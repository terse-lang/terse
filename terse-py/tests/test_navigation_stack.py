"""Phase 3.5 — navigation stack invariant tests.

The canonical 4-case example from the v2.1.5 design discussion. Pins
the rule:

  - ``?`` expansion lands at ``top_of_stack_depth + 1`` where
    ``top_of_stack_depth`` is the effective depth of the most recent
    container declaration, including dot-path extensions.
  - ``?`` does NOT push onto the navigation stack — subsequent depth
    markers resume from the stack as it was before the query line.

If this invariant ever drifts, the four cases below will catch it.
"""

from __future__ import annotations

import terse_py as terse


# A small Source.Items.* fixture used by every test. Resolves to three
# objects (a, b, c) under Source.Items at depth 3 in the source.
_SOURCE_FIXTURE = (
    "# Source\n"
    "## Items\n"
    "### a\n"
    "### b\n"
    "### c\n"
)


def _assert_has_items(parent, names=("a", "b", "c")):
    """Assert ``parent`` has the named children from the Source.Items.* expansion."""
    for n in names:
        child = parent.get_child(n)
        assert child is not None, (
            f"expected child {n!r} under {parent.display_name!r}; "
            f"got {[c.display_name for c in parent.children]}"
        )


class TestNavigationStackWithInPlaceQueries:
    """Canonical test case from the v2.1.5 design discussion.

    Verifies that ? expansion lands at top_of_stack_depth + 1, including
    dot-path extensions, and that ? does not perturb the stack for
    subsequent depth-marker declarations.
    """

    def test_query_under_triple_hash_lands_at_depth_4(self):
        """`### C` then `?` — expansion lives under A.B.C."""
        src = _SOURCE_FIXTURE + (
            "# A\n"
            "## B\n"
            "### C\n"
            "? Source.Items.*\n"
        )
        tree = terse.parse(src)
        # Expansion placed under A.B.C; literal Source.Items stripped.
        c = tree.A.B.C
        _assert_has_items(c)

    def test_query_after_dot_path_lands_at_dot_path_depth_plus_one(self):
        """`## D.E` after `?` — second expansion lives under A.D.E, NOT under C."""
        src = _SOURCE_FIXTURE + (
            "# A\n"
            "## B\n"
            "### C\n"
            "? Source.Items.*\n"
            "## D.E\n"
            "? Source.Items.*\n"
        )
        tree = terse.parse(src)
        # First expansion still under A.B.C (the ? does not perturb the stack).
        _assert_has_items(tree.A.B.C)
        # Dot-path declaration `## D.E` pops to depth 1 then pushes D@2, E@3
        # — so the second `?` lands under A.D.E at depth 4.
        de = tree.A.D.E
        _assert_has_items(de)
        # The second expansion is NOT under A.B.C.
        # (a/b/c live under C from the first expansion only.)
        assert tree.A.D is not None
        assert tree.A.D.get_child("E") is not None

    def test_subsequent_double_hash_pops_to_depth_2(self):
        """`## F` after `### C` + `?` — expansion lives under A.F at depth 3."""
        src = _SOURCE_FIXTURE + (
            "# A\n"
            "## B\n"
            "### C\n"
            "? Source.Items.*\n"
            "## F\n"
            "? Source.Items.*\n"
        )
        tree = terse.parse(src)
        # First expansion under A.B.C.
        _assert_has_items(tree.A.B.C)
        # Second expansion: `## F` pops to depth 1 then pushes F@2; `?`
        # lands under A.F at depth 3.
        f = tree.A.F
        _assert_has_items(f)

    def test_single_hash_resets_to_root(self):
        """`# X.Y` after navigation — expansion lives under X.Y, not nested under A."""
        src = _SOURCE_FIXTURE + (
            "# A\n"
            "## B\n"
            "# X.Y\n"
            "? Source.Items.*\n"
        )
        tree = terse.parse(src)
        # X.Y is a fresh root branch (depth-1 hash resets the stack).
        root_names = [r.display_name for r in tree.roots]
        assert "X" in root_names
        # X.Y is NOT nested under A.
        assert tree.A.get_child("X") is None
        # Expansion lives under X.Y at depth 3.
        _assert_has_items(tree.X.Y)

    def test_full_canonical_example_end_to_end(self):
        """All four cases composed in one document — every expansion
        lands at the correct depth simultaneously.
        """
        src = _SOURCE_FIXTURE + (
            "# A\n"
            "## B\n"
            "### C\n"
            "? Source.Items.*\n"
            "## D.E\n"
            "? Source.Items.*\n"
            "## F\n"
            "? Source.Items.*\n"
            "# X.Y\n"
            "? Source.Items.*\n"
        )
        tree = terse.parse(src)

        # Case 1: under A.B.C (depth 4).
        _assert_has_items(tree.A.B.C)

        # Case 2: under A.D.E (depth 4).
        _assert_has_items(tree.A.D.E)

        # Case 3: under A.F (depth 3).
        _assert_has_items(tree.A.F)

        # Case 4: under X.Y (depth 3).
        _assert_has_items(tree.X.Y)

        # Sanity: A.D.E is not the same path as A.B.C — D and B are siblings.
        assert tree.A.get_child("B") is not None
        assert tree.A.get_child("D") is not None
        assert tree.A.get_child("F") is not None

    def test_query_does_not_push_onto_stack(self):
        """Pin the invariant directly: a `?` line at depth N does not
        push, so a subsequent `## Name` at depth 2 lands as a sibling of
        whatever depth-2 container was on the stack BEFORE the `?`.
        """
        src = _SOURCE_FIXTURE + (
            "# A\n"
            "## B\n"
            "? Source.Items.*\n"
            "## G\n"  # G must be a sibling of B (under A), not a child of B.
        )
        tree = terse.parse(src)
        # G is a sibling of B under A.
        assert tree.A.get_child("G") is not None
        # G is NOT under B.
        assert tree.A.B.get_child("G") is None
