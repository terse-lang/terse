"""v2.5 D3 — Query directives in the ``[...]`` tail.

Conformance suite for the D3 dispatch:

- ``[DEPTH n]`` replaces the retired ``.#``/``.##``/``.###`` sugar
  (D3.1). Root form counts total levels from root; path form counts
  levels under the base.
- Legacy ``.#`` in a query path is a hard TERSE037 error; TERSE007
  retired (D3.1).
- Bare-CAPS directives after a query path are no longer recognized;
  query directives arrive exclusively via the tail (D3.2).
- ``DEPTH + MOVED`` is rejected with TERSE038 (D3.3) — the prior
  silent-truncating-move behavior would destroy descendants below
  the cap and is prevented by a regression assertion here.

Every test carries a ``BEFORE:`` / ``APPLY:`` / ``AFTER:`` note when
it exercises state; parse-only checks name their spec anchor in
``SPEC_2_5_DELTA.md``.
"""

from __future__ import annotations

import pytest

import terse_py as terse
from terse_py.api import validate
from terse_py.ast_nodes import (
    DeclCommandNode,
    MutationDirectiveKind,
    QueryDirectiveKind,
    QueryNode,
)
from terse_py.parser import parse_query_expression


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _diag_codes(source: str) -> list[str]:
    return [d.code for d in validate(source)]


def _query_codes(expr: str) -> list[str]:
    _, diags = parse_query_expression(expr)
    return [d.code for d in diags]


# ---------------------------------------------------------------------------
# D3.1 — [DEPTH n] semantics (root form / path form)
# ---------------------------------------------------------------------------


class TestDepthTailRootForm:
    """``? [DEPTH n]`` — counts total levels from root; 1 = roots only."""

    @pytest.fixture
    def tree(self):
        # Root A
        #   A.B
        #     A.B.C
        #       A.B.C.D
        # Root E
        #   E.F
        return terse.parse(
            "# A\n"
            "## B\n"
            "### C\n"
            "#### D\n"
            "# E\n"
            "## F\n"
        )

    def test_depth_1_root_form_is_roots_only(self, tree):
        """`? [DEPTH 1]` = roots only (A, E). No children."""
        results = terse.query(tree, "? [DEPTH 1]")
        names = sorted(r.display_name for r in results)
        assert names == ["A", "E"]

    def test_depth_2_root_form_is_roots_plus_one_level(self, tree):
        """`? [DEPTH 2]` = roots + 1 level of children (A, B, E, F)."""
        results = terse.query(tree, "? [DEPTH 2]")
        names = sorted(r.display_name for r in results)
        assert names == ["A", "B", "E", "F"]

    def test_depth_3_root_form_reaches_two_levels_down(self, tree):
        """`? [DEPTH 3]` = roots + 2 levels (A, B, C, E, F)."""
        results = terse.query(tree, "? [DEPTH 3]")
        names = sorted(r.display_name for r in results)
        assert names == ["A", "B", "C", "E", "F"]


class TestDepthTailPathForm:
    """``? Path [DEPTH n]`` — counts levels UNDER the base."""

    @pytest.fixture
    def tree(self):
        # A
        #   A.B
        #     A.B.C
        #       A.B.C.D
        return terse.parse(
            "# A\n"
            "## B\n"
            "### C\n"
            "#### D\n"
        )

    def test_depth_1_path_form_is_base_plus_one_level(self, tree):
        """`? A.B [DEPTH 1]` = B + 1 level (C). Excludes D."""
        results = terse.query(tree, "? A.B [DEPTH 1]")
        names = sorted(r.display_name for r in results)
        assert names == ["B", "C"]

    def test_depth_2_path_form_is_base_plus_two_levels(self, tree):
        """`? A.B [DEPTH 2]` = B + 2 levels (C + D)."""
        results = terse.query(tree, "? A.B [DEPTH 2]")
        names = sorted(r.display_name for r in results)
        assert names == ["B", "C", "D"]


class TestDepthTailInPlaceQuery:
    """``[DEPTH n]`` on an in-place expansion caps the cloned subtree."""

    def test_depth_2_caps_cloned_subtree(self):
        """In-place expansion of ``? Source [DEPTH 2]`` under Mirror
        keeps Source, L1, L2 and cuts L3."""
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
        placed = mirror.get_child("Source")
        assert placed is not None
        l1 = placed.get_child("L1")
        assert l1 is not None
        l2 = l1.get_child("L2")
        assert l2 is not None
        # L3 is at depth 3 under Source — cut off by DEPTH 2.
        assert l2.get_child("L3") is None


