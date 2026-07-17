"""Phase 1.7 — read-only directive execution and trailing depth-bound capping.

Tests verify that ``api.query`` actually filters/expands/caps results based
on the WHERE / REFERENCES / CONTAINERS / WHEN directives and trailing
depth bounds. Both the pure-query path and the in-place expansion funnel
through ``_query_eval.evaluate_query`` / ``evaluate_in_place``.
"""

from __future__ import annotations

import pytest

import terse_py as terse


# ---------------------------------------------------------------------------
# WHERE — predicate evaluator
# ---------------------------------------------------------------------------

class TestWhereExecution:
    """WHERE filters matches by predicate over each match's attributes."""

    @pytest.fixture
    def items_tree(self):
        return terse.parse(
            "# Items\n"
            "## sword(damage: 5)\n"
            "## axe(damage: 30)\n"
            "## bow(damage: 15)\n"
        )

    @pytest.fixture
    def char_tree(self):
        return terse.parse(
            "# Characters\n"
            '## alice(status: "active"; level: 5)\n'
            '## bob(status: "inactive"; level: 3)\n'
            '## carol(status: "active"; level: 7)\n'
        )

    def test_where_filters_by_int_equality(self, items_tree):
        results = terse.query(items_tree, "? Items.* [WHERE Its.damage == 30]")
        names = [r.display_name for r in results]
        assert names == ["axe"]

    def test_where_filters_by_int_greater(self, items_tree):
        results = terse.query(items_tree, "? Items.* [WHERE Its.damage > 10]")
        names = sorted(r.display_name for r in results)
        assert names == ["axe", "bow"]

    def test_where_filters_by_int_less_equal(self, items_tree):
        results = terse.query(items_tree, "? Items.* [WHERE Its.damage <= 15]")
        names = sorted(r.display_name for r in results)
        assert names == ["bow", "sword"]

    def test_where_filters_by_string_equality(self, char_tree):
        results = terse.query(
            char_tree, '? Characters.* [WHERE Its["status"] == "active"]'
        )
        names = sorted(r.display_name for r in results)
        assert names == ["alice", "carol"]

    def test_where_its_indexer_and_dot_equivalent(self, char_tree):
        a = terse.query(char_tree, '? Characters.* [WHERE Its.status == "active"]')
        b = terse.query(char_tree, '? Characters.* [WHERE Its["status"] == "active"]')
        assert sorted(r.display_name for r in a) == sorted(r.display_name for r in b)

    def test_where_bare_attr_name_works(self, char_tree):
        # Bare attribute name (no Its prefix) must also resolve.
        results = terse.query(char_tree, '? Characters.* [WHERE status == "active"]')
        names = sorted(r.display_name for r in results)
        assert names == ["alice", "carol"]

    def test_where_missing_attribute_drops_match(self):
        tree = terse.parse(
            "# Items\n"
            "## sword(damage: 5)\n"
            "## stone\n"  # no damage attribute
            "## bow(damage: 15)\n"
        )
        results = terse.query(tree, "? Items.* [WHERE Its.damage > 0]")
        names = sorted(r.display_name for r in results)
        assert names == ["bow", "sword"]

    def test_where_type_mismatch_returns_false(self, items_tree):
        # int == string: per spec §4 always false (no coercion).
        results = terse.query(items_tree, '? Items.* [WHERE Its.damage == "30"]')
        assert results == []

    def test_where_logical_and(self, items_tree):
        results = terse.query(
            items_tree, "? Items.* [WHERE Its.damage > 5 AND Its.damage < 20]"
        )
        names = [r.display_name for r in results]
        assert names == ["bow"]

    def test_where_logical_or(self, items_tree):
        results = terse.query(
            items_tree, "? Items.* [WHERE Its.damage == 5 OR Its.damage == 30]"
        )
        names = sorted(r.display_name for r in results)
        assert names == ["axe", "sword"]

    def test_where_logical_not(self, char_tree):
        results = terse.query(
            char_tree, '? Characters.* [WHERE NOT Its.status == "active"]'
        )
        names = [r.display_name for r in results]
        assert names == ["bob"]

    def test_where_malformed_emits_diagnostic(self, items_tree):
        with pytest.raises(terse.TerseError) as ei:
            terse.query(items_tree, "? Items.* [WHERE Its.damage >>>>]")
        assert ei.value.code == "TERSE024"


# ---------------------------------------------------------------------------
# REFERENCES — one-hop @-target expansion
# ---------------------------------------------------------------------------

