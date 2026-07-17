"""Roundtrip tests: parse -> serialize -> parse."""

import pytest

import terse_py as terse


class TestRoundtrip:
    """Test that parse -> serialize -> parse preserves semantics."""

    def test_simple_roundtrip(self):
        source = """\
# Characters
## Kell(level: 5)
health(hp: 25; wounded)
"""
        tree1 = terse.parse(source)
        output = terse.dumps(tree1)
        tree2 = terse.parse(output)

        assert tree2.Characters.Kell.level == 5
        assert tree2.Characters.Kell.health.hp == 25
        assert "wounded" in tree2.Characters.Kell.health

    def test_nested_containers_roundtrip(self):
        source = """\
# World
## Places
### City
downtown
### Forest
clearing
"""
        tree1 = terse.parse(source)
        output = terse.dumps(tree1)
        tree2 = terse.parse(output)

        # `in` on a Container is attribute-only post-Phase-2.
        assert tree2.World.get_child("Places") is not None
        places = tree2.World.Places
        assert places.get_child("City") is not None
        assert places.get_child("Forest") is not None

    def test_attributes_roundtrip(self):
        source = """\
# Data
## Record(active: true; count: 42; ratio: 3.14; name: "test")
"""
        tree1 = terse.parse(source)
        output = terse.dumps(tree1)
        tree2 = terse.parse(output)

        rec = tree2.Data.Record
        assert rec.active is True
        assert rec.count == 42
        assert rec.ratio == pytest.approx(3.14)

    def test_flags_roundtrip(self):
        source = """\
# C
## K
status(wounded; poisoned; exhausted)
"""
        tree1 = terse.parse(source)
        output = terse.dumps(tree1)
        tree2 = terse.parse(output)

        status = tree2.C.K.status
        assert status.has_flag("wounded")
        assert status.has_flag("poisoned")
        assert status.has_flag("exhausted")

    def test_reference_roundtrip(self):
        source = """\
# Characters
## Kell
current location @Places.Resort
"""
        tree1 = terse.parse(source)
        output = terse.dumps(tree1)
        tree2 = terse.parse(output)

        loc = tree2.Characters.Kell.current_location
        assert loc.reference is not None
        assert loc.reference.segments == ["Places", "Resort"]

    def test_text_sugar_roundtrip(self):
        source = '''\
# Document
## Summary
"A brief summary"
'''
        tree1 = terse.parse(source)
        output = terse.dumps(tree1)
        tree2 = terse.parse(output)
        assert tree2.Document.Summary.text == "A brief summary"

    def test_text_block_roundtrip(self):
        source = '''\
# Document
## Notes
"""
Line one
Line two
"""
'''
        tree1 = terse.parse(source)
        output = terse.dumps(tree1)
        tree2 = terse.parse(output)
        assert "Line one" in tree2.Document.Notes.text
        assert "Line two" in tree2.Document.Notes.text

    def test_mutation_preserves_state(self):
        tree = terse.parse("# C\n## K\nhealth(hp: 25; wounded)")
        tree.C.K.health.hp = 50
        tree.C.K.health.remove_flag("wounded")
        tree.C.K.health.add_flag("healing")

        output = terse.dumps(tree)
        tree2 = terse.parse(output)

        assert tree2.C.K.health.hp == 50
        assert not tree2.C.K.health.has_flag("wounded")
        assert tree2.C.K.health.has_flag("healing")
