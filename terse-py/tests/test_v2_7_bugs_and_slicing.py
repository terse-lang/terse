"""v2.7 regression suite for Bug 2 (TERSE036 on bare trailing CAPS
directive after a query path), Bug 3 (pure-query placement/decl-only
directives now fail cleanly instead of crashing), and the FIRST n /
LAST n query-tail slicing feature.

Cross-references:
- BRIEF_object_attrs_and_slicing.md §"Bug 2", §"Bug 3", §"Feature".
- Bug 1 lives in ``test_v2_7_object_attr_mutations.py`` (separate matrix).
"""

import pytest

import terse_py as terse
from terse_py.parser import parse_query_expression


def _err_codes(diags) -> list[str]:
    return [d.code for d in diags if d.severity == "error"]


# ---------------------------------------------------------------------------
# Bug 2 — TERSE036 for bare trailing CAPS directive on a query path
# ---------------------------------------------------------------------------
#
# `? T.probe MOVED` used to silently absorb MOVED into the last name
# segment. Post-v2.7 it emits TERSE036 and drops the unit.


class TestBug2BareTrailingCapsOnQueryPath:
    @pytest.mark.parametrize("keyword", [
        "MOVED", "NEW", "FILL", "REMOVED", "MERGED",
        "AS", "WAS", "APPEND", "CONTAINERS", "REFERENCES",
        "WHERE", "WHEN", "DEPTH", "CONTAINS",
        "FIRST", "LAST", "BEFORE", "AFTER",
    ])
    def test_bare_trailing_caps_directive_fires_terse036(self, keyword):
        _, diags = parse_query_expression(f"? T.probe {keyword}")
        assert "TERSE036" in _err_codes(diags), keyword

    def test_reserved_directive_keyword_also_fires(self):
        """Reserved-for-future keywords still count as CAPS directives —
        their appearance after the path is a migration trap too."""
        _, diags = parse_query_expression("? T.probe FUZZY")
        assert "TERSE036" in _err_codes(diags)

    def test_legit_path_segment_names_still_parse(self):
        """Legit multi-word names whose trailing token isn't a directive
        keyword still parse as one segment."""
        node, diags = parse_query_expression("? T.probe status ok")
        assert not _err_codes(diags)
        assert node.path.segments[-1].value == "probe status ok"

    def test_interior_caps_word_is_still_name_text(self):
        """CAPS in the middle of a name doesn't trigger TERSE036 —
        only the LAST whitespace-separated token is inspected."""
        node, diags = parse_query_expression("? T.probe MOVED status")
        assert not _err_codes(diags)
        assert node.path.segments[-1].value == "probe MOVED status"

    def test_dropped_unit_produces_empty_query(self):
        """The 'unit is dropped' contract: the parser hands back an
        empty QueryNode so downstream callers don't blow up on the
        malformed path — the diagnostic carries the failure."""
        from terse_py.ast_nodes import QueryNode
        node, _ = parse_query_expression("? T.probe MOVED")
        assert isinstance(node, QueryNode)
        assert node.path.segments == []

    def test_terse036_message_directs_author_to_tail_form(self):
        _, diags = parse_query_expression("? T.probe MOVED")
        msg = next(d.message for d in diags if d.code == "TERSE036")
        assert "[MOVED]" in msg


# ---------------------------------------------------------------------------
# Bug 3 — pure-query placement / decl-only directives fail cleanly
# ---------------------------------------------------------------------------
#
# Pre-v2.7 `? Characters.* [LAST]` crashed with
# `AttributeError: 'DeclCommandNode' object has no attribute 'directives'`
# surfaced as TERSE_SYS_001. Post-v2.7 it emits a clean TERSE_QUERY_ERR.


