"""Phase 1.8 — query-in-place mutation directive execution.

Implements the expand-then-integrate pipeline for ``DeclCommandNode``
(``?`` lines carrying mutation directives, inside a container declaration).
The query is resolved against the source tree, per-match modifiers
(attribute mutations, ``AS`` rename) are applied to clones of the matches,
and the result is integrated under the enclosing target container.

Pipeline (per spec §6 + §7a + §7b):

    1. Resolve cmd.path against the tree → list of matched nodes.
    2. Validate directive combos (NEW + FILL exclusive, REMOVED standalone,
       AS multi-match guard).
    3. For each match:
       a. Clone the match.
       b. Apply attribute modifications from cmd.attributes (replacement /
          modify mode; MERGED forces modify mode).
       c. Apply AS(NewName) rename.
       d. Compute placement chain via literal-prefix-stripping (§7a).
    4. Integrate per conflict-resolution directive:
       - default: re-declared name's attributes get replaced; children of
         unmentioned names preserved; new names added.
       - NEW: pre-wipe destination subtree, then default.
       - FILL: skip whole block if target already has the named child.
    5. Post-integration source-side effects:
       - MOVED: delete each matched source node (only if integrated).
    6. REMOVED short-circuits the expand path (§F of the brief).

Phase 3 (spec v2.1.4): query-position APPEND is rejected outright with
``TERSE_QUERY_ERR``. The invariant is "pure queries cannot mutate
state" — the `? path APPEND "text"` form was the lone exception in
Phase 1.8 and the user explicitly retired it. APPEND now requires a
container-level declaration (lexer support tracked separately).

Behavior is ported from the original (private) C# reference
implementation, ``TERSE2/Models``:

- Default merge (replacement mode + child preservation):
  ``DeclarativeExpander.cs`` (top-level expansion) +
  ``StateModeler.Command.cs`` (replace-children semantics).
- NEW marker: ``DeclarativeExpander.Directives.cs`` ``ParseNewDirective``.
- AS rename: ``DeclarativeExpander.Directives.cs`` ``ApplyRenameToHierarchy``.
- MOVED source-delete: ``DeclarativeExpander.Directives.cs``
  (``_movedSourcePaths`` + post-pass REMOVED-emit).

C# does not implement FILL (it silently strips unknown directives via
``StripUnknownDirectivesAtEnd``). Phase 1.8 introduces FILL as a v2.1.3
spec addition; semantics are defined in spec/syntax/05-semantic-rules.md
§7b.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .ast_nodes import (
    AttributeNode,
    AttrMutation,
    DeclCommandNode,
    FlagAttrNode,
    IdentifierAttrNode,
    MutationDirectiveKind,
    MutationDirectiveNode,
    QueryDirectiveNode,
    QueryNode,
    QueryPath,
    RawValueAttrNode,
    is_mixed_prefix_attr_list,
)
from .errors import TerseError
from .semantic import normalize_name

if TYPE_CHECKING:
    from .state import Container, Object, StateTree


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def evaluate_decl_command(
    target: "Container",
    cmd: "DeclCommandNode | QueryNode",
    tree: "StateTree",
) -> None:
    """Execute a declarative-position query against ``tree`` under ``target``.

    Accepts either a ``DeclCommandNode`` (carries mutation directives /
    attribute mods) or a bare ``QueryNode`` (no directives — default merge).

    The function mutates ``tree`` in place. ``target`` is the enclosing
    container that received the ``?`` line in source order. Empty match
    sets are not an error — they simply produce no integration.
    """
    from ._query_eval import evaluate_in_place
    from .state import Container

    # ----- Normalize input shape -----
    if isinstance(cmd, DeclCommandNode):
        path = cmd.path
        attributes = list(cmd.attributes) if cmd.attributes else []
        query_directives = list(cmd.query_directives)
        mutation_directives = list(cmd.mutation_directives)
        cmd_span = cmd.span
    else:
        # Bare QueryNode in declarative position — default merge.
        path = cmd.path
        attributes = []
        query_directives = list(cmd.directives)
        mutation_directives = []
        cmd_span = cmd.span

    # ----- Directive scan -----
    has = _DirectiveSet(mutation_directives)

    # ----- Compatibility validation (safety net; parser may already cover) -----
    if has.new and has.fill:
        raise TerseError(
            "NEW and FILL are mutually exclusive — pick one "
            "conflict-resolution mode (spec §8 directive compatibility).",
            cmd_span,
            "TERSE_QUERY_ERR",
        )
    if has.removed and (has.new or has.fill or has.moved or has.as_dir
                        or has.append):
        raise TerseError(
            "REMOVED is standalone — it cannot combine with copy/move/"
            "rename/append (spec §8 directive compatibility).",
            cmd_span,
            "TERSE_QUERY_ERR",
        )
    # Phase 3: query-position APPEND is rejected. Pure queries cannot
    # mutate state, and the only place APPEND used to live (the `? path
    # APPEND "text"` form) is now disallowed by spec v2.1.4. APPEND must
    # arrive through a container-level declaration. Container-line APPEND
    # tokenization is tracked separately (see test_query_in_place.py
    # xfail block); when that lands, the directive will route through a
    # different code path and never reach evaluate_decl_command via a `?`
    # line.
    if has.append:
        raise TerseError(
            "APPEND requires a container-level declaration; "
            "query-position APPEND (? path APPEND ...) is not supported.",
            cmd_span,
            "TERSE_QUERY_ERR",
        )

    # ----- Build a synthetic QueryNode for path resolution -----
    # v2.7 feature: slice mutation directives (FIRST n / LAST n) piggy-
    # back on the QueryNode directive list so the shared evaluator in
    # ``_query_eval`` applies them uniformly for pure-query AND
    # decl-command callers. The QueryNode.directives field is nominally
    # typed as QueryDirectiveNode only, but the evaluator dispatches on
    # ``.directive`` field values — a slice MutationDirectiveNode with
    # kind FIRST/LAST + integer argument is transparent to
    # QueryDirectiveKind checks and fires only in ``_extract_slice``.
    slice_dirs = [
        d for d in mutation_directives
        if d.directive in (
            MutationDirectiveKind.FIRST, MutationDirectiveKind.LAST,
        )
        and isinstance(getattr(d, "argument", None), str)
        and d.argument.strip().isdigit()
    ]
    qnode = QueryNode(
        span=cmd_span,
        path=path,
        directives=list(query_directives) + slice_dirs,
    )
    matches, depth_levels = evaluate_in_place(tree, qnode)

    # ----- AS multi-match guard -----
    if has.as_dir and len(matches) > 1:
        raise TerseError(
            "AS(NewName) requires a single-match query (spec §8).",
            cmd_span,
            "TERSE_QUERY_ERR",
        )

    # ----- Short-circuit: REMOVED in query position -----
    if has.removed:
        for match in matches:
            _delete_node_from_parent(match.node)
        return

    # ----- Standard pipeline: clone + transform + integrate -----
    moved_sources: list["Container | Object"] = []
    for match in matches:
        matched = match.node
        was_wildcard = match.kinds

        # Step a-c: build the transformed clone of the matched node.
        cloned_match = _clone_node_with_depth(matched, depth_levels)
        if attributes:
            _apply_attrs_to_node(cloned_match, attributes, force_modify=has.merged)
        if has.as_dir:
            new_name = has.as_name or ""
            cloned_match.display_name = new_name
            cloned_match.normalized_name = normalize_name(new_name)

        # Step d: compute placement chain (§7a literal-prefix-stripping).
        preserved_chain = _build_preserved_chain(
            matched, cloned_match, was_wildcard,
        )

        # Step 4: integrate.
        integrated = _integrate(
            target, preserved_chain, has,
        )
        if integrated and has.moved:
            moved_sources.append(matched)

    # Step 5: MOVED source delete (only after successful integration).
    if has.moved:
        for src in moved_sources:
            _delete_node_from_parent(src)


# ---------------------------------------------------------------------------
# Directive set helper
# ---------------------------------------------------------------------------

class _DirectiveSet:
    """Flatten the directive list into named flags + arguments."""

    __slots__ = (
        "new", "fill", "moved", "as_dir", "as_name", "removed",
        "append", "append_text", "merged",
    )

    def __init__(self, directives: list[MutationDirectiveNode]) -> None:
        self.new = False
        self.fill = False
        self.moved = False
        self.as_dir = False
        self.as_name: str | None = None
        self.removed = False
        self.append = False
        self.append_text: str | None = None
        self.merged = False
        for d in directives:
            kind = d.directive
            if kind == MutationDirectiveKind.NEW:
                self.new = True
            elif kind == MutationDirectiveKind.FILL:
                self.fill = True
            elif kind == MutationDirectiveKind.MOVED:
                self.moved = True
            elif kind == MutationDirectiveKind.AS:
                self.as_dir = True
                arg = d.argument
                if isinstance(arg, str):
                    self.as_name = arg.strip()
            elif kind == MutationDirectiveKind.REMOVED:
                self.removed = True
            elif kind == MutationDirectiveKind.APPEND:
                self.append = True
                arg = d.argument
                if isinstance(arg, str):
                    self.append_text = _strip_quotes(arg)
            elif kind == MutationDirectiveKind.MERGED:
                self.merged = True


# ---------------------------------------------------------------------------
# Cloning — routes through the public ``.clone()`` surface (v2.5 D6/C
# dogfood proof: no duplicated private helpers). The single call site
# below is the depth-capped variant used by query-in-place expansion.
# ---------------------------------------------------------------------------

def _clone_node_with_depth(
    src: "Container | Object", depth: int | None,
) -> "Container | Object":
    """Clone via the public API, honoring an optional depth cap.

    Thin wrapper preserved so the two call sites read at intent-level
    rather than sprouting a ``max_depth=depth_levels`` kwarg. The
    actual cloning walk lives in ``state._deep_clone``.
    """
    return src.clone(max_depth=depth)


# ---------------------------------------------------------------------------
# Attribute mutation application
# ---------------------------------------------------------------------------

def _apply_attrs_to_node(
    node: "Container | Object",
    attrs: list[AttributeNode],
    *,
    force_modify: bool = False,
) -> None:
    """Apply query-line attribute modifications to ``node``.

    Mode selection (spec §6a):
      - MODIFY: every non-raw attribute carries `+`/`-` prefix, OR
        ``force_modify`` is true (MERGED directive present). Surgical
        add/remove on top of existing attrs.
      - REPLACEMENT: otherwise. New attrs replace all existing wholesale.

    v2.6 D2: a mixed list is caught and discarded at the parser
    (TERSE042 emitted, attribute list emptied), so this function
    always sees either an empty list, an all-prefixed list, or an
    all-unprefixed list.
    """
    if not attrs:
        return

    all_prefixed = all(
        getattr(a, "mutation", AttrMutation.MERGE) in (
            AttrMutation.ADD, AttrMutation.REMOVE,
        )
        for a in attrs
        if not isinstance(a, RawValueAttrNode)
    )
    modify_mode = all_prefixed or force_modify

    if not modify_mode:
        node.attrs.clear()

    for attr_node in attrs:
        mutation = getattr(attr_node, "mutation", AttrMutation.MERGE)
        if mutation == AttrMutation.REMOVE:
            # Mirror state._load_attributes REMOVE semantics: a bare
            # `-name` (FlagAttrNode) drops either kind; an explicit
            # IdentifierAttrNode REMOVE only drops variables. Routed
            # through the public ``AttrsView.remove`` so this call
            # site keeps its promise of "no private-slot pokes"
            # (v2.5 D6/C dogfood).
            norm = attr_node.normalized_name
            if isinstance(attr_node, IdentifierAttrNode):
                for existing in list(node.attrs):
                    if (
                        existing.is_variable
                        and existing.normalized_name == norm
                    ):
                        node.attrs.remove(existing.display_name)
            elif isinstance(attr_node, FlagAttrNode):
                for existing in list(node.attrs):
                    if (
                        (existing.is_variable or existing.is_marker)
                        and existing.normalized_name == norm
                    ):
                        node.attrs.remove(existing.display_name)
            continue

        if isinstance(attr_node, IdentifierAttrNode):
            value = attr_node.value.value if attr_node.value is not None else None
            node.set_identifier(attr_node.display_name, value)
        elif isinstance(attr_node, FlagAttrNode):
            node.add_flag(attr_node.display_name, attr_node.is_bracketed)
        elif isinstance(attr_node, RawValueAttrNode):
            value = attr_node.value.value if attr_node.value is not None else None
            # Public raw-value entrance: ``add_raw`` preserves the
            # original TypedValue so the serializer re-emits with the
            # same kind (typed literal vs. quoted string) as source.
            node.attrs.add_raw(value, raw_typed_value=attr_node.value)


# ---------------------------------------------------------------------------
# Placement chain (literal-prefix-stripping per §7a)
# ---------------------------------------------------------------------------

def _build_preserved_chain(
    matched_orig: "Container | Object",
    matched_clone: "Container | Object",
    was_wildcard: list[bool] | None,
) -> list["Container | Object"]:
    """Build the placement chain top-down.

    Returns a list of nodes to nest under ``target`` in order. The
    deepest entry is ``matched_clone`` (the transformed match); any
    entries before it are shallow clones of the wildcard-matched
    ancestors that the §7a rule preserves.
    """
    if was_wildcard is None:
        # Synthetic match (e.g. from REFERENCES) — place directly.
        return [matched_clone]

    # Walk back from matched_orig collecting the segment-aligned ancestor
    # chain (one node per resolved segment). Uses the public ``.parent``
    # surface (v2.5 D6/C — no more ``getattr(n, "_parent", None)``).
    chain: list["Container | Object"] = []
    n: "Container | Object | None" = matched_orig
    for _ in range(len(was_wildcard)):
        if n is None:
            break
        chain.append(n)
        n = n.parent
    chain.reverse()

    # Find the first wildcard segment; literal segments before it are
    # stripped per §7a.
    first_preserved = next(
        (i for i, w in enumerate(was_wildcard) if w),
        len(was_wildcard),
    )
    preserved = chain[first_preserved:]
    if not preserved:
        # All segments literal — drop entire prefix; place the match.
        return [matched_clone]

    # Rebuild with shallow clones for ancestors and the transformed clone
    # at the deepest position.
    rebuilt: list["Container | Object"] = []
    for i, node in enumerate(preserved):
        if i == len(preserved) - 1:
            rebuilt.append(matched_clone)
        else:
            rebuilt.append(_clone_node_shallow(node))
    return rebuilt


# ---------------------------------------------------------------------------
# Integration (default / NEW / FILL)
# ---------------------------------------------------------------------------

def _integrate(
    target: "Container",
    chain: list["Container | Object"],
    has: _DirectiveSet,
) -> bool:
    """Integrate the chain under ``target`` per the directive set.

    Returns True if any state was integrated; False if FILL skipped.
    """
    from .state import Container

    if not chain:
        return False

    head = chain[0]
    name = head.normalized_name
    existing = target.get_child(name)

    # FILL: per top-level expanded name, if target already has it, skip
    # the entire block (spec §6 / brief §C).
    if has.fill and existing is not None:
        return False

    # NEW: pre-wipe at top-level if name exists (spec §6 / brief §C).
    if has.new and existing is not None:
        # discard_child is the soft form — remove_child now raises
        # KeyError on miss under the v2.5 D6 Phase B contract, and
        # since we've already confirmed presence via `existing`, we
        # could safely call either; `discard_child` documents intent.
        target.discard_child(name)
        existing = None

    if existing is None:
        # No existing — attach the chain head and proceed by adding the
        # rest of the chain as nested children of the head clone (which
        # for shallow ancestor entries has no children attached yet).
        target.add_child(head)
        cur: "Container | Object" = head
        for nxt in chain[1:]:
            if isinstance(cur, Container):
                cur.add_child(nxt)
            cur = nxt
        return True

    # Existing present — merge per default rules. The chain "extends"
    # through `existing`: walk down, ensuring ancestors merge, until we
    # reach the deepest entry (which carries the actual subtree).
    cur_target: "Container | Object" = existing
    for i, link in enumerate(chain):
        is_last = i == len(chain) - 1
        if is_last:
            _merge_into(cur_target, link)
        else:
            # Replace this ancestor's attributes with link's attributes
            # (shallow clones carry only attrs anyway).
            _replace_attrs(cur_target, link)
            # Descend to the next chain segment under cur_target.
            nxt = chain[i + 1]
            child = (
                cur_target.get_child(nxt.normalized_name)
                if isinstance(cur_target, Container)
                else None
            )
            if child is None:
                # Add the rest of the chain as new descendants and stop.
                if isinstance(cur_target, Container):
                    cur_target.add_child(nxt)
                    nested: "Container | Object" = nxt
                    for further in chain[i + 2:]:
                        if isinstance(nested, Container):
                            nested.add_child(further)
                        nested = further
                return True
            cur_target = child
    return True


def _replace_attrs(dest: "Container | Object", src: "Container | Object") -> None:
    """Replace ``dest``'s attributes with ``src``'s (default-mode behavior).

    v2.5 D6/C dogfood: routes through the public ``AttrsView`` surface
    so this helper touches no private slots.
    """
    dest.attrs.clear()
    for attr in src.attributes:
        if attr.is_marker:
            dest.attrs.add_marker(
                attr.display_name, bracketed=attr.is_bracketed,
            )
        elif attr.is_variable:
            dest.attrs.add_var(attr.display_name, attr.value)
        else:
            dest.attrs.add_raw(
                attr.value, raw_typed_value=attr.raw_typed_value,
            )


def _merge_into(
    existing: "Container | Object",
    incoming: "Container | Object",
) -> None:
    """Default integration: replace attrs, recursively merge mentioned children.

    Ports the "re-declared name → attributes replaced; children of
    unmentioned names preserved" behavior from TERSE's standard
    declaration-apply path. Children present on ``existing`` but absent
    from ``incoming`` are preserved untouched.
    """
    from .state import Container

    _replace_attrs(existing, incoming)
    if isinstance(existing, Container) and isinstance(incoming, Container):
        if incoming.text is not None:
            existing.text = incoming.text
        for child in incoming.children:
            existing_child = existing.get_child(child.normalized_name)
            if existing_child is None:
                existing.add_child(child)
            else:
                _merge_into(existing_child, child)


# ---------------------------------------------------------------------------
# REMOVED + APPEND helpers
# ---------------------------------------------------------------------------

def _delete_node_from_parent(node: "Container | Object") -> None:
    parent = node.parent
    if parent is None:
        return
    # discard_child (soft form) — a REMOVED directive that fires twice
    # against an already-detached node is not a hard error.
    parent.discard_child(node.normalized_name)


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s
