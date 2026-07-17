"""Parser for TERSE v2.1: tokens -> AST.

Converts classified/tokenized lines into the AST node tree defined in
ast_nodes.py. The parser is line-oriented and builds hierarchy by tracking
container depth.
"""

from __future__ import annotations

import unicodedata
from datetime import date

from .ast_nodes import (
    AttributeNode,
    AttrMutation,
    BoolValue,
    ChildNode,
    CommentNode,
    ContainerNode,
    DateTimeValue,
    DeclCommandNode,
    DepthSegment,
    DirectiveNode,
    DocumentNode,
    FlagAttrNode,
    FloatValue,
    IdentifierAttrNode,
    IntValue,
    MutationDirectiveKind,
    MutationDirectiveNode,
    NameSegment,
    ObjectNode,
    QueryDirectiveKind,
    QueryDirectiveNode,
    QueryNode,
    QueryPath,
    QueryPathSegment,
    RawValueAttrNode,
    ReferenceNode,
    StringValue,
    TextContentNode,
    TextForm,
    TypedValue,
    VariableSegment,
    WildcardSegment,
    is_mixed_prefix_attr_list,
)
from .errors import Diagnostic, SourceSpan, TerseParseError
from .lexer import ClassifiedLine, Lexer, LineType
from .semantic import normalize_name
from .tokens import Token, TokenType, is_name_char


# Identifier-position forbidden characters (spec §13 TERSE028).
# v2.5 (D4) adds '[' and ']' to the forbidden set: bracket bytes in
# identifier positions (container names, object names, identifier-attr
# keys, reference path segments) are hard errors — the tail lexer
# consumes legal `[...]` uses before this validator runs.
# Author-named: '(' ')' '#' '"' ';' '[' ']' ': ' (colon-space pair).
# Implicit structural: '.' '@' newline. Every other character is
# allowed in display and is silently handleized at the semantic layer
# (§8.2).
_FORBIDDEN_IDENT_CHARS: frozenset[str] = frozenset('()#";.@[]\n')


def _identifier_violation(display_name: str) -> str | None:
    """Validate a captured identifier byte sequence (spec §13 TERSE028
    + §8.2 step 5).

    Algorithm (v2.1.9):
      1. Forbidden-char scan. If the captured bytes contain any of
         '(', ')', '#', '"', ';', '.', '@', newline, or the two-char
         sequence ': ' (colon-space), return a string of the forbidden
         chars found (caller emits TERSE028 and drops the unit).
      2. Empty-handle check. If ``normalize_name`` returns the empty
         string, return "" (caller emits TERSE021 and drops the unit).
      3. Otherwise return None — identifier is valid; characters
         outside XID_Continue ∪ {' ', '-', "'", '_'} are handled
         silently by the strip-and-handleize algorithm (no diagnostic).
    """
    if display_name is None:
        return ""
    found: list[str] = []
    seen: set[str] = set()
    for ch in display_name:
        if ch in _FORBIDDEN_IDENT_CHARS and ch not in seen:
            found.append(ch if ch != '\n' else '\\n')
            seen.add(ch)
    if ": " in display_name and ": " not in seen:
        found.append(": ")
        seen.add(": ")
    if found:
        return "".join(found)
    if not normalize_name(display_name):
        return ""
    return None


def _looks_like_container_header(content: str) -> int:
    """Return the inferred container depth for a line that visually starts
    with ``#`` but was misclassified as OBJECT because of leading Unicode
    format-control bytes (BOM ``\\uFEFF``, ZWSP ``\\u200B``, etc.).

    Returns 0 if the line is not container-shaped. The first non-
    (ASCII whitespace ∪ Unicode ``Cf`` category) character must be ``#``;
    the depth is the count of contiguous ``#`` characters following.

    Used by the object-path TERSE028 emission to branch its diagnostic
    wording and engage the lenient cascade (spec §"Iron Rule and Lenient
    Escalation" / Container-cascade scope) on container-shaped lines that
    the lexer routed through the object path because of an invisible
    leading byte.
    """
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if ch in ' \t' or unicodedata.category(ch) == 'Cf':
            i += 1
            continue
        break
    if i >= n or content[i] != '#':
        return 0
    depth = 0
    while i < n and content[i] == '#':
        depth += 1
        i += 1
    return depth