class TestBug3PureQueryDeclOnlyDirectives:
    def _tree(self):
        return terse.parse("# Characters\n## Kell\n## Rin\n## Ash\n")

    @pytest.mark.parametrize("directive", [
        "[FIRST]", "[LAST]", "[BEFORE Kell]", "[AFTER Ash]",
        "[MOVED]", "[NEW]", "[FILL]", "[AS NewName]",
        "[REMOVED]",
    ])
    def test_pure_query_with_decl_only_directive_raises_clean_error(self, directive):
        with pytest.raises(terse.TerseError) as ex:
            terse.query(self._tree(), f"? Characters.* {directive}")
        assert ex.value.code == "TERSE_QUERY_ERR"

    def test_pure_query_with_decl_only_directive_does_not_crash(self):
        """The pre-fix crash surfaced through TERSE_SYS_001 — any exception
        other than TerseError is a regression."""
        try:
            terse.query(self._tree(), "? Characters.* [LAST]")
        except terse.TerseError:
            pass  # expected
        except Exception as e:
            pytest.fail(
                f"pure-query placement crashed the engine: "
                f"{type(e).__name__}: {e}"
            )

    def test_decl_command_bare_placement_still_works(self):
        """The reverse invariant: bare `[FIRST]` / `[LAST]` on a
        decl-command in landing position remains a legal placement
        directive."""
        # Not a pure query — this is a decl-command inside a container.
        src = "# Src\n## A\n## B\n## C\n# Dst\n? Src.* [LAST]\n"
        tree = terse.parse(src)
        # No crash, Dst got the three children.
        assert [c.display_name for c in tree.Dst.children] == ["A", "B", "C"]

    def test_declaration_bare_placement_still_works(self):
        """Bare `[FIRST]` on a plain declaration is a placement anchor
        and still functions — the guard is scoped to pure-query
        callers only."""
        src = "# T\n## A\n## B\n## C\n## D [FIRST]\n"
        tree = terse.parse(src)
        assert [c.display_name for c in tree.T.children][0] == "D"


# ---------------------------------------------------------------------------
# Feature — FIRST n / LAST n slicing on query match-sets
# ---------------------------------------------------------------------------


def _log_tree(n: int = 6) -> terse.StateTree:
    """Build a canonical ordered-log tree with `n` records for slicing
    tests: Log.Records has r1…rn in state order."""
    body = "".join(f"r{i}\n" for i in range(1, n + 1))
    return terse.parse(f"# Log\n## Records\n{body}")


class TestSliceInPureQuery:
    def test_last_n_returns_final_n_in_state_order(self):
        tree = _log_tree(6)
        result = terse.query(tree, "? Log.Records.* [LAST 3]")
        assert [n.display_name for n in result] == ["r4", "r5", "r6"]

    def test_first_n_returns_initial_n_in_state_order(self):
        tree = _log_tree(6)
        result = terse.query(tree, "? Log.Records.* [FIRST 3]")
        assert [n.display_name for n in result] == ["r1", "r2", "r3"]

    def test_n_greater_than_match_count_returns_whole_set(self):
        """Brief pin: n > count → whole set, no error."""
        tree = _log_tree(3)
        result = terse.query(tree, "? Log.Records.* [LAST 100]")
        assert [n.display_name for n in result] == ["r1", "r2", "r3"]

    def test_first_n_equals_match_count_returns_whole_set(self):
        tree = _log_tree(4)
        result = terse.query(tree, "? Log.Records.* [FIRST 4]")
        assert [n.display_name for n in result] == ["r1", "r2", "r3", "r4"]


class TestSliceMalformed:
    def _tree(self):
        return _log_tree(4)

    @pytest.mark.parametrize("bad_arg", ["0", "-1", "abc", "1.5", "-100"])
    def test_malformed_slice_count_raises_terse_query_err(self, bad_arg):
        with pytest.raises(terse.TerseError) as ex:
            terse.query(self._tree(), f"? Log.Records.* [LAST {bad_arg}]")
        assert ex.value.code == "TERSE_QUERY_ERR"

    def test_both_slices_in_one_tail_rejected(self):
        with pytest.raises(terse.TerseError) as ex:
            terse.query(
                self._tree(), "? Log.Records.* [FIRST 2; LAST 2]",
            )
        assert ex.value.code == "TERSE_QUERY_ERR"

    def test_duplicate_slice_kind_rejected(self):
        with pytest.raises(terse.TerseError) as ex:
            terse.query(
                self._tree(), "? Log.Records.* [FIRST 2; FIRST 3]",
            )
        assert ex.value.code == "TERSE_QUERY_ERR"


class TestSliceComposesWithFilters:
    def test_where_then_slice_order(self):
        """Slice runs AFTER WHERE — the brief's filter-then-slice order.
        Verify by picking a WHERE that shrinks the set: only records
        marked ``active`` survive, then LAST 2 of THOSE."""
        src = "# Rec\n"
        src += "r1(active)\nr2\nr3(active)\nr4\nr5(active)\nr6(active)\n"
        tree = terse.parse(src)
        result = terse.query(tree, "? Rec.* [WHERE Its.active; LAST 2]")
        assert [n.display_name for n in result] == ["r5", "r6"]

    def test_when_then_slice_order(self):
        src = "# Log\n"
        src += "e1(at: 2023-01-01)\ne2(at: 2024-01-01)\ne3(at: 2024-06-01)\n"
        tree = terse.parse(src)
        result = terse.query(tree, "? Log.* [WHEN 2024; FIRST 1]")
        assert [n.display_name for n in result] == ["e2"]

    def test_contains_then_slice_order(self):
        src = "# Log\n"
        src += 'e1(tag: alpha)\ne2(tag: bravo)\ne3(tag: alpha)\ne4(tag: alpha)\n'
        tree = terse.parse(src)
        result = terse.query(tree, '? Log.* [CONTAINS "alpha"; LAST 2]')
        assert [n.display_name for n in result] == ["e3", "e4"]


