"""State-machine lexer for TERSE v2.1 (post iron-rule refactor).

The lexer is a **pure structural-delimiter state machine**. It does NOT
character-validate identifiers; it captures the bytes between structural
delimiters into typed tokens. A separate post-tokenization validation
pass (run by the parser) calls ``normalize_name()`` on identifier-position
tokens and emits TERSE021 / TERSE028 when they fail UAX #31.

Recovery is at the unit level (attribute / object / container) per the
lenient-mode escalation policy in ``spec/TERSE_Specification_2_1.md``
*Iron Rule and Lenient Escalation*. The lexer never advances past
unrecognized bytes — it captures them — and never deletes bytes from
inside a unit. When boundary detection breaks (unclosed paren at EOL,
unclosed quoted string at EOL), the entire containing unit is dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto

from .errors import Diagnostic, SourceSpan, TerseLexError
from .tokens import Token, TokenType, is_name_char


# ---------------------------------------------------------------------------
# Line types (classification result)
# ---------------------------------------------------------------------------

class LineType(Enum):
    CONTAINER = auto()
    OBJECT = auto()
    TEXT_SUGAR = auto()
    TRIPLE_QUOTE = auto()
    QUERY = auto()
    COMMENT = auto()
    BLANK = auto()


@dataclass
class ClassifiedLine:
    """A source line after classification and comment stripping."""

    line_number: int
    line_type: LineType
    content: str  # after comment stripping, trimmed
    comment: str | None = None  # comment text if any
    raw: str = ""
    # Iron-rule lenient drop: when the line tokenizer detects a unit
    # boundary failure (bad container header, bad object name, unclosed
    # paren at EOL, etc.), it sets ``dropped`` so the parser skips the
    # line entirely instead of emitting a partial node with mutated
    # bytes. ``drop_subtree_depth`` is set when a *container* line is
    # dropped — the parser then pops to that depth-1 and skips state
    # lines until the next valid container at depth ≤ that one's.
    dropped: bool = False
    drop_subtree_depth: int | None = None
    # v2.5 APPEND (post-block form): when a triple-quote close line
    # carries a trailing directive tail (e.g. ``""" [APPEND]``), this
    # field holds the raw tail text so the parser can attach the
    # directive to the emitted TextContentNode. ``None`` on ordinary
    # ``"""`` close lines.
    close_tail_raw: str | None = None


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