class Parser:
    """Parses TERSE source text into a DocumentNode AST."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.lexer = Lexer(source)
        self.diagnostics: list[Diagnostic] = []
        # v2.5 D2 (Ordering): track the normalized name of the
        # most-recently-declared sibling under each parent, keyed by
        # ``id(parent_ast_node)`` (or ``id(doc)`` for root-level).
        # Every container/object DECLARATION LINE — whether it results
        # in a fresh AST add or an AST-level reopen collapse — updates
        # this map; fresh-add nodes get the pre-update value stamped
        # onto ``prev_sibling_norm``. Preserves the source-order
        # anchor-above signal through reopen collapse.
        self._prev_sibling_norm: dict[int, str] = {}
        # v2.5 APPEND (pre-block form): container ids whose next text
        # payload (triple-quote block or "..." sugar) should be marked
        # ``is_append=True`` because the container header carried a
        # bare ``[APPEND]`` directive. Consumed on first text add.
        self._pending_append_container_ids: set[int] = set()

    def _stamp_sibling(
        self, parent_key: int, ast_child, is_fresh_add: bool,
    ) -> None:
        """Record a container/object declaration for anchor-above.

        ``parent_key`` is ``id(parent_ast_node)`` or ``id(doc)`` for
        root-level. On a fresh add, stamps ``ast_child.prev_sibling_norm``
        to whatever the tracker previously held (may be None for the
        first declaration at this level). Always advances the tracker
        to the newly-declared node's normalized name, so a subsequent
        sibling — whether under a reopen or in the same source pass —
        anchors above THIS declaration line.
        """
        if is_fresh_add:
            ast_child.prev_sibling_norm = self._prev_sibling_norm.get(
                parent_key,
            )
        self._prev_sibling_norm[parent_key] = ast_child.normalized_name

    def parse(self) -> DocumentNode:
        """Parse the full document and return the AST root."""
        classified = self.lexer.classify_lines()
        self.lexer._check_line_shapes(classified)
        # Capture lexer diagnostics emitted by classify + line-shape pass.
        # Tokenization-time diagnostics (e.g. TERSE028 / TERSE029) are
        # picked up by a second pass at the end of parse() so callers of
        # api.validate see strict-name and reference-placement errors.
        pre_tokenize_count = len(self.lexer.diagnostics)
        self.diagnostics.extend(self.lexer.diagnostics)

        doc = DocumentNode(span=SourceSpan(1, 1, 0))

        # Stack: list of (depth, ContainerNode) tracking nesting
        container_stack: list[tuple[int, ContainerNode]] = []
        # Depth offset from path shortcuts: when '# A.B' is used, subsequent
        # '##' lines need their depth increased by (path_segments - 1).
        depth_offset = 0
        text_block_lines: list[str] = []
        in_text_block = False
        text_block_start_line = 0
        # Iron-rule lenient-mode subtree drop: when a container header
        # fails (TERSE028 / TERSE029 / unclosed paren / etc.), its
        # entire subtree is dropped. The parser pops to (bad_depth - 1)
        # and skips state lines until the next valid container at depth
        # ≤ bad_depth. ``skip_subtree_until_depth`` carries that
        # threshold; while non-None, every non-container line is
        # skipped, and a container line is admitted only if its depth
        # is ≤ the threshold (then the threshold clears).
        skip_subtree_until_depth: int | None = None

        for cl in classified:
            # --- Iron-rule lenient drop ---
            # Triple-quote frame markers must always thread through so
            # an open block doesn't accidentally consume subsequent
            # lines; everything else honors the cl.dropped sentinel.
            if cl.dropped and cl.line_type != LineType.TRIPLE_QUOTE:
                if cl.drop_subtree_depth is not None:
                    bad_depth = cl.drop_subtree_depth
                    while (
                        container_stack
                        and container_stack[-1][0] >= bad_depth
                    ):
                        container_stack.pop()
                    skip_subtree_until_depth = bad_depth
                continue

            # --- Container subtree skip ---
            if skip_subtree_until_depth is not None:
                if cl.line_type == LineType.CONTAINER:
                    head = cl.content
                    new_depth = 0
                    for ch in head:
                        if ch == '#':
                            new_depth += 1
                        else:
                            break
                    if new_depth <= skip_subtree_until_depth:
                        skip_subtree_until_depth = None
                    else:
                        continue
                elif cl.line_type == LineType.TRIPLE_QUOTE:
                    pass
                else:
                    continue

            # --- Triple-quote handling ---
            if cl.line_type == LineType.TRIPLE_QUOTE:
                if not in_text_block:
                    in_text_block = True
                    text_block_start_line = cl.line_number
                    text_block_lines = []
                else:
                    in_text_block = False
                    content = "\n".join(text_block_lines)
                    text_node = TextContentNode(
                        span=SourceSpan(text_block_start_line, 1, len(content)),
                        content=content,
                        form=TextForm.BLOCK,
                    )
                    # v2.5 APPEND (post-block form): ``""" [APPEND]`` on
                    # the close line marks this block as an append.
                    # Emitted independently of any pre-block ``[APPEND]``
                    # on the container header — both routes converge on
                    # ``TextContentNode.is_append``. Unknown tail keywords
                    # emit TERSE040 so authors see the bad directive
                    # rather than the payload silently landing as a
                    # regular replacement.
                    if cl.close_tail_raw is not None:
                        self._apply_close_tail(text_node, cl)
                    self._add_to_current_container(container_stack, doc, text_node)
                continue

            if in_text_block:
                text_block_lines.append(cl.content)
                continue

            # --- Skip blanks ---
            if cl.line_type == LineType.BLANK:
                continue

            # --- Comments ---
            if cl.line_type == LineType.COMMENT:
                node = CommentNode(
                    span=SourceSpan(cl.line_number, 1, len(cl.comment or "")),
                    text=cl.comment or "",
                )
                if container_stack:
                    container_stack[-1][1].children.append(node)
                else:
                    doc.comments.append(node)
                continue

            # --- Container ---
            if cl.line_type == LineType.CONTAINER:
                containers = self._parse_container_line(cl)
                if cl.dropped:
                    if cl.drop_subtree_depth is not None:
                        bad_depth = cl.drop_subtree_depth
                        while (
                            container_stack
                            and container_stack[-1][0] >= bad_depth
                        ):
                            container_stack.pop()
                        skip_subtree_until_depth = bad_depth
                    continue
                if not containers:
                    continue

                # If the first container in the list is a path-shortcut
                # expansion (multiple containers from one line), compute
                # the depth offset for subsequent non-shortcut lines.
                #
                # v2.1.5: depth_offset is set only by depth-1 shortcuts
                # (e.g. ``# Characters.Kell``) so a subsequent ``##`` is
                # interpreted relative to the deepest segment. Depth-N
                # shortcuts (N > 1, e.g. ``## D.E``) do NOT propagate an
                # offset: a following ``## F`` pops back to its literal
                # depth and lands as a sibling of D, not a child of E.
                # The navigation-stack invariant in §13 / spec v2.1.5
                # pins this contract.
                is_shortcut = len(containers) > 1
                if is_shortcut and containers[0].depth == 1:
                    base_hash = containers[0].depth
                    depth_offset = len(containers) - 1
                elif not is_shortcut and containers[0].depth == 1:
                    # A new root-level container resets the offset
                    depth_offset = 0

                for i, container in enumerate(containers):
                    # For non-shortcut containers, apply the current offset
                    if not is_shortcut and i == 0 and depth_offset > 0:
                        container.depth += depth_offset

                    # Pop stack until we find the right parent depth
                    while container_stack and container_stack[-1][0] >= container.depth:
                        container_stack.pop()

                    if container_stack:
                        parent = container_stack[-1][1]
                        # Check for merge: existing container with same name
                        existing = self._find_existing_container(parent, container)
                        if existing is not None:
                            if self._handle_collision_diagnostic(
                                existing, container,
                            ):
                                # Diagnostic emitted; drop the new
                                # declaration rather than silently
                                # merging into a different display.
                                continue
                            self._merge_into_existing(existing, container)
                            container_stack.append((container.depth, existing))
                            # v2.5 D2: reopen still counts as a source
                            # declaration for anchor-above tracking.
                            self._stamp_sibling(
                                id(parent), existing, is_fresh_add=False,
                            )
                            continue
                        parent.children.append(container)
                        self._stamp_sibling(
                            id(parent), container, is_fresh_add=True,
                        )
                    else:
                        # Root level — check for merge with existing root containers
                        existing_root = self._find_existing_root(doc, container)
                        if existing_root is not None:
                            if self._handle_collision_diagnostic(
                                existing_root, container,
                            ):
                                continue
                            self._merge_into_existing(existing_root, container)
                            container_stack.append((container.depth, existing_root))
                            self._stamp_sibling(
                                id(doc), existing_root, is_fresh_add=False,
                            )
                            continue
                        doc.children.append(container)
                        self._stamp_sibling(
                            id(doc), container, is_fresh_add=True,
                        )

                    container_stack.append((container.depth, container))
                # v2.5 APPEND container-line forms: after the container
                # for this source line is on the stack, route any APPEND
                # directive on the deepest fresh segment to text-append
                # semantics.
                #   - ``[APPEND "text"]`` (single-line): synthesize a
                #     ``TextContentNode(is_append=True)`` child so the
                #     text lands at the container's declaration position
                #     even under a same-doc reopen.
                #   - bare ``[APPEND]`` (pre-block): mark the container
                #     as pending; ``_add_to_current_container`` promotes
                #     the next text payload to append.
                if containers and container_stack:
                    fresh_deepest = containers[-1]
                    if container_stack[-1][0] == fresh_deepest.depth:
                        self._route_container_append_directives(
                            container_stack[-1][1], fresh_deepest,
                        )
                continue

            # --- Text sugar ---
            if cl.line_type == LineType.TEXT_SUGAR:
                text_node = self._parse_text_sugar(cl)
                self._add_to_current_container(container_stack, doc, text_node)
                continue

            # --- Query ---
            if cl.line_type == LineType.QUERY:
                query_node = self._parse_query_line(cl)
                # v2.7 hotfix: a query line whose parse emitted a
                # unit-fatal diagnostic (TERSE036, TERSE037,
                # TERSE039/40/23/44/34/35/38, TERSE_QUERY_ERR)
                # contributes ZERO state effects — dropped BEFORE the
                # AST records it, so `_expand_in_place_queries` never
                # sees a degenerate empty-path QueryNode and cannot
                # accidentally splice the whole state under the
                # enclosing container. Pre-hotfix, an errored
                # trailing-CAPS query in decl position ran as a bare
                # ``?`` whole-state expansion — the worst possible
                # failure mode for a syntax error.
                if cl.dropped:
                    continue
                self._add_to_current_container(container_stack, doc, query_node)
                continue

            # --- Object ---
            if cl.line_type == LineType.OBJECT:
                obj_node = self._parse_object_line(cl)
                if cl.dropped or obj_node is None:
                    # If _parse_object_line detected a container-shaped
                    # line that was misclassified (BOM/ZWSP-prefixed
                    # header) and set drop_subtree_depth, engage the
                    # lenient cascade — same pop-and-skip pattern as
                    # the CONTAINER branch above.
                    if cl.drop_subtree_depth is not None:
                        bad_depth = cl.drop_subtree_depth
                        while (
                            container_stack
                            and container_stack[-1][0] >= bad_depth
                        ):
                            container_stack.pop()
                        skip_subtree_until_depth = bad_depth
                    continue
                # Sibling handle-collision check (TERSE031): an object
                # whose handle matches an existing sibling's but whose
                # display differs is rejected so the second display
                # doesn't silently disappear.
                #
                # v2.7 Bug 1: a same-display Object re-declaration is a
                # legit reopen — aggregate its attributes/directives
                # into the existing ObjectNode instead of appending a
                # duplicate sibling. This mirrors the container reopen
                # path so `probe(alpha)` + `probe(+beta)` behave the
                # same for containers and objects.
                if container_stack:
                    parent_node = container_stack[-1][1]
                    existing_sibling = self._find_existing_named_child(
                        parent_node, obj_node.normalized_name,
                    )
                    if existing_sibling is not None:
                        if (
                            isinstance(existing_sibling, ObjectNode)
                            and existing_sibling.display_name
                                == obj_node.display_name
                        ):
                            self._merge_into_existing_object(
                                existing_sibling, obj_node,
                            )
                            self._stamp_sibling(
                                id(parent_node),
                                existing_sibling,
                                is_fresh_add=False,
                            )
                            continue
                        if self._handle_collision_diagnostic(
                            existing_sibling, obj_node,
                        ):
                            continue
                # v2.5 D2 (Ordering): stamp anchor-above signal from
                # the current parent's sibling tracker.
                parent_for_stamp = (
                    container_stack[-1][1] if container_stack else doc
                )
                self._stamp_sibling(
                    id(parent_for_stamp), obj_node, is_fresh_add=True,
                )
                self._add_to_current_container(container_stack, doc, obj_node)
                continue

        # Pick up diagnostics emitted during parser-driven tokenization
        # (TERSE028 / TERSE029 from _tokenize_container, etc.) so
        # api.validate sees them.
        for d in self.lexer.diagnostics[pre_tokenize_count:]:
            self.diagnostics.append(d)
        return doc

    # ------------------------------------------------------------------
    # Container parsing
    # ------------------------------------------------------------------

    def _parse_container_line(self, cl: ClassifiedLine) -> list[ContainerNode]:
        """Parse a container line into one or more ContainerNodes (for path shortcuts)."""
        tokens = self.lexer._tokenize_container(cl)
        if cl.dropped or not tokens:
            return []

        pos = 0

        # Depth from hash tokens
        if tokens[pos].type != TokenType.HASH:
            return []
        depth = len(tokens[pos].value)
        pos += 1

        # Collect name segments (dot-separated for path shortcuts)
        path_segments: list[str] = []
        is_removed = False
        was_name: str | None = None
        attributes: list[AttributeNode] = []
        directives: list[DirectiveNode] = []
        attr_list_span: SourceSpan | None = None

        tail_raw: str | None = None
        tail_span: SourceSpan | None = None
        while pos < len(tokens):
            tok = tokens[pos]
            if tok.type == TokenType.NAME:
                path_segments.append(tok.value)
                pos += 1
            elif tok.type == TokenType.DOT:
                pos += 1
                continue
            elif tok.type == TokenType.LPAREN:
                attributes, pos, attr_list_span = self._parse_attr_tokens(tokens, pos)
            elif tok.type == TokenType.DIRECTIVE_TAIL:
                tail_raw = tok.value
                tail_span = tok.span
                pos += 1
            else:
                pos += 1

        if tail_raw is not None:
            tail_mut, tail_qry, tail_removed, tail_was = (
                self._parse_directive_tail(
                    tail_raw, tail_span, is_query=False,
                )
            )
            directives.extend(tail_mut)
            # A container / object declaration doesn't carry query-only
            # directives (WHERE / WHEN / REFERENCES / CONTAINERS); flag
            # them as TERSE040 so authors know they belong on a query.
            for qd in tail_qry:
                self.diagnostics.append(Diagnostic(
                    code="TERSE040", severity="error",
                    message=(
                        f"query-only tail directive '{qd.directive.value}' "
                        "is not legal on a container/object declaration "
                        "(TERSE040); this keyword belongs on a `?` query "
                        "line"
                    ),
                    span=qd.span,
                ))
            if tail_removed:
                is_removed = True
            if tail_was is not None:
                was_name = tail_was

        # v2.7 hotfix Item 2: capture whether the source line included
        # an attribute-list ``(`` (empty or not) BEFORE the mixed-shape
        # check runs — TERSE042 empties the list but the syntax was
        # still present. Also record whether the finalize step actually
        # dropped a non-empty list so the reopen merge can distinguish
        # "author wrote ()" from "author wrote (+a; b) which TERSE042
        # emptied".
        _has_attr_list_syntax = attr_list_span is not None
        _pre_finalize_count = len(attributes)

        # v2.6 D2 mixed-shape check (deferred until the tail is parsed
        # so that a rescuing ``[MERGED]`` directive can suppress
        # TERSE042).
        attributes = self._finalize_mixed_attrs(
            attributes, directives, attr_list_span,
        )
        _attrs_dropped_by_diagnostic = (
            _pre_finalize_count > 0 and len(attributes) == 0
        )

        if not path_segments:
            # Bare depth marker with no topic name — ``#`` / ``##`` /
            # ``###`` alone on a line, whether unindented or indented.
            # Fires TERSE013 so the line never silently vanishes; the
            # depth-marker signal by itself carries no state, so we still
            # produce no container (the caller drops the line).
            self.diagnostics.append(Diagnostic(
                code="TERSE013", severity="error",
                message=(
                    "state without topic name (TERSE013): a depth marker "
                    f"({'#' * max(depth, 1)}) appeared with no container "
                    "name — write a name after the marker or delete the "
                    "line. The line is dropped."
                ),
                span=SourceSpan(cl.line_number, 1, len(cl.content)),
            ))
            return []

        # Iron-rule validation: every container-name segment is in
        # identifier position. A bad byte sequence (TERSE028) or empty
        # handle (TERSE021) drops the whole container line and its
        # subtree per the lenient escalation policy.
        for seg in path_segments:
            bad = _identifier_violation(seg)
            if bad is None:
                continue
            if not bad:
                self.diagnostics.append(Diagnostic(
                    code="TERSE021", severity="error",
                    message=(
                        f"identifier '{seg}' is empty after handleization "
                        "(TERSE021); the entire container line and its "
                        "subtree are dropped per the iron-rule lenient "
                        "escalation policy"
                    ),
                    span=SourceSpan(cl.line_number, 1, len(cl.content)),
                ))
            else:
                self.diagnostics.append(Diagnostic(
                    code="TERSE028", severity="error",
                    message=(
                        f"forbidden character(s) {bad!r} in identifier "
                        f"{seg!r} (TERSE028); allowed chars are letters, "
                        "digits, spaces, hyphens, apostrophes, underscores, "
                        "and most punctuation (see spec §13). The entire "
                        "container line and its subtree are dropped"
                    ),
                    span=SourceSpan(cl.line_number, 1, len(cl.content)),
                ))
            cl.dropped = True
            cl.drop_subtree_depth = depth
            return []

        # Create containers for path segments
        if len(path_segments) == 1:
            display_name = path_segments[0]
            container = ContainerNode(
                span=SourceSpan(cl.line_number, 1, len(cl.content)),
                depth=depth,
                display_name=display_name,
                normalized_name=normalize_name(display_name),
                path_segments=path_segments,
                attributes=attributes,
                directives=directives,
                is_removed=is_removed,
                was_name=was_name,
                has_attr_list_syntax=_has_attr_list_syntax,
                attrs_dropped_by_diagnostic=_attrs_dropped_by_diagnostic,
            )
            return [container]
        else:
            # Path shortcut: # A.B.C creates nested containers. Only
            # the deepest segment inherits the attr-list-syntax
            # signals; intermediate path shortcuts are bare by
            # construction.
            containers: list[ContainerNode] = []
            for i, seg in enumerate(path_segments):
                is_last = i == len(path_segments) - 1
                container = ContainerNode(
                    span=SourceSpan(cl.line_number, 1, len(cl.content)),
                    depth=depth + i,
                    display_name=seg,
                    normalized_name=normalize_name(seg),
                    path_segments=[seg],
                    attributes=attributes if is_last else [],
                    directives=directives if is_last else [],
                    is_removed=is_removed if is_last else False,
                    was_name=was_name if is_last else None,
                    has_attr_list_syntax=(
                        _has_attr_list_syntax if is_last else False
                    ),
                    attrs_dropped_by_diagnostic=(
                        _attrs_dropped_by_diagnostic if is_last else False
                    ),
                )
                containers.append(container)
            return containers

    # ------------------------------------------------------------------
    # Object parsing
    # ------------------------------------------------------------------

    def _parse_object_line(self, cl: ClassifiedLine) -> ObjectNode | None:
        """Parse an object line into an ObjectNode (or None if dropped)."""
        tokens = self.lexer._tokenize_object(cl)
        if cl.dropped:
            return None
        pos = 0
        is_removed = False
        was_name: str | None = None
        reference: ReferenceNode | None = None
        prefix_text: str | None = None
        attributes: list[AttributeNode] = []
        directives: list[DirectiveNode] = []

        # Check remove prefix
        if pos < len(tokens) and tokens[pos].type == TokenType.NAME_REMOVE:
            is_removed = True
            pos += 1

        # Collect name parts
        name_parts: list[str] = []
        tail_raw: str | None = None
        tail_span: SourceSpan | None = None
        attr_list_span: SourceSpan | None = None
        while pos < len(tokens):
            tok = tokens[pos]
            if tok.type == TokenType.NAME:
                name_parts.append(tok.value)
                pos += 1
            elif tok.type == TokenType.DOT:
                # Part of a path in name? Shouldn't happen for objects normally
                if name_parts:
                    name_parts[-1] += '.'
                pos += 1
            elif tok.type == TokenType.LPAREN:
                attributes, pos, attr_list_span = self._parse_attr_tokens(tokens, pos)
            elif tok.type == TokenType.AT:
                reference, pos = self._parse_reference_tokens(tokens, pos)
            elif tok.type == TokenType.DIRECTIVE_TAIL:
                tail_raw = tok.value
                tail_span = tok.span
                pos += 1
            else:
                pos += 1

        if tail_raw is not None:
            tail_mut, tail_qry, tail_removed, tail_was = (
                self._parse_directive_tail(
                    tail_raw, tail_span, is_query=False,
                )
            )
            directives.extend(tail_mut)
            for qd in tail_qry:
                self.diagnostics.append(Diagnostic(
                    code="TERSE040", severity="error",
                    message=(
                        f"query-only tail directive '{qd.directive.value}' "
                        "is not legal on an object declaration (TERSE040); "
                        "this keyword belongs on a `?` query line"
                    ),
                    span=qd.span,
                ))
            if tail_removed:
                is_removed = True
            if tail_was is not None:
                was_name = tail_was

        # v2.7 hotfix Item 2: same signals as the container path — see
        # ``_parse_container_line`` for rationale.
        _has_attr_list_syntax = attr_list_span is not None
        _pre_finalize_count = len(attributes)

        # v2.6 D2 mixed-shape check.
        attributes = self._finalize_mixed_attrs(
            attributes, directives, attr_list_span,
        )
        _attrs_dropped_by_diagnostic = (
            _pre_finalize_count > 0 and len(attributes) == 0
        )

        display_name = " ".join(name_parts) if name_parts else ""

        # Iron-rule validation: object name is in identifier position.
        # Drop the whole line if it contains characters outside the
        # spec §8.1 identifier class. A bare-reference object line
        # (display_name == "" and reference present) is exempt — it has
        # no name to validate.
        if display_name:
            bad = _identifier_violation(display_name)
            if bad is not None:
                # If the offending line *looks* like a container header
                # (first significant char after stripping ASCII whitespace
                # and Unicode Cf bytes is '#'), emit the container-flavor
                # diagnostic AND set drop_subtree_depth so the lenient
                # cascade engages. Without this, a BOM-prefixed or
                # ZWSP-prefixed container line gets routed to the object
                # path by the lexer, fires TERSE028 with the wrong wording,
                # and leaves descendants un-cascaded — they re-anchor to
                # root, which is silent data corruption. Belt-and-suspenders
                # with the BOM strip in cli._read_stdin_utf8().
                container_depth = _looks_like_container_header(cl.content)
                line_kind = "container" if container_depth else "object"
                drop_clause = (
                    "container line and its subtree are dropped"
                    if container_depth
                    else "object line is dropped"
                )
                if bad == "":
                    self.diagnostics.append(Diagnostic(
                        code="TERSE021", severity="error",
                        message=(
                            f"{line_kind} name '{display_name}' is empty "
                            "after handleization (TERSE021); the entire "
                            f"{drop_clause}"
                        ),
                        span=SourceSpan(cl.line_number, 1, len(cl.content)),
                    ))
                else:
                    self.diagnostics.append(Diagnostic(
                        code="TERSE028", severity="error",
                        message=(
                            f"forbidden character(s) {bad!r} in identifier "
                            f"{display_name!r} (TERSE028); allowed chars "
                            "are letters, digits, spaces, hyphens, "
                            "apostrophes, underscores, and most punctuation "
                            f"(see spec §13). The entire {drop_clause}"
                        ),
                        span=SourceSpan(cl.line_number, 1, len(cl.content)),
                    ))
                cl.dropped = True
                if container_depth:
                    cl.drop_subtree_depth = container_depth
                return None

        # Handle reference objects (name might contain prefix text)
        if reference and not display_name:
            display_name = ""

        return ObjectNode(
            span=SourceSpan(cl.line_number, 1, len(cl.content)),
            display_name=display_name,
            normalized_name=normalize_name(display_name) if display_name else "",
            attributes=attributes,
            reference=reference,
            prefix_text=prefix_text,
            directives=directives,
            is_removed=is_removed,
            was_name=was_name,
            has_attr_list_syntax=_has_attr_list_syntax,
            attrs_dropped_by_diagnostic=_attrs_dropped_by_diagnostic,
        )

    # ------------------------------------------------------------------
    # Query parsing
    # ------------------------------------------------------------------

    def _parse_query_line(self, cl: ClassifiedLine) -> QueryNode | DeclCommandNode:
        """Parse a query line into a QueryNode or DeclCommandNode.

        v2.7 hotfix (drop-leak): a query line whose parse emits any
        unit-fatal diagnostic sets ``cl.dropped = True`` before
        returning, so the caller in ``parse()`` refuses to attach the
        (possibly degenerate) node to the AST. The lexer's
        ``_tokenize_query`` already sets ``cl.dropped`` for its own
        drop cases (TERSE037 etc.); this method extends the guarantee
        to parse-time errors emitted here or by ``_parse_directive_tail``.
        """
        pre_lexer_diag_count = len(self.lexer.diagnostics)
        pre_parser_diag_count = len(self.diagnostics)
        tokens = self.lexer._tokenize_query(cl)
        pos = 0

        # Skip initial ?
        if pos < len(tokens) and tokens[pos].type == TokenType.QUESTION:
            pos += 1

        # Parse path segments
        segments: list[QueryPathSegment] = []
        is_root = True

        while pos < len(tokens):
            tok = tokens[pos]
            if tok.type == TokenType.NAME:
                segments.append(NameSegment(value=tok.value))
                is_root = False
                pos += 1
            elif tok.type == TokenType.DOT:
                pos += 1
            elif tok.type == TokenType.STAR:
                segments.append(WildcardSegment())
                is_root = False
                pos += 1
            elif tok.type == TokenType.QUESTION:
                # v2.1 §13: '?Name' iterator path segment is reserved for
                # the future projection feature. Emit TERSE022 and consume
                # the tokens so the path parse can continue.
                self.diagnostics.append(Diagnostic(
                    code="TERSE022", severity="error",
                    message=(
                        "Reserved iterator form '?Name' inside a query "
                        "path. Use '*' for path-segment wildcards."
                    ),
                    span=tok.span,
                ))
                pos += 1
                name = None
                if pos < len(tokens) and tokens[pos].type == TokenType.NAME:
                    name = tokens[pos].value
                    pos += 1
                segments.append(VariableSegment(name=name))
                is_root = False
            else:
                break

        query_path = QueryPath(segments=segments, is_root_query=is_root and len(segments) == 0)

        # Parse directives and attributes
        query_directives: list[QueryDirectiveNode] = []
        mutation_directives: list[MutationDirectiveNode] = []
        attributes: list[AttributeNode] = []
        attr_list_span: SourceSpan | None = None

        # v2.7 Bug 2: TERSE036 for a bare CAPS directive keyword left
        # dangling at the end of a query path. Post-v2.5 the query-name
        # lexer no longer breaks at whitespace + CAPS, so `? T.probe
        # MOVED` ends up as a single path segment `"probe MOVED"` — the
        # user's `MOVED` intention is silently absorbed into the name.
        # Detect the trailing whitespace-separated CAPS token in the
        # final NameSegment and drop the whole query with TERSE036 so
        # this migration trap from the pre-0.2.x bare-CAPS form is
        # loud.
        if segments and isinstance(segments[-1], NameSegment):
            last_value = segments[-1].value or ""
            parts = last_value.rsplit(None, 1)
            if len(parts) == 2:
                _, trailing = parts
                if trailing in _QUERY_PATH_TRAILING_BARE_CAPS_TRIGGER:
                    self.diagnostics.append(Diagnostic(
                        code="TERSE036", severity="error",
                        message=(
                            f"trailing bare CAPS directive {trailing!r} "
                            "after query path (TERSE036); v2.5 requires "
                            "the `[...]` tail form — write "
                            f"`[{trailing}]` instead. The entire query "
                            "unit is dropped."
                        ),
                        span=SourceSpan(cl.line_number, 1, len(cl.content)),
                    ))
                    # v2.7 hotfix: mark the classified line dropped so
                    # ``parse()``'s QUERY branch refuses to attach a
                    # degenerate empty-path QueryNode. Pre-hotfix this
                    # returned an empty node that ``_expand_in_place_
                    # queries`` then evaluated as a bare `?` whole-state
                    # expansion, splicing the entire root state under
                    # the enclosing container.
                    cl.dropped = True
                    return QueryNode(
                        span=SourceSpan(cl.line_number, 1, len(cl.content)),
                        path=QueryPath(segments=[], is_root_query=True),
                        directives=[],
                    )

        while pos < len(tokens):
            tok = tokens[pos]

            # Attribute list on query
            if tok.type == TokenType.LPAREN:
                attributes, pos, attr_list_span = self._parse_attr_tokens(tokens, pos)
                continue

            # v2.5 D3.2: query directives live exclusively in the
            # directive tail `[DEPTH n; WHERE …; MOVED; …]`. Bare-CAPS
            # keywords after the query path were retired — path segments
            # may now contain former directive words (`? Big Resort
            # CONTAINERS` is a path, not path + CONTAINERS directive).
            if tok.type == TokenType.DIRECTIVE_TAIL:
                tail_mut, tail_qry, _removed, _was = (
                    self._parse_directive_tail(
                        tok.value, tok.span, is_query=True,
                    )
                )
                mutation_directives.extend(tail_mut)
                query_directives.extend(tail_qry)
                pos += 1
                continue

            pos += 1

        # v2.6 D2 mixed-shape check on the decl-command attribute list.
        attributes = self._finalize_mixed_attrs(
            attributes, mutation_directives, attr_list_span,
        )

        # v2.7 hotfix (drop-leak audit): if any diagnostic emitted for
        # THIS query line is unit-fatal (malformed tail keyword,
        # unknown directive, empty tail, DEPTH+MOVED, placement
        # conflict, slice error, reserved keyword, malformed CONTAINS,
        # etc.), mark ``cl.dropped`` so ``parse()`` refuses to attach
        # the node. Pre-hotfix these emissions kept the (partly-
        # parsed) query alive and let a decl-command with a survivor
        # directive like MOVED silently mutate live state even though
        # the source was malformed.
        if _query_line_has_unit_fatal_diagnostic(
            self.lexer.diagnostics, pre_lexer_diag_count,
            self.diagnostics, pre_parser_diag_count,
        ):
            cl.dropped = True

        # Phase 1.8: a query line that carries attribute modifications is a
        # declarative command (the attributes are applied to each match per
        # spec §7b *Attribute Modifications on Queries*). Without this
        # routing the attributes would be silently dropped on the floor.
        if mutation_directives or attributes:
            return DeclCommandNode(
                span=SourceSpan(cl.line_number, 1, len(cl.content)),
                path=query_path,
                attributes=attributes,
                query_directives=query_directives,
                mutation_directives=mutation_directives,
            )

        return QueryNode(
            span=SourceSpan(cl.line_number, 1, len(cl.content)),
            path=query_path,
            directives=query_directives,
        )

    # ------------------------------------------------------------------
    # Text sugar
    # ------------------------------------------------------------------

    def _parse_text_sugar(self, cl: ClassifiedLine) -> TextContentNode:
        """Parse single-line text sugar: "..." """
        text = cl.content.strip()
        # Remove surrounding quotes
        if text.startswith('"') and text.endswith('"') and len(text) >= 2:
            content = self._unescape_string(text[1:-1])
        else:
            content = text
        return TextContentNode(
            span=SourceSpan(cl.line_number, 1, len(cl.content)),
            content=content,
            form=TextForm.SUGAR,
        )

    # ------------------------------------------------------------------
    # Attribute token parsing
    # ------------------------------------------------------------------

    def _finalize_mixed_attrs(
        self,
        attrs: list[AttributeNode],
        directives: list,
        list_span: SourceSpan | None,
    ) -> list[AttributeNode]:
        """v2.6 D2 mixed-shape check, deferred until the line's tail
        is known so a rescuing ``[MERGED]`` directive can suppress
        TERSE042.

        If the attribute list mixes prefixed (`+`/`-`) and unprefixed
        attributes AND the line's directive tail lacks ``MERGED``,
        emit TERSE042 (error, non-fatal) at the attribute-list span
        and return an empty list. Otherwise return the attribute list
        unchanged.

        ``directives`` is the union of mutation and query directives
        that survive from the line's tail parse; the check inspects it
        for a ``MERGED`` marker. ``[MERGED]`` is documented in the
        pointer text as one of the three valid fixes for the mixed
        shape.
        """
        if not attrs or list_span is None:
            return attrs
        if not is_mixed_prefix_attr_list(attrs):
            return attrs
        # MERGED rescue — search the parsed tail directives for a
        # ``MutationDirectiveKind.MERGED`` marker.
        has_merged = any(
            getattr(d, "directive", None) is MutationDirectiveKind.MERGED
            for d in directives
        )
        if has_merged:
            return attrs
        self.diagnostics.append(Diagnostic(
            code="TERSE042", severity="error",
            message=(
                "mixed +/- and bare attributes — prefix all "
                "(MODIFY), prefix none (REPLACEMENT), or add "
                "[MERGED] (TERSE042); attribute list applied no "
                "change, existing attributes untouched"
            ),
            span=list_span,
        ))
        return []

    def _parse_attr_tokens(self, tokens: list[Token], pos: int) -> tuple[list[AttributeNode], int, SourceSpan | None]:
        """Parse attribute tokens from position (starting at LPAREN).

        Returns ``(attrs, pos, list_span)`` where ``list_span`` is the
        span of the opening ``(`` (used by the v2.6 D2 mixed-shape
        check for TERSE042 pointer text). ``list_span`` is ``None`` if
        the caller never saw an ``(`` in the first place.
        """
        attrs: list[AttributeNode] = []
        if pos >= len(tokens) or tokens[pos].type != TokenType.LPAREN:
            return attrs, pos, None
        # Remember the LPAREN span so v2.6 D2 TERSE042 can point at the
        # attribute-list, not the whole line.
        list_span = tokens[pos].span
        pos += 1  # skip (

        # Check for empty parens (clear)
        if pos < len(tokens) and tokens[pos].type == TokenType.RPAREN:
            pos += 1
            return attrs, pos, list_span

        while pos < len(tokens):
            tok = tokens[pos]
            if tok.type == TokenType.RPAREN:
                pos += 1
                break

            if tok.type in (TokenType.SEMICOLON, TokenType.COMMA_LEGACY):
                pos += 1
                continue

            mutation = AttrMutation.MERGE
            is_bracketed = False

            # Check modifier
            if tok.type == TokenType.ATTR_REMOVE:
                mutation = AttrMutation.REMOVE
                pos += 1
                if pos >= len(tokens):
                    break
                tok = tokens[pos]
            elif tok.type == TokenType.ATTR_ADD:
                mutation = AttrMutation.ADD
                pos += 1
                if pos >= len(tokens):
                    break
                tok = tokens[pos]

            # Bracketed name
            if tok.type == TokenType.LBRACKET:
                pos += 1
                if pos < len(tokens) and tokens[pos].type == TokenType.NAME:
                    flag_name = tokens[pos].value
                    pos += 1
                    if pos < len(tokens) and tokens[pos].type == TokenType.RBRACKET:
                        pos += 1
                    attrs.append(FlagAttrNode(
                        span=tok.span,
                        display_name=flag_name,
                        normalized_name=normalize_name(flag_name),
                        is_bracketed=True,
                        mutation=mutation,
                    ))
                continue

            # NAME token — could be flag or identifier
            if tok.type == TokenType.NAME:
                name = tok.value
                pos += 1

                # Check for colon (identifier attribute)
                if pos < len(tokens) and tokens[pos].type == TokenType.COLON:
                    pos += 1  # skip colon

                    # Iron-rule validation: identifier-attr KEY is in
                    # identifier position. Bad bytes drop the attribute
                    # as a unit (the smallest cleanly-detectable unit).
                    bad = _identifier_violation(name)
                    if bad is not None:
                        if bad == "":
                            self.diagnostics.append(Diagnostic(
                                code="TERSE021", severity="error",
                                message=(
                                    f"identifier-attr key '{name}' is "
                                    "empty after handleization (TERSE021)"
                                    "; attribute dropped"
                                ),
                                span=tok.span,
                            ))
                        else:
                            self.diagnostics.append(Diagnostic(
                                code="TERSE028", severity="error",
                                message=(
                                    f"forbidden character(s) {bad!r} in "
                                    f"identifier-attr key {name!r} "
                                    "(TERSE028); allowed chars are letters, "
                                    "digits, spaces, hyphens, apostrophes, "
                                    "underscores, and most punctuation "
                                    "(see spec §13). The attribute is "
                                    "dropped"
                                ),
                                span=tok.span,
                            ))
                        # Skip past the value tokens until next ; or )
                        while pos < len(tokens) and tokens[pos].type not in (
                            TokenType.SEMICOLON,
                            TokenType.RPAREN,
                        ):
                            pos += 1
                        continue

                    # Parse value
                    value: TypedValue | None = None
                    if pos < len(tokens):
                        value_tok = tokens[pos]
                        if value_tok.type == TokenType.VAL_BOOL:
                            value = BoolValue(value=value_tok.value == 'true')
                            pos += 1
                        elif value_tok.type == TokenType.VAL_INT:
                            value = IntValue(value=int(value_tok.value))
                            pos += 1
                        elif value_tok.type == TokenType.VAL_FLOAT:
                            value = FloatValue(value=float(value_tok.value))
                            pos += 1
                        elif value_tok.type == TokenType.VAL_DATETIME:
                            from .semantic import parse_date_literal
                            parsed = parse_date_literal(value_tok.value)
                            if parsed is None:
                                # Shape passed the lexer's cheap check
                                # but the calendar is invalid — demote
                                # to string per v2.6 D3 (unquoted string
                                # is normative).
                                value = StringValue(value=value_tok.value)
                            else:
                                value = DateTimeValue(
                                    value=parsed,
                                    raw=value_tok.value,
                                )
                            pos += 1
                        elif value_tok.type == TokenType.VAL_STRING:
                            sv = value_tok.value
                            if sv.startswith('"') and sv.endswith('"'):
                                sv = self._unescape_string(sv[1:-1])
                            value = StringValue(value=sv)
                            pos += 1
                        elif value_tok.type == TokenType.NAME:
                            # Unquoted text after colon — treat as string but
                            # semantic phase should flag this
                            value = StringValue(value=value_tok.value)
                            pos += 1

                    # Check for special TEXT identifier
                    attrs.append(IdentifierAttrNode(
                        span=tok.span,
                        display_name=name,
                        normalized_name=normalize_name(name),
                        value=value,
                        mutation=mutation,
                    ))
                else:
                    # Flag attribute. Flag display names are NOT in
                    # identifier position — permissive attribute text
                    # per the v2.1.8 spec patch (``$``, ``#``, ``@`` and
                    # ``,`` are all valid flag-attr text bytes).
                    attrs.append(FlagAttrNode(
                        span=tok.span,
                        display_name=name,
                        normalized_name=normalize_name(name),
                        is_bracketed=False,
                        mutation=mutation,
                    ))
                continue

            # Raw value tokens
            if tok.type in (TokenType.VAL_BOOL, TokenType.VAL_INT, TokenType.VAL_FLOAT,
                            TokenType.VAL_DATETIME, TokenType.VAL_STRING):
                value = self._token_to_value(tok)
                attrs.append(RawValueAttrNode(span=tok.span, value=value, mutation=mutation))
                pos += 1
                continue

            pos += 1

        # v2.6 D2 mixed-shape check is deferred to the caller because
        # a trailing `[MERGED]` directive in the same line's tail
        # rescues the intent (the pointer text lists MERGED as one of
        # the three fixes). See ``_finalize_mixed_attrs``.

        return attrs, pos, list_span

    # ------------------------------------------------------------------
    # Reference token parsing
    # ------------------------------------------------------------------

    def _parse_reference_tokens(self, tokens: list[Token], pos: int) -> tuple[ReferenceNode, int]:
        """Parse reference tokens from position (starting at AT)."""
        if pos >= len(tokens) or tokens[pos].type != TokenType.AT:
            return ReferenceNode(), pos
        span = tokens[pos].span
        pos += 1

        segments: list[str] = []
        raw_parts: list[str] = []

        while pos < len(tokens):
            tok = tokens[pos]
            if tok.type == TokenType.NAME:
                segments.append(tok.value)
                raw_parts.append(tok.value)
                pos += 1
            elif tok.type == TokenType.DOT:
                raw_parts.append('.')
                pos += 1
            else:
                break

        return ReferenceNode(
            span=span,
            raw_path=".".join(segments),
            segments=segments,
            normalized_segments=[normalize_name(s) for s in segments],
        ), pos

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # v2.5 directive tail parsing
    # ------------------------------------------------------------------

    def _parse_directive_tail(
        self,
        raw: str,
        span: SourceSpan | None,
        *,
        is_query: bool,
    ) -> tuple[
        list[MutationDirectiveNode],
        list[QueryDirectiveNode],
        bool,
        str | None,
    ]:
        """Parse a directive-tail body (the bytes between `[` and `]`).

        Returns ``(mutation_directives, query_directives, is_removed,
        was_name)``. ``is_removed`` and ``was_name`` are pulled out
        because container/object nodes carry them as top-level fields
        for compat with the semantic pass. All other segments become
        either ``MutationDirectiveNode`` or ``QueryDirectiveNode``
        entries per D1.2's directive inventory.

        Segment grammar (D1.1): ``KEYWORD [WS1 ArgText]``. Segments are
        separated by top-level ``;`` — the scan is quote- and bracket-
        nesting-aware. The FIRST token of each segment must be a CAPS
        keyword; the remaining bytes to the segment boundary are the
        argument text (verbatim).
        """
        span = span or SourceSpan(line=0, col=0, length=0)
        mut_directives: list[MutationDirectiveNode] = []
        query_directives: list[QueryDirectiveNode] = []
        is_removed = False
        was_name: str | None = None

        segments = self._split_tail_segments(raw)
        if not segments:
            self.diagnostics.append(Diagnostic(
                code="TERSE039", severity="error",
                message=(
                    "empty directive tail '[]' (TERSE039); a tail must "
                    "carry at least one directive segment. Remove the "
                    "brackets or write '[REMOVED]' / '[FIRST]' / etc."
                ),
                span=span,
            ))
            return mut_directives, query_directives, is_removed, was_name

        placement_count = 0
        slice_count = 0
        first_n_seen = False
        last_n_seen = False
        for seg_text, seg_offset in segments:
            seg_stripped = seg_text.strip()
            if not seg_stripped:
                self.diagnostics.append(Diagnostic(
                    code="TERSE039", severity="error",
                    message=(
                        "empty directive segment inside tail (TERSE039); "
                        "each ';'-separated segment must carry a CAPS "
                        "keyword"
                    ),
                    span=span,
                ))
                continue

            keyword, argtext = self._split_keyword_and_argtext(seg_stripped)

            if not keyword:
                self.diagnostics.append(Diagnostic(
                    code="TERSE040", severity="error",
                    message=(
                        f"unknown directive keyword in tail (TERSE040): "
                        f"{seg_stripped!r}. Segments must begin with an "
                        "ALL-CAPS keyword such as WAS / REMOVED / APPEND / "
                        "MOVED / FIRST / LAST / BEFORE / AFTER / DEPTH / "
                        "WHERE / WHEN"
                    ),
                    span=span,
                ))
                continue

            argument: str | None = argtext.strip() or None

            if keyword in _QUERY_TAIL_KEYWORDS:
                # v2.6 D1 / D10: CONTAINS requires exactly one quoted
                # string argument. Missing, unquoted, or multiple
                # arguments emit TERSE044 (error, fatal at containing
                # unit — the segment is dropped so the query still
                # parses but the CONTAINS directive is not emitted).
                if _QUERY_TAIL_KEYWORDS[keyword] is QueryDirectiveKind.CONTAINS:
                    unescaped = self._parse_contains_argument(
                        argument, span,
                    )
                    if unescaped is None:
                        continue
                    argument = unescaped
                query_directives.append(QueryDirectiveNode(
                    span=span,
                    directive=_QUERY_TAIL_KEYWORDS[keyword],
                    argument=argument,
                ))
                continue

            if keyword not in _TAIL_KEYWORDS:
                if keyword in _RESERVED_TAIL_KEYWORDS:
                    self.diagnostics.append(Diagnostic(
                        code="TERSE023", severity="error",
                        message=(
                            f"'{keyword}' is a reserved future directive; "
                            "not permitted in the v2.5 directive tail "
                            "(TERSE023)"
                        ),
                        span=span,
                    ))
                    continue
                self.diagnostics.append(Diagnostic(
                    code="TERSE040", severity="error",
                    message=(
                        f"unknown directive keyword '{keyword}' in tail "
                        "(TERSE040); see the v2.5 tail-directive inventory "
                        "in SPEC_2_5_DELTA.md §D1.2"
                    ),
                    span=span,
                ))
                continue

            kind = _TAIL_KEYWORDS[keyword]

            # v2.7 feature: FIRST/LAST with an integer argument is a
            # SLICE directive (match-set slicing on a query). Bare
            # FIRST / LAST / BEFORE / AFTER (no arg) is placement.
            # Slice vs placement is decided PER SEGMENT here so a tail
            # like `[LAST 5; MOVED]` counts LAST as slice and MOVED
            # composes with it — that's the motivating case from the
            # brief. A malformed slice count (0, negative, non-integer)
            # is TERSE_QUERY_ERR at parse time, per brief; we do NOT
            # mint new TERSE0xx codes.
            is_slice = False
            if keyword in ("FIRST", "LAST") and argument is not None:
                try:
                    slice_n = int(argument.strip())
                except ValueError:
                    self.diagnostics.append(Diagnostic(
                        code="TERSE_QUERY_ERR", severity="error",
                        message=(
                            f"slice directive `{keyword} {argument}` "
                            "requires a positive integer count "
                            "(TERSE_QUERY_ERR); write `FIRST 5` / "
                            "`LAST 5`. The tail unit is dropped."
                        ),
                        span=span,
                    ))
                    continue
                if slice_n < 1:
                    self.diagnostics.append(Diagnostic(
                        code="TERSE_QUERY_ERR", severity="error",
                        message=(
                            f"slice directive `{keyword} {slice_n}` "
                            "requires n >= 1 (TERSE_QUERY_ERR); a "
                            "zero or negative slice is meaningless. "
                            "The tail unit is dropped."
                        ),
                        span=span,
                    ))
                    continue
                is_slice = True
                slice_count += 1
                if keyword == "FIRST":
                    first_n_seen = True
                else:
                    last_n_seen = True

            if not is_slice and keyword in ("FIRST", "LAST", "BEFORE", "AFTER"):
                placement_count += 1
                if is_removed:
                    self.diagnostics.append(Diagnostic(
                        code="TERSE035", severity="error",
                        message=(
                            "placement directive combined with REMOVED "
                            "(TERSE035); removal and re-placement are "
                            "mutually exclusive"
                        ),
                        span=span,
                    ))
                    continue
            if keyword == "REMOVED":
                is_removed = True
            if keyword == "WAS" and argument:
                was_name = argument

            mut_directives.append(MutationDirectiveNode(
                span=span,
                directive=kind,
                argument=argument,
            ))

        if placement_count > 1:
            self.diagnostics.append(Diagnostic(
                code="TERSE034", severity="error",
                message=(
                    "multiple placement directives in one tail (TERSE034); "
                    "at most one of FIRST / LAST / BEFORE / AFTER may "
                    "appear per declaration line"
                ),
                span=span,
            ))

        # v2.7 feature: at most one slice directive per tail; FIRST n
        # + LAST n in the same tail is meaningless (which end of the
        # sorted match set do you want?) and is rejected with
        # TERSE_QUERY_ERR. Duplicates of the same slice kind
        # (`[FIRST 3; FIRST 5]`) hit the same guard.
        if slice_count > 1:
            self.diagnostics.append(Diagnostic(
                code="TERSE_QUERY_ERR", severity="error",
                message=(
                    "at most one slice directive per tail "
                    "(TERSE_QUERY_ERR); `FIRST n` and `LAST n` cannot "
                    "compose in the same tail" if first_n_seen and last_n_seen
                    else "at most one slice directive per tail "
                    "(TERSE_QUERY_ERR); write a single `FIRST n` or "
                    "`LAST n`"
                ),
                span=span,
            ))

        mut_kinds = {d.directive for d in mut_directives}
        qry_kinds = {d.directive for d in query_directives}
        if (QueryDirectiveKind.DEPTH in qry_kinds
                and MutationDirectiveKind.MOVED in mut_kinds):
            self.diagnostics.append(Diagnostic(
                code="TERSE038", severity="error",
                message=(
                    "DEPTH combined with MOVED is rejected (TERSE038); "
                    "a depth-capped MOVED would silently discard "
                    "descendants below the cap. Use one or the other"
                ),
                span=span,
            ))

        return mut_directives, query_directives, is_removed, was_name

    def _split_tail_segments(self, raw: str) -> list[tuple[str, int]]:
        """Split the tail body by top-level ';', respecting quotes and
        nested brackets. Returns ``[(seg_text, offset), ...]`` where
        ``offset`` is the character offset inside ``raw`` of each seg's
        first byte (for future span accounting).
        """
        segments: list[tuple[str, int]] = []
        depth = 0
        in_string = False
        escape = False
        seg_start = 0
        for i, ch in enumerate(raw):
            if escape:
                escape = False
                continue
            if in_string:
                if ch == '\\':
                    escape = True
                    continue
                if ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
                continue
            if ch == '[':
                depth += 1
                continue
            if ch == ']':
                if depth > 0:
                    depth -= 1
                continue
            if ch == ';' and depth == 0:
                segments.append((raw[seg_start:i], seg_start))
                seg_start = i + 1
        segments.append((raw[seg_start:], seg_start))
        # Drop trailing empty segment when raw is empty; keep intermediate
        # empties so TERSE039 fires on `[; ; ]`.
        if len(segments) == 1 and not segments[0][0].strip():
            return []
        return segments

    def _split_keyword_and_argtext(self, seg: str) -> tuple[str, str]:
        """Split a stripped segment into (CAPS_KEYWORD, argtext).

        The keyword is the initial run of ASCII letters / underscores
        / digits that is entirely uppercase and not empty. If the
        segment does NOT start with a CAPS token, returns ``("", seg)``
        so the caller can emit TERSE040.
        """
        if not seg:
            return "", ""
        i = 0
        while i < len(seg) and (
            seg[i].isalpha() or seg[i] == '_' or seg[i].isdigit()
        ):
            i += 1
        keyword = seg[:i]
        if not keyword:
            return "", seg
        alpha = "".join(ch for ch in keyword if ch.isalpha())
        if not alpha or alpha != alpha.upper():
            return "", seg
        return keyword, seg[i:]

    def _add_to_current_container(
        self,
        stack: list[tuple[int, ContainerNode]],
        doc: DocumentNode,
        node: ChildNode,
    ) -> None:
        """Add a child node to the current container or document root.

        v2.5 APPEND (pre-block form): when the enclosing container's
        header carried a bare ``[APPEND]`` directive, the *next* text
        payload added under that container is flagged ``is_append=True``
        so ``Container.from_ast`` joins it to the standing TEXT instead
        of overwriting. The pending signal is consumed on first use so
        subsequent text payloads without their own APPEND signal fall
        through to normal (last-wins + TERSE045) semantics.
        """
        if stack:
            top = stack[-1][1]
            if isinstance(node, TextContentNode):
                top_id = id(top)
                if top_id in self._pending_append_container_ids:
                    node.is_append = True
                    self._pending_append_container_ids.discard(top_id)
            top.children.append(node)
        # If no container context, text/objects at document level is unusual
        # but we still store comments at doc level handled elsewhere

    def _route_container_append_directives(
        self,
        top: ContainerNode,
        fresh: ContainerNode,
    ) -> None:
        """Route ``[APPEND]`` / ``[APPEND "text"]`` on a container line
        to text-append semantics.

        Called once per container declaration line after the container
        for the deepest fresh segment has been pushed onto the stack.
        ``top`` is the stack-top container (either ``fresh`` itself or
        the existing container that ``fresh`` merged into); ``fresh``
        carries the directives from THIS source line.

        Behavior:
          - ``[APPEND "text"]`` (single-line): synthesizes a
            ``TextContentNode(is_append=True)`` under ``top`` so the
            appended text sits at this declaration's position in
            child-order. Works uniformly for fresh declarations and
            for same-container reopens.
          - Bare ``[APPEND]`` (pre-block): marks ``id(top)`` in
            ``_pending_append_container_ids``; the next text payload
            added under ``top`` inherits ``is_append=True``.

        The APPEND directive is removed from both ``top.directives``
        and ``fresh.directives`` after routing so downstream passes
        (validation, placement, from-ast) don't double-process it.
        """
        routed: list[MutationDirectiveNode] = []
        for d in fresh.directives:
            if not isinstance(d, MutationDirectiveNode):
                continue
            if d.directive != MutationDirectiveKind.APPEND:
                continue
            arg = d.argument
            if isinstance(arg, str) and arg.strip():
                text_content = _strip_directive_quotes(arg)
                top.children.append(TextContentNode(
                    span=d.span,
                    content=text_content,
                    form=TextForm.ATTRIBUTE,
                    is_append=True,
                ))
            else:
                self._pending_append_container_ids.add(id(top))
            routed.append(d)
        for d in routed:
            if d in top.directives:
                top.directives.remove(d)
            if fresh is not top and d in fresh.directives:
                fresh.directives.remove(d)

    def _apply_close_tail(
        self, text_node: TextContentNode, cl: ClassifiedLine,
    ) -> None:
        # Attach a post-block APPEND directive to a text node.
        # The lexer captures whatever follows the closing triple-quote
        # on the same line as ``cl.close_tail_raw``. The only tail
        # keyword the post-block form accepts is ``APPEND`` (bare, no
        # argument); anything else falls through to TERSE040 so authors
        # see the misuse rather than a silently-replaced payload.
        raw = (cl.close_tail_raw or "").strip()
        span = SourceSpan(cl.line_number, 1, len(raw))
        if not raw:
            return
        # v2.5 tail form: ``[APPEND]``.
        if raw.startswith('[') and raw.endswith(']'):
            inner = raw[1:-1].strip()
            if inner == 'APPEND':
                text_node.is_append = True
                return
        self.diagnostics.append(Diagnostic(
            code="TERSE040", severity="error",
            message=(
                "unknown directive after triple-quote close "
                f"(TERSE040): {raw!r}; the only tail directive legal on "
                "a block close line is ``[APPEND]``"
            ),
            span=span,
        ))

    def _parse_contains_argument(
        self, argument: str | None, span: SourceSpan,
    ) -> str | None:
        """Validate and unescape a CONTAINS directive argument (v2.6 D1).

        The argument MUST be exactly one quoted string. Anything else
        (missing, unquoted, or multiple strings in one segment) emits
        TERSE044 and returns ``None``; the caller drops the segment.
        Escapes handled: ``\\"``, ``\\\\``, ``\\n``.
        """
        raw = (argument or "").strip()
        if not raw:
            self.diagnostics.append(Diagnostic(
                code="TERSE044", severity="error",
                message=(
                    "CONTAINS requires exactly one quoted string "
                    "argument (TERSE044); got no argument"
                ),
                span=span,
            ))
            return None
        if not (raw.startswith('"')):
            self.diagnostics.append(Diagnostic(
                code="TERSE044", severity="error",
                message=(
                    "CONTAINS requires a quoted string argument "
                    "(TERSE044); write `CONTAINS \"text\"`, not "
                    f"`CONTAINS {raw}`"
                ),
                span=span,
            ))
            return None
        # Scan the quoted string; anything after the closing quote
        # (beyond whitespace) is a second argument → TERSE044.
        i = 1
        buf: list[str] = []
        closed = False
        while i < len(raw):
            ch = raw[i]
            if ch == '\\' and i + 1 < len(raw):
                nxt = raw[i + 1]
                if nxt == '"':
                    buf.append('"')
                    i += 2
                    continue
                if nxt == '\\':
                    buf.append('\\')
                    i += 2
                    continue
                if nxt == 'n':
                    buf.append('\n')
                    i += 2
                    continue
                buf.append(ch)
                i += 1
                continue
            if ch == '"':
                closed = True
                i += 1
                break
            buf.append(ch)
            i += 1
        if not closed:
            self.diagnostics.append(Diagnostic(
                code="TERSE044", severity="error",
                message=(
                    "unterminated quoted string in CONTAINS argument "
                    "(TERSE044)"
                ),
                span=span,
            ))
            return None
        trailing = raw[i:].strip()
        if trailing:
            self.diagnostics.append(Diagnostic(
                code="TERSE044", severity="error",
                message=(
                    "CONTAINS accepts exactly one quoted string per "
                    "segment (TERSE044); use `CONTAINS \"a\"; "
                    "CONTAINS \"b\"` for conjunctive substring "
                    "matching"
                ),
                span=span,
            ))
            return None
        return "".join(buf)

    def _find_existing_container(self, parent: ContainerNode, new: ContainerNode) -> ContainerNode | None:
        """Find an existing child container with the same normalized name and depth."""
        for child in parent.children:
            if (isinstance(child, ContainerNode)
                    and child.normalized_name == new.normalized_name
                    and child.depth == new.depth):
                return child
        return None

    def _find_existing_root(self, doc: DocumentNode, new: ContainerNode) -> ContainerNode | None:
        """Find an existing root container with the same normalized name."""
        for child in doc.children:
            if child.normalized_name == new.normalized_name:
                return child
        return None

    def _find_existing_named_child(
        self, parent: ContainerNode, normalized_name: str,
    ):
        """Find a sibling (container OR object) under ``parent`` whose
        ``normalized_name`` matches. Used for TERSE031 collision detection
        on object adds — a new object whose handle matches an existing
        sibling's collides regardless of which kind that sibling is."""
        for child in parent.children:
            if isinstance(child, (ContainerNode, ObjectNode)) and (
                child.normalized_name == normalized_name
            ):
                return child
        return None

    def _merge_into_existing(self, existing: ContainerNode, incoming: ContainerNode) -> None:
        """Merge an incoming container declaration into an existing one.

        v2.7 hotfix Item 2 (command-channel REPLACE/CLEAR):
        redeclaration semantics on the attribute list now match the
        normative spec (§Mutations REPLACEMENT Mode, §Command
        Directives MERGED, §Attribute Mutations empty ``()``):

        - Bare reopen (no ``(`` on the source line): attributes
          untouched. Only directives and structural flags merge. This
          is the case interleaved-order round-trip depends on
          (``# Root`` reopen with children under it).
        - ``foo()`` empty attribute list: CLEAR the standing attrs.
          Serialization + reparse would emit ``foo()`` for a truly-
          empty node, so this is the reachable meaning.
        - ``foo(+x; -y)`` all-prefixed OR ``foo(x) [MERGED]``: MODIFY
          layering — aggregate onto the standing attrs so the state
          loader's `_load_attributes` applies them per §Mutations
          MODIFY.
        - ``foo(x; y)`` non-empty unprefixed and no MERGED: REPLACE
          the standing attrs with exactly this list — the spec's
          Bulk-patch worked example.
        - TERSE042'd (non-empty list that ``_finalize_mixed_attrs``
          emptied): standing attrs untouched (structural effects
          survive but the attr mutation is a no-op).

        Directives, is_removed, and was_name always merge/carry
        forward — those channels are always additive.
        """
        _merge_declaration_attrs(existing, incoming)
        if incoming.is_removed:
            existing.is_removed = True
        if incoming.was_name:
            existing.was_name = incoming.was_name
        existing.directives.extend(incoming.directives)

    def _merge_into_existing_object(
        self, existing: ObjectNode, incoming: ObjectNode,
    ) -> None:
        """Merge an incoming object re-declaration into an existing
        ObjectNode. Semantics parallel ``_merge_into_existing`` for
        containers so ``probe(alpha)`` + ``probe(gamma)`` REPLACES,
        ``probe(+gamma)`` MODIFIES, ``probe()`` CLEARS, bare
        ``probe`` is silence-defers (§v2.7 hotfix Item 2). Reference
        and prefix_text propagate forward as before.
        """
        _merge_declaration_attrs(existing, incoming)
        if incoming.is_removed:
            existing.is_removed = True
        if incoming.was_name:
            existing.was_name = incoming.was_name
        existing.directives.extend(incoming.directives)
        if incoming.reference is not None:
            existing.reference = incoming.reference
        if incoming.prefix_text is not None and existing.prefix_text is None:
            existing.prefix_text = incoming.prefix_text

    def _handle_collision_diagnostic(
        self, existing: ContainerNode, incoming: ContainerNode,
    ) -> bool:
        """Emit TERSE031 when displays differ but normalize to the same
        handle. Same-display merges pass silently. Returns True when a
        collision was reported (caller skips the merge so the document
        stays as-authored)."""
        if existing.display_name == incoming.display_name:
            return False
        self.diagnostics.append(Diagnostic(
            code="TERSE031",
            severity="error",
            message=(
                f"Cannot add '{incoming.display_name}': mapped identifier "
                f"'{incoming.normalized_name}' already exists in this "
                f"scope (existing display: '{existing.display_name}')."
            ),
            span=incoming.span,
        ))
        return True

    def _token_to_value(self, tok: Token) -> TypedValue:
        """Convert a value token to a TypedValue."""
        if tok.type == TokenType.VAL_BOOL:
            return BoolValue(value=tok.value == 'true')
        elif tok.type == TokenType.VAL_INT:
            return IntValue(value=int(tok.value))
        elif tok.type == TokenType.VAL_FLOAT:
            return FloatValue(value=float(tok.value))
        elif tok.type == TokenType.VAL_DATETIME:
            from .semantic import parse_date_literal
            parsed = parse_date_literal(tok.value)
            if parsed is None:
                return StringValue(value=tok.value)
            return DateTimeValue(value=parsed, raw=tok.value)
        elif tok.type == TokenType.VAL_STRING:
            v = tok.value
            if v.startswith('"') and v.endswith('"'):
                v = self._unescape_string(v[1:-1])
            return StringValue(value=v)
        return StringValue(value=tok.value)

    def _unescape_string(self, s: str) -> str:
        """Process escape sequences in a string."""
        result: list[str] = []
        i = 0
        while i < len(s):
            if s[i] == '\\' and i + 1 < len(s):
                nxt = s[i + 1]
                if nxt == '"':
                    result.append('"')
                    i += 2
                elif nxt == '\\':
                    result.append('\\')
                    i += 2
                elif nxt == 'n':
                    result.append('\n')
                    i += 2
                else:
                    result.append(s[i])
                    i += 1
            else:
                result.append(s[i])
                i += 1
        return ''.join(result)


