"""Phase 3 — security tests.

Adversarial inputs and round-trip property tests against day-1
vulnerabilities:
- text-block close-marker injection
- string-value escape injection (newline, backslash, quote, control)
- render-side escape automation (preserve content under round-trip)
- Python-API guards (defense-in-depth for direct API mutations)
"""

from __future__ import annotations

import pytest

import terse_py as terse


# ---------------------------------------------------------------------------
# Section 1 — triple-quote text block safety
# ---------------------------------------------------------------------------


class TestTripleQuoteSafety:
    """Triple-quote blocks must close exactly once and never silently
    swallow their content. Adversarial close-marker injection is the
    primary risk.
    """

    def test_unclosed_triple_quote_block_diagnoses(self):
        """Opening `\"\"\"` with no matching close: the lexer emits
        TERSE027 with a span pointing at the open marker.
        """
        src = (
            "# Note\n"
            '"""\n'
            "unclosed forever\n"
            "more content here\n"
        )
        diags = terse.validate(src)
        terse027 = [d for d in diags if d.code == "TERSE027"]
        assert len(terse027) == 1
        # Span points at the open marker (line 2 in this source).
        assert terse027[0].span.line == 2
        # Severity is error (silent loss is the failure mode).
        assert terse027[0].severity == "error"

    def test_triple_quote_inside_text_via_escape(self):
        # v2.1.11: the sole block escape is the 4-char sequence
        # backslash + three quotes, which collapses to a literal
        # three-quote sequence. Older forms (three separate \" escapes)
        # are NOT recognized — the backslashes survive as literal bytes.
        # New rule: write backslash + three quotes to embed a literal
        # three-quote sequence in block content.
        src = (
            "# Note\n"
            '"""\n'
            'before \\""" after\n'
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Note.text == 'before """ after'

    def test_unescaped_triple_quote_closes_block(self):
        """A bare `\"\"\"` on its own line closes the block; subsequent
        content is parsed as ordinary lines.
        """
        src = (
            "# Note\n"
            '"""\n'
            "stuff\n"
            '"""\n'
            "## Inner\n"
        )
        tree = terse.parse(src)
        assert tree.Note.text == "stuff"
        # The line after close is parsed as a normal container child.
        assert tree.Note.get_child("Inner") is not None

    def test_triple_quote_in_quoted_attribute_value(self):
        """Inside a regular quoted string, escaped `\\\"\\\"\\\"` is a
        normal string value — never a block delimiter.
        """
        src = '# A\n## B(t: "contains \\"\\"\\" sequence")\n'
        tree = terse.parse(src)
        assert tree.A.B.t == 'contains """ sequence'

    def test_text_block_cannot_contain_unescaped_close_marker(self):
        """Adversarial: an attacker writes content trying to break out
        of the block. Every variation that ends with an unescaped
        `\"\"\"` on its own line must close the block at that point;
        anything after is parsed as ordinary source lines (not as
        smuggled state).
        """
        # Variant 1: close marker preceded by content lines.
        src1 = (
            "# Note\n"
            '"""\n'
            "smuggled content\n"
            '"""\n'
            "# Smuggled\n"   # this is OUTSIDE the block as expected
        )
        tree = terse.parse(src1)
        assert tree.Note.text == "smuggled content"
        assert any(r.display_name == "Smuggled" for r in tree.roots), (
            "lines after the unescaped close must parse as normal source"
        )

        # Variant 2: indented close marker still closes (content stripped).
        src2 = (
            "# Note\n"
            '"""\n'
            "first\n"
            '   """\n'   # indented close — still recognized
        )
        tree = terse.parse(src2)
        assert tree.Note.text == "first"

        # Variant 3: close-marker characters embedded in content do NOT
        # close (only own-line `"""` does).
        src3 = (
            "# Note\n"
            '"""\n'
            'word """ on the same line as text\n'
            '"""\n'
        )
        tree = terse.parse(src3)
        assert tree.Note.text == 'word """ on the same line as text'


# ---------------------------------------------------------------------------
# Section 2 — string value safety
# ---------------------------------------------------------------------------


class TestStringValueSafety:
    """Regular quoted strings must escape special chars correctly and
    refuse to silently swallow injected content.
    """

    def test_line_break_in_single_line_string_diagnoses(self):
        """v2.1.5: line break between an opening ``"`` and its closing
        ``"`` inside an attribute string fires TERSE002.

        Multi-line attribute lists (newline between ``;``-separated
        attributes) remain legal — only an unclosed string at the line
        boundary trips the diagnostic.
        """
        src = '# A\n## B(t: "line1\nline2")\n'
        diags = terse.validate(src)
        terse002 = [d for d in diags if d.code == "TERSE002"]
        assert len(terse002) >= 1, (
            f"expected TERSE002 for line break inside string; got {diags}"
        )

    def test_line_break_in_string_value_via_escape(self):
        r"""Source `\\n` (backslash + n) becomes a literal newline after
        unescape; source `\\\\n` (two backslashes + n) becomes literal
        backslash + n.
        """
        # \n in source → newline in value.
        src1 = '# A\n## B(t: "line1\\nline2")\n'
        tree = terse.parse(src1)
        assert tree.A.B.t == "line1\nline2"

        # \\n in source → backslash + n in value (literal "\n").
        src2 = '# A\n## B(t: "line1\\\\nline2")\n'
        tree = terse.parse(src2)
        assert tree.A.B.t == "line1\\nline2"

    def test_special_chars_in_string_value_round_trip(self):
        """Quote, backslash, newline, tab, control codes, and unicode
        must all survive render → parse round-trip in attribute values.
        """
        adversarial = [
            'embedded "quote"',
            'backslash \\ inside',
            'newline\nhere',
            'tab\there',
            'control \x01 byte',
            'unicode 日本語',
            'mixed: \\" and \\n and "literal"',
        ]
        for value in adversarial:
            src = '# A\n## B\n'
            tree = terse.parse(src)
            tree.A.B.set_identifier("payload", value)
            out = terse.dumps(tree)
            tree2 = terse.parse(out)
            assert tree2.A.B.payload == value, (
                f"round-trip lost content: {value!r} -> {tree2.A.B.payload!r}\n"
                f"--- rendered ---\n{out}"
            )


# ---------------------------------------------------------------------------
# Section 3 — render escape automation
# ---------------------------------------------------------------------------


class TestRenderEscapeAutomation:
    """The render path must escape every source-poisonous character on
    its own. A user calling ``api.dumps`` should never produce output
    that re-parses to a different state.
    """

    def test_render_escapes_quote_in_string_value(self):
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.set_identifier("name", 'O"Brien')
        out = terse.dumps(tree)
        # Output contains the escaped form, never a bare unescaped quote
        # adjacent to the close-quote position.
        assert '\\"' in out
        # Round-trip preserves the value.
        tree2 = terse.parse(out)
        assert tree2.A.B.name == 'O"Brien'

    def test_render_escapes_backslash_in_string_value(self):
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.set_identifier("path", "C:\\Users\\Lou")
        out = terse.dumps(tree)
        # Backslash is doubled in output.
        assert "C:\\\\Users\\\\Lou" in out
        tree2 = terse.parse(out)
        assert tree2.A.B.path == "C:\\Users\\Lou"

    def test_render_escapes_newline_in_single_line_string(self):
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.set_identifier("note", "line1\nline2")
        out = terse.dumps(tree)
        # Newline is escaped as \n in the rendered single-line form.
        assert "\\n" in out
        # The literal newline is NOT present inside the attr value.
        # (Find the line carrying the attribute and confirm it's a
        # single line with the escape.)
        attr_line = next(line for line in out.split("\n") if "note:" in line)
        assert "\\n" in attr_line
        tree2 = terse.parse(out)
        assert tree2.A.B.note == "line1\nline2"

    def test_render_escapes_triple_quote_in_text_block(self):
        """If a tree contains text that includes `\"\"\"`, the renderer
        must emit `\\\"\\\"\\\"` so re-parse produces the original value.
        Without escaping, the rendered close would be ambiguous.
        """
        src = '# A\n## B\n'
        tree = terse.parse(src)
        tree.A.B.text = "innocent\n\"\"\" evil close marker\nstill in block"
        out = terse.dumps(tree)
        # No bare `"""` content line in the rendered output (only the
        # opening + closing delimiters, which are full-line markers).
        body_lines = out.split("\n")
        opens = [i for i, line in enumerate(body_lines) if line.strip() == '"""']
        # Exactly two open/close markers and no bare `"""` content lines.
        assert len(opens) == 2, (
            f"expected exactly 2 \"\"\" delimiter lines, got {len(opens)}: {opens}"
        )
        # Round-trip is the truth.
        tree2 = terse.parse(out)
        assert tree2.A.B.text == "innocent\n\"\"\" evil close marker\nstill in block"

    def test_render_round_trip_property(self):
        """Property: build a state with adversarial text, render to
        TERSE source, parse back, assert the text is byte-identical.
        """
        adversarial_texts = [
            'plain content',
            'embedded "quotes"',
            'backslash \\ inside',
            'multi\nline\ncontent',
            'evil \"\"\" close marker',
            'escaped backslash-n: \\n literal',
            'unicode payload 日本語 emoji',
            # Multi-line with every dangerous char.
            'line1\nline2 has \"\"\" embedded\nline3 ends with \\',
        ]
        for text in adversarial_texts:
            src = '# Note\n'
            tree = terse.parse(src)
            tree.Note.text = text
            out = terse.dumps(tree)
            tree2 = terse.parse(out)
            assert tree2.Note.text == text, (
                f"round-trip lost content for {text!r}\n"
                f"--- rendered ---\n{out}\n"
                f"--- re-parsed ---\n{tree2.Note.text!r}"
            )


# ---------------------------------------------------------------------------
# Section 4 — Python API guards
# ---------------------------------------------------------------------------


class TestPythonAPIGuards:
    """Defense in depth: the API entry points should not let direct
    Python-side assignments produce TERSE source that misparses. The
    render-escape automation tests above prove the CORRECT case (bad
    content → safe output). These tests pin specific entry points.
    """

    def test_api_set_text_does_not_allow_block_close_injection(self):
        """``container.text = '...'`` followed by ``dumps`` must produce
        output where the assigned value re-parses to the original
        — even if the value contains `\"\"\"`.
        """
        src = '# A\n## B\n'
        tree = terse.parse(src)
        # Adversarial: bare close marker as the entire text.
        tree.A.B.text = '"""'
        out = terse.dumps(tree)
        tree2 = terse.parse(out)
        assert tree2.A.B.text == '"""', (
            f"set text to '\"\"\"' didn't round-trip; rendered:\n{out}"
        )

        # Adversarial: close marker preceded by valid content.
        tree.A.B.text = 'before\n"""\nafter'
        out2 = terse.dumps(tree)
        tree3 = terse.parse(out2)
        assert tree3.A.B.text == 'before\n"""\nafter'

    def test_api_set_attribute_value_strips_or_escapes_newlines(self):
        """``set_identifier(name, 'value\\n...')`` must render so that
        re-parse recovers the same string. Newlines never silently
        truncate or split into separate attributes.
        """
        src = '# A\n## B\n'
        tree = terse.parse(src)
        # Adversarial: newline + injected attribute syntax.
        tree.A.B.set_identifier("note", "first line\n; injected: pwn")
        out = terse.dumps(tree)
        tree2 = terse.parse(out)
        # Original value preserved; no second attribute named 'injected'.
        assert tree2.A.B.note == "first line\n; injected: pwn"
        assert tree2.A.B.get_identifier("injected") is None

    def test_api_set_name_rejects_invalid_chars(self):
        """Direct assignment to ``container.display_name`` is allowed
        as a low-level escape hatch but the rendered output must still
        round-trip. If the name contains chars that would corrupt the
        line-classification (e.g. literal `#`), round-trip should fail
        in a detectable way OR the API should guard.

        Today, ``display_name`` is a plain attribute with no validation.
        This test pins the current behavior and the gap.
        """
        src = '# A\n## B\n'
        tree = terse.parse(src)
        # Test a benign rename — must round-trip.
        tree.A.display_name = "Renamed"
        out = terse.dumps(tree)
        tree2 = terse.parse(out)
        assert "Renamed" in [r.display_name for r in tree2.roots]

        # An attempt to inject a structural char as a name corrupts the
        # rendered TERSE because there is no name-side escape mechanism
        # in the spec. v2.1.8 iron-rule: the bad container line drops
        # entirely on re-parse (TERSE028) — no phantom siblings, and no
        # silent truncation either.
        tree.A.display_name = "Bad#Name"
        out2 = terse.dumps(tree)
        tree3 = terse.parse(out2)
        roots = [r.display_name for r in tree3.roots]
        # v2.1.8 iron-rule: drop the corrupt container; ``len(roots)`` ≤ 1
        # (could be 0 if dropped, never > 1). No phantom siblings.
        assert len(tree3.roots) <= 1, (
            f"name-injection produced spurious roots: {roots}"
        )