class TestReferencesExecution:
    """REFERENCES expands the result set to include @-resolved targets.

    Per ``DeclarativeExpander.References.cs``, the C# expansion is one-hop
    only: references found on the *original* matches are resolved. We do
    not recursively walk references-of-references.
    """

    def test_references_includes_resolved_target(self):
        tree = terse.parse(
            "# Characters\n"
            "## Hero(level: 5)\n"
            "partner @Characters.Sidekick\n"
            "## Sidekick(level: 3)\n"
        )
        results = terse.query(tree, "? Characters.Hero [REFERENCES]")
        names = sorted(r.display_name for r in results)
        assert "Hero" in names
        assert "Sidekick" in names

    def test_references_unresolved_skipped(self):
        # Hero references a non-existent target; should silently skip.
        tree = terse.parse(
            "# Characters\n"
            "## Hero(level: 5)\n"
            "partner @Characters.Ghost\n"
        )
        results = terse.query(tree, "? Characters.Hero [REFERENCES]")
        names = [r.display_name for r in results]
        assert names == ["Hero"]

    def test_references_dedupes_with_existing_match(self):
        # Both Hero and Sidekick are matched by `?Characters.*`; REFERENCES
        # must not duplicate Sidekick when expanding Hero's reference.
        tree = terse.parse(
            "# Characters\n"
            "## Hero(level: 5)\n"
            "partner @Characters.Sidekick\n"
            "## Sidekick(level: 3)\n"
        )
        results = terse.query(tree, "? Characters.* [REFERENCES]")
        names = [r.display_name for r in results]
        assert names.count("Sidekick") == 1

    def test_references_one_hop_not_recursive(self):
        """C# behavior is one-hop. Verify we match it.

        Hero -> Sidekick -> Mentor. Querying Hero REFERENCES adds Sidekick
        but NOT Mentor (one-hop only).
        """
        tree = terse.parse(
            "# Characters\n"
            "## Hero(level: 5)\n"
            "partner @Characters.Sidekick\n"
            "## Sidekick(level: 3)\n"
            "advisor @Characters.Mentor\n"
            "## Mentor(level: 9)\n"
        )
        results = terse.query(tree, "? Characters.Hero [REFERENCES]")
        names = sorted(r.display_name for r in results)
        assert "Hero" in names
        assert "Sidekick" in names
        assert "Mentor" not in names


# ---------------------------------------------------------------------------
# CONTAINERS — drop Object/text from results
# ---------------------------------------------------------------------------

class TestContainersFilter:
    """CONTAINERS keeps only Container nodes."""

    def test_containers_drops_objects(self):
        tree = terse.parse(
            "# World\n"
            "## Region\n"
            "## Other\n"
            "city\n"          # object child of World
            "mountain\n"      # object child of World
        )
        # `World.*` matches Region, Other, city, mountain. CONTAINERS drops objs.
        results = terse.query(tree, "? World.* [CONTAINERS]")
        kinds = [type(r).__name__ for r in results]
        assert all(k == "Container" for k in kinds)
        names = sorted(r.display_name for r in results)
        assert names == ["Other", "Region"]

    def test_containers_keeps_subcontainers(self):
        tree = terse.parse(
            "# Places\n"
            "## Resort\n"
            "### Pool\n"
            "### Lobby\n"
            "guest book\n"  # object child of Lobby
        )
        results = terse.query(tree, "? Places.Resort.* [CONTAINERS]")
        kinds = [type(r).__name__ for r in results]
        names = sorted(r.display_name for r in results)
        assert all(k == "Container" for k in kinds)
        assert names == ["Lobby", "Pool"]


# ---------------------------------------------------------------------------
# WHEN — temporal filter
# ---------------------------------------------------------------------------

class TestWhenTemporal:
    """WHEN matches against any datetime-typed identifier attribute."""

    @pytest.fixture
    def events_tree(self):
        # Note: TERSE date literal is MM/DD/YYYY (zero-padded), parsed in
        # semantic.parse_value to a Python date.
        return terse.parse(
            "# Events\n"
            "## E1(when: 04/01/2023)\n"
            "## E2(when: 05/15/2023)\n"
            "## E3(when: 03/01/2022)\n"
            "## E4(when: 12/31/2024)\n"
        )

    def test_when_year_only(self, events_tree):
        results = terse.query(events_tree, "? Events.* [WHEN 2023]")
        names = sorted(r.display_name for r in results)
        assert names == ["E1", "E2"]

    def test_when_month_year(self, events_tree):
        results = terse.query(events_tree, "? Events.* [WHEN May 2023]")
        names = [r.display_name for r in results]
        assert names == ["E2"]

    def test_when_full_date(self, events_tree):
        results = terse.query(events_tree, "? Events.* [WHEN 3/1/2022]")
        names = [r.display_name for r in results]
        assert names == ["E3"]

    def test_when_month_abbreviation(self, events_tree):
        results = terse.query(events_tree, "? Events.* [WHEN Apr 2023]")
        names = [r.display_name for r in results]
        assert names == ["E1"]

    def test_when_month_case_insensitive(self, events_tree):
        results = terse.query(events_tree, "? Events.* [WHEN MAY 2023]")
        names = [r.display_name for r in results]
        assert names == ["E2"]
        results = terse.query(events_tree, "? Events.* [WHEN may 2023]")
        names = [r.display_name for r in results]
        assert names == ["E2"]

    def test_when_no_date_attrs_drops_match(self):
        tree = terse.parse(
            "# Events\n"
            "## E1(when: 04/01/2023)\n"
            '## E2(name: "no date")\n'
        )
        results = terse.query(tree, "? Events.* [WHEN 2023]")
        names = [r.display_name for r in results]
        assert names == ["E1"]

    def test_when_malformed_emits_diagnostic(self, events_tree):
        with pytest.raises(terse.TerseError) as ei:
            terse.query(events_tree, "? Events.* [WHEN Foozle]")
        assert ei.value.code == "TERSE025"


