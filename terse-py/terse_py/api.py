"""High-level API for TERSE v2.1.

This module provides the public API for parsing, querying, and mutating
TERSE state trees.

Usage:
    import terse_py as terse

    tree = terse.parse('''
    # Characters
    ## Kell(level: 5; class: fighter)
    health(hp: 25; max hp: 80; wounded)
    ''')

    print(tree.Characters.Kell.health.hp)  # 25
"""

from __future__ import annotations

from pathlib import Path

from ._atomic import atomic_write_text
from ._inplace import evaluate_decl_command
from ._query_eval import (
    evaluate_in_place,
    evaluate_query,
)
from .ast_nodes import (
    ContainerNode,
    DeclCommandNode,
    DocumentNode,
    QueryNode,
)
from .errors import Diagnostic, TerseError
from .parser import Parser, parse_query_expression
from .semantic import validate_document
from .state import (
    Container,
    Object,
    StateTree,
    apply_placements_from_ast,
    serialize,
)


def parse(source: str) -> StateTree:
    """Parse TERSE text and return a StateTree.

    Args:
        source: TERSE-formatted text.

    Returns:
        A StateTree providing Pythonic access to the state hierarchy.

    Raises:
        TerseError: If the source contains unrecoverable parse errors,
            including TERSE031 handle-collisions (two siblings with
            different displays that normalize to the same handle).
    """
    parser = Parser(source)
    doc = parser.parse()
    # A short list of errors *block* state construction rather than
    # merely being reported by ``validate()``:
    #   TERSE031 — sibling handle collision. Placing the second sibling
    #     would silently corrupt the first.
    #   TERSE038 — DEPTH combined with MOVED. Executing the decl-command
    #     would clone only the top N levels of the source subtree and
    #     then delete the source, silently destroying every descendant
    #     below the cap. See test_v2_5_query_tail.py for the
    #     regression that locks this behavior.
    _FATAL_PARSE_CODES = {"TERSE031", "TERSE038"}
    for d in parser.diagnostics:
        if d.severity == "error" and d.code in _FATAL_PARSE_CODES:
            raise TerseError(d.message, d.span, d.code)
    tree = StateTree.from_ast(doc)
    # v2.5 D2: placement directives ([FIRST]/[LAST]/[BEFORE x]/[AFTER x])
    # are resolved after the tree is built so anchor lookup sees the
    # final child set. Diagnostics accumulate onto parser.diagnostics so
    # validate() surfaces them.
    apply_placements_from_ast(tree, doc, parser.diagnostics)
    _expand_in_place_queries(tree, doc)
    return tree


def parse_ast(source: str) -> DocumentNode:
    """Parse TERSE text and return the raw AST (for advanced use).

    Args:
        source: TERSE-formatted text.

    Returns:
        The DocumentNode AST root.
    """
    parser = Parser(source)
    return parser.parse()


def load(path: str | Path) -> StateTree:
    """Load a TERSE file from disk and parse it.

    Args:
        path: Path to a .terse file.

    Returns:
        A StateTree.

    Raises:
        FileNotFoundError: If the file doesn't exist.
        TerseError: If parsing fails.
    """
    p = Path(path)
    # ``utf-8-sig`` strips a UTF-8 BOM if present (common from Notepad
    # and some VS Code configurations) without leaking the BOM bytes
    # into the first container's display name. Plain UTF-8 files load
    # unchanged.
    source = p.read_text(encoding="utf-8-sig")
    return parse(source)


def dumps(tree: StateTree) -> str:
    """Serialize a StateTree back to TERSE text.

    Args:
        tree: The StateTree to serialize.

    Returns:
        TERSE-formatted text string.
    """
    return serialize(tree)


def dump(tree: StateTree, path: str | Path) -> None:
    """Serialize a StateTree and write it to a file atomically.

    Args:
        tree: The StateTree to serialize.
        path: Output file path.
    """
    atomic_write_text(Path(path), dumps(tree))