def parse_query_expression(
    expr: str,
) -> tuple[QueryNode | DeclCommandNode, list[Diagnostic]]:
    """Parse a single query expression and return (node, diagnostics).

    Routes through the same Lexer + ``_parse_query_line`` pipeline used
    for state-file query lines so v2.1 reserved-form rejections
    (TERSE007 / TERSE022 / TERSE023) apply uniformly to ``api.query``
    callers. The expression may optionally include the leading ``?``;
    if absent it is prepended so the lexer's query-line tokenizer fires.
    """
    s = expr.lstrip()
    source = s if s.startswith("?") else "? " + s
    parser = Parser(source)
    classified = parser.lexer.classify_lines()

    for cl in classified:
        if cl.line_type == LineType.QUERY:
            node = parser._parse_query_line(cl)
            # Collect diagnostics AFTER parse — lexer diagnostics for
            # `#` in query paths (TERSE037) are emitted during
            # ``_tokenize_query``, which fires from inside
            # ``_parse_query_line``. Snapshotting before the parse
            # would miss them.
            diagnostics: list[Diagnostic] = list(parser.lexer.diagnostics)
            diagnostics.extend(parser.diagnostics)
            # v2.7 Bug 3: pure-query callers must never receive a
            # DeclCommandNode carrying decl-only mutation directives
            # (placement, MOVED/NEW/FILL/AS/WAS/REMOVED/APPEND/MERGED).
            # Emit TERSE_QUERY_ERR and downgrade to an empty QueryNode
            # so downstream code paths (api.query, cli._expand_top_
            # level_pure_queries) can't AttributeError-crash when they
            # try to inspect ``.directives`` on a shape that never
            # belonged in this position. Slice ``FIRST n``/``LAST n``
            # (v2.7 feature — integer argument on FIRST/LAST) IS legal
            # in pure queries and is exempted by
            # ``_is_slice_directive``.
            node, diagnostics = _guard_pure_query(node, diagnostics, cl)
            return node, diagnostics

    # No query line emerged (empty input); return an empty QueryNode so
    # callers can still introspect ``.path.segments`` uniformly.
    empty = QueryNode(
        span=SourceSpan(1, 1, 0),
        path=QueryPath(segments=[], is_root_query=True),
        directives=[],
    )
    return empty, list(parser.lexer.diagnostics)


