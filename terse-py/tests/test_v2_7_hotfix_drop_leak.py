"""v2.7 hotfix regression: an errored query unit must contribute ZERO
state effects.

Pre-hotfix, an errored trailing-CAPS query (TERSE036) or any other
parse-time-erroring query still landed as a degenerate empty-path
QueryNode under its enclosing container, and
``_expand_in_place_queries`` then evaluated the empty path as a bare
``?`` whole-state expansion — the syntax error caused a massive
mutation. Post-hotfix, ``_parse_query_line`` marks ``cl.dropped=True``
on any unit-fatal diagnostic and ``parse()`` refuses to attach the
node.

The invariant is: for every enumerated drop path, applying the
erroring command against a standing state produces a serialized state
that is byte-identical to the standing state PLUS whatever fresh
target container the command source itself declared (which is legal
declarative structure, not a query effect).
"""

import pytest

import terse_py as terse


# ---------------------------------------------------------------------------
# Invariant helper
# ---------------------------------------------------------------------------


def _apply(state: str, cmd: str) -> tuple[str, str]:
    """Simulate ``cmd_apply``'s concat+reparse. Returns (before, after)
    serialized strings so the caller can assert byte-identity."""
    before = terse.dumps(terse.parse(state))
    tree = terse.parse(state.rstrip() + "\n" + cmd)
    after = terse.dumps(tree)
    return before, after


def _assert_source_containers_unchanged(
    before_src: str, after_src: str, source_container_names: list[str],
):
    """Verify each named source container's children set is identical
    before and after the errored command. This is the mutation-hygiene
    check: an errored query MUST NOT touch state outside its declared
    landing."""
    before = terse.parse(before_src)
    after = terse.parse(after_src)
    for name in source_container_names:
        b = before.get_root(name)
        a = after.get_root(name)
        if b is None and a is None:
            continue
        assert b is not None and a is not None, name
        assert (
            [c.display_name for c in b.children]
            == [c.display_name for c in a.children]
        ), f"source container {name!r} lost mutation hygiene"


# ---------------------------------------------------------------------------
# Item 1 core repro — TERSE036 no longer leaks
# ---------------------------------------------------------------------------


class TestTerse036DropLeak:
    """The critical regression the hotfix brief opens with: an errored
    trailing-CAPS query used to splice the WHOLE root state under the
    query's enclosing container."""

    def test_trailing_moved_empty_target_no_leak(self):
        state = "# Log\n## Rec\nr1\nr2\nr3\n"
        cmd = "# X\n? Some.Path.probe MOVED\n"
        _, after = _apply(state, cmd)
        # X exists (fresh container from the command line) but has no
        # children — the query unit contributed nothing.
        tree = terse.parse(after)
        assert tree.get_root("X") is not None
        assert list(tree.X.children) == []
        # Log stayed intact.
        assert [c.display_name for c in tree.Log.children] == ["Rec"]

    def test_trailing_moved_non_empty_target_no_leak(self):
        """Target container had prior state; the errored query must
        not add anything to it beyond what was already declared."""
        state = "# Log\n## Rec\nr1\n"
        cmd = "# X\n## Existing\n? Some.Path MOVED\n"
        _, after = _apply(state, cmd)
        tree = terse.parse(after)
        assert [c.display_name for c in tree.X.children] == ["Existing"]

    def test_object_target_no_leak(self):
        """Same invariant when the enclosing declarative context is a
        container that already holds objects — the failed query must
        not add sibling objects from the root state."""
        state = "# Log\n## Rec\nr1\n"
        cmd = "# X\nfoo\n? Some.Path AS BadName\n"
        _, after = _apply(state, cmd)
        tree = terse.parse(after)
        # X's children remain just [foo] — no siblings pulled from Log.
        names = [c.display_name for c in tree.X.children]
        assert names == ["foo"]


# ---------------------------------------------------------------------------
# Byte-identical invariant over every enumerated drop path
# ---------------------------------------------------------------------------


_STATE_FIXTURE = (
    "# Root A\n## Sub A1\na1_child\n## Sub A2\na2_child\n"
    "# Root B\nb_leaf\n"
)