class TestSliceComposesWithDepth:
    def test_slice_with_depth_bounds_subtree_emission(self):
        """DEPTH bounds each match's emitted subtree; slice bounds the
        match set. They compose."""
        src = (
            "# Log\n"
            "## A\nchildA1\nchildA2\n"
            "## B\nchildB1\n"
            "## C\nchildC1\n"
            "## D\nchildD1\n"
        )
        tree = terse.parse(src)
        result = terse.query(tree, "? Log.* [LAST 2; DEPTH 2]")
        names = [n.display_name for n in result]
        # Slice picks the last 2 containers (C and D), DEPTH 2 walks each
        # + immediate children.
        assert "C" in names and "D" in names
        assert "childC1" in names and "childD1" in names
        # A and B are excluded by the slice.
        assert "A" not in names and "B" not in names


class TestSliceInDeclCommand:
    def test_moved_with_last_moves_only_the_slice(self):
        """Brief motivating case: `[LAST n; MOVED]` moves the last n
        matches."""
        src = "# Src\n## A\n## B\n## C\n## D\n# Dst\n? Src.* [LAST 2; MOVED]\n"
        tree = terse.parse(src)
        assert [c.display_name for c in tree.Src.children] == ["A", "B"]
        assert [c.display_name for c in tree.Dst.children] == ["C", "D"]

    def test_as_with_slice_of_one_renames_that_match(self):
        """AS requires a single match; LAST 1 satisfies that constraint
        and lets AS re-name the sole surviving match."""
        src = "# Src\n## A\n## B\n## C\n# Dst\n? Src.* [LAST 1; AS Renamed]\n"
        tree = terse.parse(src)
        assert "Renamed" in [c.display_name for c in tree.Dst.children]

    def test_as_with_slice_greater_than_one_still_errors(self):
        """AS's single-match constraint is enforced AFTER the slice runs,
        so a slice of 2 with AS still trips the guard."""
        src = "# Src\n## A\n## B\n## C\n# Dst\n? Src.* [LAST 2; AS Renamed]\n"
        with pytest.raises(terse.TerseError) as ex:
            terse.parse(src)
        assert ex.value.code == "TERSE_QUERY_ERR"


class TestSliceMultiExpression:
    def test_slice_applies_per_query_line(self):
        """Multi-expression: each query line's slice applies to that
        line's match set before any union. This test exercises two
        separate query lines under different landing containers."""
        src = (
            "# LogA\nr1\nr2\nr3\n"
            "# LogB\ne1\ne2\ne3\n"
            "# DstA\n? LogA.* [LAST 2; MOVED]\n"
            "# DstB\n? LogB.* [FIRST 1; MOVED]\n"
        )
        tree = terse.parse(src)
        assert [c.display_name for c in tree.DstA.children] == ["r2", "r3"]
        assert [c.display_name for c in tree.DstB.children] == ["e1"]


class TestSliceParserShape:
    """Slice must NOT trip TERSE034 (multiple placement directives) —
    the parser distinguishes slice from placement per-segment."""

    def test_slice_plus_placement_composes_no_terse034(self):
        # slice + BEFORE = one slice + one placement; not two placements.
        node, diags = parse_query_expression(
            "? Src [LAST 2; BEFORE X]"
        )
        codes = _err_codes(diags)
        # Not TERSE034; may raise TERSE_QUERY_ERR because BEFORE is
        # decl-only in pure-query context. Either way, TERSE034 is not
        # what we expect.
        assert "TERSE034" not in codes

    def test_bare_first_still_placement_in_decl_command(self):
        """Bare `[FIRST]` on a query INSIDE a container is still routed
        as a decl-command placement — not silently promoted to a slice."""
        src = "# Src\n## A\n# Dst\n? Src.* [FIRST]\n"
        # Parses cleanly; the decl-command applies at landing.
        tree = terse.parse(src)
        assert "A" in [c.display_name for c in tree.Dst.children]
