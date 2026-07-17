"""End-to-end imperative-API integration test.

Builds a moderately complex document using only the polished Python
API (no parse — every node, attribute, and text block constructed
through `Container` / `Object` / `AttrsView` / `StateTree`), then
asserts that `dumps()` produces the exact canonical TERSE source we
expect, and that the document is a serialize-parse fixed point.

Closes the four-phase polish project: catches regressions in the
new surface, doubles as executable documentation of how to drive
`state.py` imperatively, and exercises every pure-state construct
in one place so we know they all compose.
"""

from datetime import date

import terse_py as terse
from terse_py.ast_nodes import ReferenceNode
from terse_py.state import Container, Object, StateTree, serialize


def _make_ref(*segments: str) -> ReferenceNode:
    """Construct a ReferenceNode for an `@Path.To.Target` reference."""
    seg_list = list(segments)
    return ReferenceNode(
        raw_path=".".join(seg_list),
        segments=seg_list,
        normalized_segments=seg_list,
    )


def test_build_moderately_complex_document_from_scratch():
    tree = StateTree()

    # ------------------------------------------------------------------
    # Root: Characters
    # ------------------------------------------------------------------
    characters = Container(
        display_name="Characters",
        normalized_name="Characters",
        depth=1,
    )

    # --- Anya O'Connor (depth 2) ---
    # Display name with apostrophe — handle drops the apostrophe.
    anya = Container(
        display_name="Anya O'Connor",
        normalized_name="Anya_OConnor",
        depth=2,
    )
    # Variables added via the explicit AttrsView form, mixed with a
    # bracketed marker (cross-kind attribute order: var, var, marker).
    anya.attrs.add_var("active", True)
    anya.attrs.add_var("level", 4)
    anya.attrs.add_marker("draft", bracketed=True)

    # Object child with cross-kind attr order and a bracketed
    # non-identifier marker (`New York, NY` has a comma — must be
    # bracketed in source to lex cleanly).
    status = Object(display_name="status", normalized_name="status")
    status.attrs.add("urgent")
    status.attrs.add_marker("New York, NY", bracketed=True)
    anya.add_child(status)

    anya_loc = Object(
        display_name="current location",
        normalized_name="current_location",
        reference=_make_ref("Locations", "Camp"),
    )
    anya.add_child(anya_loc)
    characters.add_child(anya)

    # --- Kell Strongman (depth 2) ---
    kell = Container(
        display_name="Kell Strongman",
        normalized_name="Kell_Strongman",
        depth=2,
    )
    # Variables — every typed kind. Use both dot and bracket forms.
    kell.level = 5                                       # int via dot
    kell["max hp"] = 80                                  # variable with space — bracket setter
    kell.attrs.add_var("class", "lead engineer")         # string
    kell.attrs.add_var("born", date(1985, 3, 15))        # date
    kell.attrs.add_var("active", True)                   # bool
    kell.text = "Survived the Resort siege"              # single-line text

    # Equipment (depth 3) holds a sword (depth 4) — covers the depth ≥ 3
    # requirement with breadth.
    equipment = Container(
        display_name="Equipment",
        normalized_name="Equipment",
        depth=3,
    )
    equipment.attrs.add_var("weight", 12.5)              # float

    # Cross-kind attribute order on sword: marker, raw, var, raw —
    # serialization must preserve this exact source order.
    sword = Object(display_name="sword", normalized_name="sword")
    sword.attrs.add("gleaming")
    sword.attrs.add_string("sword: +3 vs goblins")       # raw needing quoting (colon)
    sword.attrs.add_var("damage", 3)
    sword.attrs.add_string("engraved: heirloom")
    equipment.add_child(sword)
    kell.add_child(equipment)

    health = Object(display_name="health", normalized_name="health")
    health.attrs.add_var("hp", 25)
    health.attrs.add_var("max hp", 80)
    health.attrs.add("healing")
    health.attrs.add("wounded")
    kell.add_child(health)

    kell_loc = Object(
        display_name="current location",
        normalized_name="current_location",
        reference=_make_ref("Locations", "Resort"),
    )
    kell.add_child(kell_loc)
    characters.add_child(kell)

    tree.add_root(characters)

    # ------------------------------------------------------------------
    # Root: Locations
    # ------------------------------------------------------------------
    locations = Container(
        display_name="Locations",
        normalized_name="Locations",
        depth=1,
    )

    # Camp (depth 2) — bool variable, an object child with two markers
    camp = Container(display_name="Camp", normalized_name="Camp", depth=2)
    camp.attrs.add_var("active", False)
    campfire = Object(display_name="campfire", normalized_name="campfire")
    campfire.attrs.add("crackling")
    campfire.attrs.add("warm")
    camp.add_child(campfire)
    locations.add_child(camp)

    # Resort (depth 2) — bracketed non-identifier marker, multiline
    # text, and object children with all-lowercase / spaced display
    # names.
    resort = Container(display_name="Resort", normalized_name="Resort", depth=2)
    resort.attrs.add_var("rating", "five-star")
    resort.attrs.add_marker("$34,000.23", bracketed=True)
    resort.text = (
        "A coastal fortress, last refuge of the\n"
        "old guard. Now besieged by goblin raiders."
    )
    resort.add_child(Object(display_name="beach", normalized_name="beach"))
    resort.add_child(Object(
        display_name="sentry tower",
        normalized_name="sentry_tower",
    ))
    locations.add_child(resort)

    tree.add_root(locations)

    # ------------------------------------------------------------------
    # Serialize and assert canonical form
    # ------------------------------------------------------------------
    # Locked-in canonical output — v2.7 kind-scoped ordering. Every
    # line is here for a reason; if this string changes you've changed
    # the canonical-form contract. The content reflects:
    #   * Roots emit in insertion order (Characters added first, then
    #     Locations).
    #   * Each container's body emits as header → TEXT → objects
    #     (state order within the object run) → sub-containers (state
    #     order within the container run). No interleaving, no
    #     bare-reopen headers — the v2.7 design correction retired
    #     the reopen-emit rule (SPEC_2_7_DELTA.md §D7).
    #   * Cross-kind attribute order preserved on `sword`
    #     (marker → raw → variable → raw).
    #   * Every typed variable kind on `Kell Strongman` round-trips
    #     through canonical literal form (5, 80, "lead engineer",
    #     1985-03-15, true). v2.6 D6: programmatically constructed
    #     ``date`` values render as ISO 8601 (authored ``MM/DD/YYYY``
    #     text still round-trips as-is; only fresh / mutated values
    #     canonicalize to ISO).
    #   * Bracketed non-identifier markers ([draft], [New York, NY],
    #     [$34,000.23]) emit with their square-bracket wrapping.
    #   * Multiline text uses the triple-quote block form; single-
    #     line text uses the inline-quoted sugar. TEXT emits
    #     immediately under its container's header, before any
    #     objects.
    expected_lines = [
        '# Characters',
        # Anya added first, then Kell — state order within the
        # container-run.
        "## Anya O'Connor(active: true; level: 4; [draft])",
        # Anya's objects (status, current location) — no sub-containers.
        'status(urgent; [New York, NY])',
        'current location @Locations.Camp',
        # Kell Strongman: variables in source-add order.
        '## Kell Strongman(level: 5; max hp: 80; class: "lead engineer"; born: 1985-03-15; active: true)',
        # TEXT emits immediately after the header (v2.7 normative).
        '"Survived the Resort siege"',
        # Then Kell's object-run: health, current location.
        'health(hp: 25; max hp: 80; healing; wounded)',
        'current location @Locations.Resort',
        # Then Kell's container-run: Equipment (recurses into sword).
        '### Equipment(weight: 12.5)',
        'sword(gleaming; "sword: +3 vs goblins"; damage: 3; "engraved: heirloom")',
        '# Locations',
        # Camp added first, then Resort — state order in the container run.
        '## Camp(active: false)',
        'campfire(crackling; warm)',
        '## Resort(rating: "five-star"; [$34,000.23])',
        # TEXT emits immediately after the Resort header, before objects.
        '"""',
        'A coastal fortress, last refuge of the',
        'old guard. Now besieged by goblin raiders.',
        '"""',
        'beach',
        'sentry tower',
    ]
    expected = "\n".join(expected_lines)

    out = serialize(tree)
    assert out == expected, (
        "Canonical output diverged from expected. "
        "Diff (- expected, + actual):\n" + _diff(expected, out)
    )

    # ------------------------------------------------------------------
    # Round-trip stability — serialize ∘ parse ∘ serialize is identity
    # ------------------------------------------------------------------
    tree2 = terse.parse(out)
    out2 = serialize(tree2)
    assert out2 == out, (
        "serialize(parse(serialize(tree))) is not a fixed point. "
        "Diff (- first pass, + second pass):\n" + _diff(out, out2)
    )

    # And the reparsed tree should also re-walk to a structurally
    # equivalent shape — sanity check that the live tree is intact.
    nodes = list(tree2.walk())
    container_names = sorted(n.display_name for n in nodes if n.is_container)
    object_names = sorted(n.display_name for n in nodes if n.is_object)
    assert container_names == [
        "Anya O'Connor", "Camp", "Characters", "Equipment",
        "Kell Strongman", "Locations", "Resort",
    ]
    assert object_names == [
        "beach", "campfire", "current location", "current location",
        "health", "sentry tower", "status", "sword",
    ]


def _diff(a: str, b: str) -> str:
    """Tiny line-level diff helper for failure messages."""
    import difflib
    return "\n".join(difflib.unified_diff(
        a.splitlines(), b.splitlines(),
        fromfile="expected", tofile="actual", lineterm="",
    ))