def _is_slice_directive(d: MutationDirectiveNode) -> bool:
    """v2.7 feature: distinguish ``FIRST n``/``LAST n`` (slice, legal in
    pure queries) from bare ``FIRST``/``LAST`` (placement, decl-only).

    A slice directive is a MutationDirectiveNode with kind FIRST or
    LAST and an argument that parses to a positive integer. Any other
    shape falls through to placement.
    """
    if d.directive not in (
        MutationDirectiveKind.FIRST, MutationDirectiveKind.LAST,
    ):
        return False
    arg = d.argument
    if not isinstance(arg, str):
        return False
    s = arg.strip()
    if not s:
        return False
    try:
        n = int(s)
    except ValueError:
        return False
    return n >= 1


def _guard_pure_query(
    node: QueryNode | DeclCommandNode,
    diagnostics: list[Diagnostic],
    cl: ClassifiedLine,
) -> tuple[QueryNode, list[Diagnostic]]:
    """Reject decl-only directives in pure-query position (v2.7 Bug 3).

    Called at the ``parse_query_expression`` boundary — every caller of
    this function evaluates the returned node as a read-only query, so
    a DeclCommandNode carrying mutation directives is a category error.
    Rather than crashing downstream on ``.directives`` access (the
    pre-fix behavior, surfaced as TERSE_SYS_001), emit a clean
    TERSE_QUERY_ERR and hand back an empty QueryNode.

    Slice directives (``FIRST n`` / ``LAST n``, integer arg) are the
    ONE exception — they compose with pure queries by design.
    Attribute lists on a pure query line are similarly decl-only and
    are dropped with the same error.
    """
    if isinstance(node, QueryNode):
        return node, diagnostics
    forbidden = [
        d for d in node.mutation_directives
        if d.directive in _PURE_QUERY_FORBIDDEN_MUTATION_KINDS
        and not _is_slice_directive(d)
    ]
    if not forbidden and not node.attributes:
        # DeclCommandNode carrying ONLY slice + query directives is
        # exactly a pure-query with slicing. Promote back to QueryNode
        # shape so downstream code (api.query, cli emission) never
        # sees the decl-command discriminant on a slice-only query.
        preserved_slices = [
            d for d in node.mutation_directives if _is_slice_directive(d)
        ]
        promoted = QueryNode(
            span=node.span,
            path=node.path,
            directives=list(node.query_directives) + preserved_slices,
        )
        return promoted, diagnostics
    line_no = getattr(cl, "line_number", 1)
    for d in forbidden:
        diagnostics.append(Diagnostic(
            code="TERSE_QUERY_ERR", severity="error",
            message=(
                f"directive '{d.directive.value}' is not legal in a "
                "pure query — it belongs on a container/object "
                "declaration or a decl-command landing "
                "(`? Src [MOVED; BEFORE sum]`). Pure queries are "
                "read-only. The query unit is dropped."
            ),
            span=d.span or SourceSpan(line_no, 1, len(cl.content)),
        ))
    if node.attributes:
        diagnostics.append(Diagnostic(
            code="TERSE_QUERY_ERR", severity="error",
            message=(
                "attribute list on a pure query line is a decl-command "
                "shape; write the query without attributes, or turn it "
                "into a decl-command by placing it inside a container "
                "declaration. The query unit is dropped."
            ),
            span=node.span or SourceSpan(line_no, 1, len(cl.content)),
        ))
    empty = QueryNode(
        span=node.span,
        path=QueryPath(segments=[], is_root_query=True),
        directives=[],
    )
    return empty, diagnostics