# ---------------------------------------------------------------------------
# D3.1 — TERSE037 hard error on legacy `.#` / `.##` / `.###`
# ---------------------------------------------------------------------------


class TestTerse037LegacyDepthMarker:
    """The trailing ``.#`` / ``.##`` / ``.###`` sugar retired in v2.5.
    Mid-path or trailing, every occurrence fires TERSE037."""

    def test_trailing_single_hash_fires_terse037(self):
        assert "TERSE037" in _query_codes("? Places.#")

    def test_trailing_double_hash_fires_terse037(self):
        assert "TERSE037" in _query_codes("? Places.##")

    def test_trailing_triple_hash_fires_terse037(self):
        assert "TERSE037" in _query_codes("? Places.###")

    def test_mid_path_hash_fires_terse037(self):
        assert "TERSE037" in _query_codes("? Places.##.Bucket")

    def test_root_bare_hash_fires_terse037(self):
        assert "TERSE037" in _query_codes("? #")

    def test_terse007_never_fires_after_v2_5(self):
        """TERSE007 retired with the depth marker. `? Places.##.Bucket`
        must fire TERSE037 exclusively."""
        codes = _query_codes("? Places.##.Bucket")
        assert "TERSE037" in codes
        assert "TERSE007" not in codes

    def test_terse037_message_points_at_depth_tail(self):
        """Message must direct authors to the ``[DEPTH n]`` form so the
        migration path is discoverable."""
        _, diags = parse_query_expression("? Places.##")
        msg = next(d.message for d in diags if d.code == "TERSE037")
        assert "[DEPTH" in msg


# ---------------------------------------------------------------------------
# D3.2 — bare-CAPS directives retired; former directive words are names
# ---------------------------------------------------------------------------


class TestBareCapsUnreserved:
    """Path segments may contain former directive words *provided* the
    trailing whitespace-separated token isn't itself a directive
    keyword. v2.7 (Bug 2) reversed the v2.5 D3.2 "silent absorption"
    stance for the trailing case only: a bare CAPS directive keyword
    dangling at the end of a query path is TERSE036 (spec §Diagnostics
    row TERSE036: "a bare CAPS trailing directive after a query path
    is invalid — directives use the `[...]` tail"). Interior CAPS
    words are still legal name text; only the LAST whitespace token
    triggers the check."""

    def test_path_with_bare_trailing_caps_is_terse036(self):
        """``? Big Resort CONTAINERS`` ends in the CAPS directive
        keyword ``CONTAINERS`` — TERSE036 fires and the query unit is
        dropped. Pre-v2.7 this silently absorbed the CONTAINERS into
        the name segment, which was the migration trap Bug 2 fixed."""
        _, diags = parse_query_expression("? Big Resort CONTAINERS")
        codes = [d.code for d in diags if d.severity == "error"]
        assert "TERSE036" in codes

    def test_directive_still_parses_when_written_in_tail(self):
        """``? Big Resort [CONTAINERS]`` treats CONTAINERS as a tail
        directive on a path named ``Big Resort``. The bracketed form
        remains the only legal way to invoke a directive on a query."""
        node, diags = parse_query_expression("? Big Resort [CONTAINERS]")
        assert not [d for d in diags if d.severity == "error"]
        assert isinstance(node, QueryNode)
        assert len(node.path.segments) == 1
        assert node.path.segments[0].value == "Big Resort"
        kinds = {d.directive for d in node.directives}
        assert QueryDirectiveKind.CONTAINERS in kinds

    def test_bare_trailing_moved_is_terse036(self):
        """``? Src.X MOVED`` — bare trailing CAPS keyword on a query
        path fires TERSE036 (v2.7 Bug 2)."""
        _, diags = parse_query_expression("? Src.X MOVED")
        codes = [d.code for d in diags if d.severity == "error"]
        assert "TERSE036" in codes

    def test_moved_in_tail_rejected_in_pure_query_context(self):
        """v2.7 Bug 3: ``parse_query_expression`` is a pure-query entry;
        a decl-only directive (MOVED here) in that position emits
        TERSE_QUERY_ERR. The parser still routes MOVED into a
        DeclCommandNode when it appears on a query line INSIDE a
        container declaration (covered by test_query_in_place.py); the
        pure-query API surface just refuses the shape."""
        _, diags = parse_query_expression("? Src.X [MOVED]")
        codes = [d.code for d in diags if d.severity == "error"]
        assert "TERSE_QUERY_ERR" in codes

    def test_interior_caps_word_is_still_name_text(self):
        """``? Big MOVED Resort`` — the trailing token is ``Resort``,
        NOT a CAPS keyword. TERSE036 must NOT fire; the whole run
        stays as one name segment."""
        node, diags = parse_query_expression("? Big MOVED Resort")
        assert not [d for d in diags if d.severity == "error"]
        assert isinstance(node, QueryNode)
        assert node.path.segments[0].value == "Big MOVED Resort"


