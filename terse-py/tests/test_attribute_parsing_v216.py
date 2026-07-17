"""Phase 3.6 — plain-attribute char rules + ': ' (colon-space) discriminator.

Locks the v2.1.6 attribute-parsing contract:

- The first ``: `` (colon followed by a space) outside any quoted string
  inside an attribute item is the discriminator between an identifier-
  variable name (left of ``: ``) and its typed value (right of the space).
- A bare ``:`` not followed by a space is a literal char in a flag/raw
  value (so ``at 12:00``, ``ratio 3:1``, ``version 1.2.3`` all parse as
  flags without quoting).
- Plain attribute values (flags + raw values) carry ``#``, ``.``, ``%``,
  ``$``, ``*``, etc. without diagnostic. The structural delimiters that
  still terminate them are ``;``, unescaped ``(``/``)``, and unescaped
  ``"``.
- TERSE007 keeps its Phase 1.7 meaning (mid-path depth bound rejection
  in queries) and is no longer emitted for ``#`` in attribute values.
- TERSE008 is retired in v2.1.6.

BEFORE / APPLY / AFTER style where the case has observable state; pure
parse-shape locks where the case is shape-only.
"""

from __future__ import annotations

import pytest

import terse_py as terse
from terse_py.parser import Parser


def _parse(src: str):
    """Return (object_node, diagnostics) for ``# A\\n## Foo(...)``-shaped
    test sources. Picks out the first child of the first root container
    so individual tests can read ``.attributes`` directly.
    """
    parser = Parser(src)
    doc = parser.parse()
    diags = list(parser.diagnostics) + list(parser.lexer.diagnostics)
    return doc.children[0].children[0], diags


def _validate_diags(src: str):
    """Surface both early and tokenization-time diagnostics through
    ``terse.validate`` parity (parser appends late lexer diagnostics).
    """
    parser = Parser(src)
    parser.parse()
    return list(parser.diagnostics) + list(parser.lexer.diagnostics)


# ---------------------------------------------------------------------------
# A. ': ' (colon-space) discriminator
# ---------------------------------------------------------------------------


class TestColonSpaceDiscriminator:
    """Spec v2.1.6 *Values in Attributes → The ': ' discriminator*.

    The discriminator is the two-character sequence ``: `` (colon followed
    by a space) outside any quoted string. A bare ``:`` is a literal
    character; only ``: `` triggers identifier-pair parsing.
    """

    def test_colon_no_space_is_flag(self):
        # 'at 12:00' has no ': ' (colon-space) — entire item is a flag.
        obj, diags = _parse("# A\n## Foo(at 12:00)\n")
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 1
        attr = obj.attributes[0]
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.display_name == "at 12:00"

    def test_colon_with_space_is_identifier_pair(self):
        # 'hp: 25' — first ': ' splits identifier 'hp' from int value 25.
        obj, diags = _parse("# A\n## Foo(hp: 25)\n")
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.kind.name == "IDENTIFIER_ATTR"
        assert attr.display_name == "hp"
        assert attr.value.value == 25
        assert attr.value.type == "int"

    def test_colon_space_inside_quoted_string_is_literal(self):
        # The ': ' inside the quoted value is just text; the only
        # discriminator-eligible ': ' is the one outside the string.
        obj, diags = _parse('# A\n## Foo(name: "the colon: is here")\n')
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.kind.name == "IDENTIFIER_ATTR"
        assert attr.display_name == "name"
        assert attr.value.value == "the colon: is here"

    def test_first_colon_space_wins(self):
        # 'name: prefix: value' — first ': ' marks the boundary, so the
        # value text becomes 'prefix: value'. That value text doesn't
        # match any typed-value pattern (bool/int/float/datetime/quoted-
        # string), so the lexer falls back to a string token. The parser
        # does not currently emit a type-coercion diagnostic for this
        # fallback — locking the actual behavior here so any future
        # tightening is a deliberate change, not a silent regression.
        obj, diags = _parse("# A\n## Foo(name: prefix: value)\n")
        attr = obj.attributes[0]
        assert attr.kind.name == "IDENTIFIER_ATTR"
        assert attr.display_name == "name"
        assert attr.value.value == "prefix: value"

    def test_colon_space_with_invalid_typed_value(self):
        # 'at 12: 00' — first ': ' splits identifier 'at 12' from value
        # '00'. '00' parses as int(0) per the int regex (leading zeros
        # are not rejected by the spec); locked here so leading-zero
        # behavior is explicit.
        obj, diags = _parse("# A\n## Foo(at 12: 00)\n")
        attr = obj.attributes[0]
        assert attr.kind.name == "IDENTIFIER_ATTR"
        assert attr.display_name == "at 12"
        assert attr.value.value == 0
        assert attr.value.type == "int"

    def test_colon_space_then_compound_value(self):
        # 'at 12: 00:00' — first ': ' splits identifier 'at 12' from
        # value text '00:00'. '00:00' is not bool/int/float/datetime, so
        # the lexer falls back to a string token (no error today).
        obj, _ = _parse("# A\n## Foo(at 12: 00:00)\n")
        attr = obj.attributes[0]
        assert attr.kind.name == "IDENTIFIER_ATTR"
        assert attr.display_name == "at 12"
        assert attr.value.value == "00:00"

    def test_no_colon_pattern_is_flag(self):
        # 'version 1.2.3' has no ':' at all — single flag.
        obj, diags = _parse("# A\n## Foo(version 1.2.3)\n")
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 1
        attr = obj.attributes[0]
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.display_name == "version 1.2.3"

    def test_ratio_colon_no_space_is_flag(self):
        # 'ratio 3:1' — bare ':' is a literal char (no space follows).
        obj, _ = _parse("# A\n## Foo(ratio 3:1)\n")
        attr = obj.attributes[0]
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.display_name == "ratio 3:1"