def _strip_directive_quotes(s: str) -> str:
    """Strip one balanced pair of double quotes from a directive argument.

    Mirrors ``_inplace._strip_quotes`` so container-line APPEND argument
    handling is consistent with the query-in-place directive path.
    Leaves unquoted arguments untouched.
    """
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


# Mapping from token types to directive kinds
_QUERY_DIRECTIVE_MAP: dict[TokenType, QueryDirectiveKind] = {
    TokenType.DIR_WHERE: QueryDirectiveKind.WHERE,
    TokenType.DIR_REFERENCES: QueryDirectiveKind.REFERENCES,
    TokenType.DIR_CONTAINERS: QueryDirectiveKind.CONTAINERS,
    TokenType.DIR_WHEN: QueryDirectiveKind.WHEN,
    TokenType.DIR_FUZZY: QueryDirectiveKind.FUZZY,
    TokenType.DIR_LINQ: QueryDirectiveKind.LINQ,
}

_MUTATION_DIRECTIVE_MAP: dict[TokenType, MutationDirectiveKind] = {
    TokenType.DIR_MOVED: MutationDirectiveKind.MOVED,
    TokenType.DIR_NEW: MutationDirectiveKind.NEW,
    TokenType.DIR_AS: MutationDirectiveKind.AS,
    TokenType.DIR_REMOVED: MutationDirectiveKind.REMOVED,
    TokenType.DIR_APPEND: MutationDirectiveKind.APPEND,
    TokenType.DIR_FILL: MutationDirectiveKind.FILL,
    TokenType.DIR_MERGED: MutationDirectiveKind.MERGED,
}

