"""v2.6 conformance tests.

Cross-cutting scenarios for the D1–D7 language deltas landed in this
run:
- D1 CONTAINS: raw-text substring filter, subtree expansion, ancestor
  preservation, composition with WHERE/DEPTH, TERSE044 arg errors.
- D2 mixed-mode: TERSE042 at parse time; ``[MERGED]`` rescue;
  processing-continues invariant; parser-merge of reopens is not
  treated as mixed.
- D3 unquoted string values: normative; equality with quoted form.
- D4 HAS predicate in WHERE.
- D5 dangling references: TERSE043 warning, no fatal.
- D6 ISO 8601 date/datetime literals; renderer preserves authored form.
- D7 WHERE edge semantics: absent/mismatch silently false.
"""

from __future__ import annotations

from datetime import date, datetime

from terse_py import parse
from terse_py.parser import parse_query_expression, Parser
from terse_py.state import StateTree, _format_value
from terse_py._query_eval import evaluate_query_with_emission
from terse_py.semantic import (
    parse_date_literal,
    format_date_iso,
    looks_like_date_literal,
)


# ---------------------------------------------------------------------------
# D1 CONTAINS
# ---------------------------------------------------------------------------

class TestContainsD1:
    def _tree(self):
        src = (
            '# People\n'
            '## Marcus(retired)\n'
            '"Loves fly fishing on the Metolius."\n'
            '## Dana(active)\n'
            'gear list(rods: 4)\n'
        )
        return parse(src)

    def _run(self, tree, expr):
        node, diags = parse_query_expression(expr)
        assert not [d for d in diags if d.severity == "error"], diags
        results, _ = evaluate_query_with_emission(tree, node)
        return [n.display_name for n in results]

    def test_basic_substring_match_on_text(self):
        tree = self._tree()
        assert self._run(tree, 'People [CONTAINS "fishing"]') == ['Marcus']

    def test_case_insensitive_via_simple_case_folding(self):
        tree = self._tree()
        assert self._run(tree, 'People [CONTAINS "FISHING"]') == ['Marcus']

    def test_match_on_attribute_value_of_descendant(self):
        # 'rods' is an identifier key on Dana.gear list; CONTAINS walks
        # into the subtree.
        tree = self._tree()
        assert self._run(tree, 'People [CONTAINS "rods"]') == ['gear list']

    def test_conjunctive_multiple_segments(self):
        tree = self._tree()
        # Two segments = AND
        assert self._run(
            tree, 'People [CONTAINS "fish"; CONTAINS "Metolius"]'
        ) == ['Marcus']
        assert self._run(
            tree, 'People [CONTAINS "fish"; CONTAINS "goblin"]'
        ) == []

    def test_root_form_scans_all(self):
        tree = self._tree()
        assert self._run(tree, '[CONTAINS "fishing"]') == ['Marcus']

    def test_composes_with_where(self):
        # People.* — walk the subtree — filter by CONTAINS "rods" and WHERE
        src = (
            '# People\n'
            '## Marcus(retired; age: 62)\n'
            '"fly fishing"\n'
            '## Dana(active; age: 34)\n'
            '"river fishing weekly"\n'
        )
        tree = parse(src)
        node, _ = parse_query_expression(
            'People.* [CONTAINS "fishing"; WHERE Its.age > 40]'
        )
        results, _ = evaluate_query_with_emission(tree, node)
        assert [n.display_name for n in results] == ['Marcus']

    def test_terse044_missing_argument(self):
        _, diags = parse_query_expression('People [CONTAINS]')
        codes = [d.code for d in diags]
        assert 'TERSE044' in codes

    def test_terse044_unquoted_argument(self):
        _, diags = parse_query_expression('People [CONTAINS fishing]')
        codes = [d.code for d in diags]
        assert 'TERSE044' in codes

    def test_terse044_two_strings(self):
        _, diags = parse_query_expression('People [CONTAINS "a" "b"]')
        codes = [d.code for d in diags]
        assert 'TERSE044' in codes

    def test_matches_across_newlines_in_text_block(self):
        # Resolution #4: raw substring, byte-literal, including \n.
        src = (
            '# People\n'
            '## Marcus\n'
            '"""\n'
            'line one\n'
            'line two\n'
            '"""\n'
        )
        tree = parse(src)
        node, _ = parse_query_expression(
            'People [CONTAINS "line one\\nline two"]'
        )
        results, _ = evaluate_query_with_emission(tree, node)
        assert [n.display_name for n in results] == ['Marcus']


# ---------------------------------------------------------------------------
# D2 mixed-mode TERSE042
# ---------------------------------------------------------------------------