# ---------------------------------------------------------------------------
# B. Plain-attribute character flexibility
# ---------------------------------------------------------------------------


class TestPlainAttributeCharacterFlexibility:
    """Spec v2.1.6 *Values in Attributes*. Plain attributes (flags +
    raw values) carry previously-restricted chars without diagnostic.
    """

    def test_hash_in_plain_attribute(self):
        # '#' appears literally in the flag display name. No TERSE007.
        obj, diags = _parse("# A\n## Foo(I'm #1, babe)\n")
        assert not any(d.code == "TERSE007" for d in diags)
        assert any(a.kind.name == "FLAG_ATTR" for a in obj.attributes)

    def test_dot_in_plain_attribute(self):
        # '.' appears literally in the flag. No TERSE008 (retired).
        obj, diags = _parse("# A\n## Foo(version 1.2.3)\n")
        assert not any(d.code == "TERSE008" for d in diags)
        attr = obj.attributes[0]
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.display_name == "version 1.2.3"

    def test_percent_exclamation_apostrophe(self):
        obj, diags = _parse("# A\n## Foo(it's 100%!)\n")
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.display_name == "it's 100%!"

    def test_quoted_string_as_single_attribute(self):
        # Whole quoted string is ONE attribute even when it carries a
        # ';' inside — the semicolon-separator is not active inside a
        # quoted string. The result is a single raw-value attribute.
        src = (
            '# A\n'
            "## Foo(\"Don't forget I'm #1, babe; with a semicolon inside the string\")\n"
        )
        obj, diags = _parse(src)
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 1
        attr = obj.attributes[0]
        assert attr.kind.name == "RAW_VALUE_ATTR"
        assert attr.value.value == (
            "Don't forget I'm #1, babe; with a semicolon inside the string"
        )

    def test_multiple_quoted_strings_as_separate_attributes(self):
        obj, diags = _parse(
            '# A\n## Foo("first string"; "second string")\n'
        )
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 2
        for attr in obj.attributes:
            assert attr.kind.name == "RAW_VALUE_ATTR"
        values = [a.value.value for a in obj.attributes]
        assert values == ["first string", "second string"]

    def test_numeric_raw_value_as_plain_attribute(self):
        # '34.5; 28; 3.14' — three plain attributes, no errors. The
        # parser currently classifies them as flag-shaped raw values
        # (each is a NAME token because no ': ' splits any item).
        obj, diags = _parse("# A\n## Foo(34.5; 28; 3.14)\n")
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 3
        names = [a.display_name for a in obj.attributes]
        assert names == ["34.5", "28", "3.14"]

    def test_mixed_quoted_and_unquoted(self):
        obj, diags = _parse(
            '# A\n## Foo("quoted"; unquoted; another: "id-value")\n'
        )
        assert not any(d.severity == "error" for d in diags)
        # Three attributes: a raw quoted string, a flag, and an
        # identifier-value pair with a string value.
        assert len(obj.attributes) == 3
        kinds = [a.kind.name for a in obj.attributes]
        assert "RAW_VALUE_ATTR" in kinds
        assert "FLAG_ATTR" in kinds
        assert "IDENTIFIER_ATTR" in kinds
        ident = next(a for a in obj.attributes if a.kind.name == "IDENTIFIER_ATTR")
        assert ident.display_name == "another"
        assert ident.value.value == "id-value"


# ---------------------------------------------------------------------------
# C. Quote escaping in attributes
# ---------------------------------------------------------------------------