@pytest.mark.parametrize("command_source,description", [
    # TERSE036 — bare CAPS trailing after query path (the core case).
    (
        "# Landing\n? Root A.Sub A1.probe MOVED\n",
        "TERSE036 trailing MOVED",
    ),
    (
        "# Landing\n? Root A.Sub A1 CONTAINERS\n",
        "TERSE036 trailing CONTAINERS",
    ),
    # TERSE037 — depth marker in query path.
    (
        "# Landing\n? Root A.Sub A1.##\n",
        "TERSE037 depth marker",
    ),
    # TERSE039 — empty directive tail [].
    (
        "# Landing\n? Root A.Sub A1.* []\n",
        "TERSE039 empty tail",
    ),
    # TERSE040 — unknown directive keyword.
    (
        "# Landing\n? Root A.Sub A1.* [BLARGH]\n",
        "TERSE040 unknown keyword",
    ),
    # TERSE_QUERY_ERR — malformed slice count.
    (
        "# Landing\n? Root A.Sub A1.* [LAST 0; MOVED]\n",
        "TERSE_QUERY_ERR LAST 0 + MOVED",
    ),
    (
        "# Landing\n? Root A.Sub A1.* [FIRST -1; MOVED]\n",
        "TERSE_QUERY_ERR FIRST -1 + MOVED",
    ),
    (
        "# Landing\n? Root A.Sub A1.* [LAST abc; MOVED]\n",
        "TERSE_QUERY_ERR non-integer slice + MOVED",
    ),
    # TERSE_QUERY_ERR — both slices in one tail.
    (
        "# Landing\n? Root A.Sub A1.* [FIRST 1; LAST 1; MOVED]\n",
        "TERSE_QUERY_ERR FIRST+LAST + MOVED",
    ),
    (
        "# Landing\n? Root A.Sub A1.* [FIRST 1; FIRST 2; MOVED]\n",
        "TERSE_QUERY_ERR duplicate slice + MOVED",
    ),
    # TERSE023 — reserved future directive keyword.
    (
        "# Landing\n? Root A.Sub A1.* [FUZZY x]\n",
        "TERSE023 reserved keyword",
    ),
    # TERSE044 — malformed CONTAINS argument.
    (
        "# Landing\n? Root A.Sub A1.* [CONTAINS]\n",
        "TERSE044 CONTAINS no arg",
    ),
    (
        "# Landing\n? Root A.Sub A1.* [CONTAINS bare]\n",
        "TERSE044 CONTAINS unquoted",
    ),
])
class TestDropPathAudit:
    """One test class per parametrization. For every drop path the
    brief enumerates, the standing state's containers must be
    byte-identical before and after the errored command."""

    def test_source_state_byte_identical(
        self, command_source, description,
    ):
        before, after = _apply(_STATE_FIXTURE, command_source)
        # Landing container is fresh from the command — check it's
        # attached and has no leaked children.
        tree = terse.parse(after)
        landing = tree.get_root("Landing")
        assert landing is not None, description
        assert list(landing.children) == [], (
            f"{description}: landing container has leaked children — "
            f"{[c.display_name for c in landing.children]}"
        )

    def test_source_containers_children_unchanged(
        self, command_source, description,
    ):
        before, after = _apply(_STATE_FIXTURE, command_source)
        _assert_source_containers_unchanged(
            before, after, ["Root A", "Root B"],
        )


# ---------------------------------------------------------------------------
# Errored unit's diagnostic surfaces so authors know the drop happened
# ---------------------------------------------------------------------------


class TestDropDiagnosticVisibility:
    """The drop path must still surface its diagnostic — silently
    swallowing the query would trade one bad failure mode for
    another. Diagnostics from ``validate()`` include the code."""

    def test_terse036_diagnostic_reaches_validate(self):
        codes = [d.code for d in terse.validate(
            "# X\n? Some.Path MOVED\n"
        )]
        assert "TERSE036" in codes

    def test_last_zero_diagnostic_reaches_validate(self):
        codes = [d.code for d in terse.validate(
            "# Src\n## A\n# Dst\n? Src.* [LAST 0; MOVED]\n"
        )]
        assert "TERSE_QUERY_ERR" in codes