class TestMixedModeD2:
    def test_mixed_list_fires_terse042(self):
        p = Parser('# X\n## Kell(+saved; ending)\n')
        p.parse()
        codes = [d.code for d in p.diagnostics]
        assert 'TERSE042' in codes

    def test_mixed_list_applies_no_change(self):
        # Kell exists first with (a: 1); a mixed second decl must NOT
        # touch existing attrs.
        src = (
            '# X\n'
            '## Kell(a: 1; b: 2)\n'
            '## Kell(+saved; ending)\n'
        )
        tree = parse(src)
        kell = tree.X.Kell
        assert kell.get_identifier('a') == 1
        assert kell.get_identifier('b') == 2
        assert not kell.has_flag('saved')
        assert not kell.has_flag('ending')

    def test_line_structural_effects_survive(self):
        # Even though the mixed attr list is discarded, the node is
        # still created and subsequent lines still apply.
        src = (
            '# X\n'
            '## Kell(+saved; ending)\n'
            'note(hp: 5)\n'
        )
        tree = parse(src)
        assert tree.X.Kell is not None
        # child note under Kell was still parsed
        assert tree.X.Kell.get_child('note') is not None

    def test_merged_directive_rescues(self):
        # `[MERGED]` on the same line disables TERSE042; the attrs
        # apply as MODIFY-mode.
        src = (
            '# X\n'
            '## Kell(a: 1)\n'
            '## Kell(+saved; ending) [MERGED]\n'
        )
        p = Parser(src)
        p.parse()
        codes = [d.code for d in p.diagnostics]
        assert 'TERSE042' not in codes
        tree = StateTree.from_ast(Parser(src).parse())
        kell = tree.X.Kell
        assert kell.has_flag('saved')
        assert kell.has_flag('ending')
        assert kell.get_identifier('a') == 1

    def test_reopen_merge_across_two_source_decls_not_mixed(self):
        # Two separate source lines, each internally consistent
        # (one REPLACEMENT, one MODIFY). The parser merges into a
        # single AST node — but each source-line is judged separately.
        src = (
            '# X(a: 1; "raw1")\n'
            '# X(+a: 10; "raw2")\n'
        )
        p = Parser(src)
        p.parse()
        assert 'TERSE042' not in [d.code for d in p.diagnostics]

    def test_all_prefixed_still_modify(self):
        src = (
            '# X\n'
            '## Kell(a: 1; b: 2)\n'
            '## Kell(-a; +c: 3)\n'
        )
        tree = parse(src)
        kell = tree.X.Kell
        assert kell.get_identifier('a') is None
        assert kell.get_identifier('b') == 2
        assert kell.get_identifier('c') == 3


# ---------------------------------------------------------------------------
# D3 unquoted strings
# ---------------------------------------------------------------------------

class TestUnquotedStringsD3:
    def test_bare_word_after_colon_is_string(self):
        tree = parse('# X\n## Kell(class: fighter)\n')
        assert tree.X.Kell.get_identifier('class') == 'fighter'

    def test_multi_word_value_is_string(self):
        tree = parse('# X\n## Kell(location: New York, NY)\n')
        assert tree.X.Kell.get_identifier('location') == 'New York, NY'

    def test_two_words_that_look_like_error_are_string(self):
        tree = parse('# X\n## Kell(color: red flag)\n')
        assert tree.X.Kell.get_identifier('color') == 'red flag'

    def test_equality_with_quoted_form(self):
        a = parse('# X\n## Kell(class: fighter)\n').X.Kell.get_identifier('class')
        b = parse('# X\n## Kell(class: "fighter")\n').X.Kell.get_identifier('class')
        assert a == b == 'fighter'

    def test_typed_lexing_still_wins(self):
        tree = parse('# X\n## Kell(count: 5; alive: true; when: 07/08/2026)\n')
        kell = tree.X.Kell
        assert kell.get_identifier('count') == 5
        assert kell.get_identifier('alive') is True
        assert kell.get_identifier('when') == date(2026, 7, 8)


# ---------------------------------------------------------------------------
# D4 HAS predicate
# ---------------------------------------------------------------------------

