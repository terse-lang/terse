"""Shared fixtures for TERSE v2.1 tests."""

import pytest


@pytest.fixture
def simple_doc():
    """Simple TERSE document with one container and objects."""
    return """\
# Characters
## Kell(level: 5; class: "fighter")
health(hp: 25; max hp: 80; wounded)
equipment(sword: +3; shield: +1)
current location @Places.Resort
"""


@pytest.fixture
def complex_doc():
    """Complex TERSE document with nested containers, text, and references."""
    return """\
# Characters
## Kell Strongman(level: 5; class: "fighter"; alignment: "good")
health(hp: 25; max hp: 80; wounded; poisoned)
current location @Places.Resort
### Equipment
sword(attack bonus: +3; enchanted; two-handed)
shield(defense: +1)
armor plate
### Mind
current thought(urgency: "high"; focused on escape)
#### Memories(confused)
childhood memory
recent events
"""


@pytest.fixture
def text_block_doc():
    """TERSE document with text blocks."""
    return '''\
# Document
## Summary
"A brief summary of findings"
## Details
"""
This is a longer text
that spans multiple lines
and contains detailed information.
"""
'''


@pytest.fixture
def reference_doc():
    """TERSE document with various reference styles."""
    return """\
# Characters
## Kell
current location @Places.Resort
remembering @Characters.Anya
## Anya
brave

# Places
## Resort
beautiful
"""


@pytest.fixture
def mutation_doc():
    """TERSE document with mutation operations.

    v2.6 D2: the second declaration is fully-prefixed (MODIFY mode).
    Under v2.5 a mixed list `(-wounded; healed; hp: 30)` was silently
    reinterpreted as REPLACEMENT; v2.6 makes that shape TERSE042 and
    discards the list, so the correct spelling of the intent is
    `+healed; +hp: 30` alongside `-wounded`.
    """
    return """\
# Characters
## Kell(wounded; hp: 25)
## Kell(-wounded; +healed; +hp: 30)
"""


@pytest.fixture
def path_shortcut_doc():
    """TERSE document with path shortcuts."""
    return """\
# Characters.Kell
## Health
wounded
poisoned
## Inventory(empty)
lint(in pocket)
"""


@pytest.fixture
def query_doc():
    """TERSE document with queries."""
    return """\
? Characters.*
? Characters.Kell
? Characters.* WHERE(Its.hp > 10)
? Places.##
"""


@pytest.fixture
def removal_doc():
    """TERSE document with removals."""
    return """\
# Inventory
broken shield REMOVED
-old map
useful sword(damage: +5)
"""


@pytest.fixture
def multiline_attrs_doc():
    """TERSE document with multi-line attribute lists."""
    return """\
# Characters
## Kell(
  hp: 25; max hp: 80; level: 5;
  class: "fighter"; alignment: "good";
  wounded; poisoned; exhausted
)
"""