# v2.1.3 §2d: ALL_OBJECTS / ALL_CONTAINERS / SOURCE are reserved for future
# work. Conforming parsers reject with TERSE023.
_RESERVED_MUTATION_DIRECTIVES: dict[TokenType, str] = {
    TokenType.DIR_ALL_OBJECTS: "ALL_OBJECTS",
    TokenType.DIR_ALL_CONTAINERS: "ALL_CONTAINERS",
    TokenType.DIR_SOURCE: "SOURCE",
}

# v2.5 directive tail (D1.2) — recognized keywords inside `[...]`.
# WHERE / WHEN / REFERENCES / CONTAINERS also belong here but are
# handled as query-directives on QueryNode; the tail parser accepts
# them and packs them into MutationDirectiveNode wrappers that the
# query-side code path later re-routes. Placement + WAS/REMOVED etc.
# route straight into container/object mutation directives.
_TAIL_KEYWORDS: dict[str, MutationDirectiveKind] = {
    "WAS": MutationDirectiveKind.WAS,
    "REMOVED": MutationDirectiveKind.REMOVED,
    "APPEND": MutationDirectiveKind.APPEND,
    "MOVED": MutationDirectiveKind.MOVED,
    "NEW": MutationDirectiveKind.NEW,
    "AS": MutationDirectiveKind.AS,
    "MERGED": MutationDirectiveKind.MERGED,
    "FILL": MutationDirectiveKind.FILL,
    "FIRST": MutationDirectiveKind.FIRST,
    "LAST": MutationDirectiveKind.LAST,
    "BEFORE": MutationDirectiveKind.BEFORE,
    "AFTER": MutationDirectiveKind.AFTER,
}