class TestHasD4:
    def _tree(self):
        src = (
            '# Chars\n'
            '## Alice(fighter; hp: 25)\n'
            '## Bob(wizard; hp: 40; under_review)\n'
            '## Carol(healer; hp: 30; under review)\n'
        )
        return parse(src)

    def _run(self, tree, expr):
        node, diags = parse_query_expression(expr)
        assert not [d for d in diags if d.severity == "error"], diags
        results, _ = evaluate_query_with_emission(tree, node)
        return [n.display_name for n in results]

    def test_bare_word_rhs(self):
        assert self._run(self._tree(), 'Chars.* [WHERE Its HAS fighter]') == ['Alice']

    def test_quoted_multi_word_rhs(self):
        assert self._run(
            self._tree(), 'Chars.* [WHERE Its HAS "under review"]'
        ) == ['Bob', 'Carol']

    def test_bare_multi_word_rhs(self):
        # Bare word-run terminates at next operator/paren, so multi-word
        # is legal without quotes.
        assert self._run(
            self._tree(), 'Chars.* [WHERE Its HAS under review]'
        ) == ['Bob', 'Carol']

    def test_handle_normalization(self):
        # under_review ≡ under review after handleization.
        assert self._run(
            self._tree(), 'Chars.* [WHERE Its HAS under_review]'
        ) == ['Bob', 'Carol']

    def test_identifier_key_qualifies(self):
        # HAS reaches identifier keys too, not just flag/marker names.
        assert self._run(self._tree(), 'Chars.* [WHERE Its HAS hp]') == [
            'Alice', 'Bob', 'Carol',
        ]

    def test_composition_with_and(self):
        assert self._run(
            self._tree(),
            'Chars.* [WHERE Its HAS fighter AND Its.hp > 20]',
        ) == ['Alice']

    def test_composition_with_or(self):
        assert self._run(
            self._tree(),
            'Chars.* [WHERE Its HAS wizard OR Its HAS healer]',
        ) == ['Bob', 'Carol']

    def test_composition_with_parens(self):
        assert self._run(
            self._tree(),
            'Chars.* [WHERE (Its HAS fighter OR Its HAS wizard) AND Its.hp > 30]',
        ) == ['Bob']

    def test_absent_is_false_not_error(self):
        # HAS-missing = false silently.
        assert self._run(self._tree(), 'Chars.* [WHERE Its HAS unknown]') == []

    def test_has_rhs_never_typed_as_bool(self):
        # `HAS on` is a flag-name check for 'on', NOT boolean coercion.
        src = (
            '# Chars\n'
            '## Alice(on)\n'
            '## Bob(off)\n'
        )
        tree = parse(src)
        node, _ = parse_query_expression('Chars.* [WHERE Its HAS on]')
        results, _ = evaluate_query_with_emission(tree, node)
        assert [n.display_name for n in results] == ['Alice']


# ---------------------------------------------------------------------------
# D5 dangling references
# ---------------------------------------------------------------------------

class TestDanglingReferencesD5:
    def test_dangling_reference_emits_terse043_warning(self):
        src = (
            '# Places\n'
            '## Home\n'
            'gate @Places.Missing\n'
        )
        tree = parse(src)
        node, _ = parse_query_expression('Places.Home [REFERENCES]')
        diags: list = []
        results, _ = evaluate_query_with_emission(tree, node, diagnostics=diags)
        codes = [d.code for d in diags]
        assert 'TERSE043' in codes
        # The reference contributes no state — result is just Home.
        assert [getattr(n, 'display_name', None) for n in results] == ['Home']

    def test_no_diag_when_reference_resolves(self):
        src = (
            '# Places\n'
            '## Home\n'
            'gate @Places.Yard\n'
            '## Yard\n'
        )
        tree = parse(src)
        node, _ = parse_query_expression('Places.Home [REFERENCES]')
        diags: list = []
        evaluate_query_with_emission(tree, node, diagnostics=diags)
        assert 'TERSE043' not in [d.code for d in diags]

    def test_dangling_does_not_stop_processing(self):
        src = (
            '# Places\n'
            '## Home\n'
            'gate @Places.Missing\n'
            '## Yard\n'
        )
        tree = parse(src)
        node, _ = parse_query_expression('Places.Home [REFERENCES]')
        diags: list = []
        results, _ = evaluate_query_with_emission(tree, node, diagnostics=diags)
        # Home still emits; TERSE043 shows up alongside.
        assert 'TERSE043' in [d.code for d in diags]


# ---------------------------------------------------------------------------
# D6 ISO 8601 dates
# ---------------------------------------------------------------------------