# ---------------------------------------------------------------------------
# Trailing depth bound — cap subtree emission
# ---------------------------------------------------------------------------

class TestDepthBound:
    """Trailing `#` / `##` caps subtree emission to N levels of descendants."""

    @pytest.fixture
    def depth_tree(self):
        # Build a tree with explicit depth so we can count.
        # Root: A
        #   A.B
        #     A.B.C
        #       A.B.C.D
        return terse.parse(
            "# A\n"
            "## B\n"
            "### C\n"
            "#### D\n"
            "# E\n"
            "## F\n"
        )

    def test_depth_one_caps_at_one_level(self, depth_tree):
        # `? A.B.#` = B + 1 level (C). Exclude D.
        results = terse.query(depth_tree, "? A.B [DEPTH 1]")
        names = sorted(r.display_name for r in results)
        assert names == ["B", "C"]

    def test_depth_two_caps_at_two_levels(self, depth_tree):
        # `? A.B.##` = B + 2 levels (C + D).
        results = terse.query(depth_tree, "? A.B [DEPTH 2]")
        names = sorted(r.display_name for r in results)
        assert names == ["B", "C", "D"]

    def test_root_depth_one_emits_root_only(self, depth_tree):
        # `? #` = roots only (A and E). No children.
        results = terse.query(depth_tree, "? [DEPTH 1]")
        names = sorted(r.display_name for r in results)
        assert names == ["A", "E"]

    def test_root_depth_two(self, depth_tree):
        # `? ##` = roots + 1 level of children (A, B, E, F).
        results = terse.query(depth_tree, "? [DEPTH 2]")
        names = sorted(r.display_name for r in results)
        assert names == ["A", "B", "E", "F"]

    def test_depth_in_in_place_query(self):
        # In-place expansion must respect the depth cap when cloning the
        # matched subtree under the target. ``? Source.##`` matches
        # Source (single literal segment), so per spec §7a the entire
        # literal prefix is stripped — but Source IS the match itself,
        # not a prefix, so it lands under target.  Source's subtree
        # under the target must be capped at depth 2 (2 levels of
        # descendants beyond Source).
        src = (
            "# Source\n"
            "## L1\n"
            "### L2\n"
            "#### L3\n"
            "##### L4\n"
            "\n"
            "# Mirror\n"
            "? Source [DEPTH 2]\n"
        )
        tree = terse.parse(src)
        mirror = tree.Mirror
        # Source itself lands under Mirror (it is the matched base).
        # Phase 2: bracket access is attribute-only — children go via dot.
        assert mirror.get_child("Source") is not None
        placed_source = mirror.Source
        assert placed_source.get_child("L1") is not None
        l1 = placed_source.L1
        assert l1.get_child("L2") is not None
        # Depth cap: depth=2 → Source + 2 levels (L1 at depth 1, L2 at
        # depth 2). L3 is at depth 3 — must be cut off.
        l2 = l1.L2
        assert l2.get_child("L3") is None

    def test_trailing_wildcard_not_a_depth_bound(self, depth_tree):
        # ? A.* yields A's children (B), not depth-bounded.
        results = terse.query(depth_tree, "? A.*")
        names = [r.display_name for r in results]
        assert names == ["B"]
        # Compare with depth-1 form which includes A itself.
        results_depth = terse.query(depth_tree, "? A [DEPTH 1]")
        names_depth = sorted(r.display_name for r in results_depth)
        assert names_depth == ["A", "B"]


# ---------------------------------------------------------------------------
# Directive composition
# ---------------------------------------------------------------------------

