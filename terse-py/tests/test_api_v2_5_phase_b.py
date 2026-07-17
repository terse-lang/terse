"""Tests for the v2.5 Python API Phase B changes.

Covers the SPEC_2_5_DELTA §D6.B graph-surgery surface:

- Public ``.parent`` (read-only).
- Public ``.clone()`` (single canonical deep-copy entrance).
- ``move_to`` / ``copy_to`` with position keyword args
  (``before=`` / ``after=`` / ``first=`` / ``last=``).
- ``add_child`` gains position keyword args and same-handle merge
  (mirrors parser reopen semantics).
- ``remove_child`` detaches ``_parent`` and raises KeyError on miss;
  new ``discard_child`` is the soft form.
- Legacy ``set_identifier`` / ``add_flag`` delegate to the AttrsView
  implementations (cross-kind duplicate handles now impossible).
- ``attrs.get(name) -> Attribute | None``.
"""

from __future__ import annotations

import pytest

import terse_py as terse
from terse_py.state import Container, Object


SAMPLE = """
# Characters
## Kell(level: 5)
health(hp: 25; wounded)
inventory(gold: 12)
## Vera(level: 4)
health(hp: 30)
"""


# ---------------------------------------------------------------------------
# .parent
# ---------------------------------------------------------------------------