def validate(source: str) -> list[Diagnostic]:
    """Parse and validate TERSE text, returning diagnostics.

    Args:
        source: TERSE-formatted text.

    Returns:
        List of Diagnostic objects (warnings and errors).
    """
    parser = Parser(source)
    doc = parser.parse()
    diagnostics = list(parser.diagnostics)
    # v2.5 D2: placement diagnostics (TERSE032, TERSE033) surface only
    # after the state tree is built and the placement pass runs.
    # validate() has to mirror that so authoring tools see them.
    try:
        tree = StateTree.from_ast(doc)
        apply_placements_from_ast(tree, doc, diagnostics)
    except TerseError:
        # Tree building failed on a fatal parser code (TERSE031/038);
        # already surfaced via parser.diagnostics.
        pass
    diagnostics.extend(validate_document(doc))
    return diagnostics


def query(tree: StateTree, path: str) -> list[Container | Object]:
    """Query a StateTree using a dot-path expression.

    Args:
        tree: The StateTree to query.
        path: Dot-separated path, e.g. "Characters.Kell.health".
              May optionally include a leading '?'. Supports '*'
              wildcard for all children. Trailing depth bounds
              ('#'/'##') cap subtree emission to N levels. Read-only
              directives (WHERE, REFERENCES, CONTAINERS, WHEN) filter
              or augment the result set per spec §Query Directives.

    Returns:
        List of matching Container or Object nodes after directive
        evaluation and depth-bound capping.

    Raises:
        TerseError: If the expression contains a v2.1 reserved form —
            ``?Name`` mid-path iterator (TERSE022), mid-path depth bound
            ``#``/``##`` (TERSE007), or a reserved future directive
            (FUZZY/LINQ/AUTONUMBER/MORE — TERSE023). Also raised on
            malformed WHERE / WHEN arguments (TERSE_QUERY_ERR) and on
            invalid directive combinations (REFERENCES + CONTAINERS).
    """
    expr = path.strip()
    if expr.startswith("?"):
        expr = expr[1:].lstrip()
    if not expr:
        return list(tree.roots)

    node, diagnostics = parse_query_expression(expr)
    errors = [d for d in diagnostics if d.severity == "error"]
    if errors:
        first = errors[0]
        raise TerseError(first.message, first.span, first.code)

    # v2.7 Bug 3 defense-in-depth: parse_query_expression already
    # downgrades decl-only shapes to an empty QueryNode + diagnostic
    # error. If a future caller construction path bypasses that guard
    # (or a downstream refactor drops it), this belt-and-suspenders
    # check refuses to hand a DeclCommandNode to evaluate_query — which
    # would AttributeError-crash on ``.directives`` and surface as
    # TERSE_SYS_001 to the user. Clean TERSE_QUERY_ERR instead.
    if isinstance(node, DeclCommandNode):
        raise TerseError(
            "pure-query API received a decl-command shape (directives "
            "or attributes require a declarative landing position). "
            "The query unit is dropped.",
            node.span,
            "TERSE_QUERY_ERR",
        )

    if not node.path.segments and not node.directives:
        return list(tree.roots)

    return evaluate_query(tree, node)


# ---------------------------------------------------------------------------
# In-place query expansion (declarative-position queries)
# ---------------------------------------------------------------------------
#
# Implements spec/syntax/05-semantic-rules.md §7a *In-Place Context
# Stripping*: when a `?` line lives inside a container declaration, the
# matched subtree is placed under that container with the literal-named
# prefix of the query path stripped, and any `*`-matched segments
# preserved as part of the placed structure. Phase 1.7 routes both the
# pure-query and in-place paths through ``_query_eval`` so directive
# evaluation and depth-bound capping stay in lock-step.


# v2.5 D6 Phase C: the local ``_clone_container`` / ``_clone_object``
# duplicates were deleted; the sole public deep-copy is
# ``StateNode.clone`` (backed by ``state._deep_clone``). Everything in
# this file that used to call the local helpers now delegates.


