"""TERSE031 — handle-collision (round-2 / Fix #6).

Two siblings whose display names normalize to the same handle, but
which are NOT identical displays, are rejected with TERSE031. Same-
display re-declarations continue to merge as intentional re-opening.
"""

from __future__ import annotations

import pytest

import terse_py as terse
from terse_py.api import validate


class TestHandleCollisionParse:
    """`terse.parse(...)` raises TerseError(TERSE031) on collision."""

    def test_root_containers_space_vs_underscore(self):
        src = "# Big Resort\n# Big_Resort\n"
        with pytest.raises(terse.TerseError) as ei:
            terse.parse(src)
        assert ei.value.code == "TERSE031"
        assert "Big_Resort" in str(ei.value)

    def test_nested_container_hyphen_vs_dropped(self):
        # After Fix #4 hyphens drop: `Stop-sign` and `Stopsign` both
        # handle to `Stopsign`. Different displays, same handle.
        src = "# Park\n## Stop-sign\n## Stopsign\n"
        with pytest.raises(terse.TerseError) as ei:
            terse.parse(src)
        assert ei.value.code == "TERSE031"
        assert "Stopsign" in str(ei.value)

    def test_apostrophe_drop_collision(self):
        src = "# People\n## O'Brien\n## OBrien\n"
        with pytest.raises(terse.TerseError) as ei:
            terse.parse(src)
        assert ei.value.code == "TERSE031"

    def test_object_handle_collision(self):
        # Two objects under the same container with displays that
        # normalize to the same handle.
        src = "# Inv\nStop-sign\nStopsign\n"
        with pytest.raises(terse.TerseError) as ei:
            terse.parse(src)
        assert ei.value.code == "TERSE031"

    def test_same_display_still_merges(self):
        # Identical displays continue to merge — this is the re-open
        # pattern, intentional and unchanged.
        tree = terse.parse(
            "# Foo\n## A\n# Foo\n## B\n"
        )
        foo = tree.Foo
        children = sorted(c.display_name for c in foo.children)
        assert children == ["A", "B"]

    def test_distinct_handles_not_a_collision(self):
        # Different displays with different handles — fine.
        tree = terse.parse(
            "# Apple\n# Banana\n"
        )
        roots = sorted(r.display_name for r in tree.roots)
        assert roots == ["Apple", "Banana"]


class TestHandleCollisionValidate:
    """`terse.validate(...)` surfaces TERSE031 as a Diagnostic without
    raising — useful for editor integrations and the lenient validate
    subcommand."""

    def test_root_collision_diagnostic(self):
        src = "# Big Resort\n# Big_Resort\n"
        diags = validate(src)
        terse031 = [d for d in diags if d.code == "TERSE031"]
        assert len(terse031) >= 1
        assert terse031[0].severity == "error"
        assert "Big_Resort" in terse031[0].message

    def test_object_collision_diagnostic(self):
        src = "# Inv\nStop-sign\nStopsign\n"
        diags = validate(src)
        terse031 = [d for d in diags if d.code == "TERSE031"]
        assert len(terse031) >= 1


class TestHandleCollisionScope:
    """Collisions are scoped per-parent. Uncle/nephew handles are fine."""

    def test_uncle_nephew_handles_dont_collide(self):
        # `Stop-sign` lives under Park; `Stopsign` lives under Other.
        # Different parents, no collision.
        tree = terse.parse(
            "# Park\n## Stop-sign\n# Other\n## Stopsign\n"
        )
        assert "Park" in {r.display_name for r in tree.roots}
        assert "Other" in {r.display_name for r in tree.roots}


class TestHandleCollisionApply:
    """The apply path also rejects handle collisions: existing state
    has `# Big Resort`; an apply that adds `# Big_Resort` is an error."""

    def test_apply_introduces_collision(self):
        # Use parse(combined) to mimic the apply read-modify-write,
        # which concatenates state + change before re-parsing.
        existing = "# Big Resort\n"
        change = "# Big_Resort\n"
        with pytest.raises(terse.TerseError) as ei:
            terse.parse(existing + change)
        assert ei.value.code == "TERSE031"