class Lexer:
    """Tokenizes TERSE source text into a stream of tokens."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.lines = source.splitlines()
        self.diagnostics: list[Diagnostic] = []

    # ------------------------------------------------------------------
    # Phase 1: line classification
    # ------------------------------------------------------------------

    def classify_lines(self) -> list[ClassifiedLine]:
        """Phase 1: classify each line and strip comments."""
        result: list[ClassifiedLine] = []
        in_triple_quote = False
        triple_quote_open_line = 0

        for i, raw_line in enumerate(self.lines):
            line_num = i + 1
            stripped = raw_line.rstrip()

            if in_triple_quote:
                lstripped = stripped.lstrip()
                if lstripped == '"""' or (
                    lstripped.startswith('"""')
                    and lstripped[3:4] in (' ', '\t')
                ):
                    # Post-block APPEND (v2.5): the close line may carry
                    # a trailing directive tail, e.g. ``""" [APPEND]``.
                    # Capture whatever follows the closing quotes so the
                    # parser can attach it to the emitted TextContentNode.
                    in_triple_quote = False
                    tail_raw = lstripped[3:].strip() or None
                    result.append(ClassifiedLine(
                        line_number=line_num,
                        line_type=LineType.TRIPLE_QUOTE,
                        content='"""',
                        close_tail_raw=tail_raw,
                        raw=raw_line,
                    ))
                else:
                    raw_content = raw_line.rstrip("\r\n")
                    processed = self._process_text_block_escapes(
                        raw_content, line_num,
                    )
                    result.append(ClassifiedLine(
                        line_number=line_num,
                        line_type=LineType.BLANK,  # text block content
                        content=processed,
                        raw=raw_line,
                    ))
                continue

            content, comment = self._strip_comment(stripped)
            content = content.rstrip()

            if not content:
                if comment:
                    result.append(ClassifiedLine(
                        line_number=line_num,
                        line_type=LineType.COMMENT,
                        content="",
                        comment=comment,
                        raw=raw_line,
                    ))
                else:
                    result.append(ClassifiedLine(
                        line_number=line_num,
                        line_type=LineType.BLANK,
                        content="",
                        raw=raw_line,
                    ))
                continue

            first = content.lstrip()

            # BOL dispatch (iron rule): `#`, `?`, `"` are structural
            # ONLY at first non-whitespace col. Mid-line they are plain
            # bytes captured into the surrounding token.
            if first.startswith('"""'):
                in_triple_quote = True
                triple_quote_open_line = line_num
                result.append(ClassifiedLine(
                    line_number=line_num,
                    line_type=LineType.TRIPLE_QUOTE,
                    content='"""',
                    comment=comment,
                    raw=raw_line,
                ))
            elif first.startswith('#'):
                stripped_after_hash = first.lstrip('#')
                if (stripped_after_hash != first
                        and stripped_after_hash.startswith((' ', '\t'))
                        and stripped_after_hash.lstrip().startswith('?')):
                    self.diagnostics.append(Diagnostic(
                        code="TERSE012", severity="error",
                        message=(
                            "'## ?' placement form removed in v2.1; drop the "
                            "leading depth marker — bare '?' is the only "
                            "query-in-place form"
                        ),
                        span=SourceSpan(line_num, 1, len(first)),
                    ))
                    result.append(ClassifiedLine(
                        line_number=line_num,
                        line_type=LineType.BLANK,
                        content="",
                        raw=raw_line,
                    ))
                    continue
                result.append(ClassifiedLine(
                    line_number=line_num,
                    line_type=LineType.CONTAINER,
                    content=first,
                    comment=comment,
                    raw=raw_line,
                ))
            elif first.startswith('?'):
                result.append(ClassifiedLine(
                    line_number=line_num,
                    line_type=LineType.QUERY,
                    content=first,
                    comment=comment,
                    raw=raw_line,
                ))
            elif first.startswith('"'):
                result.append(ClassifiedLine(
                    line_number=line_num,
                    line_type=LineType.TEXT_SUGAR,
                    content=first,
                    comment=comment,
                    raw=raw_line,
                ))
            elif first.startswith('@'):
                # Bare-reference object line at BOL. Leading whitespace
                # was already stripped above; record as OBJECT line so
                # ``_tokenize_object`` produces a NAME-less node with a
                # reference token sequence.
                result.append(ClassifiedLine(
                    line_number=line_num,
                    line_type=LineType.OBJECT,
                    content=first,
                    comment=comment,
                    raw=raw_line,
                ))
            else:
                result.append(ClassifiedLine(
                    line_number=line_num,
                    line_type=LineType.OBJECT,
                    content=first,
                    comment=comment,
                    raw=raw_line,
                ))

        if in_triple_quote:
            self.diagnostics.append(Diagnostic(
                code="TERSE027", severity="error",
                message=(
                    "unclosed triple-quote text block: opened on line "
                    f"{triple_quote_open_line}, no matching '\"\"\"' "
                    "before end of file"
                ),
                span=SourceSpan(triple_quote_open_line, 1, 3),
            ))

        return result

    def _process_text_block_escapes(
        self, line_content: str, line_num: int,
    ) -> str:
        r'''Process the sole triple-quote-block escape (v2.1.11 §9b).

        The 4-char sequence backslash + quote + quote + quote (written
        in ASCII as ``\"""``) collapses to the literal 3-char sequence
        of three quotes. Every other byte survives verbatim — including
        a stray backslash, a lone quote, the two-char ``\n``, and the
        two-char ``\\``. No diagnostics are emitted from this pass:
        there are no "unknown escapes" inside a block under v2.1.11,
        only literal bytes.
        '''
        del line_num  # diagnostics are no longer emitted here
        result: list[str] = []
        i = 0
        n = len(line_content)
        while i < n:
            if (
                line_content[i] == '\\'
                and i + 3 < n
                and line_content[i + 1] == '"'
                and line_content[i + 2] == '"'
                and line_content[i + 3] == '"'
            ):
                result.append('"""')
                i += 4
                continue
            result.append(line_content[i])
            i += 1
        return ''.join(result)

    # ------------------------------------------------------------------
    # Phase 2: paren / line-shape pre-validation (iron rule)
    # ------------------------------------------------------------------

    def _check_line_shapes(self, lines: list[ClassifiedLine]) -> None:
        """Iron-rule pre-pass: identify lines whose structural-delimiter
        boundaries cannot be cleanly detected at line scope, and mark
        them ``dropped``.

        The two boundary failures handled here are:

        1. EOL with paren depth > 0 — the closing ``)`` is missing, so
           the attribute boundary (``;`` or ``)``) cannot be detected
           past the line. Multi-line attribute continuation is removed
           in the v2.1.8 refactor. Drop the line; emit TERSE001.
        2. EOL inside a quoted string — the closing ``"`` is missing,
           so the string body cannot be delimited. Drop the line; emit
           TERSE002.

        For container lines, also computes the depth so the parser can
        skip the containing subtree on further failures.
        """
        for cl in lines:
            if cl.line_type not in (
                LineType.CONTAINER, LineType.OBJECT, LineType.QUERY,
            ):
                continue
            depth, in_string = self._scan_paren_state(cl.content, 0, False)
            if in_string:
                self.diagnostics.append(Diagnostic(
                    code="TERSE002", severity="error",
                    message=(
                        "unclosed quoted string at end of line (TERSE002); "
                        "strings must close on the line they open. The "
                        "entire line is dropped — open a new string on a "
                        "single line, or use a triple-quote text block"
                    ),
                    span=SourceSpan(cl.line_number, 1, len(cl.content)),
                ))
                cl.dropped = True
                if cl.line_type == LineType.CONTAINER:
                    cl.drop_subtree_depth = self._container_depth(cl.content)
                continue
            if depth > 0:
                self.diagnostics.append(Diagnostic(
                    code="TERSE001", severity="error",
                    message=(
                        "unbalanced parentheses: unclosed '(' at end of "
                        "line (TERSE001). Multi-line attribute continuation "
                        "is removed in v2.1.8 — close the '(' on the same "
                        "line. The entire line is dropped to avoid silently "
                        "absorbing the next line into this attribute list"
                    ),
                    span=SourceSpan(cl.line_number, 1, len(cl.content)),
                ))
                cl.dropped = True
                if cl.line_type == LineType.CONTAINER:
                    cl.drop_subtree_depth = self._container_depth(cl.content)

    def _container_depth(self, content: str) -> int:
        depth = 0
        for ch in content:
            if ch == '#':
                depth += 1
            else:
                break
        return depth

    def _scan_paren_state(
        self, text: str, depth: int, in_string: bool,
    ) -> tuple[int, bool]:
        """Compute net depth + in_string state after processing ``text``."""
        escape = False
        for ch in text:
            if escape:
                escape = False
                continue
            if ch == '\\' and in_string:
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
        return depth, in_string

    # Backwards-compatible name for tests still referencing the prior
    # multi-line-paren handler. Iron-rule refactor removes line joining;
    # this is now the boundary-failure detector.
    def _handle_multiline_parens(self, lines: list[ClassifiedLine]) -> None:
        self._check_line_shapes(lines)

    def _paren_depth(self, text: str) -> int:
        depth, _ = self._scan_paren_state(text, 0, False)
        return depth

    # ------------------------------------------------------------------
    # Comment stripping
    # ------------------------------------------------------------------

    def _strip_comment(self, line: str) -> tuple[str, str | None]:
        """Strip ``//`` comment from a line, respecting quoted strings."""
        in_string = False
        escape = False
        i = 0
        while i < len(line):
            ch = line[i]
            if escape:
                escape = False
                i += 1
                continue
            if ch == '\\' and in_string:
                escape = True
                i += 1
                continue
            if ch == '"':
                in_string = not in_string
                i += 1
                continue
            if (
                not in_string
                and ch == '/'
                and i + 1 < len(line)
                and line[i + 1] == '/'
            ):
                return line[:i], line[i + 2:].strip()
            i += 1
        return line, None

    # ------------------------------------------------------------------
    # Phase 3: token streams
    # ------------------------------------------------------------------

    def tokenize(self) -> list[Token]:
        classified = self.classify_lines()
        self._check_line_shapes(classified)
        return []

    def tokenize_lines(self) -> list[list[Token]]:
        classified = self.classify_lines()
        self._check_line_shapes(classified)
        result: list[list[Token]] = []
        text_block_lines: list[str] = []
        in_text_block = False
        text_block_start = 0

        for cl in classified:
            if cl.line_type == LineType.TRIPLE_QUOTE:
                if not in_text_block:
                    in_text_block = True
                    text_block_start = cl.line_number
                    text_block_lines = []
                else:
                    in_text_block = False
                    content = "\n".join(text_block_lines)
                    result.append([Token(
                        type=TokenType.TRIPLE_QUOTE,
                        value=content,
                        span=SourceSpan(
                            text_block_start, 1, len(content),
                        ),
                    )])
                continue

            if in_text_block:
                text_block_lines.append(cl.content)
                continue

            if cl.dropped:
                continue
            if cl.line_type == LineType.BLANK:
                continue
            if cl.line_type == LineType.COMMENT:
                result.append([Token(
                    type=TokenType.COMMENT,
                    value=cl.comment or "",
                    span=SourceSpan(
                        cl.line_number, 1, len(cl.comment or ""),
                    ),
                )])
                continue

            line_tokens = self._tokenize_line(cl)
            if line_tokens:
                result.append(line_tokens)

        return result

    def _tokenize_line(self, cl: ClassifiedLine) -> list[Token]:
        if cl.line_type == LineType.CONTAINER:
            return self._tokenize_container(cl)
        elif cl.line_type == LineType.OBJECT:
            return self._tokenize_object(cl)
        elif cl.line_type == LineType.QUERY:
            return self._tokenize_query(cl)
        elif cl.line_type == LineType.TEXT_SUGAR:
            return self._tokenize_text_sugar(cl)
        return []

    # ------------------------------------------------------------------
    # Container line tokenization
    # ------------------------------------------------------------------

    def _tokenize_container(self, cl: ClassifiedLine) -> list[Token]:
        """Tokenize ``# … Name(attrs)``.

        Iron-rule policy:
        - ``@`` in container-name position → TERSE029 + drop subtree.
        - Captured name validation is deferred to the parser's post-
          tokenization pass (it calls ``normalize_name`` on the NAME
          token's value and emits TERSE028 / drops subtree on failure).
        """
        tokens: list[Token] = []
        text = cl.content
        pos = 0
        ln = cl.line_number

        hash_count = 0
        while pos < len(text) and text[pos] == '#':
            hash_count += 1
            pos += 1
        tokens.append(Token(
            TokenType.HASH, '#' * hash_count, SourceSpan(ln, 1, hash_count),
        ))

        pos = self._skip_ws(text, pos)

        if pos < len(text) and text[pos] == '@':
            self.diagnostics.append(Diagnostic(
                code="TERSE029", severity="error",
                message=(
                    "reference '@' is not allowed in container name "
                    "position (TERSE029); references may appear only on "
                    "object lines or as attribute values. The entire "
                    "container line and its subtree are dropped — write "
                    "a normal container name like '# Notes' or move the "
                    "reference to an attribute value"
                ),
                span=SourceSpan(ln, pos + 1, 1),
            ))
            cl.dropped = True
            cl.drop_subtree_depth = hash_count
            return []

        tokens.extend(self._tokenize_name_and_rest(text, pos, ln, cl))
        return tokens

    # ------------------------------------------------------------------
    # Object line tokenization
    # ------------------------------------------------------------------

    def _tokenize_object(self, cl: ClassifiedLine) -> list[Token]:
        tokens: list[Token] = []
        text = cl.content
        pos = 0
        ln = cl.line_number

        if text.startswith('-'):
            tokens.append(Token(
                TokenType.NAME_REMOVE, '-', SourceSpan(ln, 1, 1),
            ))
            pos = 1

        tokens.extend(self._tokenize_name_and_rest(text, pos, ln, cl))
        return tokens

    def _tokenize_name_and_rest(
        self, text: str, pos: int, ln: int, cl: ClassifiedLine,
    ) -> list[Token]:
        """Tokenize ``Name[.Name]* [(attrs)] [@ref] [[...]]``.

        Captures the NAME run as plain bytes between structural
        delimiters (``(``, ``@``, ``[``, ``.``, EOL). The post-
        tokenization validator on the parser side calls ``normalize_name``
        and decides whether the captured bytes survive as an identifier.

        v2.5: former directive keywords (WAS/REMOVED/APPEND/…) are NOT
        reserved in name position. A trailing ``[...]`` block on the line
        is captured as a single ``DIRECTIVE_TAIL`` token (quote- and
        bracket-nesting-aware inner scan) and the parser splits it into
        segments. Legacy paren-arg forms like ``WAS(Old)`` after a name
        are caught and reported as TERSE036.
        """
        tokens: list[Token] = []
        pos = self._skip_ws(text, pos)

        while pos < len(text):
            name_start = pos
            raw = self._read_name(text, pos)
            if not raw or not raw.strip():
                break
            pos += len(raw)
            display = self._collapse_ws(raw.rstrip())

            legacy_tokens, pos = self._detect_legacy_paren_directives(
                display, text, pos, ln, name_start, cl,
            )
            if cl.dropped:
                return []

            if display:
                tokens.append(Token(
                    TokenType.NAME, display,
                    SourceSpan(ln, name_start + 1, len(display)),
                ))

            tokens.extend(legacy_tokens)

            if pos < len(text) and text[pos] == '.':
                tokens.append(Token(
                    TokenType.DOT, '.', SourceSpan(ln, pos + 1, 1),
                ))
                pos += 1
                continue
            break

        pos = self._skip_ws(text, pos)

        if pos < len(text) and text[pos] == '(':
            attr_tokens, pos = self._tokenize_attr_list(text, pos, ln)
            tokens.extend(attr_tokens)

        pos = self._skip_ws(text, pos)

        if pos < len(text) and text[pos] == '@':
            ref_tokens, pos = self._tokenize_reference(text, pos, ln)
            tokens.extend(ref_tokens)

        pos = self._skip_ws(text, pos)

        # v2.5 directive tail `[...]`. Must sit at the absolute end of
        # the line (after name / attrs / reference). One tail per line.
        if pos < len(text) and text[pos] == '[':
            tail_tokens, pos, drop = self._tokenize_directive_tail(
                text, pos, ln, cl,
            )
            if drop:
                return []
            tokens.extend(tail_tokens)

        # Iron rule: trailing junk after the structurally complete line
        # cannot be silently dropped. If anything non-whitespace remains,
        # emit TERSE003 and mark the line dropped (parser then drops the
        # whole node so partial mutations don't leak through).
        pos = self._skip_ws(text, pos)
        if pos < len(text):
            trailing = text[pos:].rstrip()
            if trailing:
                # Belt-and-suspenders: legacy bare-directive after an
                # attribute list (`)REMOVED`, `)APPEND "x"`) reports the
                # tail-migration hint alongside TERSE003 per D1.3.
                hint = ""
                if trailing.startswith(('REMOVED', 'APPEND', 'WAS', 'AS',
                                        'FIRST', 'LAST', 'BEFORE', 'AFTER')):
                    hint = (
                        " — directives now use the '[...]' tail; write "
                        "'[REMOVED]' / '[APPEND \"...\"]' / '[WAS X]' after "
                        "the attribute list"
                    )
                self.diagnostics.append(Diagnostic(
                    code="TERSE003", severity="error",
                    message=(
                        "invalid trailing content after structurally complete "
                        f"line (TERSE003): {trailing!r}. The entire line is "
                        "dropped to preserve byte fidelity — extra ')' or "
                        f"stray '@' bytes cannot be silently discarded{hint}"
                    ),
                    span=SourceSpan(ln, pos + 1, len(trailing)),
                ))
                cl.dropped = True
                if cl.line_type == LineType.CONTAINER:
                    cl.drop_subtree_depth = self._container_depth(text)

        return tokens

    def _detect_legacy_paren_directives(
        self, name: str, text: str, pos: int, ln: int,
        name_start: int, cl: ClassifiedLine,
    ) -> tuple[list[Token], int]:
        """Detect v2.1-era paren-arg directive forms after a name.

        ``# Foo WAS(Old)`` / ``## X AS(Y)`` / ``## Z APPEND "text"`` are
        hard-errors under v2.5 (TERSE036). The tail form is
        ``# Foo [WAS Old]``. Detection scope:

        - If the name ends with a whitespace-preceded final token that
          equals a legacy directive keyword AND the next non-whitespace
          byte in the source is ``(``, emit TERSE036 and drop the line.
        - Bare trailing ``REMOVED`` (``## Foo REMOVED``) becomes a name
          under un-reservation; if the caller intended the directive
          they must write ``## Foo [REMOVED]``. To catch pre-2.5 files
          that meant the directive we still emit TERSE036 when the last
          token of the captured name equals ``REMOVED`` / ``APPEND`` and
          the surrounding shape suggests intent (see _looks_like_legacy_
          bare_directive).
        - Bare ``APPEND "text"`` after a name: same TERSE036 as above.
        """
        directive_tokens: list[Token] = []

        # First: check whitespace + legacy keyword + `(` shape ahead.
        ws_end = self._skip_ws(text, pos)
        if ws_end > pos:
            word_end = ws_end
            while word_end < len(text) and (
                text[word_end].isalpha() or text[word_end] == '_'
            ):
                word_end += 1
            word = text[ws_end:word_end]
            if word in _LEGACY_PAREN_DIRECTIVES:
                after_word = self._skip_ws(text, word_end)
                if after_word < len(text) and text[after_word] == '(':
                    self._emit_terse036_paren(
                        ln, ws_end, word, cl,
                    )
                    return [], pos
            if word == "APPEND":
                after_word = self._skip_ws(text, word_end)
                if after_word < len(text) and text[after_word] == '"':
                    self._emit_terse036_bare_append(ln, ws_end, cl)
                    return [], pos

        # Second: patterns where the legacy trailing keyword got glued
        # into the captured name run (`# Foo WAS(...)` collapses to the
        # name `Foo WAS(` etc.).
        for legacy_kw in _LEGACY_PAREN_DIRECTIVES:
            suffix = " " + legacy_kw
            if name.endswith(suffix):
                pos2 = self._skip_ws(text, pos)
                if pos2 < len(text) and text[pos2] == '(':
                    self._emit_terse036_paren(
                        ln, name_start + len(name) - len(legacy_kw),
                        legacy_kw, cl,
                    )
                    return [], pos

        return directive_tokens, pos

    def _emit_terse036_paren(
        self, ln: int, col: int, keyword: str, cl: ClassifiedLine,
    ) -> None:
        self.diagnostics.append(Diagnostic(
            code="TERSE036", severity="error",
            message=(
                f"legacy paren-arg directive '{keyword}(...)' is retired "
                "in v2.5 (TERSE036); directives now sit in a `[...]` tail "
                f"at the end of the line. Rewrite as '[{keyword} ...]'. "
                "The entire line is dropped"
            ),
            span=SourceSpan(ln, col + 1, len(keyword)),
        ))
        cl.dropped = True
        if cl.line_type == LineType.CONTAINER:
            cl.drop_subtree_depth = self._container_depth(cl.content)

    def _emit_terse036_bare_append(
        self, ln: int, col: int, cl: ClassifiedLine,
    ) -> None:
        self.diagnostics.append(Diagnostic(
            code="TERSE036", severity="error",
            message=(
                "bare 'APPEND \"...\"' after a container name is retired "
                "in v2.5 (TERSE036); wrap it in the directive tail: "
                "'[APPEND \"...\"]'. The entire line is dropped"
            ),
            span=SourceSpan(ln, col + 1, 6),
        ))
        cl.dropped = True
        if cl.line_type == LineType.CONTAINER:
            cl.drop_subtree_depth = self._container_depth(cl.content)

    # ------------------------------------------------------------------
    # v2.5 directive tail `[...]`
    # ------------------------------------------------------------------

    def _tokenize_directive_tail(
        self, text: str, pos: int, ln: int, cl: ClassifiedLine,
    ) -> tuple[list[Token], int, bool]:
        """Extract a directive tail `[...]` starting at ``text[pos]``.

        The scan is quote-aware and bracket-nesting-aware: quoted
        strings pass through verbatim (``";"`` and ``"]"`` inside a
        string are captured bytes), and inner ``[...]`` pairs (e.g.
        ``Its["max hp"]``) are balanced.

        Returns ``(tokens, new_pos, dropped)``. On a boundary failure
        (unclosed `[` at EOL) emits TERSE001 and drops the line.
        """
        assert pos < len(text) and text[pos] == '['
        tail_start_col = pos + 1
        start = pos + 1
        depth = 1
        in_string = False
        escape = False
        scan = start
        while scan < len(text):
            ch = text[scan]
            if escape:
                escape = False
                scan += 1
                continue
            if in_string:
                if ch == '\\':
                    escape = True
                    scan += 1
                    continue
                if ch == '"':
                    in_string = False
                    scan += 1
                    continue
                scan += 1
                continue
            if ch == '"':
                in_string = True
                scan += 1
                continue
            if ch == '[':
                depth += 1
                scan += 1
                continue
            if ch == ']':
                depth -= 1
                if depth == 0:
                    break
                scan += 1
                continue
            scan += 1

        if depth != 0:
            # Unclosed tail — treat as an unclosed-bracket failure.
            self.diagnostics.append(Diagnostic(
                code="TERSE001", severity="error",
                message=(
                    "unclosed directive tail: `[` at end of line has no "
                    "matching `]` (TERSE001). The entire line is dropped"
                ),
                span=SourceSpan(ln, tail_start_col, 1),
            ))
            cl.dropped = True
            if cl.line_type == LineType.CONTAINER:
                cl.drop_subtree_depth = self._container_depth(cl.content)
            return [], scan, True

        raw = text[start:scan]
        tokens = [Token(
            TokenType.DIRECTIVE_TAIL, raw,
            SourceSpan(ln, tail_start_col, len(raw)),
        )]
        return tokens, scan + 1, False

    def _read_name(self, text: str, pos: int) -> str:
        """Capture name bytes until a structural delimiter.

        v2.5 name-capture policy: capture every byte between the
        structural delimiters ``(``, ``@``, ``[``, ``.`` and EOL.
        Un-reservation (D1.3): former directive keywords (WAS, MOVED,
        REMOVED, APPEND, …) are NO LONGER reserved in name position.
        ``# State Example TEST(...)`` is a container named
        ``State Example TEST`` — the parser's TERSE028 pass rejects
        forbidden identifier bytes (`;` `.` `@` `#` etc.) but permits
        legacy-directive spellings.

        Exception (legacy-migration hint): break at whitespace + a
        legacy paren-arg keyword (`WAS`/`AS`/`WHERE`/`WHEN`) directly
        followed by `(`, or `APPEND` directly followed by `"`, so the
        caller's TERSE036 detector can fire with the migration wording
        rather than a bare TERSE028 for a stray `(` or `"` in the
        captured name run. This makes `# Foo APPEND "x"` a TERSE036,
        not a TERSE028.
        """
        start = pos
        while pos < len(text):
            ch = text[pos]
            if ch in ('(', '@', '.', '['):
                break
            if ch in (' ', '\t'):
                ws_run = pos
                while ws_run < len(text) and text[ws_run] in (' ', '\t'):
                    ws_run += 1
                word_start = ws_run
                word_end = word_start
                while word_end < len(text) and (
                    text[word_end].isalpha() or text[word_end] == '_'
                ):
                    word_end += 1
                if word_end > word_start:
                    word = text[word_start:word_end]
                    if word in _LEGACY_PAREN_DIRECTIVES:
                        after = self._skip_ws(text, word_end)
                        if after < len(text) and text[after] == '(':
                            break
                    elif word == "APPEND":
                        after = self._skip_ws(text, word_end)
                        if after < len(text) and text[after] == '"':
                            break
            pos += 1
        return text[start:pos]

    @staticmethod
    def _collapse_ws(s: str) -> str:
        out: list[str] = []
        prev_ws = False
        for ch in s:
            if ch in (' ', '\t'):
                if not prev_ws:
                    out.append(' ')
                prev_ws = True
            else:
                out.append(ch)
                prev_ws = False
        return ''.join(out)

    # ------------------------------------------------------------------
    # Attribute list tokenization
    # ------------------------------------------------------------------

    def _tokenize_attr_list(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        """Tokenize ``(attr1; attr2; …)``.

        Iron-rule policy: each attribute slot is captured between
        structural delimiters (``;``, balanced ``)``). Within an
        attribute, ``@`` opens a reference value (legal). A bare ``@``
        before ``: `` is illegal (TERSE029, the ``@`` is in attribute-
        identifier position). Parens nested inside an attribute carry
        as bytes (string body or balanced sub-paren).
        """
        tokens: list[Token] = []
        tokens.append(Token(
            TokenType.LPAREN, '(', SourceSpan(ln, pos + 1, 1),
        ))
        pos += 1

        skip = self._skip_ws(text, pos)
        if skip < len(text) and text[skip] == ')':
            tokens.append(Token(
                TokenType.RPAREN, ')', SourceSpan(ln, skip + 1, 1),
            ))
            return tokens, skip + 1

        while pos < len(text) and text[pos] != ')':
            pos = self._skip_ws(text, pos)
            if pos >= len(text) or text[pos] == ')':
                break

            if text[pos] == '-':
                next_pos = pos + 1
                if next_pos < len(text) and text[next_pos] == '[':
                    tokens.append(Token(
                        TokenType.ATTR_REMOVE, '-',
                        SourceSpan(ln, pos + 1, 1),
                    ))
                    pos = next_pos
                    bracket_tokens, pos = self._tokenize_bracketed(
                        text, pos, ln,
                    )
                    tokens.extend(bracket_tokens)
                else:
                    tokens.append(Token(
                        TokenType.ATTR_REMOVE, '-',
                        SourceSpan(ln, pos + 1, 1),
                    ))
                    pos += 1
            elif text[pos] == '+':
                self.diagnostics.append(Diagnostic(
                    code="TERSE005", severity="warning",
                    message="Deprecated '+' prefix on attribute",
                    span=SourceSpan(ln, pos + 1, 1),
                ))
                next_pos = pos + 1
                if next_pos < len(text) and text[next_pos] == '[':
                    tokens.append(Token(
                        TokenType.ATTR_ADD, '+',
                        SourceSpan(ln, pos + 1, 1),
                    ))
                    pos = next_pos
                    bracket_tokens, pos = self._tokenize_bracketed(
                        text, pos, ln,
                    )
                    tokens.extend(bracket_tokens)
                else:
                    tokens.append(Token(
                        TokenType.ATTR_ADD, '+',
                        SourceSpan(ln, pos + 1, 1),
                    ))
                    pos += 1
            elif text[pos] == '[':
                bracket_tokens, pos = self._tokenize_bracketed(
                    text, pos, ln,
                )
                tokens.extend(bracket_tokens)

            if pos >= len(text) or text[pos] in (';', ')'):
                pass
            else:
                attr_tokens, pos = self._tokenize_attr_content(
                    text, pos, ln,
                )
                tokens.extend(attr_tokens)

            pos = self._skip_ws(text, pos)
            if pos < len(text) and text[pos] == ';':
                tokens.append(Token(
                    TokenType.SEMICOLON, ';', SourceSpan(ln, pos + 1, 1),
                ))
                pos += 1
            # Iron-rule v2.1.8: comma-as-separator legacy is REMOVED.
            # ',' is now plain attribute-text — captured into the
            # surrounding NAME token by ``_tokenize_attr_content``.

        if pos < len(text) and text[pos] == ')':
            tokens.append(Token(
                TokenType.RPAREN, ')', SourceSpan(ln, pos + 1, 1),
            ))
            pos += 1

        return tokens, pos

    def _tokenize_bracketed(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        """Tokenize ``[multi word name]``."""
        tokens: list[Token] = []
        tokens.append(Token(
            TokenType.LBRACKET, '[', SourceSpan(ln, pos + 1, 1),
        ))
        pos += 1
        start = pos
        while pos < len(text) and text[pos] != ']':
            pos += 1
        name = text[start:pos]
        tokens.append(Token(
            TokenType.NAME, name, SourceSpan(ln, start + 1, len(name)),
        ))
        if pos < len(text) and text[pos] == ']':
            tokens.append(Token(
                TokenType.RBRACKET, ']', SourceSpan(ln, pos + 1, 1),
            ))
            pos += 1
        return tokens, pos

    def _tokenize_attr_content(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        """Tokenize one attribute slot.

        v2.1.8 attribute-text policy:
        - ``: `` (colon followed by space, outside a quoted string) is
          the discriminator between an identifier-attr key and its
          typed value. A bare ``:`` is plain text.
        - ``@`` inside an attribute is plain text (it survives verbatim
          into the flag display name or value text). Round-trip
          preserves the byte. The only ``@`` rule the lexer enforces is
          TERSE029: ``@`` may not appear as an identifier-attr KEY
          (i.e., on the LEFT of ``: ``).
        - ``"`` is restricted to attribute-start (after ``(`` / ``;`` /
          ``: `` with optional whitespace) or as the matching close
          (TERSE030 elsewhere).
        - ``;`` and ``)`` end the slot. ``,`` is plain text (legacy
          separator removed in v2.1.8).
        """
        # AT_START quoted string raw value
        if pos < len(text) and text[pos] == '"':
            str_tokens, pos = self._tokenize_quoted_string(text, pos, ln)
            pos = self._validate_after_string_close(text, pos, ln)
            return str_tokens, pos

        # Look ahead: is there a `': '` discriminator before the next
        # `';'` / `')'`? If yes, the slot is an identifier-attr; the
        # text left of `: ` is the key and must not start with `@`
        # (TERSE029). If the attribute is a bare `@Ref` flag, no
        # `: ` is found and the byte sequence is just attribute text.
        scan = pos
        depth = 0
        colon_space_pos = -1
        while scan < len(text):
            ch = text[scan]
            if ch == '"':
                scan += 1
                while scan < len(text):
                    if text[scan] == '\\' and scan + 1 < len(text):
                        scan += 2
                        continue
                    if text[scan] == '"':
                        scan += 1
                        break
                    scan += 1
                continue
            if ch == '(':
                depth += 1
                scan += 1
                continue
            if ch == ')':
                if depth == 0:
                    break
                depth -= 1
                scan += 1
                continue
            if ch == ';' and depth == 0:
                break
            if (
                ch == ':'
                and depth == 0
                and scan + 1 < len(text)
                and text[scan + 1] == ' '
            ):
                colon_space_pos = scan
                break
            scan += 1

        if colon_space_pos >= 0:
            # Identifier-attr form. Validate the KEY: TERSE029 if it
            # starts with `@`. The key is captured byte-for-byte; the
            # parser's name-validator runs TERSE028 / TERSE021 on it.
            key_text = text[pos:colon_space_pos]
            stripped = key_text.lstrip()
            if stripped.startswith('@'):
                self.diagnostics.append(Diagnostic(
                    code="TERSE029", severity="error",
                    message=(
                        "reference '@' is not allowed as an attribute "
                        "identifier (TERSE029); references may appear "
                        "only on object lines or as attribute values. "
                        "The entire attribute slot is dropped"
                    ),
                    span=SourceSpan(
                        ln,
                        pos + 1 + (len(key_text) - len(stripped)),
                        1,
                    ),
                ))
                return [], self._skip_to_attr_boundary(text, pos)

        return self._tokenize_attr_slot(text, pos, ln)

    def _skip_to_attr_boundary(self, text: str, pos: int) -> int:
        depth = 0
        in_string = False
        escape = False
        while pos < len(text):
            ch = text[pos]
            if escape:
                escape = False
                pos += 1
                continue
            if in_string:
                if ch == '\\':
                    escape = True
                    pos += 1
                    continue
                if ch == '"':
                    in_string = False
                pos += 1
                continue
            if ch == '"':
                in_string = True
                pos += 1
                continue
            if ch == '(':
                depth += 1
                pos += 1
                continue
            if ch == ')':
                if depth == 0:
                    return pos
                depth -= 1
                pos += 1
                continue
            if ch == ';' and depth == 0:
                return pos
            pos += 1
        return pos

    def _tokenize_attr_slot(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        """Tokenize an attribute slot.

        Captures bytes until the slot boundary (``;`` or ``)``). Inside
        the slot, ``: `` discriminates identifier-attr from flag/raw-
        value. ``@`` is plain attribute-text byte and survives into the
        flag display name (or value text) verbatim; round-trip preserves
        it. Mid-slot ``"`` emits TERSE030.
        """
        tokens: list[Token] = []
        content_start = pos

        while pos < len(text) and text[pos] not in (';', ')'):
            ch = text[pos]
            if ch == '"':
                self._emit_terse030_mid_attr(ln, pos)
                pos = self._skip_terse030_recovery(text, pos)
                continue
            if (
                ch == ':'
                and pos + 1 < len(text)
                and text[pos + 1] == ' '
            ):
                attr_name = self._collapse_ws(
                    text[content_start:pos].rstrip()
                )
                tokens.append(Token(
                    TokenType.NAME, attr_name,
                    SourceSpan(ln, content_start + 1, len(attr_name)),
                ))
                tokens.append(Token(
                    TokenType.COLON, ':',
                    SourceSpan(ln, pos + 1, 1),
                ))
                value_start = self._skip_ws(text, pos + 2)
                if (
                    value_start < len(text)
                    and text[value_start] == '"'
                ):
                    str_tokens, after = self._tokenize_quoted_string(
                        text, value_start, ln,
                    )
                    tokens.extend(str_tokens)
                    after = self._validate_after_string_close(
                        text, after, ln,
                    )
                    return tokens, after
                val_tokens, after = self._tokenize_plain_value(
                    text, value_start, ln,
                )
                tokens.extend(val_tokens)
                return tokens, after
            pos += 1

        raw_content = self._collapse_ws(
            text[content_start:pos].rstrip()
        )
        if raw_content:
            tokens.append(Token(
                TokenType.NAME, raw_content,
                SourceSpan(ln, content_start + 1, len(raw_content)),
            ))
        return tokens, pos

    def _tokenize_plain_value(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        """Tokenize a plain (unquoted) identifier-attr value.

        ``"`` mid-value is TERSE030. Everything else (including ``@``,
        ``,``, ``#``, ``$``) is captured byte-for-byte into the value
        text; the typed-value parser tries int/float/datetime/bool and
        falls back to a string.
        """
        tokens: list[Token] = []
        content_start = pos

        while pos < len(text) and text[pos] not in (';', ')'):
            ch = text[pos]
            if ch == '"':
                self._emit_terse030_mid_attr(ln, pos)
                pos = self._skip_terse030_recovery(text, pos)
                continue
            pos += 1

        value_text = self._collapse_ws(text[content_start:pos].strip())
        if value_text:
            val_tokens = self._tokenize_value(
                value_text, ln, content_start + 1,
            )
            tokens.extend(val_tokens)
        return tokens, pos

    def _validate_after_string_close(
        self, text: str, pos: int, ln: int,
    ) -> int:
        scan = self._skip_ws(text, pos)
        if scan >= len(text) or text[scan] in (';', ')'):
            return scan
        bad_start = scan
        while scan < len(text) and text[scan] not in (';', ')'):
            scan += 1
        bad_run = text[bad_start:scan]
        self.diagnostics.append(Diagnostic(
            code="TERSE030", severity="error",
            message=(
                "unexpected text after closing '\"' (TERSE030); a quoted "
                "string must be followed by ';', ')', or end of "
                f"line — got {bad_run!r}"
            ),
            span=SourceSpan(ln, bad_start + 1, len(bad_run) or 1),
        ))
        return scan

    def _emit_terse030_mid_attr(self, ln: int, pos: int) -> None:
        self.diagnostics.append(Diagnostic(
            code="TERSE030", severity="error",
            message=(
                "unescaped '\"' in disallowed position (TERSE030); a "
                "quote may appear only at attribute-start (after '(', "
                "';', or ': ') or as the matching close of such a "
                "string. Inside a string, use '\\\"' for a literal quote"
            ),
            span=SourceSpan(ln, pos + 1, 1),
        ))

    def _skip_terse030_recovery(self, text: str, pos: int) -> int:
        pos += 1
        escape = False
        while pos < len(text):
            ch = text[pos]
            if escape:
                escape = False
                pos += 1
                continue
            if ch == '\\':
                escape = True
                pos += 1
                continue
            if ch == '"':
                pos += 1
                break
            if ch in (';', ')'):
                break
            pos += 1
        return pos

    def _tokenize_value(
        self, text: str, ln: int, col_offset: int,
    ) -> list[Token]:
        text = text.strip()
        if not text:
            return []
        col = col_offset
        if text == 'true':
            return [Token(
                TokenType.VAL_BOOL, 'true', SourceSpan(ln, col, 4),
            )]
        if text == 'false':
            return [Token(
                TokenType.VAL_BOOL, 'false', SourceSpan(ln, col, 5),
            )]
        if text.startswith('"'):
            return [Token(
                TokenType.VAL_STRING, text, SourceSpan(ln, col, len(text)),
            )]
        if self._is_int(text):
            return [Token(
                TokenType.VAL_INT, text, SourceSpan(ln, col, len(text)),
            )]
        if self._is_float(text):
            return [Token(
                TokenType.VAL_FLOAT, text, SourceSpan(ln, col, len(text)),
            )]
        if self._is_datetime(text):
            return [Token(
                TokenType.VAL_DATETIME, text,
                SourceSpan(ln, col, len(text)),
            )]
        return [Token(
            TokenType.VAL_STRING, text, SourceSpan(ln, col, len(text)),
        )]

    def _is_int(self, text: str) -> bool:
        s = text
        if s and s[0] in ('+', '-'):
            s = s[1:]
        return s.isdigit() and len(s) > 0

    def _is_float(self, text: str) -> bool:
        s = text
        if s and s[0] in ('+', '-'):
            s = s[1:]
        parts = s.split('.')
        return (
            len(parts) == 2
            and parts[0].isdigit()
            and parts[1].isdigit()
        )

    def _is_datetime(self, text: str) -> bool:
        """Cheap shape check for date/datetime tokens.

        Accepts the legacy loose ``MM/DD/YYYY`` and the v2.6 D6 ISO
        forms: ``YYYY-MM-DD``, ``YYYY-MM-DDTHH:MM``,
        ``YYYY-MM-DDTHH:MM:SS``. ISO is strict zero-pad; a trailing
        timezone suffix demotes to string (does not match here).
        """
        # Loose MM/DD/YYYY (fast path, no `-` or `T`).
        if '/' in text and '-' not in text and 'T' not in text:
            parts = text.split('/')
            if len(parts) != 3:
                return False
            return (
                len(parts[0]) == 2 and parts[0].isdigit()
                and len(parts[1]) == 2 and parts[1].isdigit()
                and len(parts[2]) == 4 and parts[2].isdigit()
            )
        # ISO forms — delegate to the shared shape check so lexer,
        # parser, and semantic converter agree.
        from .semantic import looks_like_date_literal
        return looks_like_date_literal(text)

    def _tokenize_quoted_string(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        start = pos
        pos += 1
        escape = False
        closed = False
        while pos < len(text):
            if escape:
                escape = False
                pos += 1
                continue
            if text[pos] == '\\':
                escape = True
                pos += 1
                continue
            if text[pos] == '"':
                pos += 1
                closed = True
                break
            pos += 1
        if not closed:
            self.diagnostics.append(Diagnostic(
                code="TERSE002", severity="error",
                message=(
                    "unclosed quoted string (TERSE002); a string opened "
                    "with '\"' must close on the same line — strings "
                    "may not span line breaks"
                ),
                span=SourceSpan(ln, start + 1, max(1, pos - start)),
            ))
        value = text[start:pos]
        return [Token(
            TokenType.VAL_STRING, value,
            SourceSpan(ln, start + 1, len(value)),
        )], pos

    # ------------------------------------------------------------------
    # Reference path tokenization
    # ------------------------------------------------------------------

    def _tokenize_reference(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        """Tokenize ``@Path.Segment.Name``.

        Iron-rule policy: capture path identifier bytes between dots
        until a non-name-char delimiter. The raw bytes survive into the
        NAME tokens; validation (UAX #31) runs after on each segment.
        """
        tokens: list[Token] = []
        tokens.append(Token(
            TokenType.AT, '@', SourceSpan(ln, pos + 1, 1),
        ))
        pos += 1

        first_segment = True
        while pos < len(text):
            seg_start = pos
            while pos < len(text) and is_name_char(text[pos]):
                pos += 1
            seg = text[seg_start:pos].rstrip()
            if seg:
                tokens.append(Token(
                    TokenType.NAME, seg,
                    SourceSpan(ln, seg_start + 1, len(seg)),
                ))
            elif first_segment:
                # `@` followed immediately by something that isn't a
                # name char — bare `@` with no segment. Capture as
                # zero-length NAME; validator will TERSE021 it.
                tokens.append(Token(
                    TokenType.NAME, "",
                    SourceSpan(ln, seg_start + 1, 0),
                ))
            first_segment = False
            if pos < len(text) and text[pos] == '.':
                tokens.append(Token(
                    TokenType.DOT, '.', SourceSpan(ln, pos + 1, 1),
                ))
                pos += 1
            else:
                break

        return tokens, pos

    # ------------------------------------------------------------------
    # Query line tokenization
    # ------------------------------------------------------------------

    def _tokenize_query(self, cl: ClassifiedLine) -> list[Token]:
        """Tokenize a query line.

        Iron-rule policy: a query line is an indivisible unit. Any byte
        that fails to fit a recognized query token shape drops the
        entire line with TERSE_QUERY_ERR — never silently skipped.

        Round-2 grammar tightening (Fix #1): the `?` introducer must be
        followed by **at least one** whitespace byte (space or tab)
        before any path / directive / depth token. Bare `?` (followed
        by EOL) remains legal — that's RootQuery in the grammar. A
        non-whitespace byte immediately after `?` (e.g. `?#`, `?*`,
        `?Foo`) is rejected with TERSE_QUERY_ERR. Cf.
        spec/syntax/02-grammar.md §6 (`QueryExpr = WS1 …`).
        """
        tokens: list[Token] = []
        text = cl.content
        pos = 0
        ln = cl.line_number

        tokens.append(Token(
            TokenType.QUESTION, '?', SourceSpan(ln, 1, 1),
        ))
        pos = 1
        if pos < len(text) and text[pos] not in (' ', '\t'):
            bad = text[pos:].rstrip()
            self.diagnostics.append(Diagnostic(
                code="TERSE_QUERY_ERR", severity="error",
                message=(
                    "missing whitespace after '?' (TERSE_QUERY_ERR): "
                    f"{bad!r}. A pure query must have whitespace "
                    "(space or tab) between the '?' introducer and the "
                    "rest of the query — see spec/syntax/02-grammar.md §6"
                ),
                span=SourceSpan(ln, pos + 1, max(1, len(bad))),
            ))
            cl.dropped = True
            return []
        pos = self._skip_ws(text, pos)

        if pos >= len(text):
            return tokens

        while pos < len(text):
            pos = self._skip_ws(text, pos)
            if pos >= len(text):
                break

            ch = text[pos]

            # v2.5 D3.1: `#` in a query path is retired. Depth bounds
            # move to the `[DEPTH n]` tail directive. `.#`/`.##`/`.###`
            # (or bare `? #` / `? ##`) fires TERSE037 as a hard error.
            if ch == '#':
                bad_start = pos
                while pos < len(text) and text[pos] == '#':
                    pos += 1
                run = text[bad_start:pos]
                self.diagnostics.append(Diagnostic(
                    code="TERSE037", severity="error",
                    message=(
                        f"legacy depth marker '{run}' in query path "
                        "(TERSE037); depth bounds moved to [DEPTH n] "
                        "in v2.5 — write '? Path [DEPTH "
                        f"{len(run)}]' instead of "
                        f"'? Path.{run}', or '? [DEPTH {len(run)}]' "
                        "for the root form"
                    ),
                    span=SourceSpan(ln, bad_start + 1, len(run)),
                ))
                cl.dropped = True
                return []

            if ch == '*':
                tokens.append(Token(
                    TokenType.STAR, '*', SourceSpan(ln, pos + 1, 1),
                ))
                pos += 1
                continue

            if ch == '.':
                tokens.append(Token(
                    TokenType.DOT, '.', SourceSpan(ln, pos + 1, 1),
                ))
                pos += 1
                continue

            if ch == '?':
                tokens.append(Token(
                    TokenType.QUESTION, '?',
                    SourceSpan(ln, pos + 1, 1),
                ))
                pos += 1
                name = self._read_query_name(text, pos)
                if name:
                    tokens.append(Token(
                        TokenType.NAME, name,
                        SourceSpan(ln, pos + 1, len(name)),
                    ))
                    pos += len(name)
                continue

            if ch == '(':
                attr_tokens, pos = self._tokenize_attr_list(
                    text, pos, ln,
                )
                tokens.extend(attr_tokens)
                continue

            if ch == '[':
                tail_tokens, pos, drop = self._tokenize_directive_tail(
                    text, pos, ln, cl,
                )
                if drop:
                    return []
                tokens.extend(tail_tokens)
                continue

            # v2.5 D3.2: bare-CAPS directive keywords after the query
            # path are no longer recognized — path segments may contain
            # former directive words. `? Big Resort CONTAINERS` is a
            # path named `Big Resort CONTAINERS`, not path + directive.
            # All query directives arrive via `[...]` tails.
            name = self._read_query_name(text, pos)
            if name:
                tokens.append(Token(
                    TokenType.NAME, name,
                    SourceSpan(ln, pos + 1, len(name)),
                ))
                pos += len(name)
            else:
                # Iron-rule: do NOT silently advance past an
                # unrecognized byte. Emit TERSE_QUERY_ERR and drop the
                # entire query line.
                bad = text[pos:].rstrip()
                self.diagnostics.append(Diagnostic(
                    code="TERSE_QUERY_ERR", severity="error",
                    message=(
                        "unrecognized character in query path "
                        f"(TERSE_QUERY_ERR): {bad!r}. The entire query "
                        "line is dropped — query forms are documented "
                        "in spec/syntax/02-grammar.md §6"
                    ),
                    span=SourceSpan(ln, pos + 1, max(1, len(bad))),
                ))
                cl.dropped = True
                return []

        return tokens

    def _read_query_name(self, text: str, pos: int) -> str:
        """Read a name segment for a query-path token using strict UAX
        #31 char acceptance.

        Inside a query path each segment is an *identifier* (it must
        match a stored container/object/attr name). Captured runs that
        fail UAX #31 shouldn't make it into the path; they fall through
        to the generic TERSE_QUERY_ERR drop instead.

        v2.5 D3.2: name-reading no longer breaks at whitespace + CAPS
        directive keyword. Former directive words (WHERE / WHEN /
        CONTAINERS / …) are legal path-segment content now that all
        query directives live in the `[...]` tail. The run terminates
        naturally at the first non-name character (`.`, `[`, `(`,
        end-of-line, etc.).
        """
        start = pos
        while pos < len(text) and is_name_char(text[pos]):
            pos += 1
        return text[start:pos].rstrip()

    def _tokenize_paren_expr(
        self, text: str, pos: int, ln: int,
    ) -> tuple[list[Token], int]:
        tokens: list[Token] = []
        tokens.append(Token(
            TokenType.LPAREN, '(', SourceSpan(ln, pos + 1, 1),
        ))
        pos += 1
        start = pos
        depth = 1
        while pos < len(text) and depth > 0:
            if text[pos] == '(':
                depth += 1
            elif text[pos] == ')':
                depth -= 1
                if depth == 0:
                    break
            pos += 1
        expr = text[start:pos]
        tokens.append(Token(
            TokenType.TEXT_CONTENT, expr,
            SourceSpan(ln, start + 1, len(expr)),
        ))
        if pos < len(text) and text[pos] == ')':
            tokens.append(Token(
                TokenType.RPAREN, ')', SourceSpan(ln, pos + 1, 1),
            ))
            pos += 1
        return tokens, pos

    def _tokenize_text_sugar(self, cl: ClassifiedLine) -> list[Token]:
        text = cl.content.strip()
        return [Token(
            TokenType.VAL_STRING, text,
            SourceSpan(cl.line_number, 1, len(text)),
        )]

    def _read_word(self, text: str, pos: int) -> str:
        start = pos
        while pos < len(text) and (
            text[pos].isalpha() or text[pos] == '_'
        ):
            pos += 1
        return text[start:pos]

    def _skip_ws(self, text: str, pos: int) -> int:
        while pos < len(text) and text[pos] in (' ', '\t'):
            pos += 1
        return pos


# Set of all directive keyword strings for fast lookup. Used by the
# query lexer to reject legacy bare-CAPS forms as name tokens and by
# the tail parser as its keyword table. Names in decl / query paths
# are NO LONGER interrupted by these keywords (D1.3 un-reservation).
DIRECTIVE_SET = frozenset({
    "WHERE", "REFERENCES", "CONTAINERS", "WHEN", "FUZZY", "LINQ",
    "MOVED", "NEW", "AS", "WAS", "REMOVED", "SOURCE", "APPEND",
    "ALL_OBJECTS", "ALL_CONTAINERS", "AUTONUMBER", "MORE",
    "FILL", "MERGED", "BEFORE", "AFTER", "FIRST", "LAST", "DEPTH",
})

# Directives that had a v2.1-era paren-arg form. Every entry here fires
# TERSE036 when written outside the v2.5 `[...]` tail.
_LEGACY_PAREN_DIRECTIVES = frozenset({
    "WAS", "AS", "WHERE", "WHEN",
})
