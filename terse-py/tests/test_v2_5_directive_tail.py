"""v2.5 D1 / D4 / D5 conformance tests — directive tail `[...]`.

Covers:

- **Tail lexing / parsing** (D1.1 / D1.2): `[WAS x]`, `[REMOVED]`,
  `[APPEND "x"]`, multi-segment `[WAS old; APPEND "x"]`, nested-bracket
  arg (`[WHERE Its["max hp"] > 30]`), quote-aware segment split.
- **Un-reservation** (D1.3): former directive keywords (WAS / MOVED /
  REMOVED / APPEND / …) are no longer reserved in name position.
  `# State Example TEST(attribute)` is a container named
  `State Example TEST` with a flag attribute.
- **Identifier position** (D4): `[` and `]` are TERSE028 in identifier
  positions (outside legal tail / attribute-brackets / query-string
  contexts).
- **Diagnostics** (D5): TERSE036 on legacy paren-arg forms
  (`WAS(x)`, `AS(x)`, bare `APPEND "x"`); TERSE039 on empty tail;
  TERSE040 on unknown tail keyword; TERSE023 narrowed to tail-only
  (FUZZY / LINQ / SOURCE / AUTONUMBER / MORE / ALL_OBJECTS / ALL_CONTAINERS
  rejected inside the tail).
"""

from __future__ import annotations

from terse_py.ast_nodes import (
    ContainerNode,
    FlagAttrNode,
    IdentifierAttrNode,
    MutationDirectiveKind,
    ObjectNode,
    TextContentNode,
)
from terse_py.parser import Parser
from terse_py.tokens import TokenType


def _parse(src: str):
    parser = Parser(src)
    doc = parser.parse()
    return doc, parser.diagnostics


def _codes(diags) -> list[str]:
    return [d.code for d in diags]


# ---------------------------------------------------------------------------
# D1.1 / D1.2 — Tail grammar and inventory
# ---------------------------------------------------------------------------


class TestTailBasics:
    def test_was_in_tail(self):
        doc, diags = _parse("## NewName [WAS OldName]")
        assert not diags
        c = doc.children[0]
        assert c.was_name == "OldName"
        assert any(
            d.directive == MutationDirectiveKind.WAS for d in c.directives
        )

    def test_removed_in_tail(self):
        doc, diags = _parse("# Places\n## Camp [REMOVED]")
        assert not diags
        assert doc.children[0].children[0].is_removed

    def test_append_in_tail(self):
        # v2.5 (bug-fix cluster): container-line APPEND with an inline
        # argument is routed to text-append at parse time — the
        # directive is consumed off ``c.directives`` and replaced by a
        # synthesized ``TextContentNode(is_append=True)`` child so the
        # apply pipeline joins the argument to the standing TEXT.
        doc, diags = _parse('## Notes [APPEND "extra"]')
        assert not diags
        c = doc.children[0]
        kinds = [d.directive for d in c.directives]
        assert MutationDirectiveKind.APPEND not in kinds
        text_children = [
            ch for ch in c.children if isinstance(ch, TextContentNode)
        ]
        assert len(text_children) == 1
        assert text_children[0].is_append is True
        assert text_children[0].content == "extra"

    def test_multi_segment_tail(self):
        doc, diags = _parse('## NewName [WAS Old; APPEND "more"]')
        assert not diags
        c = doc.children[0]
        assert c.was_name == "Old"
        kinds = [d.directive for d in c.directives]
        assert MutationDirectiveKind.WAS in kinds
        # APPEND is routed out of ``c.directives`` into a synthesized
        # append text child (see ``test_append_in_tail``).
        assert MutationDirectiveKind.APPEND not in kinds
        text_children = [
            ch for ch in c.children if isinstance(ch, TextContentNode)
        ]
        assert len(text_children) == 1
        assert text_children[0].is_append is True
        assert text_children[0].content == "more"

    def test_tail_after_attributes(self):
        # `[REMOVED]` after `(attrs)` — the pre-2.5 spec-conformance gap.
        doc, diags = _parse("# C\nold map(torn) [REMOVED]")
        assert not diags
        obj = doc.children[0].children[0]
        assert obj.is_removed

    def test_tail_semicolon_inside_quoted_string_is_literal(self):
        # ArgText is quote-aware — the `;` inside "..." must not split
        # the segment. After the bug-fix cluster the APPEND is routed
        # into a synthesized text child; verify the FULL argument
        # (including the literal semicolon) survived the tail parse.
        doc, diags = _parse('## Notes [APPEND "a; b"]')
        assert not diags
        c = doc.children[0]
        text_children = [
            ch for ch in c.children if isinstance(ch, TextContentNode)
        ]
        assert len(text_children) == 1
        assert text_children[0].is_append is True
        assert text_children[0].content == "a; b"

    def test_tail_nested_brackets_balance(self):
        # `Its["max hp"]` inside a WHERE tail arg — balanced inner
        # brackets must not close the outer tail.
        doc, diags = _parse('? Places [WHERE Its["hp"] > 30]')
        # The WHERE query directive should be parsed; the whole thing
        # should not emit TERSE039 / TERSE040 / TERSE001.
        codes = _codes(diags)
        assert "TERSE039" not in codes
        assert "TERSE040" not in codes
        assert "TERSE001" not in codes

    def test_placement_first(self):
        doc, diags = _parse("# A\n## X [FIRST]")
        assert not diags
        c = doc.children[0].children[0]
        kinds = [d.directive for d in c.directives]
        assert MutationDirectiveKind.FIRST in kinds

    def test_placement_before(self):
        doc, diags = _parse("# A\n## X [BEFORE Sibling]")
        assert not diags
        c = doc.children[0].children[0]
        d = next(iter(c.directives))
        assert d.directive == MutationDirectiveKind.BEFORE
        assert d.argument == "Sibling"