class TestDirectiveCombination:
    """Compound directive forms — applied as conjunctive filters."""

    @pytest.fixture
    def char_tree(self):
        return terse.parse(
            "# Characters\n"
            '## alice(status: "active"; level: 5)\n'
            "partner @Characters.bob\n"
            '## bob(status: "inactive"; level: 3)\n'
            '## carol(status: "active"; level: 7)\n'
        )

    def test_where_then_references(self, char_tree):
        # WHERE filters to active chars (alice, carol). REFERENCES then
        # walks references on those — alice points at bob, so bob joins.
        results = terse.query(
            char_tree,
            '? Characters.* [WHERE Its["status"] == "active"; REFERENCES]',
        )
        names = sorted(r.display_name for r in results)
        assert "alice" in names
        assert "carol" in names
        assert "bob" in names

    def test_where_then_containers(self):
        # WHERE filters; CONTAINERS drops objects (none here, all containers).
        tree = terse.parse(
            "# Items\n"
            "## sword(damage: 30)\n"
            "## axe(damage: 5)\n"
        )
        results = terse.query(
            tree, "? Items.* [WHERE Its.damage > 10; CONTAINERS]"
        )
        names = [r.display_name for r in results]
        assert names == ["sword"]

    def test_where_and_when(self):
        tree = terse.parse(
            "# Events\n"
            "## E1(when: 04/01/2023; level: 5)\n"
            "## E2(when: 04/01/2023; level: 1)\n"
            "## E3(when: 04/01/2022; level: 5)\n"
        )
        results = terse.query(
            tree, "? Events.* [WHERE Its.level == 5; WHEN 2023]"
        )
        names = [r.display_name for r in results]
        assert names == ["E1"]

    def test_references_and_containers_invalid_combo(self, char_tree):
        # Per spec §8 directive compatibility table: REFERENCES + CONTAINERS
        # is mutually exclusive. We raise TERSE_QUERY_ERR at evaluator time.
        with pytest.raises(terse.TerseError) as ei:
            terse.query(char_tree, "? Characters.* [REFERENCES; CONTAINERS]")
        assert ei.value.code == "TERSE_QUERY_ERR"


# ---------------------------------------------------------------------------
# Round-2 Fix #1: whitespace required after '?' in pure queries
# ---------------------------------------------------------------------------

class TestQueryWhitespaceRequired:
    """`?` followed immediately by a non-whitespace byte is TERSE_QUERY_ERR.

    Bare `?` (followed by EOL) and `?` followed by a space or tab are
    still legal — see spec/syntax/02-grammar.md §6 (`QueryExpr = WS1 …`).
    The lexer drops the line; the CLI returns the error in diagnostics.
    """

    def test_lexer_rejects_question_hash(self):
        from terse_py.lexer import Lexer
        # v2.5: `?#` still fails on the whitespace-after-`?` rule; the
        # `#` byte itself would additionally fail as TERSE037 (legacy
        # depth marker) if it survived that far. The whitespace guard
        # fires first, so we still see TERSE_QUERY_ERR here.
        lex = Lexer("?#")
        lex.tokenize_lines()
        assert any(d.code == "TERSE_QUERY_ERR" for d in lex.diagnostics)

    def test_lexer_rejects_question_star(self):
        from terse_py.lexer import Lexer
        lex = Lexer("?*")
        lex.tokenize_lines()
        assert any(d.code == "TERSE_QUERY_ERR" for d in lex.diagnostics)

    def test_lexer_rejects_question_name(self):
        from terse_py.lexer import Lexer
        lex = Lexer("?Foo")
        lex.tokenize_lines()
        assert any(d.code == "TERSE_QUERY_ERR" for d in lex.diagnostics)

    def test_lexer_accepts_question_space_depth(self):
        """v2.5 D3.1: root-form depth via the `[DEPTH n]` tail parses
        cleanly (`? [DEPTH 1]` replaces the retired `? #` sugar)."""
        from terse_py.lexer import Lexer
        lex = Lexer("? [DEPTH 1]")
        lex.tokenize_lines()
        assert not any(
            d.code == "TERSE_QUERY_ERR" for d in lex.diagnostics
        )

    def test_lexer_accepts_bare_question(self):
        from terse_py.lexer import Lexer
        lex = Lexer("?\n")
        lex.tokenize_lines()
        assert not any(
            d.code == "TERSE_QUERY_ERR" for d in lex.diagnostics
        )

    def test_lexer_accepts_question_tab_depth(self):
        """v2.5: whitespace after `?` may be a tab; TERSE_QUERY_ERR only
        fires on non-whitespace. `? \\t[DEPTH 1]` is legal."""
        from terse_py.lexer import Lexer
        lex = Lexer("?\t[DEPTH 1]")
        lex.tokenize_lines()
        assert not any(
            d.code == "TERSE_QUERY_ERR" for d in lex.diagnostics
        )