# ---------------------------------------------------------------------------
# D3.2 — decl-command queries carry mutation directives in the tail
# ---------------------------------------------------------------------------


class TestDeclCommandTail:
    """``? Src.X [MOVED; AS New Name]`` — decl-command queries mix
    mutation and query directives in one tail."""

    def test_moved_and_as_rejected_in_pure_query_context(self):
        """v2.7 Bug 3: pure-query context rejects decl-only directives.
        Parser-shape verification for decl-command tails moved into
        ``test_query_in_place.py`` where the container declaration
        provides the required landing position."""
        _, diags = parse_query_expression("? Src.X [MOVED; AS NewName]")
        codes = [d.code for d in diags if d.severity == "error"]
        assert "TERSE_QUERY_ERR" in codes

    def test_new_fill_and_placement_rejected_in_pure_query_context(self):
        """v2.7 Bug 3: FILL + BEFORE are decl-only; pure-query context
        drops the unit with TERSE_QUERY_ERR."""
        _, diags = parse_query_expression(
            "? Src.X [FILL; BEFORE SiblingA]"
        )
        codes = [d.code for d in diags if d.severity == "error"]
        assert "TERSE_QUERY_ERR" in codes

    def test_where_predicate_keeps_internal_parens(self):
        """WHERE arguments keep parentheses INTERNALLY for expression
        grouping — the tail parser only cares about top-level ``;`` and
        ``]``."""
        node, diags = parse_query_expression(
            "? People [WHERE (Its.a OR Its.b) AND Its.c]"
        )
        assert not [d for d in diags if d.severity == "error"]
        assert isinstance(node, QueryNode)
        where_dir = next(
            d for d in node.directives
            if d.directive == QueryDirectiveKind.WHERE
        )
        assert where_dir.argument == "(Its.a OR Its.b) AND Its.c"


# ---------------------------------------------------------------------------
# D3.3 — DEPTH + MOVED rejected with TERSE038
# ---------------------------------------------------------------------------


class TestTerse038DepthPlusMoved:
    """``[DEPTH n; MOVED]`` is rejected with TERSE038. The pre-v2.5
    behavior silently truncated the moved subtree — descendants below
    the depth cap were destroyed. This regression test locks the
    diagnostic AND proves the data loss no longer occurs."""

    def test_depth_moved_emits_terse038(self):
        """The parser emits TERSE038 on the offending tail."""
        codes = _query_codes("? Src [DEPTH 2; MOVED]")
        assert "TERSE038" in codes

    def test_depth_moved_message_names_the_hazard(self):
        _, diags = parse_query_expression("? Src [DEPTH 2; MOVED]")
        msg = next(d.message for d in diags if d.code == "TERSE038")
        assert "descendants" in msg.lower()

    def test_reversed_order_still_rejected(self):
        """Order-independent — ``[MOVED; DEPTH 2]`` is equally bad."""
        codes = _query_codes("? Src [MOVED; DEPTH 2]")
        assert "TERSE038" in codes

    def test_depth_moved_prevents_silent_descendant_loss(self):
        """Regression: pre-v2.5, ``? Src.## MOVED`` would silently move
        Src + 2 levels and destroy everything deeper. Post-v2.5 the
        tail form ``[DEPTH 2; MOVED]`` is rejected AND the tree stays
        intact — no partial move, no data destruction.

        BEFORE:
            # Src / ## L1 / ### L2 / #### L3 / ##### L4
            # Dst  (empty)
        APPLY:
            # Dst / ? Src [DEPTH 2; MOVED]
        AFTER (v2.5):
            Dst untouched; Src fully preserved (no partial move).

        The pre-v2.5 buggy AFTER would have been:
            Dst/Src/L1/L2  (L3 and L4 silently destroyed)
            Src deleted from its original parent
        """
        src = (
            "# Src\n"
            "## L1\n"
            "### L2\n"
            "#### L3\n"
            "##### L4\n"
            "# Dst\n"
            "# Dst\n"
            "? Src [DEPTH 2; MOVED]\n"
        )
        # The invalid directive combination raises during parse.
        with pytest.raises(terse.TerseError) as ei:
            terse.parse(src)
        assert ei.value.code == "TERSE038"

    def test_depth_alone_still_works(self):
        """The check is DEPTH+MOVED, not DEPTH alone. `? Src [DEPTH 2]`
        remains a legal read-only cap."""
        assert "TERSE038" not in _query_codes("? Src [DEPTH 2]")

    def test_moved_alone_still_works(self):
        """MOVED alone is a legal decl-command."""
        assert "TERSE038" not in _query_codes("? Src [MOVED]")