# ---------------------------------------------------------------------------
# D1.3 — Un-reservation
# ---------------------------------------------------------------------------


class TestUnreservation:
    def test_legacy_keyword_as_name_segment(self):
        # `TEST` and `MOVED` are no longer reserved as identifiers.
        doc, diags = _parse("# State Example TEST(attribute)")
        assert not diags
        c = doc.children[0]
        assert isinstance(c, ContainerNode)
        assert c.display_name == "State Example TEST"
        assert len(c.attributes) == 1
        assert isinstance(c.attributes[0], FlagAttrNode)

    def test_legacy_keyword_in_path(self):
        doc, diags = _parse("# Big.MOVED.Space")
        assert not diags
        # Three-level nested path
        assert doc.children[0].display_name == "Big"
        assert doc.children[0].children[0].display_name == "MOVED"
        assert (
            doc.children[0].children[0].children[0].display_name == "Space"
        )

    def test_bare_removed_after_name_is_a_name_now(self):
        # `# Foo REMOVED` without brackets is now the container named
        # 'Foo REMOVED'. Users who wanted the directive must write
        # `# Foo [REMOVED]`.
        doc, diags = _parse("# Foo REMOVED")
        assert not diags
        c = doc.children[0]
        assert c.display_name == "Foo REMOVED"
        assert not c.is_removed


# ---------------------------------------------------------------------------
# D4 — `[` and `]` in identifier positions
# ---------------------------------------------------------------------------


class TestIdentifierBrackets:
    def test_bracket_in_container_name_position_is_terse028(self):
        # A `[` in an identifier position outside a legal tail context
        # (no closing `]` on the same line) is TERSE028 via the
        # lenient-cascade path — the line is dropped, and we get either
        # TERSE001 (unclosed tail) or TERSE028 (forbidden char).
        _, diags = _parse("# Foo[bar")
        codes = _codes(diags)
        assert any(c in codes for c in ("TERSE028", "TERSE001"))

    def test_bracket_in_reference_segment(self):
        # `@X[bad]` — `[` should be rejected. The reference tokenizer
        # stops at `[` (not a name char) which leaves TERSE003 on the
        # trailing `[bad]` — or TERSE028 if the parser routes it back.
        _, diags = _parse("# C\nlink @X.Y[bad]")
        assert diags  # something rejects this


# ---------------------------------------------------------------------------
# D5 — Diagnostics
# ---------------------------------------------------------------------------


class TestTERSE036LegacyParenForm:
    def test_was_paren_form(self):
        _, diags = _parse("## NewName WAS(OldName)")
        assert "TERSE036" in _codes(diags)

    def test_as_paren_form(self):
        _, diags = _parse("## NewName AS(OldName)")
        assert "TERSE036" in _codes(diags)

    def test_where_paren_form_on_decl(self):
        _, diags = _parse("# C\n## X WHERE(Its.hp > 5)")
        assert "TERSE036" in _codes(diags)

    def test_when_paren_form_on_decl(self):
        _, diags = _parse("# C\n## X WHEN(2024)")
        assert "TERSE036" in _codes(diags)

    def test_bare_append_string(self):
        _, diags = _parse('## Notes APPEND "extra"')
        assert "TERSE036" in _codes(diags)

    def test_bare_append_after_attrs(self):
        _, diags = _parse('## Notes(tag) APPEND "extra"')
        # After `)` the trailing content triggers TERSE003 (with the
        # migration hint) — legacy `APPEND` post-attrs is caught by
        # the trailing-junk detector.
        assert "TERSE003" in _codes(diags) or "TERSE036" in _codes(diags)


class TestTERSE039EmptyTail:
    def test_empty_tail(self):
        _, diags = _parse("## X []")
        assert "TERSE039" in _codes(diags)

    def test_empty_segment(self):
        _, diags = _parse("## X [;WAS Old]")
        assert "TERSE039" in _codes(diags)


class TestTERSE040UnknownKeyword:
    def test_unknown_keyword(self):
        _, diags = _parse("## X [FROBNICATE 42]")
        assert "TERSE040" in _codes(diags)

    def test_lowercase_keyword_rejected(self):
        # Keywords are ALL CAPS, case-sensitive.
        _, diags = _parse("## X [was Old]")
        assert "TERSE040" in _codes(diags)

    def test_query_keyword_on_container_rejected(self):
        _, diags = _parse("## X [WHERE Its.hp > 5]")
        assert "TERSE040" in _codes(diags)


class TestTERSE023NarrowedToTail:
    def test_fuzzy_in_tail_rejected(self):
        _, diags = _parse("? Foo [FUZZY]")
        assert "TERSE023" in _codes(diags)

    def test_linq_in_tail_rejected(self):
        _, diags = _parse("? Foo [LINQ]")
        assert "TERSE023" in _codes(diags)

    def test_all_objects_in_tail_rejected(self):
        _, diags = _parse("? Foo [ALL_OBJECTS]")
        assert "TERSE023" in _codes(diags)

    def test_fuzzy_as_container_name_is_ok(self):
        # Un-reserved outside the tail.
        doc, diags = _parse("# FUZZY(active)")
        assert not diags
        assert doc.children[0].display_name == "FUZZY"


# ---------------------------------------------------------------------------
# Placement / TERSE034 / TERSE035
# ---------------------------------------------------------------------------


class TestPlacementCompatibility:
    def test_two_placements_rejected(self):
        _, diags = _parse("# A\n## X [FIRST; LAST]")
        assert "TERSE034" in _codes(diags)

    def test_placement_with_removed_rejected(self):
        _, diags = _parse("# A\n## X [REMOVED; FIRST]")
        assert "TERSE035" in _codes(diags)
