"""Shared read-only query evaluator for TERSE v2.1 (Phase 1.7).

Both the pure-query API (``api.query``) and in-place query expansion
(``api._apply_in_place_query``) funnel through this module so directive
evaluation and depth-bound capping stay in lock-step.

The evaluator runs in this order:

    1. Resolve the path (excluding any trailing depth segment).
    2. Apply WHERE / WHEN as conjunctive predicate filters.
    3. Apply REFERENCES (one-hop @-target expansion) or CONTAINERS
       (drop Object/text). REFERENCES + CONTAINERS is rejected per
       spec/syntax/05-semantic-rules.md §8.
    4. Apply trailing depth-bound capping (`Path.#` / `Path.##` /
       `? #` / `? ##`) — flatten base node + descendants up to N levels.

Behavior is ported from the original (private) C# reference
implementation, ``TERSE2``:

- WHERE: ``Models/DeclarativeExpander.Filtering.cs``
- REFERENCES: ``Models/DeclarativeExpander.References.cs``
- WHEN: ``Services/TimeframeService.cs`` (we follow the spec's strict
  semantics — bare year / month-year / full date — over ANY datetime
  attribute, not the C# fuzzy ±1-month/±6-day match against named
  ``when`` / ``month_when`` / ``year_when`` attributes; flagged in the
  Phase 1.7 report).
- Depth: ``Models/StateModeler.Query.cs`` (search "depth" — the
  ``CollectDepthLimited`` / ``CollectRootDepth`` / ``IsChildWithinDepth``
  region around lines 688–770 / 1040–1062).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Iterator, Union

from .ast_nodes import (
    DepthSegment,
    MutationDirectiveKind,
    MutationDirectiveNode,
    NameSegment,
    QueryDirectiveKind,
    QueryDirectiveNode,
    QueryNode,
    QueryPath,
    QueryPathSegment,
    VariableSegment,
    WildcardSegment,
)
from .errors import Diagnostic, SourceSpan, TerseError
from .semantic import normalize_name

if TYPE_CHECKING:
    from .state import Container, Object, StateTree


# ---------------------------------------------------------------------------
# Result shape
# ---------------------------------------------------------------------------

@dataclass
class _QueryMatch:
    """A single resolved match.

    ``kinds`` mirrors the post-resolve segment list: True at index i means
    the i-th literal segment was consumed by a wildcard (`*`); False means
    it was a literal name match. ``None`` is used for synthetic matches
    introduced by REFERENCES (no wildcard structure).
    """

    node: "Container | Object"
    kinds: list[bool] | None = None


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def evaluate_query(tree: "StateTree", qnode: QueryNode) -> list["Container | Object"]:
    """Pure read-only query: returns matches after directives + depth cap."""
    out, _ = evaluate_query_with_emission(tree, qnode)
    return out


def evaluate_query_with_emission(
    tree: "StateTree", qnode: QueryNode,
    *, diagnostics: "list | None" = None,
) -> tuple[list["Container | Object"], set[int] | None]:
    """Evaluate a query and return (matches, matched_ids).

    ``matches`` is the list of nodes that should appear in the output —
    deduplicated and expanded (depth walk and/or recursive container
    closure) per the directives in play.

    ``matched_ids`` is the set of ``id()`` values for every node in
    ``matches`` when a filter directive (DepthSpec or CONTAINERS) is
    active. The CLI serializer uses this set to prune the live-tree
    walk so descendants the filter excluded are not re-introduced.

    When neither a depth bound nor CONTAINERS is in play, ``matched_ids``
    is ``None`` and CLI emission is free to walk each match's full
    subtree (preserving the spec's "unfiltered query returns subtree"
    semantics — `?Foo` keeps everything under Foo).
    """
    from .state import Container

    matches, depth = _evaluate_to_matches(tree, qnode, diagnostics=diagnostics)
    has_containers = any(
        d.directive == QueryDirectiveKind.CONTAINERS for d in qnode.directives
    )
    has_depth = depth is not None
    has_contains = any(
        d.directive == QueryDirectiveKind.CONTAINS for d in qnode.directives
    )

    # v2.6 D1.3: CONTAINS is grep-shaped — a matching container does
    # NOT drag its full subtree into the result. Return the matched
    # nodes with a matched_ids restricted to just those nodes; the
    # serializer will emit each match's decl line + its own TEXT
    # only, ancestors preserved as bare headers.
    if has_contains and not has_depth and not has_containers:
        node_list = [m.node for m in matches]
        return node_list, {id(n) for n in node_list}

    if not has_depth and not has_containers:
        return [m.node for m in matches], None

    out: list["Container | Object"] = []
    seen: set[int] = set()

    if has_depth:
        # Root-depth queries (``? #`` / ``? ##``) count total levels
        # from root, where 1 = roots only. Path-depth queries
        # (``Path.#`` / ``Path.##``) count relative levels under the
        # base, where 1 = base + 1 level of children. Cf.
        # ``CollectRootDepth`` vs ``CollectDepthLimited`` in
        # StateModeler.Query.cs.
        is_root_depth = (
            not qnode.path.segments
            or (
                len(qnode.path.segments) == 1
                and isinstance(qnode.path.segments[0], DepthSegment)
            )
        )
        walk_depth = depth - 1 if is_root_depth else depth
        if walk_depth < 0:
            walk_depth = 0
        for m in matches:
            for desc in _walk_with_depth(m.node, walk_depth):
                ident = id(desc)
                if ident in seen:
                    continue
                if has_containers and not isinstance(desc, Container):
                    continue
                seen.add(ident)
                out.append(desc)
    else:
        # CONTAINERS without depth: recursive container-only closure
        # under each match. Spec §"CONTAINERS — return only containers,
        # excluding objects and text" is recursive on intent.
        for m in matches:
            for desc in _walk_all_containers(m.node):
                ident = id(desc)
                if ident in seen:
                    continue
                seen.add(ident)
                out.append(desc)

    return out, {id(n) for n in out}


def _walk_all_containers(node: "Container | Object") -> Iterator["Container"]:
    """Yield ``node`` and every descendant Container (skipping Objects)."""
    from .state import Container

    if not isinstance(node, Container):
        return
    yield node
    for child in node.children:
        yield from _walk_all_containers(child)


def evaluate_in_place(
    tree: "StateTree", qnode: QueryNode,
    *, diagnostics: "list | None" = None,
) -> tuple[list[_QueryMatch], int | None]:
    """In-place mode: returns matches with wildcard kinds + depth cap (if any).

    The caller (``api._apply_in_place_query``) is responsible for cloning
    the matched subtrees into the target container, applying the literal-
    prefix-stripping rule from spec §7a, and respecting ``depth`` when
    cloning descendants.

    v2.6 D5: pass a ``diagnostics`` list to collect TERSE043 warnings
    for dangling references resolved during REFERENCES expansion.
    """
    return _evaluate_to_matches(tree, qnode, diagnostics=diagnostics)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def _evaluate_to_matches(
    tree: "StateTree", qnode: QueryNode,
    *, diagnostics: "list | None" = None,
) -> tuple[list[_QueryMatch], int | None]:
    path = qnode.path
    directives = list(qnode.directives)

    # Reject REFERENCES + CONTAINERS combo (§8). FUZZY/LINQ are already
    # rejected at parse time (TERSE023).
    has_refs = any(d.directive == QueryDirectiveKind.REFERENCES for d in directives)
    has_cont = any(d.directive == QueryDirectiveKind.CONTAINERS for d in directives)
    if has_refs and has_cont:
        raise TerseError(
            "REFERENCES and CONTAINERS are mutually exclusive directives "
            "(spec §8 Directive Compatibility).",
            None,
            "TERSE_QUERY_ERR",
        )

    # Detect DEPTH from the v2.5 tail (`? Path [DEPTH n]`). The
    # trailing `.#`/`.##` sugar was retired in v2.5 (TERSE037 hard
    # error), but the DepthSegment fallback path is kept as a defensive
    # branch: if a caller synthesizes a QueryNode with a trailing
    # DepthSegment programmatically, we still honor it.
    depth_levels: int | None = None
    base_segments: list[QueryPathSegment] = list(path.segments)
    for d in directives:
        if d.directive == QueryDirectiveKind.DEPTH:
            depth_levels = _parse_depth_argument(d)
            break
    if depth_levels is None and base_segments and isinstance(
        base_segments[-1], DepthSegment,
    ):
        depth_levels = base_segments[-1].levels
        base_segments = base_segments[:-1]

    # Root form (`? [DEPTH n]` / bare `? #` legacy) counts total levels
    # from root. Path form counts levels under the base. This mirrors
    # the pre-v2.5 semantics: `is_root_depth` is true iff the base path
    # is empty when DEPTH is active.
    is_root_depth = depth_levels is not None and not base_segments

    # Resolve path → base matches with wildcard kinds.
    matches = _resolve_path(tree, base_segments, is_root_depth)

    # v2.6 D1: CONTAINS is a candidate-set filter that also expands the
    # match closure to include descendants (bounded by DEPTH when
    # present). Multiple CONTAINS segments compose conjunctively — each
    # is a substring predicate against every candidate's own text.
    # Filter runs BEFORE WHERE / WHEN and BEFORE REFERENCES expands
    # (resolution #3: referenced-in nodes are NOT re-filtered).
    contains_directives = [
        d for d in directives
        if d.directive == QueryDirectiveKind.CONTAINS
    ]
    if contains_directives:
        matches = _apply_contains(
            matches, contains_directives, depth_levels, is_root_depth,
        )

    # Apply WHERE / WHEN as conjunctive filters first (before REFERENCES so
    # references are only collected from filtered matches, per brief §F).
    for d in directives:
        if d.directive == QueryDirectiveKind.WHERE:
            matches = _apply_where(matches, d)
        elif d.directive == QueryDirectiveKind.WHEN:
            matches = _apply_when(matches, d)

    # v2.7 feature: FIRST n / LAST n slicing runs AFTER filters
    # (WHERE/WHEN/CONTAINS) and BEFORE REFERENCES expansion, per brief.
    # State order is never reversed — LAST n returns the final n matches
    # in state order; FIRST n returns the first n. n > len(matches)
    # returns the whole set (no error). Parse-time already validated
    # n >= 1 int and rejected multi-slice tails, so at most one slice
    # survives here.
    slice_spec = _extract_slice(directives)
    if slice_spec is not None:
        kind, n = slice_spec
        if n < len(matches):
            if kind is MutationDirectiveKind.LAST:
                matches = matches[-n:]
            else:
                matches = matches[:n]

    # REFERENCES expands; CONTAINERS filters.
    for d in directives:
        if d.directive == QueryDirectiveKind.REFERENCES:
            matches = _apply_references(tree, matches, directive=d, diagnostics=diagnostics)
        elif d.directive == QueryDirectiveKind.CONTAINERS:
            matches = _apply_containers(matches)

    return matches, depth_levels


def _extract_slice(directives) -> "tuple[MutationDirectiveKind, int] | None":
    """v2.7 feature: return the single ``FIRST n`` / ``LAST n`` slice on
    ``directives``, or ``None`` if none present.

    The parser has already validated the argument as a positive integer
    and rejected multi-slice tails, so this scan is a straight lookup —
    the first slice-shaped directive wins. Recognizes the slice by
    kind + int-parseable argument to stay robust against callers that
    build QueryNodes programmatically (bypassing the tail parser).
    """
    for d in directives:
        kind = getattr(d, "directive", None)
        if kind not in (MutationDirectiveKind.FIRST, MutationDirectiveKind.LAST):
            continue
        arg = getattr(d, "argument", None)
        if not isinstance(arg, str):
            continue
        try:
            n = int(arg.strip())
        except ValueError:
            continue
        if n < 1:
            continue
        return kind, n
    return None


def _parse_depth_argument(directive: QueryDirectiveNode) -> int:
    """Parse a `[DEPTH n]` argument to a positive integer.

    The tail parser stores the raw argument string (whitespace-stripped)
    on the directive node. `[DEPTH 2]` → 2. Missing / non-integer / non-
    positive values raise a TERSE_QUERY_ERR that the caller surfaces at
    evaluation time — the same shape used by the other query-error
    paths (WHERE malform → TERSE024, WHEN malform → TERSE025).
    """
    arg = directive.argument
    if arg is None or not arg.strip():
        raise TerseError(
            "DEPTH requires an integer level count, e.g. [DEPTH 2] "
            "(spec §D3.1).",
            directive.span,
            "TERSE_QUERY_ERR",
        )
    try:
        levels = int(arg.strip())
    except ValueError:
        raise TerseError(
            f"DEPTH argument {arg!r} is not an integer; write "
            "[DEPTH n] where n is a positive integer.",
            directive.span,
            "TERSE_QUERY_ERR",
        )
    if levels < 1:
        raise TerseError(
            f"DEPTH argument {levels} must be a positive integer "
            "(1 = root/base only; higher counts extend downward).",
            directive.span,
            "TERSE_QUERY_ERR",
        )
    return levels


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------

def _seg_to_literal(seg: QueryPathSegment) -> str | None:
    """Reduce a path segment to a literal name or None for wildcards."""
    if isinstance(seg, NameSegment):
        return seg.value
    # WildcardSegment, VariableSegment, DepthSegment all become wildcards
    # for the path-resolve phase. (Trailing DepthSegment is stripped before
    # this is called; mid-path Depth/Variable are reserved-form rejections
    # at parse time, but defensive: treat as wildcard.)
    return None


def _resolve_path(
    tree: "StateTree",
    segments: list[QueryPathSegment],
    root_depth_only: bool,
) -> list[_QueryMatch]:
    """Resolve a query path against the tree.

    ``root_depth_only=True`` indicates a bare ``? #``/``? ##`` query —
    after stripping the trailing DepthSegment the path is empty, and we
    want the roots themselves as base matches (not all-roots-and-children).
    """
    from .state import Container

    if not segments:
        # Bare ? or trailing-depth at root: every root is a base match.
        return [_QueryMatch(node=root, kinds=[]) for root in tree.roots]

    literals = [_seg_to_literal(s) for s in segments]
    out: list[_QueryMatch] = []

    first = literals[0]
    rest = literals[1:]
    if first is None:
        for root in tree.roots:
            if not rest:
                out.append(_QueryMatch(node=root, kinds=[True]))
            else:
                for sub, kinds in _walk_with_kinds(root, rest):
                    out.append(_QueryMatch(node=sub, kinds=[True] + kinds))
    else:
        norm = normalize_name(first)
        root = tree.get_root(norm)
        if root is None:
            return []
        if not rest:
            out.append(_QueryMatch(node=root, kinds=[False]))
        else:
            for sub, kinds in _walk_with_kinds(root, rest):
                out.append(_QueryMatch(node=sub, kinds=[False] + kinds))
    return out


def _walk_with_kinds(
    node: "Container | Object",
    segs: list[str | None],
) -> Iterator[tuple["Container | Object", list[bool]]]:
    from .state import Container

    if not segs:
        yield node, []
        return
    if not isinstance(node, Container):
        return

    first = segs[0]
    rest = segs[1:]
    if first is None:
        for child in node.children:
            for sub, kinds in _walk_with_kinds(child, rest):
                yield sub, [True] + kinds
    else:
        norm = normalize_name(first)
        child = node._children.get(norm)
        if child is not None:
            for sub, kinds in _walk_with_kinds(child, rest):
                yield sub, [False] + kinds


# ---------------------------------------------------------------------------
# Depth cap traversal
# ---------------------------------------------------------------------------

def _walk_with_depth(
    node: "Container | Object", max_levels: int,
) -> Iterator["Container | Object"]:
    """Yield ``node`` plus descendants down to ``max_levels`` deep.

    ``max_levels=1`` yields ``node`` plus its immediate children. Ports
    the relative-depth logic from C# ``IsChildWithinDepth`` (StateModeler.
    Query.cs L1040-L1062).
    """
    from .state import Container

    yield node
    if max_levels <= 0 or not isinstance(node, Container):
        return
    stack: list[tuple["Container | Object", int]] = [(node, 0)]
    while stack:
        cur, level = stack.pop()
        if not isinstance(cur, Container):
            continue
        if level >= max_levels:
            continue
        for child in cur.children:
            yield child
            if isinstance(child, Container) and level + 1 < max_levels:
                stack.append((child, level + 1))


# ---------------------------------------------------------------------------
# WHERE — predicate evaluator
# ---------------------------------------------------------------------------

def _apply_where(
    matches: list[_QueryMatch], directive: QueryDirectiveNode,
) -> list[_QueryMatch]:
    expr = (directive.argument or "").strip()
    if not expr:
        raise TerseError(
            "WHERE() directive requires a predicate expression.",
            directive.span,
            "TERSE024",
        )
    try:
        ast = _parse_predicate(expr)
    except _PredicateParseError as ex:
        raise TerseError(
            f"Malformed WHERE expression: {ex}",
            directive.span,
            "TERSE024",
        ) from ex
    return [m for m in matches if _eval_predicate(ast, m.node)]


# Predicate AST: tagged tuples for compactness.
#   ("lit", typed_value)
#   ("attr", name)
#   ("cmp", op, left, right)
#   ("and", left, right)
#   ("or",  left, right)
#   ("not", operand)
#   ("group", inner)


class _PredicateParseError(Exception):
    pass


def _parse_predicate(expr: str) -> tuple:
    """Parse a WHERE expression into a predicate AST.

    Grammar:
        expr := or_expr
        or_expr := and_expr ("OR" and_expr)*
        and_expr := not_expr ("AND" not_expr)*
        not_expr := "NOT" not_expr | comparison
        comparison := operand (op operand)?
        op := == | != | < | <= | > | >=
        operand := literal | attr_ref | "(" expr ")"
        attr_ref := IDENT | "Its" "." IDENT | "Its" "[" STRING "]"
        literal := INT | FLOAT | STRING | BOOL
    """
    tokens = _tokenize_predicate(expr)
    parser = _PredicateParser(tokens)
    ast = parser.parse_or()
    if parser.peek() is not None:
        raise _PredicateParseError(
            f"unexpected trailing token: {parser.peek()!r}"
        )
    return ast


# Tokens are (kind, value) tuples.
#   ("op", str)        # == != < <= > >=
#   ("lparen", "(")
#   ("rparen", ")")
#   ("lbracket", "[")
#   ("rbracket", "]")
#   ("dot", ".")
#   ("kw", str)        # AND, OR, NOT, HAS, Its (case-folded)
#   ("ident", str)
#   ("int", int)
#   ("float", float)
#   ("str", str)
#   ("bool", bool)
#   ("has_rhs", str)   # v2.6 D4: RHS of a HAS predicate — always text,
#                     # never typed-classified (per resolution #7). Emitted
#                     # by a state-lite side-scan after the HAS keyword.


import re as _re

# Recognize either ISO date/datetime or the loose MM/DD/YYYY form as a
# whole-token literal inside a WHERE predicate. Anchored via re.match at
# a position; we do not enforce end-of-token here (the tokenizer picks
# up the trailing char naturally).
_PREDICATE_DATE_RE = _re.compile(
    r'\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?)?'
    r'|'
    r'\d{2}/\d{2}/\d{4}'
)


def _tokenize_predicate(expr: str) -> list[tuple]:
    out: list[tuple] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch.isspace():
            i += 1
            continue
        # v2.6 D4: after a HAS keyword, the next non-space run is the
        # RHS text (or a quoted string). Delegate to the RHS scanner.
        if out and out[-1] == ("kw", "HAS"):
            i, rhs = _scan_has_rhs(expr, i)
            if rhs is None:
                raise _PredicateParseError(
                    "HAS requires an attribute-name argument (a bare "
                    "word-run or a quoted string)"
                )
            out.append(("has_rhs", rhs))
            continue
        # String literal
        if ch == '"':
            j = i + 1
            buf = []
            while j < n and expr[j] != '"':
                if expr[j] == "\\" and j + 1 < n:
                    nxt = expr[j + 1]
                    if nxt == '"':
                        buf.append('"')
                        j += 2
                        continue
                    if nxt == "\\":
                        buf.append("\\")
                        j += 2
                        continue
                buf.append(expr[j])
                j += 1
            if j >= n:
                raise _PredicateParseError("unterminated string literal")
            out.append(("str", "".join(buf)))
            i = j + 1
            continue
        # Single-char punctuation
        if ch == "(":
            out.append(("lparen", "("))
            i += 1
            continue
        if ch == ")":
            out.append(("rparen", ")"))
            i += 1
            continue
        if ch == "[":
            out.append(("lbracket", "["))
            i += 1
            continue
        if ch == "]":
            out.append(("rbracket", "]"))
            i += 1
            continue
        if ch == ".":
            out.append(("dot", "."))
            i += 1
            continue
        # Comparison operators
        if ch in "=!<>":
            if ch == "=" and i + 1 < n and expr[i + 1] == "=":
                out.append(("op", "=="))
                i += 2
                continue
            if ch == "!" and i + 1 < n and expr[i + 1] == "=":
                out.append(("op", "!="))
                i += 2
                continue
            if ch == "<":
                if i + 1 < n and expr[i + 1] == "=":
                    out.append(("op", "<="))
                    i += 2
                else:
                    out.append(("op", "<"))
                    i += 1
                continue
            if ch == ">":
                if i + 1 < n and expr[i + 1] == "=":
                    out.append(("op", ">="))
                    i += 2
                else:
                    out.append(("op", ">"))
                    i += 1
                continue
            raise _PredicateParseError(f"unrecognized operator near '{ch}'")
        # v2.6 D6: date/datetime literal in WHERE. Try before the plain
        # numeric branch — `2026-07-08` starts with digits, so we need
        # to inspect further before treating the leading `2026` as an
        # int.
        if ch.isdigit():
            date_match = _PREDICATE_DATE_RE.match(expr, i)
            if date_match:
                text = date_match.group(0)
                from .semantic import parse_date_literal
                parsed = parse_date_literal(text)
                if parsed is not None:
                    out.append(("date", parsed))
                    i += len(text)
                    continue
        # Number
        if ch.isdigit() or (ch == "-" and i + 1 < n and expr[i + 1].isdigit()):
            j = i + 1
            saw_dot = False
            while j < n and (expr[j].isdigit() or expr[j] == "."):
                if expr[j] == ".":
                    if saw_dot:
                        break
                    # Distinguish between numeric float and a dot operator
                    # following an integer (e.g. "Its.foo"). If the next
                    # char isn't a digit, stop.
                    if j + 1 >= n or not expr[j + 1].isdigit():
                        break
                    saw_dot = True
                j += 1
            num_text = expr[i:j]
            if saw_dot:
                out.append(("float", float(num_text)))
            else:
                out.append(("int", int(num_text)))
            i = j
            continue
        # Identifier / keyword
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (expr[j].isalnum() or expr[j] == "_"):
                j += 1
            word = expr[i:j]
            upper = word.upper()
            if upper in ("AND", "OR", "NOT"):
                out.append(("kw", upper))
            elif upper == "HAS":
                # v2.6 D4: HAS is a flag-existence operator that binds
                # like a comparison. RHS is text (bare word-run or
                # quoted string), collected by the side-scan above
                # after the HAS token is emitted.
                out.append(("kw", "HAS"))
            elif upper == "TRUE":
                out.append(("bool", True))
            elif upper == "FALSE":
                out.append(("bool", False))
            elif word == "Its" or upper == "ITS":
                out.append(("kw", "ITS"))
            else:
                out.append(("ident", word))
            i = j
            continue
        raise _PredicateParseError(f"unexpected character {ch!r}")
    return out


def _scan_has_rhs(expr: str, i: int) -> tuple[int, str | None]:
    """Scan the RHS of a ``HAS`` predicate starting at position ``i``.

    v2.6 D4 + resolution #7: RHS is always text, never typed-classified.
    Accepted forms:
      - A quoted string: ``HAS "under review"``. Uses the standard
        escape rules (``\\"``, ``\\\\``).
      - A bare word-run: ``HAS fighter`` or ``HAS fighter class``.
        The run terminates at the first ``(``, ``)``, or the next
        top-level boolean keyword (``AND`` / ``OR`` / ``NOT``) at a
        word boundary, or end of expression.

    Returns ``(new_pos, rhs_text)``. Returns ``(new_pos, None)`` if the
    RHS is missing (empty). The caller raises TERSE024-shaped errors.
    """
    n = len(expr)
    # Skip leading whitespace inside the RHS position.
    while i < n and expr[i].isspace():
        i += 1
    if i >= n:
        return i, None
    if expr[i] == '"':
        # Delegate to a mini quoted-string scanner mirroring the outer
        # tokenizer's escape handling.
        j = i + 1
        buf: list[str] = []
        while j < n and expr[j] != '"':
            if expr[j] == "\\" and j + 1 < n:
                nxt = expr[j + 1]
                if nxt == '"':
                    buf.append('"')
                    j += 2
                    continue
                if nxt == "\\":
                    buf.append("\\")
                    j += 2
                    continue
            buf.append(expr[j])
            j += 1
        if j >= n:
            raise _PredicateParseError(
                "unterminated string literal in HAS argument"
            )
        return j + 1, "".join(buf)
    # Bare word-run. Terminate at '(', ')', or a top-level AND/OR/NOT
    # keyword at a word boundary.
    start = i
    while i < n:
        ch = expr[i]
        if ch in "()":
            break
        if ch.isspace():
            # Peek ahead: does the next non-space run spell AND/OR/NOT?
            j = i
            while j < n and expr[j].isspace():
                j += 1
            if j >= n:
                break
            # Read the next word.
            k = j
            while k < n and (expr[k].isalnum() or expr[k] == "_"):
                k += 1
            candidate = expr[j:k].upper()
            if candidate in ("AND", "OR", "NOT"):
                break
            # Otherwise, keep going — the whitespace + next word are
            # part of the multi-word RHS.
            i = k
            continue
        i += 1
    text = expr[start:i].rstrip()
    if not text:
        return i, None
    return i, text


class _PredicateParser:
    def __init__(self, tokens: list[tuple]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> tuple | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def advance(self) -> tuple:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def expect(self, kind: str) -> tuple:
        tok = self.peek()
        if tok is None or tok[0] != kind:
            raise _PredicateParseError(f"expected {kind}, got {tok!r}")
        return self.advance()

    def parse_or(self) -> tuple:
        left = self.parse_and()
        while True:
            tok = self.peek()
            if tok is None or tok != ("kw", "OR"):
                break
            self.advance()
            right = self.parse_and()
            left = ("or", left, right)
        return left

    def parse_and(self) -> tuple:
        left = self.parse_not()
        while True:
            tok = self.peek()
            if tok is None or tok != ("kw", "AND"):
                break
            self.advance()
            right = self.parse_not()
            left = ("and", left, right)
        return left

    def parse_not(self) -> tuple:
        tok = self.peek()
        if tok == ("kw", "NOT"):
            self.advance()
            inner = self.parse_not()
            return ("not", inner)
        return self.parse_comparison()

    def parse_comparison(self) -> tuple:
        left = self.parse_operand()
        tok = self.peek()
        if tok is not None and tok[0] == "op":
            self.advance()
            right = self.parse_operand()
            return ("cmp", tok[1], left, right)
        # v2.6 D4: HAS binds at comparison precedence — `Its HAS x`
        # produces a ("has", left, name) node. RHS is a raw text token
        # emitted by the tokenizer side-scan (never typed-classified,
        # per resolution #7).
        if tok is not None and tok == ("kw", "HAS"):
            self.advance()
            rhs = self.peek()
            if rhs is None or rhs[0] != "has_rhs":
                raise _PredicateParseError(
                    "HAS requires an attribute-name argument"
                )
            self.advance()
            return ("has", left, rhs[1])
        return left

    def parse_operand(self) -> tuple:
        tok = self.peek()
        if tok is None:
            raise _PredicateParseError("unexpected end of expression")
        kind = tok[0]
        if kind == "lparen":
            self.advance()
            inner = self.parse_or()
            if self.peek() is None or self.peek()[0] != "rparen":
                raise _PredicateParseError("missing closing ')'")
            self.advance()
            return ("group", inner)
        if kind in ("int", "float", "str", "bool", "date"):
            self.advance()
            return ("lit", tok[1])
        if kind == "kw" and tok[1] == "ITS":
            self.advance()
            nxt = self.peek()
            if nxt is None:
                raise _PredicateParseError("'Its' without attribute access")
            if nxt[0] == "dot":
                self.advance()
                ident = self.expect("ident")
                return ("attr", ident[1])
            if nxt[0] == "lbracket":
                self.advance()
                str_tok = self.expect("str")
                self.expect("rbracket")
                return ("attr", str_tok[1])
            # v2.6 D4: `Its HAS name` — bare `Its` is a legal operand
            # when followed by HAS. The comparison parser handles the
            # HAS token and consumes the RHS; the operand is a sentinel
            # that _eval_has does not otherwise inspect.
            if nxt == ("kw", "HAS"):
                return ("its",)
            raise _PredicateParseError("'Its' must be followed by '.' or '['")
        if kind == "ident":
            self.advance()
            return ("attr", tok[1])
        raise _PredicateParseError(f"unexpected token {tok!r}")


def _resolve_attr(node: "Container | Object", name: str):
    """Resolve an attribute name against a node.

    Tries normalized-name match against variables, then a defensive
    display-name match (per spec §3 Reference Resolution: identifiers
    are interchangeable display/handle), then marker presence.
    Returns the typed Python value, or ``_MISSING`` if unresolved.

    v2.6 D7: an unresolved attribute yields ``_MISSING`` silently — no
    diagnostic. Downstream, ``_eval_node`` treats any comparison whose
    operand is ``_MISSING`` as false (including ``==``), and boolean
    composition proceeds normally. Filter callers see the node
    excluded from the match set; there is no error to surface.
    """
    norm = normalize_name(name)
    var_match = None
    display_match = None
    has_marker = False
    for a in node.attributes:
        if a.is_variable:
            if a.normalized_name == norm and var_match is None:
                var_match = a
            elif a.display_name == name and display_match is None:
                display_match = a
        elif a.is_marker and a.normalized_name == norm:
            has_marker = True
    if var_match is not None:
        return var_match.value
    if display_match is not None:
        return display_match.value
    if has_marker:
        return True
    return _MISSING


_MISSING = object()


def _eval_predicate(ast: tuple, node: "Container | Object") -> bool:
    val = _eval_node(ast, node)
    if val is _MISSING:
        return False
    return bool(val)


def _eval_node(ast: tuple, node: "Container | Object"):
    tag = ast[0]
    if tag == "lit":
        return ast[1]
    if tag == "attr":
        return _resolve_attr(node, ast[1])
    if tag == "group":
        return _eval_node(ast[1], node)
    if tag == "not":
        inner = _eval_node(ast[1], node)
        if inner is _MISSING:
            return True  # NOT missing = true (predicate not satisfied -> negate)
        return not bool(inner)
    if tag == "and":
        a = _eval_node(ast[1], node)
        if a is _MISSING or not bool(a):
            return False
        b = _eval_node(ast[2], node)
        if b is _MISSING:
            return False
        return bool(b)
    if tag == "or":
        a = _eval_node(ast[1], node)
        if a is not _MISSING and bool(a):
            return True
        b = _eval_node(ast[2], node)
        if b is _MISSING:
            return False
        return bool(b)
    if tag == "cmp":
        op = ast[1]
        left = _eval_node(ast[2], node)
        right = _eval_node(ast[3], node)
        if left is _MISSING or right is _MISSING:
            return False
        return _compare(op, left, right)
    if tag == "has":
        # v2.6 D4: exact attribute-name match, handle-normalized.
        # ast = ("has", left_operand_ast, rhs_text). LHS is required to
        # be `Its` (grammar restricts operand shape); ``_eval_has``
        # ignores it beyond that shape.
        return _eval_has(node, ast[1], ast[2])
    raise _PredicateParseError(f"unknown predicate node {tag!r}")


def _eval_has(node: "Container | Object", left_ast: tuple, rhs_text: str) -> bool:
    """Evaluate ``Its HAS <name>`` (v2.6 D4).

    Returns True if ``node`` carries an attribute whose name (variable
    key or marker name) handle-matches ``rhs_text``. Handle-matching
    uses the standard name normalizer so ``"under review"`` /
    ``"under_review"`` agree.

    ``left_ast`` is currently used only as a sanity check — Its is the
    only legal LHS for HAS in the v2.6 grammar.
    """
    target = normalize_name(rhs_text)
    if not target:
        return False
    for attr in node.attributes:
        if attr.is_raw:
            continue
        if attr.normalized_name == target:
            return True
    return False


def _compare(op: str, a, b) -> bool:
    """Compare per spec §4 Type Coercion: no cross-type coercion.

    int == int valid; string == string valid; int == string always False.
    Same for ordered comparisons. Bool is its own type.
    Ports the C# strict-equality semantics from
    ``Models/DeclarativeExpander.Filtering.cs`` (LINQ comparator).

    v2.6 D6: date-vs-datetime comparisons coerce the bare date to
    midnight of that day, so the two forms compare consistently.
    v2.6 D7: type-mismatched operands evaluate to False silently — no
    diagnostic, no coercion.
    """
    if not _types_compatible(a, b):
        return False
    # date-vs-datetime: bare date compares as midnight of the day.
    # (datetime is a subclass of date, so bare `date` needs an
    # explicit `not isinstance(..., datetime)` check.)
    a_is_dt = isinstance(a, datetime)
    b_is_dt = isinstance(b, datetime)
    a_is_bare_date = isinstance(a, date) and not a_is_dt
    b_is_bare_date = isinstance(b, date) and not b_is_dt
    if a_is_dt and b_is_bare_date:
        b = datetime(b.year, b.month, b.day)
    elif b_is_dt and a_is_bare_date:
        a = datetime(a.year, a.month, a.day)
    try:
        if op == "==":
            return a == b
        if op == "!=":
            return a != b
        if op == "<":
            return a < b
        if op == "<=":
            return a <= b
        if op == ">":
            return a > b
        if op == ">=":
            return a >= b
    except TypeError:
        return False
    return False


def _types_compatible(a, b) -> bool:
    # bool is a subclass of int in Python; treat them as distinct types.
    a_is_bool = isinstance(a, bool)
    b_is_bool = isinstance(b, bool)
    if a_is_bool != b_is_bool:
        return False
    if a_is_bool and b_is_bool:
        return True
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    if isinstance(a, str) and isinstance(b, str):
        return True
    if isinstance(a, (date, datetime)) and isinstance(b, (date, datetime)):
        return True
    return type(a) is type(b)


# ---------------------------------------------------------------------------
# WHEN — temporal filter
# ---------------------------------------------------------------------------

_MONTHS = {
    "JAN": 1, "JANUARY": 1,
    "FEB": 2, "FEBRUARY": 2,
    "MAR": 3, "MARCH": 3,
    "APR": 4, "APRIL": 4,
    "MAY": 5,
    "JUN": 6, "JUNE": 6,
    "JUL": 7, "JULY": 7,
    "AUG": 8, "AUGUST": 8,
    "SEP": 9, "SEPT": 9, "SEPTEMBER": 9,
    "OCT": 10, "OCTOBER": 10,
    "NOV": 11, "NOVEMBER": 11,
    "DEC": 12, "DECEMBER": 12,
}


@dataclass
class _DateSpec:
    year: int
    month: int | None = None
    day: int | None = None


def _parse_when_arg(text: str) -> _DateSpec:
    """Parse a WHEN(dateSpec) argument.

    Accepted forms:
      - bare year: "2023"
      - month + year: "May 2023" / "Jan 2023" / "January, 2023"
      - full date: "MM/DD/YYYY" / "M/D/YYYY"
      - v2.6 D6 ISO forms: ``YYYY-MM-DD``, ``YYYY-MM-DDTHH:MM``,
        ``YYYY-MM-DDTHH:MM:SS`` (strict zero-pad; datetime forms
        collapse to date-only matching — time-of-day is ignored for
        WHEN, which is date-set semantics).
    """
    s = (text or "").strip()
    if not s:
        raise _PredicateParseError("empty WHEN argument")

    # Bare year: all digits.
    if s.isdigit():
        year = int(s)
        return _DateSpec(year=year)

    # v2.6 D6: ISO date/datetime literal.
    from .semantic import parse_date_literal
    parsed = parse_date_literal(s)
    if parsed is not None:
        return _DateSpec(
            year=parsed.year, month=parsed.month, day=parsed.day,
        )

    # Full date: MM/DD/YYYY (or M/D/YYYY).
    if "/" in s:
        parts = [p.strip() for p in s.split("/")]
        if len(parts) == 3:
            try:
                month = int(parts[0])
                day = int(parts[1])
                year = int(parts[2])
            except ValueError as ex:
                raise _PredicateParseError(
                    f"unparseable date in WHEN: {s!r}"
                ) from ex
            if not (1 <= month <= 12):
                raise _PredicateParseError(f"invalid month in {s!r}")
            if not (1 <= day <= 31):
                raise _PredicateParseError(f"invalid day in {s!r}")
            return _DateSpec(year=year, month=month, day=day)
        raise _PredicateParseError(f"unparseable date in WHEN: {s!r}")

    # Month + year: word-of-letters then year. Allow comma separator.
    cleaned = s.replace(",", " ")
    parts = cleaned.split()
    if len(parts) == 2:
        month_word, year_word = parts
        month = _MONTHS.get(month_word.upper())
        if month is None:
            raise _PredicateParseError(
                f"unrecognized month name in WHEN: {month_word!r}"
            )
        try:
            year = int(year_word)
        except ValueError as ex:
            raise _PredicateParseError(
                f"unparseable year in WHEN: {year_word!r}"
            ) from ex
        return _DateSpec(year=year, month=month)

    raise _PredicateParseError(f"unparseable date in WHEN: {s!r}")


def _date_matches(d: date, spec: _DateSpec) -> bool:
    if d.year != spec.year:
        return False
    if spec.month is not None and d.month != spec.month:
        return False
    if spec.day is not None and d.day != spec.day:
        return False
    return True


def _node_has_matching_date(node: "Container | Object", spec: _DateSpec) -> bool:
    for attr in node.attributes:
        if not attr.is_variable:
            continue
        val = attr.value
        if isinstance(val, datetime):
            if _date_matches(val.date(), spec):
                return True
        elif isinstance(val, date):
            if _date_matches(val, spec):
                return True
    return False


def _apply_when(
    matches: list[_QueryMatch], directive: QueryDirectiveNode,
) -> list[_QueryMatch]:
    arg = directive.argument or ""
    try:
        spec = _parse_when_arg(arg)
    except _PredicateParseError as ex:
        raise TerseError(
            f"Malformed WHEN expression: {ex}",
            directive.span,
            "TERSE025",
        ) from ex
    return [m for m in matches if _node_has_matching_date(m.node, spec)]


# ---------------------------------------------------------------------------
# REFERENCES — one-hop @-target expansion
# ---------------------------------------------------------------------------

def _apply_references(
    tree: "StateTree", matches: list[_QueryMatch],
    *,
    directive: "QueryDirectiveNode | None" = None,
    diagnostics: "list | None" = None,
) -> list[_QueryMatch]:
    """Expand each matched node to include its @-resolved targets.

    Per ``DeclarativeExpander.References.cs`` ``ResolveReferences`` (one-hop:
    only references found on the *original* matches are resolved; we do not
    recursively walk references-of-references).

    v2.6 D5: an unresolved reference is a *dangling* reference — it
    contributes no state to the result, and TERSE043 is appended to
    ``diagnostics`` (warning, non-fatal). Callers that don't care about
    diagnostics may leave ``diagnostics=None``.
    """
    from .errors import Diagnostic, SourceSpan
    seen_ids: set[int] = {id(m.node) for m in matches}
    seen_danglers: set[tuple[str, ...]] = set()
    out: list[_QueryMatch] = list(matches)
    span = getattr(directive, "span", None) or SourceSpan(0, 0, 0)
    for m in matches:
        for ref_segments in _collect_reference_paths(m.node):
            target = _resolve_reference(tree, ref_segments)
            if target is None:
                if diagnostics is not None:
                    key = tuple(ref_segments)
                    if key not in seen_danglers:
                        seen_danglers.add(key)
                        path_display = ".".join(ref_segments)
                        diagnostics.append(Diagnostic(
                            code="TERSE043", severity="warning",
                            message=(
                                f"dangling reference @{path_display} — "
                                "target absent (TERSE043); the reference "
                                "contributes no state to the result"
                            ),
                            span=span,
                        ))
                continue
            if id(target) in seen_ids:
                continue
            seen_ids.add(id(target))
            out.append(_QueryMatch(node=target, kinds=None))
    return out


def _collect_reference_paths(node: "Container | Object") -> list[list[str]]:
    """Collect @-reference path segments associated with a node and its subtree.

    In the v2.1 runtime, ``ReferenceNode`` is attached to ``Object``
    instances (via ``Object.reference``). The C# reference at
    ``DeclarativeExpander.References.cs`` iterates over each LineState
    in the query result — including descendants of a matched container —
    so we recurse here to surface references from child objects in a
    matched container's subtree.
    """
    from .state import Container

    paths: list[list[str]] = []
    ref = getattr(node, "reference", None)
    if ref is not None:
        if ref.normalized_segments:
            paths.append(list(ref.normalized_segments))
        elif ref.segments:
            paths.append([normalize_name(s) for s in ref.segments])
    if isinstance(node, Container):
        for child in node.children:
            paths.extend(_collect_reference_paths(child))
    return paths


def _resolve_reference(
    tree: "StateTree", normalized_segments: list[str],
) -> "Container | Object | None":
    """Resolve a normalized reference path against the tree.

    Per spec §3 Reference Resolution: try exact-path-from-root match, then
    partial / suffix match (any node whose path-from-root ends with the
    reference segments). Ties broken by first-encountered (we don't carry
    a source-path to compute closeness; the C# uses closeness scoring but
    that requires source-path tracking which the runtime doesn't keep).
    """
    if not normalized_segments:
        return None

    # Exact match: walk from root.
    first = normalized_segments[0]
    rest = normalized_segments[1:]
    root = tree.get_root(first)
    if root is not None:
        cur: "Container | Object" = root
        ok = True
        for seg in rest:
            if not hasattr(cur, "_children"):
                ok = False
                break
            child = cur._children.get(seg)
            if child is None:
                ok = False
                break
            cur = child
        if ok:
            return cur

    # Partial match: find any node whose path-from-root ends with the segs.
    for root in tree.roots:
        match = _find_suffix_match(root, normalized_segments, [])
        if match is not None:
            return match
    return None


def _find_suffix_match(
    node: "Container | Object",
    target_segments: list[str],
    path_so_far: list[str],
) -> "Container | Object | None":
    from .state import Container

    cur_path = path_so_far + [node.normalized_name]
    if _ends_with(cur_path, target_segments):
        return node
    if isinstance(node, Container):
        for child in node.children:
            found = _find_suffix_match(child, target_segments, cur_path)
            if found is not None:
                return found
    return None


def _ends_with(path: list[str], suffix: list[str]) -> bool:
    if len(suffix) > len(path):
        return False
    return path[-len(suffix):] == suffix


# ---------------------------------------------------------------------------
# CONTAINERS — drop Object/text from results
# ---------------------------------------------------------------------------

def _apply_containers(matches: list[_QueryMatch]) -> list[_QueryMatch]:
    from .state import Container

    return [m for m in matches if isinstance(m.node, Container)]


# ---------------------------------------------------------------------------
# CONTAINS — v2.6 D1: raw-text substring filter with subtree expansion
# ---------------------------------------------------------------------------

def _apply_contains(
    matches: list[_QueryMatch],
    directives: list[QueryDirectiveNode],
    depth_levels: int | None,
    is_root_depth: bool,
) -> list[_QueryMatch]:
    """Expand the candidate set to include subtree descendants (bounded
    by ``depth_levels`` when set), then filter to nodes whose OWN
    rendered decl line or TEXT contains every CONTAINS needle (case-
    folded, byte-literal substring — no line scoping).

    Composition: multiple CONTAINS segments in one tail are conjunctive
    (spec D1.1). Descendant content does NOT make an ancestor match;
    each node matches on its own text only (D1.2). Directive tails are
    never part of the match domain.
    """
    # Collect needles case-folded once.
    needles = [
        (d.argument or "").casefold()
        for d in directives
    ]
    # Empty needle would trivially match every node — spec D1.2 does
    # not carve out an exception for the empty case, but a CONTAINS
    # with an empty argument gets caught by TERSE044 at parse time.
    # Belt-and-suspenders: drop any empty needle here.
    needles = [n for n in needles if n]
    if not needles:
        return list(matches)

    # Expand the candidate set. ``depth_levels`` is the query-level cap;
    # for a path-form query it counts levels under each base match, for
    # a root-form query it counts total levels from root.
    if depth_levels is not None:
        walk_depth = depth_levels - 1 if is_root_depth else depth_levels
        if walk_depth < 0:
            walk_depth = 0

    candidates: list[_QueryMatch] = []
    seen: set[int] = set()
    for m in matches:
        walker = (
            _walk_with_depth(m.node, walk_depth)
            if depth_levels is not None
            else _walk_all(m.node)
        )
        for desc in walker:
            ident = id(desc)
            if ident in seen:
                continue
            seen.add(ident)
            candidates.append(_QueryMatch(node=desc, kinds=m.kinds))

    def _matches(cand: "Container | Object") -> bool:
        haystack = _contains_haystack(cand).casefold()
        return all(needle in haystack for needle in needles)

    return [c for c in candidates if _matches(c.node)]


def _walk_all(node: "Container | Object") -> Iterator["Container | Object"]:
    """Yield ``node`` and every descendant (unbounded)."""
    from .state import Container

    yield node
    if isinstance(node, Container):
        for child in node.children:
            yield from _walk_all(child)


def _contains_haystack(node: "Container | Object") -> str:
    """Build the CONTAINS match domain for a single node (v2.6 D1.2).

    Per resolution #1 (supervisor answers): the rendered declaration
    line consists of the display name plus the attribute list as the
    renderer would emit it — flags, identifier keys, identifier values,
    AND raw (anonymous) string attributes — with quoted-string values
    unquoted (no surrounding ``"``, no escape backslashes).

    Per resolution #4: TEXT is included byte-literal including
    newlines; no line scoping.
    """
    from .state import Container

    parts: list[str] = []
    display = getattr(node, "display_name", "") or ""
    parts.append(display)
    for attr in node.attributes:
        if attr.is_flag:
            parts.append(attr.display_name)
        elif attr.is_raw:
            parts.append(_contains_value_str(attr.value))
        else:
            parts.append(attr.display_name)
            parts.append(_contains_value_str(attr.value))
    # Container text (single-line sugar or block).
    if isinstance(node, Container) and node.text:
        parts.append(node.text)
    return " ".join(parts)


def _contains_value_str(value) -> str:
    """Stringify a typed attribute value for the CONTAINS domain.

    Strings appear WITHOUT quotes or escape backslashes; other scalar
    types render as their obvious text (``25``, ``true``, dates in
    their canonical form). Non-scalars (should not occur — guarded at
    the API choke-point) fall through to ``str()``.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return str(value)