# ---------------------------------------------------------------------------
# D3.2 — WHERE/WHEN args are paren-less in tail; internal parens kept
# ---------------------------------------------------------------------------


class TestWhereWhenTailArgs:
    """Tail args are paren-LESS by default; expression parens inside
    WHERE arguments are preserved verbatim as the argument text."""

    def test_where_simple_arg_parses(self):
        node, diags = parse_query_expression("? Items [WHERE Its.hp > 0]")
        assert not [d for d in diags if d.severity == "error"]
        where_dir = next(
            d for d in node.directives
            if d.directive == QueryDirectiveKind.WHERE
        )
        assert where_dir.argument == "Its.hp > 0"

    def test_when_year_arg_parses(self):
        node, diags = parse_query_expression("? Events [WHEN 2023]")
        assert not [d for d in diags if d.severity == "error"]
        when_dir = next(
            d for d in node.directives
            if d.directive == QueryDirectiveKind.WHEN
        )
        assert when_dir.argument == "2023"

    def test_where_with_indexer_string_arg(self):
        """Its["status"] indexer with a string literal — quote-aware
        splitter preserves the string verbatim."""
        node, _ = parse_query_expression(
            '? P [WHERE Its["status"] == "active"]'
        )
        where_dir = next(
            d for d in node.directives
            if d.directive == QueryDirectiveKind.WHERE
        )
        assert where_dir.argument == 'Its["status"] == "active"'


# ---------------------------------------------------------------------------
# D3 diagnostics wiring
# ---------------------------------------------------------------------------


class TestDepthDirectiveValidation:
    """``[DEPTH n]`` requires an integer level count. Missing / non-
    integer / non-positive values raise at evaluation time."""

    def test_missing_argument_raises(self):
        tree = terse.parse("# A\n")
        with pytest.raises(terse.TerseError) as ei:
            terse.query(tree, "? A [DEPTH]")
        assert ei.value.code == "TERSE_QUERY_ERR"

    def test_non_integer_argument_raises(self):
        tree = terse.parse("# A\n")
        with pytest.raises(terse.TerseError) as ei:
            terse.query(tree, "? A [DEPTH deep]")
        assert ei.value.code == "TERSE_QUERY_ERR"

    def test_zero_is_rejected(self):
        tree = terse.parse("# A\n")
        with pytest.raises(terse.TerseError) as ei:
            terse.query(tree, "? A [DEPTH 0]")
        assert ei.value.code == "TERSE_QUERY_ERR"

    def test_negative_is_rejected(self):
        tree = terse.parse("# A\n")
        with pytest.raises(terse.TerseError) as ei:
            terse.query(tree, "? A [DEPTH -1]")
        assert ei.value.code == "TERSE_QUERY_ERR"


class TestDepthOnDeclLine:
    """DEPTH is a query-only keyword. On a decl line it fires TERSE040
    with a migration hint (query-only)."""

    def test_depth_on_container_decl_is_terse040(self):
        diags = _diag_codes("# Foo [DEPTH 2]")
        assert "TERSE040" in diags

    def test_depth_on_object_decl_is_terse040(self):
        diags = _diag_codes("# C\nfoo [DEPTH 2]")
        assert "TERSE040" in diags
