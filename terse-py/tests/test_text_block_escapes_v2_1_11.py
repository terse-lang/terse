r'''v2.1.11 — Triple-quote text block escape narrowing.

Spec section 9b: a triple-quoted block has a single escape, the four-
char sequence ``\"""`` (one backslash + three double-quotes), which
collapses to the literal three-char ``"""``. Every other byte inside
a block is literal — including stray ``\``, lone ``"``, the two-char
sequence ``\n``, and the two-char sequence ``\\``. Newlines come from
real source line breaks; there is no escape that produces one.

These tests pin the narrowed rule. They exist alongside the older
adversarial tests in test_security.py — together they cover both the
safety properties (close-marker ambiguity cannot be smuggled) and the
new permissiveness (literal backslashes / quotes / ``\n`` survive
unchanged).

(Note: this module deliberately uses triple-single-quoted docstrings
so that example block-escape sequences containing ``"""`` can appear
inside the prose without prematurely closing the Python string.)
'''

from __future__ import annotations

import terse_py as terse


# ---------------------------------------------------------------------------
# 1. Literal pass-through (the new permissive rule)
# ---------------------------------------------------------------------------


class TestLiteralBytesInsideBlock:
    '''Inside a block, backslash, lone quote, ``\\n``, and ``\\\\`` are
    literal bytes. The pre-v2.1.11 escape behavior is gone.
    '''

    def test_lone_backslash_is_literal(self):
        src = (
            "# Note\n"
            '"""\n'
            "line with one \\ backslash\n"
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == "line with one \\ backslash"

    def test_double_backslash_is_two_literal_chars(self):
        # Old rule: \\ -> single backslash. New rule: \\ is two chars.
        src = (
            "# Note\n"
            '"""\n'
            "double: \\\\ here\n"
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == "double: \\\\ here"

    def test_backslash_n_is_two_literal_chars_not_newline(self):
        # Old rule: \n -> newline char. New rule: literal \ + n.
        src = (
            "# Note\n"
            '"""\n'
            "no newline here: \\n only literal\n"
            '"""\n'
        )
        tree = terse.parse(src)
        # The two chars `\` and `n` survive; no actual newline appears.
        assert tree.Note.text == "no newline here: \\n only literal"
        assert "\n" not in tree.Note.text

    def test_lone_quote_inside_block_is_literal(self):
        # An unescaped `"` (lone, not three-in-a-row) is plain content.
        src = (
            "# Note\n"
            '"""\n'
            'she said "hi" mid line\n'
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == 'she said "hi" mid line'

    def test_backslash_quote_is_two_literal_chars(self):
        # Old rule: \" -> ". New rule: literal \ + ".
        src = (
            "# Note\n"
            '"""\n'
            'two chars: \\" survive\n'
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == 'two chars: \\" survive'

    def test_backslash_double_quote_pair_is_three_literal_chars(self):
        # `\""` (backslash + 2 quotes) — the escape needs THREE quotes.
        # So this is three literal chars.
        src = (
            "# Note\n"
            '"""\n'
            'two-quote: \\"" pair\n'
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == 'two-quote: \\"" pair'


# ---------------------------------------------------------------------------
# 2. The sole escape
# ---------------------------------------------------------------------------


class TestSoleBlockEscape:
    '''The 4-char ``\\"""`` (backslash + three quotes) is the only
    sequence the lexer recognizes inside a block — it collapses to the
    literal three-char ``"""``.
    '''

    def test_four_char_escape_collapses_to_three_quotes(self):
        src = (
            "# Note\n"
            '"""\n'
            'before \\""" after\n'
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == 'before """ after'

    def test_two_consecutive_escapes(self):
        # Two adjacent escapes -> six quotes total.
        src = (
            "# Note\n"
            '"""\n'
            'six: \\"""\\""" end\n'
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == 'six: """""" end'

    def test_escape_at_start_of_line(self):
        # Escape as the first non-whitespace on a content line is a
        # literal three-quote sequence — does NOT close the block.
        src = (
            "# Note\n"
            '"""\n'
            '\\"""\n'
            "after the literal\n"
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == '"""\nafter the literal'

    def test_double_backslash_then_three_quotes(self):
        # Source: \\"""  (5 chars: \, \, ", ", ")
        # First \: next 3 = \"" -> not the escape. Literal \.
        # Second \: next 3 = """ -> escape. Output """.
        # Result: \ + """ = \"""
        src = (
            "# Note\n"
            '"""\n'
            "\\\\\"\"\"\n"
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == '\\"""'

    def test_escape_needs_exactly_three_quotes(self):
        # Source \""""" (backslash + 4 quotes) -> escape consumes the
        # first 4 chars, then trailing " is literal -> """ + " = """"
        src = (
            "# Note\n"
            '"""\n'
            '\\"""" trailing\n'
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == '"""" trailing'


# ---------------------------------------------------------------------------
# 3. Close-marker is unambiguous (safety property)
# ---------------------------------------------------------------------------


class TestCloseMarkerSafety:
    '''The close-marker scan compares against the raw source line (per
    line, after lstrip + rstrip). Only an own-line bare three-quote
    sequence closes; the sole escape is the way to embed a content
    line that decodes to three quotes.
    '''

    def test_bare_triple_quote_line_closes_block(self):
        # Sanity: an unescaped own-line three-quote line still closes.
        src = (
            "# Note\n"
            '"""\n'
            "stuff\n"
            '"""\n'
            "## Inner\n"
        )
        tree = terse.parse(src)
        assert tree.Note.text == "stuff"
        assert tree.Note.get_child("Inner") is not None

    def test_escaped_close_marker_does_not_close(self):
        # Source `\"""` on its own line is content (lexes to `"""`),
        # NOT the close marker. Body continues until the bare close.
        src = (
            "# Note\n"
            '"""\n'
            '\\"""\n'
            "still inside\n"
            '"""\n'
            "## Outside\n"
        )
        tree = terse.parse(src)
        assert tree.Note.text == '"""\nstill inside'
        assert tree.Note.get_child("Outside") is not None

    def test_indented_bare_triple_quote_closes(self):
        # Existing behavior: leading whitespace before the close marker
        # is stripped for the close-marker check.
        src = (
            "# Note\n"
            '"""\n'
            "first\n"
            '   """\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == "first"


# ---------------------------------------------------------------------------
# 4. No TERSE026 inside blocks
# ---------------------------------------------------------------------------


class TestRegularStringEscapeBehaviorUnchanged:
    '''v2.1.11 narrowed the triple-quote-block escape table; regular
    `"..."` string handling was not touched. These tests pin the
    actual current behavior of unknown escapes in BOTH paths so a
    future change cannot regress one without the test noticing.

    Note on TERSE026: the diagnostic code is defined in errors.py and
    referenced by the spec, but the current implementation does not
    emit it from any path. Regular-string unescape (parser.py
    _unescape_string and semantic.py _unescape) silently passes the
    backslash through; the previous block-escape emission site was
    removed by v2.1.11 since stray backslashes inside a block are now
    literal. The "TERSE026 should be wired up for regular strings"
    gap is pre-existing and tracked separately.
    '''

    def test_stray_backslash_in_block_no_diagnostic(self):
        # v2.1.11: TERSE026 must not fire inside a block. Stray
        # backslashes are literal bytes, not "unknown escapes."
        src = (
            "# Note\n"
            '"""\n'
            "weird \\x \\y \\z\n"
            '"""\n'
        )
        diags = terse.validate(src)
        terse026 = [d for d in diags if d.code == "TERSE026"]
        assert terse026 == [], (
            f"TERSE026 must not fire inside a triple-quote block under "
            f"v2.1.11; got: {terse026}"
        )

    def test_stray_backslash_in_regular_string_passes_through(self):
        # Pre-existing behavior (untouched by v2.1.11): the regular-
        # string unescape path silently passes unknown escapes through
        # — the backslash survives as a literal byte. No diagnostic
        # fires today (TERSE026 is defined but unwired; see follow-up).
        # The value `"weird \x escape"` parses to `weird \x escape`.
        src = '# A\n## B(t: "weird \\x escape")\n'
        tree = terse.parse(src)
        assert tree.A.B.t == "weird \\x escape"
        diags = terse.validate(src)
        # No errors, and (today) no TERSE026 either.
        errors = [d for d in diags if d.severity == "error"]
        assert errors == [], (
            f"unknown escapes in regular strings must not be ERRORS; "
            f"got: {errors}"
        )

    def test_known_escapes_in_regular_string_still_decode(self):
        # Sanity: the documented regular-string escapes (\", \\, \n)
        # still decode under section 9a — unchanged by v2.1.11.
        src = '# A\n## B(t: "say \\"hi\\"\\nback \\\\slash")\n'
        tree = terse.parse(src)
        assert tree.A.B.t == 'say "hi"\nback \\slash'


# ---------------------------------------------------------------------------
# 5. Renderer round-trips under the narrowed rule
# ---------------------------------------------------------------------------


class TestRenderRoundTrip:
    '''The renderer escapes only literal three-quote substrings.
    Backslashes and lone quotes pass through. Round-trip preserves
    byte content.
    '''

    def test_renderer_preserves_lone_backslashes(self):
        src = '# A\n## B\n'
        tree = terse.parse(src)
        # Multi-line so we go through the block path.
        tree.A.B.text = "line1\npath: C:\\Users\\Lou\nline3"
        out = terse.dumps(tree)
        # No backslash doubling in the rendered block body.
        assert "C:\\Users\\Lou" in out
        # Round-trip restores the original.
        tree2 = terse.parse(out)
        assert tree2.A.B.text == "line1\npath: C:\\Users\\Lou\nline3"

    def test_renderer_preserves_lone_quotes(self):
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.text = 'line1\nshe said "hi"\nline3'
        out = terse.dumps(tree)
        # Lone quotes are NOT escaped.
        assert 'she said "hi"' in out
        tree2 = terse.parse(out)
        assert tree2.A.B.text == 'line1\nshe said "hi"\nline3'

    def test_renderer_preserves_backslash_n_two_chars(self):
        src = '# A\n## B\n'
        tree = terse.parse(src)
        # Value contains the literal two-char sequence `\` + `n`, plus
        # an actual newline so we route through the block path.
        tree.A.B.text = "line1\nliteral: \\n preserved\nline3"
        out = terse.dumps(tree)
        # The two chars `\n` appear verbatim in the rendered output.
        assert "literal: \\n preserved" in out
        tree2 = terse.parse(out)
        assert tree2.A.B.text == "line1\nliteral: \\n preserved\nline3"

    def test_renderer_escapes_only_triple_quote_substring(self):
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.text = "innocent\n\"\"\" close-looking line\nstill inside"
        out = terse.dumps(tree)
        # Body has exactly two delimiter lines: the open and the close.
        body_lines = out.split("\n")
        markers = [line for line in body_lines if line.strip() == '"""']
        assert len(markers) == 2, (
            f"expected 2 delimiter lines, got {len(markers)}: "
            f"{markers}\n--- output ---\n{out}"
        )
        tree2 = terse.parse(out)
        assert tree2.A.B.text == (
            "innocent\n\"\"\" close-looking line\nstill inside"
        )

    def test_round_trip_value_is_just_three_quotes_with_newline(self):
        # Value: three quotes followed by newline + `stuff`. The
        # renderer must escape the leading three-quote substring so
        # the first content line does not read as the close marker.
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.text = '"""\nstuff'
        out = terse.dumps(tree)
        tree2 = terse.parse(out)
        assert tree2.A.B.text == '"""\nstuff'

    def test_round_trip_value_with_backslash_then_three_quotes(self):
        # Value: line1 + newline + (literal backslash + three quotes)
        # + newline + line3. Round-trip must restore byte-identical.
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.text = 'line1\n\\"""\nline3'
        out = terse.dumps(tree)
        tree2 = terse.parse(out)
        assert tree2.A.B.text == 'line1\n\\"""\nline3'


# ---------------------------------------------------------------------------
# 6. Spec example regression
# ---------------------------------------------------------------------------


class TestSpecExample6Regression:
    '''The TERSE_Specification.md "Example 6 — Round-trip with gnarly
    characters" was rewritten under v2.1.11 to use the new block
    escape. Pin that exact example so the spec and the implementation
    cannot drift.
    '''

    def test_example_6_roundtrip(self):
        src = (
            "# Trial 2024 Results(verified: true)\n"
            "## Test Subject 23\n"
            'notes(quote: "She said \\"go\\""; '
            'path: "C:\\\\logs\\\\day-1.txt")\n'
            '"""\n'
            "First line.\n"
            'Quoted: \\"""deeply meaningful\\""".\n'
            "Last line.\n"
            '"""\n'
        )
        tree = terse.parse(src)
        # Container handles per spec normalization.
        node = tree.Trial_2024_Results.Test_Subject_23
        # Text block content includes a literal three-quote substring.
        assert node.text == (
            "First line.\n"
            'Quoted: """deeply meaningful""".\n'
            "Last line."
        )
        # Round-trip preserves the text.
        out = terse.dumps(tree)
        tree2 = terse.parse(out)
        assert tree2.Trial_2024_Results.Test_Subject_23.text == node.text
