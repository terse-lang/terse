"""Phase 3.7 — restricted positions for unescaped ``"`` (spec v2.1.7).

Locks the v2.1.7 contract: an unescaped ``"`` (outside an open quoted
string) may appear in only two positions — at attribute-start (after
``(``, ``;``, or ``: ``, with optional whitespace) and as the matching
close of such a string. Anywhere else, the lexer emits TERSE030.
Inside a quoted string, ``\\"`` remains the only way to embed a literal
``"``.

Closes the unescaped-internal-quote security gap pinned as xfail in
v2.1.6 (``TestQuoteEscapingInAttributes::test_unescaped_internal_quote_fails``).
"""

from __future__ import annotations

import terse_py as terse
from terse_py.parser import Parser


def _parse(src: str):
    parser = Parser(src)
    doc = parser.parse()
    diags = list(parser.diagnostics) + list(parser.lexer.diagnostics)
    return doc.children[0].children[0], diags


def _validate_diags(src: str):
    parser = Parser(src)
    parser.parse()
    return list(parser.diagnostics) + list(parser.lexer.diagnostics)


class TestQuotePositionRestriction:
    """v2.1.7 *Where ``"`` may appear*.

    Two legal positions for an unescaped ``"`` outside any open string:
    at the start of a quoted-string attribute (after ``(``, after ``;``
    with optional whitespace, or after ``: `` for an identifier value)
    and as the matching close. All other positions emit TERSE030.
    """

    # -- legal: attribute-start positions ---------------------------------

    def test_string_attribute_at_paren_start_legal(self):
        # '"...' is the very first attribute char after '(' — opens a
        # string. One quoted-string raw-value attribute, no diagnostic.
        obj, diags = _parse('# A\n## Foo("string at start")\n')
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 1
        attr = obj.attributes[0]
        assert attr.kind.name == "RAW_VALUE_ATTR"
        assert attr.value.value == "string at start"

    def test_string_attribute_after_semicolon_legal(self):
        # '"' immediately after ';' is the start of the second attribute.
        obj, diags = _parse('# A\n## Foo(flag; "second string")\n')
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 2
        kinds = [a.kind.name for a in obj.attributes]
        assert kinds == ["FLAG_ATTR", "RAW_VALUE_ATTR"]
        assert obj.attributes[1].value.value == "second string"

    def test_string_attribute_after_semicolon_with_whitespace_legal(self):
        # Whitespace between ';' and '"' is consumed by the attribute-
        # start scan; the '"' still counts as attribute-start.
        obj, diags = _parse('# A\n## Foo(flag;   "with extra whitespace")\n')
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 2
        assert obj.attributes[1].value.value == "with extra whitespace"

    def test_string_value_after_colon_space_legal(self):
        # In an identifier-value pair, the value position (after ': ')
        # is also an attribute-start where '"' opens a string.
        obj, diags = _parse('# A\n## Foo(name: "string value")\n')
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.kind.name == "IDENTIFIER_ATTR"
        assert attr.display_name == "name"
        assert attr.value.value == "string value"

    def test_string_followed_by_semicolon_legal(self):
        # Closing '"' followed immediately by ';' — legal terminator.
        obj, diags = _parse('# A\n## Foo("first"; second)\n')
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 2
        assert obj.attributes[0].value.value == "first"
        assert obj.attributes[1].kind.name == "FLAG_ATTR"
        assert obj.attributes[1].display_name == "second"

    def test_string_followed_by_close_paren_legal(self):
        obj, diags = _parse('# A\n## Foo("only attr")\n')
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 1
        assert obj.attributes[0].value.value == "only attr"

    def test_escaped_quote_inside_string_legal(self):
        # '\"' inside a string is a literal '"' — not a close. The
        # whole content survives as one quoted string.
        src = '# A\n## Foo("she said \\"hello\\"")\n'
        obj, diags = _parse(src)
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 1
        assert obj.attributes[0].value.value == 'she said "hello"'

    def test_multiple_quoted_strings_separated_by_semicolons_legal(self):
        obj, diags = _parse('# A\n## Foo("a"; "b"; "c")\n')
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 3
        assert [a.value.value for a in obj.attributes] == ["a", "b", "c"]

    # -- illegal: mid-attribute / mid-value '"' ---------------------------

    def test_quote_mid_attribute_rejects(self):
        # '"' between two non-quoted runs of an attribute is mid-flag.
        diags = _validate_diags('# A\n## Foo(a "b" c)\n')
        assert any(d.code == "TERSE030" and d.severity == "error" for d in diags), (
            f"expected TERSE030 on mid-attribute '\"'; got {diags}"
        )

    def test_quote_after_unquoted_value_rejects(self):
        # 'name: text "embedded"' — value starts unquoted ('text'), so a
        # later '"' is mid-value and rejected.
        diags = _validate_diags('# A\n## Foo(name: text "embedded")\n')
        assert any(d.code == "TERSE030" and d.severity == "error" for d in diags), (
            f"expected TERSE030 after unquoted value; got {diags}"
        )

    def test_text_after_string_close_rejects(self):
        # Closing '"' followed by non-separator text — TERSE030 per the
        # post-close rule (next non-WS must be ';', ',', ')', or EOL).
        diags = _validate_diags('# A\n## Foo("string" extra text)\n')
        assert any(d.code == "TERSE030" and d.severity == "error" for d in diags), (
            f"expected TERSE030 after string close; got {diags}"
        )

    def test_unclosed_string_at_eol_rejects(self):
        # An opening '"' with no matching close before end of line is
        # diagnosed (TERSE002 — strings must close on the line they
        # open).
        src = '# A\n## Foo("never closes\n)\n'
        diags = _validate_diags(src)
        assert any(d.code == "TERSE002" and d.severity == "error" for d in diags), (
            f"expected TERSE002 for unclosed string; got {diags}"
        )

    # -- user's canonical examples from the design discussion -------------

    def test_user_canonical_failing_example(self):
        # Mixed positions where '"' appears mid-attribute, mid-value,
        # and after a string close. At least one TERSE030 fires; the
        # whole declaration fails to parse cleanly.
        src = (
            '# A\n'
            "## FAILS(it's a \"string\"; str: is it \"good?\"; "
            "\"trailing is bad...\" post-string)\n"
        )
        diags = _validate_diags(src)
        terse030 = [d for d in diags if d.code == "TERSE030"]
        assert terse030, f"expected at least one TERSE030; got {diags}"

    def test_user_canonical_passing_example(self):
        # Two attributes — a quoted-string raw value and an identifier-
        # value pair whose value is itself a quoted string. Both quotes
        # are at attribute-start positions.
        obj, diags = _parse(
            '# A\n## Good("this is a string"; str: "so am I")\n'
        )
        assert not any(d.severity == "error" for d in diags), (
            f"expected clean parse; got diagnostics {diags}"
        )
        assert len(obj.attributes) == 2
        a, b = obj.attributes
        assert a.kind.name == "RAW_VALUE_ATTR"
        assert a.value.value == "this is a string"
        assert b.kind.name == "IDENTIFIER_ATTR"
        assert b.display_name == "str"
        assert b.value.value == "so am I"