def _expand_in_place_queries(tree: StateTree, doc: DocumentNode) -> None:
    """Walk the AST and apply query-in-place context stripping.

    Each ``? path`` line that appears inside a container declaration is
    resolved against the freshly-built ``tree`` and the matched subtrees
    are placed under the enclosing container, with the literal-named
    prefix of the query path stripped (per spec §7a). Wildcard-matched
    segments are preserved as part of the placed structure.
    """
    for ast_root in doc.children:
        target = tree._roots.get(ast_root.normalized_name)
        if isinstance(target, Container):
            _expand_container_queries(target, ast_root, tree)


def _expand_container_queries(
    target: Container, ast_node: ContainerNode, tree: StateTree,
) -> None:
    for child_ast in ast_node.children:
        if isinstance(child_ast, (QueryNode, DeclCommandNode)):
            # Phase 1.8: both shapes funnel through evaluate_decl_command
            # so default-merge semantics apply uniformly. Bare QueryNode
            # is treated as a default integration (no directive flags).
            evaluate_decl_command(target, child_ast, tree)
        elif isinstance(child_ast, ContainerNode):
            sub_target = target.get_child(child_ast.normalized_name)
            if isinstance(sub_target, Container):
                _expand_container_queries(sub_target, child_ast, tree)


def _apply_in_place_query(
    target: Container, query: QueryNode, tree: StateTree,
) -> None:
    if not query.path.segments and not query.directives:
        # Bare ? in declarative position: place all roots under target.
        for root in tree.roots:
            target.add_child(_clone_container(root))
        return

    matches, depth_levels = evaluate_in_place(tree, query)

    for match in matches:
        was_wildcard = match.kinds
        matched = match.node

        # Synthetic matches (e.g. from REFERENCES) carry no wildcard
        # structure — clone them whole under `target`, respecting the
        # depth cap if one is set.
        if was_wildcard is None:
            target.add_child(_clone_node_with_depth(matched, depth_levels))
            continue

        # Spec §7a: strip the literal-named *prefix* of the query path
        # and preserve any wildcard-matched segments.
        # Walk back up from `matched` to assemble the segment-aligned
        # chain (one node per resolved segment).
        chain: list[Container | Object] = []
        n: Container | Object | None = matched
        for _ in range(len(was_wildcard)):
            if n is None:
                break
            chain.append(n)
            n = getattr(n, "_parent", None)
        chain.reverse()

        # Find the first preserved (wildcard) segment; literal segments
        # before it are stripped.
        first_preserved = next(
            (i for i, w in enumerate(was_wildcard) if w), len(was_wildcard)
        )
        preserved = chain[first_preserved:]

        if not preserved:
            # All segments literal — drop entire prefix; place the match.
            target.add_child(_clone_node_with_depth(matched, depth_levels))
            continue

        # Build the placed structure top-down: the outermost preserved
        # node becomes a child of `target`; each next preserved node is
        # nested as a child of the previous; the last preserved gets the
        # subtree clone (capped to ``depth_levels`` if set).
        outer = (
            _clone_node_shallow(preserved[0])
            if len(preserved) > 1
            else _clone_node_with_depth(preserved[0], depth_levels)
        )
        cur = outer
        for i in range(1, len(preserved)):
            cloned = (
                _clone_node_with_depth(preserved[i], depth_levels)
                if i == len(preserved) - 1
                else _clone_node_shallow(preserved[i])
            )
            if isinstance(cur, Container):
                cur.add_child(cloned)
            cur = cloned
        target.add_child(outer)


def _clone_node_with_depth(
    src: Container | Object, depth: int | None,
) -> Container | Object:
    """Clone via the public API, honoring an optional depth cap.

    v2.5 D6 Phase C: the local depth-capped helper family was deleted;
    the depth cap now lives on ``StateNode.clone(max_depth=...)`` in
    ``state.py``. This wrapper is preserved as a call-site convenience
    only.
    """
    return src.clone(max_depth=depth)


def _clone_node(src: Container | Object) -> Container | Object:
    return src.clone()


def _clone_node_shallow(src: Container | Object) -> Container | Object:
    """Clone a node's identity (name + attributes) without children."""
    return src.clone(max_depth=0)