class TestIso8601D6:
    def test_iso_date_lexes(self):
        v = parse_date_literal('2026-07-08')
        assert v == date(2026, 7, 8)

    def test_iso_datetime_hh_mm_lexes(self):
        v = parse_date_literal('2026-07-08T14:30')
        assert v == datetime(2026, 7, 8, 14, 30)

    def test_iso_datetime_hh_mm_ss_lexes(self):
        v = parse_date_literal('2026-07-08T14:30:45')
        assert v == datetime(2026, 7, 8, 14, 30, 45)

    def test_strict_zero_pad(self):
        # Resolution #5: `2026-7-8` does NOT match ISO shape.
        assert parse_date_literal('2026-7-8') is None
        assert not looks_like_date_literal('2026-7-8')

    def test_timezone_suffix_demotes_to_string(self):
        # Trailing Z / offset does NOT lex as datetime.
        assert parse_date_literal('2026-07-08T14:30Z') is None
        assert parse_date_literal('2026-07-08T14:30+02:00') is None

    def test_loose_mmddyyyy_still_valid(self):
        assert parse_date_literal('07/08/2026') == date(2026, 7, 8)

    def test_iso_lands_in_attribute(self):
        tree = parse('# X\n## Kell(when: 2026-07-08)\n')
        assert tree.X.Kell.get_identifier('when') == date(2026, 7, 8)

    def test_iso_datetime_lands_in_attribute(self):
        tree = parse('# X\n## Kell(when: 2026-07-08T14:30)\n')
        assert tree.X.Kell.get_identifier('when') == datetime(2026, 7, 8, 14, 30)

    def test_authored_iso_form_roundtrips(self):
        src = '# X\n## Kell(when: 2026-07-08)\n'
        tree = parse(src)
        # Fetch the wrapper via bracket access to reach raw_typed_value.
        attr = tree.X.Kell['when']
        assert _format_value(attr.value, attr.raw_typed_value) == '2026-07-08'

    def test_authored_mmddyyyy_still_roundtrips(self):
        src = '# X\n## Kell(when: 07/08/2026)\n'
        tree = parse(src)
        attr = tree.X.Kell['when']
        assert _format_value(attr.value, attr.raw_typed_value) == '07/08/2026'

    def test_mutated_value_canonicalizes_to_iso(self):
        # Freshly-constructed date has no raw → emits ISO.
        assert _format_value(date(2026, 7, 8)) == '2026-07-08'
        assert _format_value(datetime(2026, 7, 8, 14, 30, 45)) == '2026-07-08T14:30:45'

    def test_when_accepts_iso(self):
        src = (
            '# Log\n'
            '## Entry A(when: 2026-07-08)\n'
            '## Entry B(when: 07/09/2026)\n'
        )
        tree = parse(src)
        # WHEN filter with ISO date
        node, _ = parse_query_expression('Log.* [WHEN 2026-07-08]')
        results, _ = evaluate_query_with_emission(tree, node)
        assert [n.display_name for n in results] == ['Entry A']

    def test_date_vs_datetime_comparison_bare_is_midnight(self):
        # v2.6 D6: `bare date as 00:00:00 for datetime comparison`.
        src = (
            '# Log\n'
            '## A(t: 2026-07-08)\n'
            '## B(t: 2026-07-08T00:00)\n'
            '## C(t: 2026-07-08T12:00:00)\n'
        )
        tree = parse(src)
        # A (bare date == midnight of that day) compares equal to B.
        node, _ = parse_query_expression(
            'Log.* [WHERE Its.t == 2026-07-08T00:00]'
        )
        results, _ = evaluate_query_with_emission(tree, node)
        names = [n.display_name for n in results]
        assert 'A' in names and 'B' in names
        assert 'C' not in names


# ---------------------------------------------------------------------------
# D7 WHERE edge semantics
# ---------------------------------------------------------------------------

class TestWhereEdgesD7:
    def _tree(self):
        src = (
            '# Chars\n'
            '## Alice(hp: 25)\n'
            '## Bob(hp: 40; class: wizard)\n'
            '## Carol(hp: "unknown")\n'
        )
        return parse(src)

    def _run(self, tree, expr):
        node, diags = parse_query_expression(expr)
        assert not [d for d in diags if d.severity == "error"], diags
        results, _ = evaluate_query_with_emission(tree, node)
        return [n.display_name for n in results]

    def test_missing_attribute_yields_false_on_comparison(self):
        # Alice has no `class`. Comparison against absent is silently false.
        assert self._run(self._tree(), 'Chars.* [WHERE Its.class == "wizard"]') == ['Bob']

    def test_missing_attribute_and_equals_still_false(self):
        # Even `==` is false when the LHS is absent (per D7).
        assert self._run(self._tree(), 'Chars.* [WHERE Its.class == "fighter"]') == []

    def test_type_mismatch_is_silent_false(self):
        # Carol's hp is the string "unknown"; > 30 must silently drop.
        assert self._run(self._tree(), 'Chars.* [WHERE Its.hp > 30]') == ['Bob']

    def test_boolean_composition_proceeds(self):
        # false OR true still matches.
        assert self._run(
            self._tree(),
            'Chars.* [WHERE Its.class == "wizard" OR Its.hp > 20]',
        ) == ['Alice', 'Bob']

    def test_no_diagnostic_for_absent_or_mismatch(self):
        node, _ = parse_query_expression('Chars.* [WHERE Its.hp > 30]')
        diags: list = []
        evaluate_query_with_emission(self._tree(), node, diagnostics=diags)
        # D7 says silent — no diagnostic emitted for absent/mismatch.
        assert diags == []