# v2.5 D1.3: TERSE023 narrows to inside-tail only. These reserved-for-
# future keywords remain rejected as tail keywords.
_RESERVED_TAIL_KEYWORDS: frozenset[str] = frozenset({
    "FUZZY", "LINQ", "AUTONUMBER", "MORE",
    "ALL_OBJECTS", "ALL_CONTAINERS", "SOURCE",
})

# v2.5 D3.2: WHERE / WHEN / REFERENCES / CONTAINERS move into the tail
# on query lines. The tail parser packages them as MutationDirectiveNodes
# (uniform interface); this table re-routes them onto QueryDirectiveNodes
# so the downstream evaluator sees them in its existing shape.
_MUT_KIND_TO_QUERY_KIND: dict[MutationDirectiveKind, QueryDirectiveKind] = {}


def _init_mut_to_query_kind() -> None:
    from .ast_nodes import MutationDirectiveKind as _M
    from .ast_nodes import QueryDirectiveKind as _Q
    # Only WHERE / WHEN / REFERENCES / CONTAINERS project across; the
    # remaining tail keywords stay in the mutation stream. WHERE / WHEN
    # aren't in _TAIL_KEYWORDS today (they'd land in the tail as
    # unknown-keyword TERSE040 otherwise). We add them so query tails
    # like `[WHERE Its.hp > 30]` parse.
    pass