class TestQuoteEscapingInAttributes:
    """Spec §9 *Escape Sequences*. Inside an attribute's quoted string,
    ``\\"`` is the only legal way to embed a literal ``"``. An
    unescaped internal quote closes the string prematurely — the user
    explicitly flagged this case as 'should fail.'
    """

    def test_unescaped_internal_quote_fails(self):
        # v2.1.7: an unescaped '"' mid-attribute is now rejected. The
        # second '"' (before 'good') would have prematurely closed the
        # first string and re-opened a second under the v2.1.6 lexer;
        # v2.1.7 tightens '"' to two legal positions only and flags
        # this with TERSE030.
        src = (
            '# A\n'
            "## Foo(\"Don't forget I'm #1, babe; it's \"good\"; 34.5\")\n"
        )
        diags = _validate_diags(src)
        assert any(d.code == "TERSE030" and d.severity == "error" for d in diags), (
            f"expected TERSE030 for unescaped internal quote; got {diags}"
        )

    def test_properly_escaped_internal_quote_succeeds(self):
        # Escape the inner quotes with '\"' — single string carrying
        # the full content including the literal '"' chars.
        src = (
            '# A\n'
            "## Foo(\"Don't forget I'm #1, babe; it's \\\"good\\\"; 34.5\")\n"
        )
        obj, diags = _parse(src)
        assert not any(d.severity == "error" for d in diags)
        assert len(obj.attributes) == 1
        attr = obj.attributes[0]
        assert attr.kind.name == "RAW_VALUE_ATTR"
        assert attr.value.value == "Don't forget I'm #1, babe; it's \"good\"; 34.5"

    def test_backslash_escape_round_trips(self):
        # '\\' escapes a single literal backslash inside a string.
        src = '# A\n## Foo(text: "with \\\\ literal backslash")\n'
        obj, diags = _parse(src)
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.kind.name == "IDENTIFIER_ATTR"
        assert attr.value.value == "with \\ literal backslash"


# ---------------------------------------------------------------------------
# D. Attribute removal forms
# ---------------------------------------------------------------------------


class TestAttributeRemovalForms:
    """Spec *Mutations* + *Multi-word mutations MUST use brackets*.
    A single dash-prefixed attribute counts as 'all prefixed' and
    triggers MODIFY mode.
    """

    def test_remove_quoted_string_with_dash_no_brackets(self):
        # '-"the literal string"' — dash-prefixed raw quoted string.
        # Counts as REMOVE mutation on a raw-value attribute.
        obj, diags = _parse('# A\n## Foo(-"the literal string")\n')
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.mutation.name == "REMOVE"
        assert attr.kind.name == "RAW_VALUE_ATTR"
        assert attr.value.value == "the literal string"

    def test_remove_quoted_string_with_dash_brackets(self):
        # '-["the literal string"]' — bracketed form for the same
        # removal. Bracketed names are flag-shaped (display name
        # carries the entire bracket payload, including quotes).
        obj, diags = _parse('# A\n## Foo(-["the literal string"])\n')
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.mutation.name == "REMOVE"
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.is_bracketed is True

    def test_remove_multiword_flag_brackets_required(self):
        obj, diags = _parse("# A\n## Foo(-[under review])\n")
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.mutation.name == "REMOVE"
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.is_bracketed is True
        assert attr.display_name == "under review"

    def test_remove_value_starting_with_dash_brackets_required(self):
        # '-[-3 damage]' — content starts with '-', so brackets are
        # required to prevent the inner '-' from being read as another
        # mutation prefix.
        obj, diags = _parse("# A\n## Foo(-[-3 damage])\n")
        assert not any(d.severity == "error" for d in diags)
        attr = obj.attributes[0]
        assert attr.mutation.name == "REMOVE"
        assert attr.kind.name == "FLAG_ATTR"
        assert attr.is_bracketed is True
        assert attr.display_name == "-3 damage"


# ---------------------------------------------------------------------------
# E. Vestigial diagnostics removed (TERSE007 / TERSE008 disposition)
# ---------------------------------------------------------------------------


class TestVestigialDiagnosticsRemoved:
    """v2.1.6: TERSE007 keeps its Phase 1.7 meaning (mid-path depth
    bound in queries). The 'in attribute values' meaning is dropped.
    TERSE008 is retired entirely.
    """

    def test_hash_in_attribute_value_no_longer_emits_terse007(self):
        diags = _validate_diags("# A\n## Foo(id #1234)\n")
        assert not any(d.code == "TERSE007" for d in diags)

    def test_hash_after_colon_space_no_longer_emits_terse007(self):
        # '#5' as an identifier value is now a string fallback; no
        # TERSE007 fires for the literal '#'.
        diags = _validate_diags("# A\n## Foo(hp: #5)\n")
        assert not any(d.code == "TERSE007" for d in diags)

    def test_dot_in_attribute_value_no_longer_emits_terse008(self):
        diags = _validate_diags("# A\n## Foo(version 1.2.3)\n")
        assert not any(d.code == "TERSE008" for d in diags)

    def test_dot_in_typed_value_no_longer_emits_terse008(self):
        # '1.5.5' as an identifier value is a string fallback; no
        # TERSE008 fires for the extra '.'.
        diags = _validate_diags("# A\n## Foo(hp: 1.5.5)\n")
        assert not any(d.code == "TERSE008" for d in diags)

    def test_terse037_fires_on_mid_path_depth_bound(self):
        """v2.5 D3.1: the mid-path `##` case now fires **TERSE037**
        (legacy depth marker), not TERSE007 — TERSE007 retired with
        the marker sugar. Migration pointer in the message tells
        authors to use ``[DEPTH n]`` instead."""
        src = "# Places\n## Bucket\n? Places.##.Bucket\n"
        diags = _validate_diags(src)
        assert any(
            d.code == "TERSE037" and d.severity == "error" for d in diags
        ), "expected TERSE037 to fire on mid-path '##' in query path"
        # And TERSE007 must NOT fire — the code retired in v2.5.
        assert not any(d.code == "TERSE007" for d in diags)
