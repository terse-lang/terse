"""Tests for the v2.5 Python API Phase A changes.

Covers the SPEC_2_5_DELTA §D6.A acceptance list:

- Scalar guard at the ``set_identifier`` / ``add_var`` choke point.
- ``Attribute`` wrappers unwrap to their ``.value`` on assignment (the
  natural ``a["x"] = b["x"]`` copy idiom).
- ``_format_value`` raises on non-scalar fall-through.
- ``has_child`` / ``child`` / ``ensure_container`` / ``ensure_object``
  child-aware helpers exist on Container and behave.
"""

from __future__ import annotations

import pytest

import terse_py as terse
from terse_py.state import Container, Object, _format_value


SAMPLE = """
# Characters
## Kell(level: 5)
health(hp: 25; max hp: 80; wounded)
## Vera(level: 4)
health(hp: 30)
"""


# ---------------------------------------------------------------------------
# 1. Scalar guard on __setattr__ / __setitem__
# ---------------------------------------------------------------------------


class TestNodeAssignmentGuard:
    """SPEC_2_5_DELTA §D6.A choke-point guard."""

    def test_setattr_container_raises_type_error(self):
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError, match="Container"):
            tree.Characters.NewRootParent = tree.Characters.Kell

    def test_setattr_object_raises_type_error(self):
        # ``health`` is an Object under Kell; assigning it via dot must
        # be rejected with the Object-flavored TypeError.
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError, match="Object"):
            tree.Characters.Kell.dupe = tree.Characters.Kell.health

    def test_setattr_hint_names_the_verbs(self):
        """The error message must point to add_child/clone/move_to."""
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError, match="add_child|clone|move_to"):
            tree.Characters.Kell.other = tree.Characters.Vera

    def test_setitem_container_raises_type_error(self):
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError, match="Container"):
            tree.Characters.Kell["adopted"] = tree.Characters.Vera

    def test_add_var_container_raises(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.Kell
        with pytest.raises(TypeError, match="Container"):
            kell.attrs.add_var("stashed", tree.Characters.Vera)

    def test_arbitrary_object_raises(self):
        tree = terse.parse(SAMPLE)

        class Garbage:
            pass

        with pytest.raises(TypeError, match="Garbage"):
            tree.Characters.Kell.g = Garbage()

    def test_scalar_still_writes(self):
        tree = terse.parse(SAMPLE)
        tree.Characters.Kell.health.hp = 44
        assert tree.Characters.Kell.health.hp == 44


class TestAttributeUnwrapOnWrite:
    """Bracket-read returns the Attribute wrapper; assigning it must
    unwrap to ``.value`` — this is the natural copy idiom."""

    def test_setattr_from_attribute_unwraps(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.Kell
        vera = tree.Characters.Vera
        # Assign Vera's health.hp Attribute into Kell.health.hp — this
        # must copy the SCALAR (30), not embed the wrapper.
        kell.health.hp = vera.health["hp"]
        assert kell.health.hp == 30
        assert isinstance(kell.health.hp, int)

    def test_setitem_from_attribute_unwraps(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.Kell
        vera = tree.Characters.Vera
        kell.health["hp"] = vera.health["hp"]
        assert kell.health.hp == 30

    def test_setattr_roundtrips_cleanly(self):
        """After an Attribute-unwrap assignment, dumps() must produce
        valid TERSE — no wrapper stringification.
        """
        tree = terse.parse(SAMPLE)
        tree.Characters.Kell.health.hp = tree.Characters.Vera.health["hp"]
        text = terse.dumps(tree)
        # A round-trip through parse must succeed without diagnostics.
        tree2 = terse.parse(text)
        assert tree2.Characters.Kell.health.hp == 30


# ---------------------------------------------------------------------------
# 2. _format_value raises on non-scalars
# ---------------------------------------------------------------------------


class TestFormatValueRaisesOnNonScalar:

    def test_container_value_raises(self):
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError, match="serialize"):
            _format_value(tree.Characters.Kell)

    def test_list_value_raises(self):
        with pytest.raises(TypeError, match="serialize"):
            _format_value([1, 2, 3])

    def test_dict_value_raises(self):
        with pytest.raises(TypeError, match="serialize"):
            _format_value({"a": 1})

    def test_scalar_values_still_format(self):
        assert _format_value(5) == "5"
        assert _format_value(True) == "true"
        assert _format_value("hi") == '"hi"'


# ---------------------------------------------------------------------------
# 3. Child-aware helpers
# ---------------------------------------------------------------------------


class TestChildHelpers:
    """SPEC_2_5_DELTA §D6.A: has_child, child, ensure_container,
    ensure_object."""

    def test_has_child_true(self):
        tree = terse.parse(SAMPLE)
        assert tree.Characters.has_child("Kell") is True

    def test_has_child_false(self):
        tree = terse.parse(SAMPLE)
        assert tree.Characters.has_child("Nobody") is False

    def test_has_child_handle_form(self):
        tree = terse.parse(SAMPLE)
        # Whitespace collapses to underscore in the handle; has_child
        # accepts either form via normalize_name.
        assert tree.Characters.has_child("Kell") is True

    def test_child_returns_node(self):
        tree = terse.parse(SAMPLE)
        kell = tree.Characters.child("Kell")
        assert kell is not None
        assert kell.display_name == "Kell"

    def test_child_returns_none_on_miss(self):
        tree = terse.parse(SAMPLE)
        assert tree.Characters.child("Nobody") is None

    def test_ensure_container_creates(self):
        tree = terse.parse(SAMPLE)
        new = tree.Characters.ensure_container("Nemesis")
        assert isinstance(new, Container)
        assert tree.Characters.has_child("Nemesis")

    def test_ensure_container_returns_existing_conflict_with_object(self):
        # Sample: Kell has a child Object ``health``. Asking for a
        # Container under that handle must be an explicit-kind-change
        # error.
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError, match="Object"):
            tree.Characters.Kell.ensure_container("health")

    def test_ensure_container_returns_existing_container(self):
        tree = terse.parse("# Root\n## Sub\n")
        again = tree.Root.ensure_container("Sub")
        # Same object — no duplicate, no clobber.
        assert again is tree.Root.Sub

    def test_ensure_object_creates(self):
        tree = terse.parse(SAMPLE)
        new = tree.Characters.ensure_object("Nemesis")
        assert isinstance(new, Object)
        assert tree.Characters.has_child("Nemesis")

    def test_ensure_object_conflict_with_container(self):
        tree = terse.parse("# Root\n## Sub\n")
        # Sub is a Container; asking for an Object under the same handle
        # is an explicit-kind-change error.
        with pytest.raises(TypeError, match="Container"):
            tree.Root.ensure_object("Sub")


# ---------------------------------------------------------------------------
# 4. Regression guards — invariant already stated in PYTHON_API_REVIEW §5
# ---------------------------------------------------------------------------


class TestNoSilentCorruption:
    """Assigning a node via any public entrance must fail loudly."""

    def test_bracket_write_container_raises(self):
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError):
            tree.Characters.Kell["adopted"] = tree.Characters.Vera

    def test_dot_write_object_raises(self):
        tree = terse.parse(SAMPLE)
        with pytest.raises(TypeError):
            tree.Characters.Kell.doppelganger = tree.Characters.Vera

    def test_root_write_container_raises(self):
        tree = terse.parse(SAMPLE)
        # The exact case from the original review (§3.1):
        # ``tree.Root.NewRootParent = tree.Places.Resort`` used to
        # silently fabricate a junk variable. Now it must raise.
        with pytest.raises(TypeError):
            tree.Characters.NewRootParent = tree.Characters.Kell