# Extend the tail keyword table with the query-side additions so
# `[WHERE …]` / `[WHEN …]` / `[REFERENCES]` / `[CONTAINERS]` parse
# uniformly. We reuse the mutation-kind enum as the internal keying
# medium; the projection table above turns them into QueryDirectiveKind
# where the semantics live. Adding these here keeps a single mutable
# source of truth for "which CAPS keywords is the tail willing to see."
def _extend_tail_with_query_keywords() -> None:
    # Reuse existing MutationDirectiveKind values that overlap; for
    # query-only ones we introduce phantom entries by reusing DEPTH's
    # kind as a placeholder — instead, project them into the query
    # directives via a separate keyword table below.
    pass


# Query-only tail keywords: WHERE, WHEN, REFERENCES, CONTAINERS. These
# don't have a corresponding MutationDirectiveKind (they're
# QueryDirectiveKind), so the tail parser handles them via a separate
# path when it encounters them.
_QUERY_TAIL_KEYWORDS: dict[str, QueryDirectiveKind] = {
    "WHERE": QueryDirectiveKind.WHERE,
    "WHEN": QueryDirectiveKind.WHEN,
    "REFERENCES": QueryDirectiveKind.REFERENCES,
    "CONTAINERS": QueryDirectiveKind.CONTAINERS,
    "DEPTH": QueryDirectiveKind.DEPTH,
    # v2.6 D1: CONTAINS is a query-tail directive that also composes as
    # a filter on decl-command tails (before mutation directives apply).
    "CONTAINS": QueryDirectiveKind.CONTAINS,
}


# v2.7 Bug 2: union of every CAPS directive keyword the tail parser
# recognizes (accepted + query-side + reserved-for-future). Used to
# detect a bare trailing CAPS directive on a query PATH line —
# `? T.probe MOVED` — which per spec §Diagnostics TERSE036 must be
# rejected loudly rather than silently absorbed into the last name
# segment.
_QUERY_PATH_TRAILING_BARE_CAPS_TRIGGER: frozenset[str] = (
    frozenset(_TAIL_KEYWORDS.keys())
    | frozenset(_QUERY_TAIL_KEYWORDS.keys())
    | _RESERVED_TAIL_KEYWORDS
)


def _merge_declaration_attrs(existing, incoming) -> None:
    """v2.7 hotfix Item 2: shared attribute-merge policy for the
    parser-side container / object reopen paths.

    Decides among CLEAR / REPLACE / MODIFY-aggregate / silence-defers
    by inspecting the INCOMING declaration's shape:

    - ``incoming.attrs_dropped_by_diagnostic`` (TERSE042 emptied):
      silence-defers on attrs. Structural effects survive.
    - ``not incoming.has_attr_list_syntax`` (bare reopen — no ``(``):
      silence-defers on attrs. This is the interleaved-order
      round-trip case.
    - ``has_attr_list_syntax`` AND empty ``attributes`` (author wrote
      ``()``): CLEAR the standing attrs.
    - Otherwise the list has content. If EVERY non-raw incoming attr
      carries ``+``/``-`` (all-prefixed, MODIFY mode) OR the same
      source line's directive tail carries ``[MERGED]``: MODIFY-
      aggregate (extend the standing list; ``_load_attributes`` will
      then apply the deltas over the existing set at from-ast time).
    - Otherwise (non-empty, no prefixes, no MERGED): REPLACE — the
      standing list is dropped and the incoming list becomes the
      full attribute set. This is the spec's REPLACEMENT mode
      (§Mutations §1 REPLACEMENT Mode) and the Bulk-patch worked
      example (§Ordering Worked Examples §1).
    """
    if incoming.attrs_dropped_by_diagnostic:
        return
    if not incoming.has_attr_list_syntax:
        return
    if not incoming.attributes:
        existing.attributes = []
        return
    all_prefixed = all(
        getattr(a, "mutation", AttrMutation.MERGE) in (
            AttrMutation.ADD, AttrMutation.REMOVE,
        )
        for a in incoming.attributes
        if not isinstance(a, RawValueAttrNode)
    )
    has_merged_directive = any(
        getattr(d, "directive", None) is MutationDirectiveKind.MERGED
        for d in incoming.directives
    )
    if all_prefixed or has_merged_directive:
        existing.attributes.extend(incoming.attributes)
        return
    # REPLACEMENT mode: incoming's unprefixed non-empty list replaces
    # the standing list wholesale.
    existing.attributes = list(incoming.attributes)


# v2.7 hotfix (drop-leak audit): any of these diagnostic codes emitted
# during a query-line parse marks the whole query unit dropped. The
# parse() QUERY branch then refuses to attach the AST node so
# `_expand_in_place_queries` never sees a degenerate (empty-path,
# mutation-carrying, malformed-tail) shape it might otherwise
# execute as a bare `?` whole-state expansion. Brief-enumerated
# codes + every code the tail parser can emit at unit-fatal severity.
_QUERY_UNIT_FATAL_CODES: frozenset[str] = frozenset({
    "TERSE023",   # reserved future directive in tail
    "TERSE034",   # multiple placement directives on one tail
    "TERSE035",   # placement combined with removal
    "TERSE036",   # bare CAPS trailing directive after query path
    "TERSE037",   # depth marker in query path (lexer sets cl.dropped; belt+braces)
    "TERSE038",   # DEPTH + MOVED
    "TERSE039",   # empty directive tail []
    "TERSE040",   # unknown directive keyword in tail
    "TERSE044",   # malformed CONTAINS argument
    "TERSE_QUERY_ERR",  # slice malformations, decl-only in pure-query, etc.
})
# TERSE012 (depth marker before ?) already demotes the line to BLANK
# in the lexer's classify_lines pass; parse() never sees it. TERSE015
# is defined but not emitted anywhere. TERSE022 (reserved `?Name`
# iterator segment) is intentionally survivable — the parser accepts
# the form as a VariableSegment so downstream tooling can inspect the
# reserved shape; making it unit-fatal would break long-standing
# tests. If the reserved iterator ever needs to become unit-fatal,
# add it here in a dedicated change.


def _query_line_has_unit_fatal_diagnostic(
    lexer_diags: list,
    pre_lexer_count: int,
    parser_diags: list,
    pre_parser_count: int,
) -> bool:
    """v2.7 hotfix helper: return True if any diagnostic emitted for
    the query line under parse (i.e. anything past ``pre_*_count``
    in either the lexer's or the parser's diagnostic list) carries a
    code in ``_QUERY_UNIT_FATAL_CODES``.

    The two-list interface keeps the parser layer honest about which
    layer emitted which diagnostic — lexer-emitted TERSE037 in
    ``_tokenize_query`` lives on ``self.lexer.diagnostics`` and
    ``cl.dropped`` is already set, but that's belt-and-suspenders;
    parser-emitted TERSE_QUERY_ERR from the tail parser lives on
    ``self.diagnostics`` and needs this scan to catch.
    """
    for d in lexer_diags[pre_lexer_count:]:
        if d.severity == "error" and d.code in _QUERY_UNIT_FATAL_CODES:
            return True
    for d in parser_diags[pre_parser_count:]:
        if d.severity == "error" and d.code in _QUERY_UNIT_FATAL_CODES:
            return True
    return False


# v2.7 Bug 3: mutation directives that are legal ONLY on a decl-command
# landing (or plain declaration line) — never on a pure query. The
# guard in ``_parse_query_line`` rejects them cleanly with
# TERSE_QUERY_ERR so a pure query line can never crash the engine on a
# decl-only directive (previous behavior: attribute-error crash in
# ``api.query`` when `.directives` was accessed on a DeclCommandNode).
#
# Placement (FIRST/LAST/BEFORE/AFTER) belongs to declarations and to
# decl-command landings; MOVED/NEW/FILL/AS/WAS/REMOVED/APPEND/MERGED
# either mutate state or reshape a landing, both of which require a
# declarative position. In pure-query position, a slice ``FIRST n`` /
# ``LAST n`` (v2.7) IS accepted; bare placement is not.
_PURE_QUERY_FORBIDDEN_MUTATION_KINDS: frozenset[MutationDirectiveKind] = (
    frozenset({
        MutationDirectiveKind.FIRST,
        MutationDirectiveKind.LAST,
        MutationDirectiveKind.BEFORE,
        MutationDirectiveKind.AFTER,
        MutationDirectiveKind.MOVED,
        MutationDirectiveKind.NEW,
        MutationDirectiveKind.FILL,
        MutationDirectiveKind.AS,
        MutationDirectiveKind.WAS,
        MutationDirectiveKind.REMOVED,
        MutationDirectiveKind.APPEND,
        MutationDirectiveKind.MERGED,
    })
)