class TestParent:

    def test_root_parent_is_none(self):
        tree = terse.parse(SAMPLE)
        assert tree.Characters.parent is None

    def test_container_parent(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.Kell
        assert kell.parent is tree.Characters

    def test_object_parent(self):
        tree = terse.parse(SAMPLE)
        health = tree.Characters.Kell.health
        assert health.parent is tree.Characters.Kell

    def test_parent_is_readonly(self):
        tree = terse.parse(SAMPLE)
        # Property has no setter — assigning to it raises AttributeError.
        with pytest.raises(AttributeError):
            tree.Characters.Kell.parent = tree.Characters.Vera


# ---------------------------------------------------------------------------
# clone()
# ---------------------------------------------------------------------------


class TestClone:

    def test_clone_container_is_deep(self):
        tree = terse.parse(SAMPLE)
        clone = tree.Characters.Kell.clone()
        # Distinct object.
        assert clone is not tree.Characters.Kell
        # Descendant deep-cloned too.
        assert clone.health is not tree.Characters.Kell.health
        # Attributes deep-copied — mutating the clone doesn't leak.
        clone.health.hp = 999
        assert tree.Characters.Kell.health.hp == 25

    def test_clone_is_detached(self):
        tree = terse.parse(SAMPLE)
        clone = tree.Characters.Kell.clone()
        assert clone.parent is None

    def test_clone_object(self):
        tree = terse.parse(SAMPLE)
        cloned_health = tree.Characters.Kell.health.clone()
        assert cloned_health is not tree.Characters.Kell.health
        assert cloned_health.parent is None
        assert cloned_health.hp == 25


# ---------------------------------------------------------------------------
# move_to
# ---------------------------------------------------------------------------


class TestMoveTo:

    def test_basic_move(self):
        tree = terse.parse(SAMPLE)
        # Move Kell's inventory under Vera.
        inv = tree.Characters.Kell.inventory
        inv.move_to(tree.Characters.Vera)
        assert tree.Characters.Kell.has_child("inventory") is False
        assert tree.Characters.Vera.has_child("inventory") is True
        assert tree.Characters.Vera.inventory is inv
        assert inv.parent is tree.Characters.Vera

    def test_move_with_rename(self):
        tree = terse.parse(SAMPLE)
        inv = tree.Characters.Kell.inventory
        inv.move_to(tree.Characters.Vera, name="stash")
        assert tree.Characters.Vera.has_child("stash")
        assert not tree.Characters.Kell.has_child("inventory")

    def test_move_cycle_rejected(self):
        tree = terse.parse("# Root\n## A\n### B\n")
        # Moving Root under A (which is a descendant) is a cycle.
        with pytest.raises(ValueError, match="cycle"):
            tree.Root.move_to(tree.Root.A)

    def test_self_move_rejected(self):
        tree = terse.parse("# Root\n## A\n")
        with pytest.raises(ValueError, match="cycle"):
            tree.Root.A.move_to(tree.Root.A)

    def test_move_with_before(self):
        tree = terse.parse("# Bucket\napple\nbanana\ncherry\n")
        # Move cherry before banana.
        cherry = tree.Bucket.cherry
        cherry.move_to(tree.Bucket, before="banana")
        names = [c.display_name for c in tree.Bucket.children]
        assert names == ["apple", "cherry", "banana"]

    def test_move_with_after(self):
        tree = terse.parse("# Bucket\napple\nbanana\ncherry\n")
        apple = tree.Bucket.apple
        apple.move_to(tree.Bucket, after="cherry")
        names = [c.display_name for c in tree.Bucket.children]
        assert names == ["banana", "cherry", "apple"]

    def test_move_first_last(self):
        tree = terse.parse("# Bucket\napple\nbanana\ncherry\n")
        tree.Bucket.cherry.move_to(tree.Bucket, first=True)
        names = [c.display_name for c in tree.Bucket.children]
        assert names == ["cherry", "apple", "banana"]

        tree.Bucket.apple.move_to(tree.Bucket, last=True)
        names = [c.display_name for c in tree.Bucket.children]
        assert names == ["cherry", "banana", "apple"]

    def test_move_missing_anchor(self):
        tree = terse.parse("# Bucket\napple\nbanana\n")
        with pytest.raises(KeyError):
            tree.Bucket.apple.move_to(tree.Bucket, after="ghost")


# ---------------------------------------------------------------------------
# copy_to
# ---------------------------------------------------------------------------


class TestCopyTo:

    def test_copy_shallow_places_clone(self):
        tree = terse.parse(SAMPLE)
        original = tree.Characters.Kell.inventory
        new = original.copy_to(tree.Characters.Vera, name="stash")
        # Original still under Kell.
        assert tree.Characters.Kell.has_child("inventory")
        # Clone under Vera as 'stash'.
        assert tree.Characters.Vera.has_child("stash")
        assert new is not original
        # Independence: mutating clone doesn't affect source.
        new.gold = 999
        assert original.gold == 12


# ---------------------------------------------------------------------------
# add_child merge on same-handle
# ---------------------------------------------------------------------------


class TestAddChildMerge:

    def test_merge_reopens_container(self):
        tree = terse.parse("# Root\n## Sub(a: 1)\n")
        # Programmatically re-open Sub with an additional variable.
        reopen = Container(display_name="Sub", normalized_name="Sub", depth=2)
        reopen.attrs.add_var("b", 2)
        tree.Root.add_child(reopen)
        # Merge — Sub now has both a and b.
        assert tree.Root.Sub.a == 1
        assert tree.Root.Sub.b == 2
        # Only one Sub in the child list.
        assert sum(
            1 for c in tree.Root.children if c.normalized_name == "Sub"
        ) == 1

    def test_add_child_position_ignored_on_merge(self):
        tree = terse.parse("# Root\n## A\n## B\n## C\n")
        # Re-open C with first=True — merge path ignores position, so
        # C stays in its existing spot.
        reopen = Container(display_name="C", normalized_name="C", depth=2)
        tree.Root.add_child(reopen, first=True)
        names = [c.display_name for c in tree.Root.children]
        assert names == ["A", "B", "C"]

    def test_add_child_position_fresh(self):
        tree = terse.parse("# Root\n## A\n## B\n")
        new = Container(display_name="C", normalized_name="C", depth=2)
        tree.Root.add_child(new, first=True)
        assert [c.display_name for c in tree.Root.children] == ["C", "A", "B"]


# ---------------------------------------------------------------------------
# remove_child raises + detach _parent; discard_child soft form
# ---------------------------------------------------------------------------


class TestRemoveChildContract:

    def test_remove_child_returns_detached_node(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.Kell
        detached = kell.remove_child("health")
        assert detached.parent is None
        assert not kell.has_child("health")

    def test_remove_child_missing_raises(self):
        tree = terse.parse(SAMPLE)
        with pytest.raises(KeyError):
            tree.Characters.Kell.remove_child("ghost")

    def test_discard_child_missing_returns_none(self):
        tree = terse.parse(SAMPLE)
        assert tree.Characters.Kell.discard_child("ghost") is None

    def test_discard_child_removes(self):
        tree = terse.parse(SAMPLE)
        removed = tree.Characters.Kell.discard_child("health")
        assert removed is not None
        assert removed.parent is None
        assert not tree.Characters.Kell.has_child("health")


# ---------------------------------------------------------------------------
# Legacy mutators delegate — cross-kind duplicates now impossible
# ---------------------------------------------------------------------------


class TestLegacyDelegation:

    def test_add_flag_rejects_variable_conflict(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.Kell.health
        # ``hp`` is a variable; add_flag("hp") used to append a
        # cross-kind duplicate `(hp; hp: 25)` silently. Now it must
        # raise, because the delegation routes through
        # AttrsView.add_marker which enforces the rule.
        with pytest.raises(ValueError, match="variable"):
            kell.add_flag("hp")

    def test_set_identifier_rejects_marker_conflict(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.Kell.health
        # ``wounded`` is a marker; set_identifier("wounded", 1) is a
        # cross-kind change that must be explicit — delegation routes
        # through AttrsView.add_var which raises.
        with pytest.raises(ValueError, match="marker"):
            kell.set_identifier("wounded", 1)


# ---------------------------------------------------------------------------
# attrs.get() no-raise probe
# ---------------------------------------------------------------------------


class TestAttrsGet:

    def test_get_returns_attribute_wrapper(self):
        tree = terse.parse(SAMPLE)
        got = tree.Characters.Kell.health.attrs.get("hp")
        assert got is not None
        assert got.value == 25

    def test_get_missing_returns_none(self):
        tree = terse.parse(SAMPLE)
        assert tree.Characters.Kell.health.attrs.get("nope") is None

    def test_get_finds_marker(self):
        tree = terse.parse(SAMPLE)
        got = tree.Characters.Kell.health.attrs.get("wounded")
        assert got is not None
        assert got.is_marker
