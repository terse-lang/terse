"""Command-line interface for terse-py.

Subcommands:
    validate <file>           Parse and report all diagnostics (lenient by default)
    parse <file>              Parse and emit the state tree
    fmt <file>                Parse and re-serialize in canonical form
    query <state-file> <q>    Run one or more queries against a state file
    apply <state> <change>    Apply a mutation file to a state file

Output formats (selected with --format):
    plain    Human-readable, Unix-style (default).
             Result -> stdout, diagnostics -> stderr, exit code -> status.
             Diagnostic lines are 'error: line N, col M: [CODE] message'
             (or 'warning: ...').
    tagged   AI/programmatic. Single stream on stdout with three envelopes,
             always emitted in this order even if empty:
                 <SYSTEM MESSAGES> ... sanitized host/runtime conditions ... </SYSTEM MESSAGES>
                 <OUTPUT>          ... pure TERSE result               ... </OUTPUT>
                 <ERRORS>          ... TERSE-formatted diagnostics     ... </ERRORS>
             SYSTEM MESSAGES carries TERSE_SYS_NNN codes only — disembodied
             conditions like lock timeouts that the AI cannot fix by editing
             its own input. OUTPUT is the TERSE result of the requested
             operation. ERRORS holds source-attributable diagnostics.

Exit codes:
    0  Success — no errors
    1  Errors present (or strict mode tripped)
    2  Bad CLI arguments / file not found / unhandled exception
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from ._atomic import atomic_write_text
from ._lock import FileLock, LockTimeout
from ._logging import LOGGER_NAME, setup_logger
from ._query_eval import evaluate_query_with_emission
from .api import dumps, parse, query as api_query, validate
from .ast_nodes import QueryNode
from .errors import Diagnostic, SourceSpan, TerseError
from .lexer import Lexer, LineType
from .parser import parse_query_expression
from .state import (
    Container,
    Object,
    StateTree,
    _serialize_attrs,
    _serialize_container,
    _serialize_object,
)


_log = logging.getLogger(LOGGER_NAME)


# ---------------------------------------------------------------------------
# Diagnostic rendering
# ---------------------------------------------------------------------------

def _diagnostic_to_text(d: Diagnostic, source_label: str = "") -> str:
    """Render a Diagnostic in Unix-style 'file:line:col: severity[CODE]: message'."""
    label = f"{source_label}:" if source_label else ""
    code_part = f"[{d.code}]" if d.code else ""
    return f"{label}{d.span.line}:{d.span.col}: {d.severity}{code_part}: {d.message}"


def _diagnostic_to_plain(d: Diagnostic) -> str:
    """Render a Diagnostic in human-readable plain format.

    Format: ``severity: line N, col M: [CODE] message`` — one diagnostic
    per line, no XML-ish tags, no host paths. The ``[CODE]`` prefix on
    the message is included only when the diagnostic carries a code.
    """
    code_part = f"[{d.code}] " if d.code else ""
    return (
        f"{d.severity}: line {d.span.line}, col {d.span.col}: "
        f"{code_part}{d.message}"
    )


def _build_diagnostic_tree(root_name: str, diagnostics: list[Diagnostic]) -> StateTree:
    """Build an in-memory state tree representing a diagnostic envelope body.

    Each diagnostic becomes a depth-2 child container of ``root_name``
    (depth-1). The container's display name is the 3-digit index; its
    attributes carry ``code`` and ``severity`` as bare flag-form, plus
    ``line:`` and ``col:`` as identifier-form; the message is the text
    body of the container.

    The returned tree serializes via ``dumps()`` into the same TERSE that
    the envelope wraps — proving the diagnostic body is well-formed
    TERSE that any conforming parser can read back.

    Reader contract: order of code vs. severity vs. line/col is NOT
    significant; consumers pattern-match by value (TERSE\\d+ for the
    code, ``error``/``warning``/``info`` for the severity, ``line:``
    / ``col:`` keys for the location).
    """
    tree = StateTree()
    root = Container(display_name=root_name, depth=1)
    for i, d in enumerate(diagnostics, 1):
        index_name = f"{i:03d}"
        diag = Container(display_name=index_name, depth=2)
        if d.code:
            diag.add_flag(d.code)
        diag.add_flag(d.severity)
        diag.set_identifier("line", d.span.line)
        diag.set_identifier("col", d.span.col)
        diag.text = d.message
        root.add_child(diag)
    tree.add_root(root)
    return tree


def _emit_diagnostic_envelope(diagnostics: list[Diagnostic], root_name: str) -> None:
    """Emit envelope body for a diagnostic list via the envelope-roundtrip path.

    Empty list -> nothing printed (envelope tags are still emitted by the
    caller). Non-empty -> build a state tree and serialize via dumps().
    """
    if not diagnostics:
        return
    tree = _build_diagnostic_tree(root_name, diagnostics)
    print(dumps(tree))


def _has_errors(diagnostics: list[Diagnostic]) -> bool:
    return any(d.severity == "error" for d in diagnostics)


def _read_stdin_utf8() -> str:
    """Read all of stdin as utf-8 text, ignoring locale.

    Production path goes through ``sys.stdin.buffer`` so encoding is pinned
    regardless of the host console code page (Windows GUI shells, in
    particular, do not default to utf-8). Falls back to ``sys.stdin.read()``
    for test harnesses that monkey-patch stdin with a ``StringIO``.

    Strips ANY leading run of UTF-8 BOMs (``\\ufeff``). PowerShell on
    Windows emits TWO BOMs when ``$OutputEncoding`` is UTF8Encoding-with-
    preamble and a here-string is piped to a native exe \u2014 the codec
    only handles the first. We ``lstrip`` the BOM character afterwards
    so any number of leading BOMs are tolerated uniformly across the
    bytes path and the StringIO fallback. Internal ``\\ufeff`` bytes
    elsewhere in the document are untouched.
    """
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is not None:
        text = buffer.read().decode("utf-8-sig")
    else:
        text = sys.stdin.read()
    return text.lstrip("\ufeff")


# ---------------------------------------------------------------------------
# Tagged-envelope emission
# ---------------------------------------------------------------------------

def _emit_tagged(
    output_lines: list[str],
    diagnostics: list[Diagnostic],
    system_diagnostics: list[Diagnostic] | None = None,
) -> None:
    """Emit a three-envelope tagged payload to stdout.

    Order is fixed: <SYSTEM MESSAGES>, <OUTPUT>, <ERRORS>. All three are
    always emitted, even if empty, so consumers can rely on the shape.

    The body of each non-empty envelope is well-formed TERSE — SYSTEM
    and ERRORS diagnostics are assembled as an in-memory state tree and
    serialized via ``dumps()`` (envelope-roundtrip path), proving any
    conforming parser can read the envelope back. OUTPUT is already
    canonical TERSE upstream of this call.

    ``system_diagnostics`` carries sanitized TERSE_SYS_NNN conditions
    that the AI cannot fix by re-editing its own input (lock timeouts,
    etc.). Source-attributable diagnostics belong in ``diagnostics``
    (the ERRORS envelope).
    """
    print("<SYSTEM MESSAGES>")
    _emit_diagnostic_envelope(system_diagnostics or [], "_SystemMessages")
    print("</SYSTEM MESSAGES>")
    print("<OUTPUT>")
    for line in output_lines:
        print(line)
    print("</OUTPUT>")
    print("<ERRORS>")
    _emit_diagnostic_envelope(diagnostics, "_Errors")
    print("</ERRORS>")


# ---------------------------------------------------------------------------
# Sanitized system error
# ---------------------------------------------------------------------------

_SYS_ERROR_MESSAGE = (
    "A critical system-level error occurred. Notify the user."
)


def _sanitize_system_error(
    args: argparse.Namespace,
    ctx: str,
    exc: BaseException,
    *,
    text_rc: int = 2,
    tagged_rc: int = 1,
) -> int:
    """Disembodied handling of a host-side system condition.

    Tagged mode emits a single TERSE_SYS_001 diagnostic in
    <SYSTEM MESSAGES> with a fixed, non-descriptive message. Full detail
    (errno, path, traceback, exception type) goes to the host log via
    ``logging.exception``. The envelope NEVER carries: file paths, host
    language identifiers, log file location, OS strings, stack traces,
    Python module names, or any environment-specific detail. The AI's
    response policy is to notify the user, not to debug.

    Text mode logs the same detail and prints a short ``error: <exc>``
    line to stderr — interactive Unix users want to see what failed.

    Returns ``tagged_rc`` under tagged mode (default 1) or ``text_rc``
    under text mode (default 2). Lock-timeout passes both as 2 so the
    rc is uniform across formats per the Phase 2 brief.
    """
    _log.exception("system error ctx=%s: %s", ctx, exc)
    if args.format == "tagged":
        diag = Diagnostic(
            code="TERSE_SYS_001",
            severity="error",
            message=_SYS_ERROR_MESSAGE,
            span=SourceSpan(line=0, col=0, length=0),
        )
        _emit_tagged([], [], system_diagnostics=[diag])
        return tagged_rc
    print(f"error: {exc}", file=sys.stderr)
    return text_rc


# ---------------------------------------------------------------------------
# Helpers for serializing matched nodes (query subcommand)
# ---------------------------------------------------------------------------

def _node_path(node: Container | Object) -> tuple[str, ...]:
    """Walk parent chain and return the tuple of normalized names from root.

    Per v2.1 *Query Output Contract* (`spec/syntax/05-semantic-rules.md` §7),
    each match's place in the tree is part of the result; the path tuple
    is used as the dedupe key AND (via ancestor emission) drives the
    output structure. Sort order comes from ``_document_position``
    instead so query output emits in state order (v2.5 D2).
    """
    parts: list[str] = []
    n: Container | Object | None = node
    while n is not None:
        parts.append(n.normalized_name)
        n = n.parent
    parts.reverse()
    return tuple(parts)


def _document_position(
    node: Container | Object, tree: StateTree,
) -> tuple[int, ...]:
    """Return a lex-comparable tuple giving ``node``'s document-order
    position from the tree root.

    v2.5 D2 (Ordering §"Query results emit matches in state order"):
    matches must emit in the order they appear in the state, not
    alphabetically. Each level's index is the node's position among
    its parent's children (0-based); roots use their position in
    ``tree.roots``. A shorter tuple sorts before a longer one that
    shares its prefix (a container sorts before its own descendant).
    """
    # Walk up collecting each level's sibling index. Reversed at the
    # end so [0] is the root position.
    chain: list[int] = []
    n: Container | Object | None = node
    while n is not None:
        parent = n.parent
        if parent is None:
            # ``n`` is a root; find its position in the ordered roots.
            for i, root in enumerate(tree.roots):
                if root is n:
                    chain.append(i)
                    break
            break
        # Position among parent's children (state order).
        for i, sib in enumerate(parent.children):
            if sib is n:
                chain.append(i)
                break
        n = parent
    chain.reverse()
    return tuple(chain)


def _emit_matches_with_ancestors(
    matches: list[Container | Object],
    filter_map: dict[int, set[int] | None] | None = None,
    suppress_text_map: dict[int, bool] | None = None,
    tree: StateTree | None = None,
) -> list[str]:
    """Emit a unioned, deduplicated, hierarchically-sorted result block.

    Per v2.1 *Query Output Contract* (`spec/syntax/05-semantic-rules.md` §7):
      - No shaping: output is real, re-parseable TERSE — no synthetic
        wrapper container, no per-query labels.
      - Always unioned: caller passes the union of all per-expression
        matches.
      - Ancestors preserved: each ancestor container along the path from
        root to a match is emitted with its attributes intact.

    Modeled on the C# reference's RenderLineStates + containersWithMore
    (`StateModeler.Query.cs:101–106`): collect outermost matches in path
    order, emit each ancestor header at most once, then emit each match's
    subtree — pruned to the filter directive's closure when one is in
    play. ``filter_map`` maps each node's ``id()`` to either a
    ``matched_ids`` set (for filtered matches — DepthSpec / CONTAINERS)
    or ``None`` (for unfiltered matches — full live subtree).
    """
    if not matches:
        return []

    # v2.5 D2: sort matches by DOCUMENT POSITION (state order), not by
    # normalized-name path tuple. Outermost first; descendants of an
    # outermost match are skipped — that match's subtree already
    # carries them. ``_node_path`` still provides the dedupe key for the
    # ancestor-prefix check.
    if tree is not None:
        annotated = [
            (_document_position(m, tree), _node_path(m), m) for m in matches
        ]
    else:
        # Fallback for callers that didn't pass the tree — sort by path
        # tuple (pre-v2.5 behavior). No production caller hits this,
        # but keeps the API tolerant.
        annotated = [((), _node_path(m), m) for m in matches]
    annotated.sort(key=lambda t: t[0])
    sorted_pairs = [(path, node) for (_pos, path, node) in annotated]

    top_pairs: list[tuple[tuple[str, ...], Container | Object]] = []
    for path, node in sorted_pairs:
        if any(
            len(kept_path) <= len(path) and path[: len(kept_path)] == kept_path
            for kept_path, _ in top_pairs
        ):
            continue
        top_pairs.append((path, node))

    lines: list[str] = []
    emitted_ancestors: set[tuple[str, ...]] = set()
    for path, node in top_pairs:
        # Walk the ancestor chain (excluding the match itself) and emit
        # each container header once. Depth comes from the path length so
        # the result is well-formed TERSE regardless of the match's
        # original depth value.
        ancestor_chain: list[Container] = []
        n = node.parent
        while isinstance(n, Container):
            ancestor_chain.append(n)
            n = n.parent
        ancestor_chain.reverse()

        for depth, anc in enumerate(ancestor_chain, start=1):
            anc_path = _node_path(anc)
            if anc_path in emitted_ancestors:
                continue
            emitted_ancestors.add(anc_path)
            attr_str = _serialize_attrs(anc)
            header = f"{'#' * depth} {anc.display_name}"
            if attr_str:
                header += f"({attr_str})"
            lines.append(header)

        match_depth = len(path)
        match_filter: set[int] | None = None
        if filter_map is not None:
            match_filter = filter_map.get(id(node))
        match_suppress_text = False
        if suppress_text_map is not None:
            match_suppress_text = suppress_text_map.get(id(node), False)
        if isinstance(node, Container):
            _serialize_container(
                node,
                lines,
                depth=match_depth - 1,
                matched_ids=match_filter,
                suppress_text=match_suppress_text,
            )
        else:
            _serialize_object(node, lines)

    return lines


# ---------------------------------------------------------------------------
# Subcommand: validate
# ---------------------------------------------------------------------------

def cmd_validate(args: argparse.Namespace) -> int:
    """Parse a file and report all diagnostics. Lenient by default."""
    path = Path(args.file)
    try:
        source = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        return _sanitize_system_error(args, "cmd_validate read", e)

    diagnostics: list[Diagnostic] = []
    try:
        diagnostics = validate(source)
    except TerseError as e:
        span = e.span or SourceSpan(line=1, col=1, length=0)
        diagnostics = [Diagnostic(
            code=e.code or "TERSE000",
            severity="error",
            message=str(e),
            span=span,
        )]

    has_err = _has_errors(diagnostics)

    if args.format == "tagged":
        _emit_tagged([], diagnostics)
    else:
        # plain format
        for d in diagnostics:
            print(_diagnostic_to_plain(d), file=sys.stderr)
        if not diagnostics:
            print(f"{path}: ok", file=sys.stderr)

    if args.strict and diagnostics:
        return 1
    return 1 if has_err else 0


# ---------------------------------------------------------------------------
# Subcommand: parse
# ---------------------------------------------------------------------------

def cmd_parse(args: argparse.Namespace) -> int:
    """Parse a file and emit the state tree (canonical TERSE).

    Also runs semantic validation and surfaces diagnostics. Exit 1 if
    error-severity diagnostics are present; the state is still emitted so
    the caller sees what was parsed.
    """
    path = Path(args.file)
    try:
        source = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        return _sanitize_system_error(args, "cmd_parse read", e)

    diagnostics: list[Diagnostic] = []
    tree: StateTree | None = None
    try:
        tree = parse(source)
        diagnostics = validate(source)
    except TerseError as e:
        span = e.span or SourceSpan(line=1, col=1, length=0)
        diagnostics = [Diagnostic(
            code=e.code or "TERSE000", severity="error",
            message=str(e), span=span,
        )]

    has_err = _has_errors(diagnostics)
    serialized = dumps(tree) if tree is not None else ""
    state_lines = serialized.split("\n") if serialized else []

    if args.format == "tagged":
        _emit_tagged(state_lines, diagnostics)
    else:
        if serialized and not (args.strict and has_err):
            print(serialized)
        for d in diagnostics:
            print(_diagnostic_to_plain(d), file=sys.stderr)

    return 1 if has_err else 0


# ---------------------------------------------------------------------------
# Subcommand: fmt
# ---------------------------------------------------------------------------

def cmd_fmt(args: argparse.Namespace) -> int:
    """Parse a file and re-serialize in canonical form."""
    path = Path(args.file)
    try:
        source = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        return _sanitize_system_error(args, "cmd_fmt read", e)

    diagnostics: list[Diagnostic] = []
    tree: StateTree | None = None
    try:
        tree = parse(source)
    except TerseError as e:
        span = e.span or SourceSpan(line=1, col=1, length=0)
        diagnostics = [Diagnostic(
            code=e.code or "TERSE000", severity="error",
            message=str(e), span=span,
        )]

    if tree is None:
        if args.format == "tagged":
            _emit_tagged([], diagnostics)
        else:
            for d in diagnostics:
                print(_diagnostic_to_plain(d), file=sys.stderr)
        return 1

    output = dumps(tree)
    if args.in_place:
        try:
            atomic_write_text(path, output)
        except OSError as e:
            return _sanitize_system_error(args, "cmd_fmt write", e)
        return 0

    if args.format == "tagged":
        _emit_tagged(output.split("\n") if output else [], diagnostics)
    else:
        print(output)
    return 0


# ---------------------------------------------------------------------------
# Subcommand: query
# ---------------------------------------------------------------------------

def _collect_queries(args: argparse.Namespace) -> list[str]:
    """Collect query expressions from positional arg, --queries-file, or stdin.

    ``--queries-file -`` is treated as a request to read the queries list
    from stdin (utf-8). With no expression and no ``--queries-file`` flag,
    a non-tty stdin is read as a fallback.
    """
    queries: list[str] = []
    if args.expression:
        queries.append(args.expression)
    if args.queries_file:
        if args.queries_file == "-":
            text = _read_stdin_utf8()
        else:
            text = Path(args.queries_file).read_text(encoding="utf-8-sig")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("//"):
                queries.append(stripped)
    # Stdin fallback only fires when neither an expression nor a queries
    # file was supplied — an explicit --queries-file means 'this is the
    # input source', even if it produced zero queries after filtering.
    if (
        not queries
        and not args.expression
        and not args.queries_file
        and not sys.stdin.isatty()
    ):
        for line in _read_stdin_utf8().splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("//"):
                queries.append(stripped)
    return queries


def _strip_query_prefix(q: str) -> str:
    """Strip leading '?' if present, return path expression."""
    s = q.strip()
    if s.startswith("?"):
        s = s[1:].strip()
    return s


def _run_one_query(
    tree: StateTree, expr: str,
) -> tuple[
    bool,
    list[Container | Object],
    set[int] | None,
    bool,
    list[Diagnostic],
]:
    """Execute one query. Returns (ok, matches, matched_ids, suppress_text, diagnostics).

    ``matched_ids`` is ``None`` when no filter directive (DepthSpec or
    CONTAINERS) is in play, signalling that the CLI may walk each
    match's full subtree. When set, it is the closure of every node
    that should appear in output, used by the serializer to prune
    descendants the filter excluded.

    ``suppress_text`` is True when CONTAINERS was active for this
    query; it instructs the serializer to omit text blocks on the
    matched containers (spec: "CONTAINERS — return only containers,
    excluding objects and text").

    v2.1 query forms handled here:
      - Bare ``?`` (or ``? *``) → entire state (PatternType.AllState in the
        C# reference; see ``StateModeler.Query.cs:409–415``).
      - ``? path[.*]`` → matched nodes from the shared evaluator.
    """
    # Round-2 Fix #1: `?` must be followed by whitespace or EOL. A query
    # like `?#` / `?*` / `?Foo` is TERSE_QUERY_ERR. Bare `?` (no body)
    # is still legal (RootQuery).
    raw = expr.strip()
    if raw.startswith("?") and len(raw) > 1 and raw[1] not in (" ", "\t"):
        diag = Diagnostic(
            code="TERSE_QUERY_ERR", severity="error",
            message=(
                f"missing whitespace after '?' (TERSE_QUERY_ERR): "
                f"{raw!r}. A pure query must have whitespace (space or "
                "tab) between the '?' introducer and the rest of the "
                "query — see spec/syntax/02-grammar.md §6"
            ),
            span=SourceSpan(line=1, col=2, length=max(1, len(raw) - 1)),
        )
        return False, [], None, False, [diag]
    path = _strip_query_prefix(expr)
    if not path or path == "*":
        # AllState: return all root containers; ancestor/serialization
        # preserves their full subtrees.
        return True, list(tree.roots), None, False, []
    try:
        node, diagnostics = parse_query_expression(path)
        errors = [d for d in diagnostics if d.severity == "error"]
        if errors:
            first = errors[0]
            raise TerseError(first.message, first.span, first.code)
        if not node.path.segments and not node.directives:
            return True, list(tree.roots), None, False, []
        # v2.6 D5: TERSE043 (dangling reference) is collected here and
        # surfaced alongside successful results — the query does not
        # fail, but the warning appears in the diagnostic stream.
        query_diags: list[Diagnostic] = []
        results, matched_ids = evaluate_query_with_emission(
            tree, node, diagnostics=query_diags,
        )
        from .ast_nodes import QueryDirectiveKind
        suppress_text = any(
            d.directive == QueryDirectiveKind.CONTAINERS
            for d in node.directives
        )
    except TerseError as e:
        span = e.span or SourceSpan(line=1, col=1, length=0)
        diag = Diagnostic(code=e.code or "TERSE_QUERY_ERR",
                          severity="error", message=str(e), span=span)
        return False, [], None, False, [diag]
    return True, list(results), matched_ids, suppress_text, query_diags


def cmd_query(args: argparse.Namespace) -> int:
    """Run one or more queries against a state file."""
    state_path = Path(args.state_file)
    try:
        source = state_path.read_text(encoding="utf-8-sig")
    except OSError as e:
        return _sanitize_system_error(args, "cmd_query read", e)

    try:
        tree = parse(source)
    except TerseError as e:
        span = e.span or SourceSpan(line=1, col=1, length=0)
        diag = Diagnostic(code=e.code or "TERSE000", severity="error",
                          message=str(e), span=span)
        if args.format == "tagged":
            _emit_tagged([], [diag])
        else:
            print(_diagnostic_to_plain(diag), file=sys.stderr)
        return 1

    queries = _collect_queries(args)
    if not queries:
        if args.format == "tagged":
            # Three-envelope shape contract: emit empty envelopes so
            # consumers see the expected wrapper. The rc=2 conveys
            # 'bad CLI args' without leaking a stderr write.
            _emit_tagged([], [])
        else:
            print("error: no queries provided", file=sys.stderr)
        return 2

    # v2.1 *Query Output Contract* (spec/syntax/05-semantic-rules.md §7):
    # run each query, union all matches into a single deduplicated set,
    # sort hierarchically, and emit raw TERSE — no wrapper container, no
    # per-query labels. Mirror StateModelerQueryTests.cs:166–205.
    union_matches: list[Container | Object] = []
    seen_paths: set[tuple[str, ...]] = set()
    # Per-node filter: id(node) → matched_ids set (filtered) or None
    # (unfiltered). When the same node is matched by both a filtered and
    # an unfiltered query, the unfiltered (None) wins so the user gets
    # the broader subtree.
    filter_map: dict[int, set[int] | None] = {}
    # Per-node suppress-text flag: True when CONTAINERS was the query
    # directive for this top match. False/missing means keep text.
    # Like the filter_map, "no suppression" wins on conflict so
    # union'ing a CONTAINERS query with a plain `?Path` keeps text.
    suppress_text_map: dict[int, bool] = {}
    any_filtered = False
    all_diags: list[Diagnostic] = []
    overall_ok = True
    for expr in queries:
        ok, results, matched_ids, suppress_text, diags = _run_one_query(
            tree, expr,
        )
        all_diags.extend(diags)
        if not ok:
            overall_ok = False
            if args.strict:
                # Strict: halt on first error and emit no partial output.
                union_matches = []
                filter_map = {}
                suppress_text_map = {}
                any_filtered = False
                break
            continue
        if matched_ids is not None or suppress_text:
            any_filtered = True
        for node in results:
            path = _node_path(node)
            ident = id(node)
            if path not in seen_paths:
                seen_paths.add(path)
                union_matches.append(node)
            if ident in filter_map:
                existing = filter_map[ident]
                if existing is None or matched_ids is None:
                    filter_map[ident] = None
                else:
                    filter_map[ident] = existing | matched_ids
            else:
                filter_map[ident] = matched_ids
            # Suppress-text only when EVERY query that surfaced this
            # node had CONTAINERS active. A single permissive query
            # disables suppression.
            if ident in suppress_text_map:
                suppress_text_map[ident] = (
                    suppress_text_map[ident] and suppress_text
                )
            else:
                suppress_text_map[ident] = suppress_text

    output_lines = _emit_matches_with_ancestors(
        union_matches,
        filter_map if any_filtered else None,
        suppress_text_map if any_filtered else None,
        tree=tree,
    )

    if args.format == "tagged":
        _emit_tagged(output_lines, all_diags)
    else:
        for line in output_lines:
            print(line)
        for d in all_diags:
            print(_diagnostic_to_plain(d), file=sys.stderr)

    return 0 if overall_ok else 1


# ---------------------------------------------------------------------------
# Subcommand: apply
# ---------------------------------------------------------------------------

def _expand_top_level_pure_queries(change_src: str, state_src: str) -> str:
    """Splice each top-level pure ``?`` command in the change with its
    emission against the current state.

    Design rule:
    ``?`` in command mode is a first-class command meaning "expand the
    state, then issue the command." Each top-level pure query line is
    evaluated against the CURRENT state via the same machinery
    ``cmd_query`` drives (``_run_one_query`` +
    ``_emit_matches_with_ancestors``) and the resulting TERSE bytes are
    spliced into the change in place of the ``?`` line. The apply
    concat + reparse then proceeds unchanged, so the net effect is
    byte-for-byte identical to pasting the ``terse query`` output back in
    as a change — a root-level redeclaration that merges to the same
    state, with the same downstream diagnostics (which for a clean
    same-display resend is now none: same-display object duplicates
    merge silently per spec 05 §2a Resolution, just like containers).

    "Top-level" = the ``?`` line appears in the change before any
    container header (``#``…). Once a change-declared ``#`` opens, later
    ``?`` lines are in-place queries under it and are left ALONE (they
    keep their current in-place-clone semantics).

    "Pure" = the line parses to a ``QueryNode`` (no attribute list, no
    mutation-directive tail). Decl-commands like ``? Src [MOVED]`` or
    ``? Src.X [MOVED; BEFORE sum]`` parse to ``DeclCommandNode`` and are
    NOT expanded — they run their existing mutation path unchanged.
    """
    try:
        state_tree = parse(state_src)
    except TerseError:
        # State won't parse cleanly; let the normal apply flow surface
        # the error against the combined source. Expansion needs a live
        # tree to query against, so we can't run through here.
        return change_src

    lexer = Lexer(change_src)
    classified = lexer.classify_lines()

    expansions: dict[int, list[str]] = {}
    seen_container = False
    for cl in classified:
        if cl.line_type == LineType.CONTAINER:
            seen_container = True
            continue
        if seen_container or cl.line_type != LineType.QUERY:
            continue
        try:
            node, diags = parse_query_expression(cl.content)
        except TerseError:
            continue
        if any(d.severity == "error" for d in diags):
            continue
        if not isinstance(node, QueryNode):
            continue

        # Reuse cmd_query's evaluate+emit pair so ``?``-command output
        # cannot drift from ``terse query`` output.
        ok, matches, matched_ids, suppress_text, _q_diags = _run_one_query(
            state_tree, cl.content,
        )
        if not ok:
            continue
        any_filtered = matched_ids is not None or suppress_text
        filter_map: dict[int, set[int] | None] | None = None
        suppress_map: dict[int, bool] | None = None
        if any_filtered:
            filter_map = {id(m): matched_ids for m in matches}
            suppress_map = {id(m): suppress_text for m in matches}
        emitted = _emit_matches_with_ancestors(
            matches, filter_map, suppress_map, tree=state_tree,
        )
        expansions[cl.line_number] = emitted

    if not expansions:
        return change_src

    out: list[str] = []
    for i, line in enumerate(change_src.splitlines(keepends=True), 1):
        if i not in expansions:
            out.append(line)
            continue
        for emitted_line in expansions[i]:
            out.append(emitted_line + "\n")
    return "".join(out)


def _apply_read_modify_write(
    state_path: Path,
    change_src: str,
    change_label: str,
    args: argparse.Namespace,
) -> int:
    """Inner read-modify-write step for cmd_apply.

    Caller is responsible for holding the lock when ``args.in_place`` is set.
    The non-in-place caller takes no lock — atomic-rename gives torn-read
    safety to ``cmd_query`` and any other reader, so we don't need one for
    the read-only path either.
    """
    try:
        state_src = state_path.read_text(encoding="utf-8-sig")
    except OSError as e:
        return _sanitize_system_error(args, "cmd_apply state read", e)

    change_src = _expand_top_level_pure_queries(change_src, state_src)
    combined = state_src.rstrip() + "\n" + change_src

    diagnostics: list[Diagnostic] = []
    tree: StateTree | None = None
    try:
        tree = parse(combined)
        diagnostics = validate(combined)
    except TerseError as e:
        span = e.span or SourceSpan(line=1, col=1, length=0)
        diagnostics = [Diagnostic(
            code=e.code or "TERSE000", severity="error",
            message=str(e), span=span,
        )]

    has_err = _has_errors(diagnostics)
    serialized = dumps(tree) if tree is not None else ""
    state_lines = serialized.split("\n") if serialized else []

    if tree is None:
        if args.format == "tagged":
            _emit_tagged([], diagnostics)
        else:
            for d in diagnostics:
                print(_diagnostic_to_plain(d), file=sys.stderr)
        return 1

    if args.in_place:
        try:
            atomic_write_text(state_path, serialized)
        except OSError as e:
            return _sanitize_system_error(args, "cmd_apply write", e)
        if args.format == "tagged":
            _emit_tagged(state_lines, diagnostics)
        else:
            for d in diagnostics:
                print(_diagnostic_to_plain(d), file=sys.stderr)
        return 1 if has_err else 0

    if args.format == "tagged":
        _emit_tagged(state_lines, diagnostics)
    else:
        if serialized and not (args.strict and has_err):
            print(serialized)
        for d in diagnostics:
            print(_diagnostic_to_plain(d), file=sys.stderr)
    return 1 if has_err else 0


def cmd_apply(args: argparse.Namespace) -> int:
    """Apply a mutation file to a state file by concatenating and reparsing.

    The change source can be ``-`` to read mutation text from stdin (utf-8).
    Semantic diagnostics from the combined state+change are surfaced so the
    tagged-envelope contract holds: errors land in ``<ERRORS>`` on stdout
    when ``--format=tagged``.

    With ``-i``, the read-modify-write is serialized via a sidecar lock
    file (``<state>.lock``); on lock timeout we emit a ``TERSE_SYS_001``
    diagnostic so concurrent writers see a clean failure instead of a
    silently lost update. ``cmd_query`` does not take a lock — atomic
    rename gives readers torn-read safety regardless of writer activity.
    """
    state_path = Path(args.state_file)

    if args.change_file == "-":
        change_src = _read_stdin_utf8()
        change_label = "<stdin>"
    else:
        change_path = Path(args.change_file)
        try:
            change_src = change_path.read_text(encoding="utf-8-sig")
        except OSError as e:
            return _sanitize_system_error(args, "cmd_apply change read", e)
        change_label = str(change_path)

    if not args.in_place:
        return _apply_read_modify_write(state_path, change_src, change_label, args)

    lock_path = Path(str(state_path) + ".lock")
    try:
        with FileLock(lock_path, timeout=args.lock_timeout):
            return _apply_read_modify_write(
                state_path, change_src, change_label, args,
            )
    except LockTimeout as e:
        # rc=2 across formats per Phase 2 brief: system-level error class.
        return _sanitize_system_error(
            args, "cmd_apply lock", e, text_rc=2, tagged_rc=2,
        )


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def _get_version() -> str:
    """Return the installed package version, or 'unknown' if unresolvable."""
    try:
        from importlib.metadata import version
        return version("terse-py")
    except Exception:
        return "unknown"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="terse-py",
        description="Command-line interface for the terse-py library.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"terse-py {_get_version()}",
    )
    parser.add_argument("--format", choices=["plain", "tagged"],
                        default="plain",
                        help="Output format: 'plain' (default, Unix-style "
                             "stdout/stderr split) or 'tagged' (three "
                             "envelopes on stdout: <SYSTEM MESSAGES>"
                             "...</SYSTEM MESSAGES><OUTPUT>...</OUTPUT>"
                             "<ERRORS>...</ERRORS>)")
    parser.add_argument("--strict", action="store_true",
                        help="Halt on first error and emit no partial "
                             "output. Default is lenient: partial results "
                             "are emitted alongside diagnostics.")
    parser.add_argument("--log-file", default=None,
                        help="Override the host-side log file path. Falls "
                             "back to TERSE_LOG_FILE env var, then per-OS "
                             "default (see README).")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<command>")

    sp = sub.add_parser("validate", help="Parse and report all diagnostics")
    sp.add_argument("file", help="TERSE source file to validate")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("parse", help="Parse a file and emit the state tree")
    sp.add_argument("file", help="TERSE source file to parse")
    sp.set_defaults(func=cmd_parse)

    sp = sub.add_parser("fmt", help="Parse and re-serialize in canonical form")
    sp.add_argument("file", help="TERSE source file to format")
    sp.add_argument("-i", "--in-place", action="store_true",
                    help="Write the formatted output back to the file")
    sp.set_defaults(func=cmd_fmt)

    sp = sub.add_parser("query", help="Run queries against a state file")
    sp.add_argument("state_file", help="TERSE state file to query against")
    sp.add_argument("expression", nargs="?",
                    help="Query expression, e.g. '?Alice' or 'Characters.*'")
    sp.add_argument("--queries-file",
                    help="File containing one query expression per line")
    sp.set_defaults(func=cmd_query)

    sp = sub.add_parser("apply", help="Apply a change file to a state file")
    sp.add_argument("state_file", help="Base state file")
    sp.add_argument("change_file", help="Mutation file to apply")
    sp.add_argument("-i", "--in-place", action="store_true",
                    help="Write the result back to state_file")
    sp.add_argument("--lock-timeout", type=float, default=2.0,
                    help="Seconds to wait for the state-file lock when -i "
                         "is set (0 = fail-fast). Default: 2.0")
    sp.set_defaults(func=cmd_apply)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    setup_logger(args.log_file)
    _log.info("invoke cmd=%s format=%s", args.cmd, args.format)
    try:
        rc = args.func(args)
        _log.info("exit cmd=%s rc=%d", args.cmd, rc)
        return rc
    except KeyboardInterrupt:
        _log.warning("interrupted cmd=%s", args.cmd)
        return 130
    except (OSError, LockTimeout) as e:
        # System-level conditions that escaped a per-subcommand handler.
        # Same disembodiment path as the local handlers — never leaks.
        return _sanitize_system_error(args, args.cmd, e)
    except Exception as e:  # pragma: no cover - defensive catch-all
        _log.exception("unhandled cmd=%s: %s", args.cmd, e)
        if args.format == "tagged":
            # Disembodiment principle: even an unexpected traceback path
            # must not leak to stdout/stderr in tagged mode. Sanitize.
            diag = Diagnostic(
                code="TERSE_SYS_001", severity="error",
                message=_SYS_ERROR_MESSAGE,
                span=SourceSpan(line=0, col=0, length=0),
            )
            _emit_tagged([], [], system_diagnostics=[diag])
            return 2
        print(f"unexpected error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
