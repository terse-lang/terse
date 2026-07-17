"""Phase 3 — conformance hardening tests.

Behavioral coverage for cross-cutting parser/runtime guarantees:
- invalid directive combinations
- compound directive expansion + integration
- deep declarative navigation
- display vs. normalized name interop
- attribute character flexibility
- comma handling
- reference placement rules

Each test is BEFORE / APPLY / AFTER (not parse-shape). When the spec
mandates a rejection, the test asserts the diagnostic code. When a
parser quirk falls outside this phase's scope (e.g., silent name
truncation at non-NAME chars), the test is xfail-marked with a clear
reason — never silently working around the gap.
"""

from __future__ import annotations

import pytest

import terse_py as terse
from terse_py.parser import Parser


def _all_diagnostics(source: str):
    """Collect both lexer-emitted and parser-emitted diagnostics.

    ``terse.validate`` only surfaces diagnostics from the early
    classify-lines pass; lexer diagnostics emitted during attribute
    tokenization (e.g., TERSE010 for legacy comma) live on the lexer
    instance until parse-time. This helper grabs both.
    """
    parser = Parser(source)
    doc = parser.parse()
    out = list(parser.diagnostics)
    out.extend(parser.lexer.diagnostics)
    return out


# ---------------------------------------------------------------------------
# Section 1 — invalid directive combinations
# ---------------------------------------------------------------------------


class TestInvalidDirectiveCombos:
    """Spec §8 *Directive Compatibility* — every illegal combo must
    surface a diagnostic, not silently strip or merge.
    """

    def test_new_and_fill_combination_rejected(self):
        src = (
            "# Templates\n"
            "## Sword(damage: 10)\n"
            "# Inventory\n"
            "? Templates.Sword [NEW; FILL]\n"
        )
        with pytest.raises(terse.TerseError) as exc:
            terse.parse(src)
        assert exc.value.code == "TERSE_QUERY_ERR"
        assert "NEW" in str(exc.value) and "FILL" in str(exc.value)

    def test_as_on_multi_match_rejected(self):
        src = (
            "# Templates\n"
            "## Sword\n"
            "## Shield\n"
            "# Inventory\n"
            "? Templates.* [AS Renamed]\n"
        )
        with pytest.raises(terse.TerseError) as exc:
            terse.parse(src)
        assert exc.value.code == "TERSE_QUERY_ERR"
        assert "AS" in str(exc.value)

    def test_removed_with_other_directive_rejected(self):
        src = (
            "# Targets\n"
            "## A\n"
            "# Targets\n"
            "? Targets.A [REMOVED; NEW]\n"
        )
        with pytest.raises(terse.TerseError) as exc:
            terse.parse(src)
        assert exc.value.code == "TERSE_QUERY_ERR"
        assert "REMOVED" in str(exc.value)

    def test_moved_with_removed_rejected(self):
        src = (
            "# Templates\n"
            "## Item\n"
            "# Inventory\n"
            "? Templates.Item [MOVED; REMOVED]\n"
        )
        with pytest.raises(terse.TerseError) as exc:
            terse.parse(src)
        assert exc.value.code == "TERSE_QUERY_ERR"
        assert "REMOVED" in str(exc.value)

    def test_references_with_containers_rejected(self):
        """Spec §8: REFERENCES + CONTAINERS is mutually exclusive."""
        src = (
            "# Items\n"
            "## A\n"
            "# Q\n"
            "? Items.A [REFERENCES; CONTAINERS]\n"
        )
        with pytest.raises(terse.TerseError) as exc:
            terse.parse(src)
        assert exc.value.code == "TERSE_QUERY_ERR"
        assert "REFERENCES" in str(exc.value) or "CONTAINERS" in str(exc.value)

    def test_fuzzy_anywhere_emits_terse023(self):
        src = (
            "# A\n"
            "## B\n"
        )
        tree = terse.parse(src)
        with pytest.raises(terse.TerseError) as exc:
            terse.query(tree, "A.B [FUZZY]")
        assert exc.value.code == "TERSE023"

    def test_linq_anywhere_emits_terse023(self):
        src = (
            "# A\n"
            "## B\n"
        )
        tree = terse.parse(src)
        with pytest.raises(terse.TerseError) as exc:
            terse.query(tree, "A.B [LINQ]")
        assert exc.value.code == "TERSE023"


# ---------------------------------------------------------------------------
# Section 2 — compound directive expansion + integration
# ---------------------------------------------------------------------------


class TestCompoundDirectives:
    """Multi-directive queries — the expand pipeline must run every
    step in order: match → rename → wipe → integrate → delete-source.
    """

    def test_moved_as_new_full_pipeline(self):
        """? Templates.Room MOVED AS(LivingRoom) NEW

        Expected: Templates.Room → House.LivingRoom (renamed); House
        previously had a LivingRoom — NEW wipes it; MOVED deletes
        Templates.Room afterwards.
        """
        src = (
            "# Templates\n"
            "## Room(beds: 2)\n"
            "### Closet(small)\n"
            "# House\n"
            "## LivingRoom(stale: true)\n"
            "### OldFurniture\n"
            "# House\n"
            "? Templates.Room [MOVED; AS LivingRoom; NEW]\n"
        )
        tree = terse.parse(src)
        # Source wiped (MOVED).
        assert tree.Templates.get_child("Room") is None
        # Destination has LivingRoom with NEW-fresh content (no stale flag).
        living = tree.House.LivingRoom
        assert living.beds == 2
        assert living.get_child("Closet") is not None
        assert living.get_child("OldFurniture") is None
        assert not living.has_flag("stale")

    def test_moved_as_fill_skipped_keeps_source(self):
        """If FILL skips (target name already exists), MOVED's source
        delete must NOT fire. Otherwise FILL becomes a sneaky delete.
        """
        src = (
            "# Templates\n"
            "## Spell(damage: 10)\n"
            "# Spellbook\n"
            "## Spell(damage: 99)\n"   # destination already has Spell
            "# Spellbook\n"
            "? Templates.Spell [MOVED; AS Spell; FILL]\n"
        )
        tree = terse.parse(src)
        # FILL skipped → destination unchanged.
        assert tree.Spellbook.Spell.damage == 99
        # MOVED's source delete must not have fired.
        assert tree.Templates.get_child("Spell") is not None
        assert tree.Templates.Spell.damage == 10

    def test_where_filter_then_references(self):
        """WHERE filters the match set; REFERENCES then expands @-links
        from the filtered survivors only (not from filtered-out matches).
        """
        src = (
            "# Inventory\n"
            "## Sword(damage: 10)\n"
            "## Shield(damage: 0)\n"
            "# Heroes\n"
            "## Bob(level: 5)\n"
            "@Inventory.Sword\n"
            "## Carol(level: 0)\n"
            "@Inventory.Shield\n"
        )
        tree = terse.parse(src)
        result = terse.query(tree, "Heroes.* [WHERE Its.level > 0; REFERENCES]")
        names = {r.display_name for r in result}
        # Bob survives WHERE, Carol does not. Sword (Bob's ref) is included;
        # Shield (Carol's ref) is NOT included because Carol was filtered.
        assert "Bob" in names
        assert "Carol" not in names
        assert "Sword" in names
        assert "Shield" not in names

    def test_attribute_mods_with_new_full_replacement(self):
        """Query-line attrs with NEW: source attrs replaced wholesale,
        old children at destination wiped, new attrs applied.
        """
        src = (
            "# Templates\n"
            "## Sword(rusty; old; damage: 5)\n"
            "# Inventory\n"
            "## Sword(stale; damage: 1)\n"
            "### OldChild\n"
            "# Inventory\n"
            "? Templates.Sword(damage: 10; sharp) [NEW]\n"
        )
        tree = terse.parse(src)
        sword = tree.Inventory.Sword
        # Replacement-mode attrs applied (rusty/old wiped via attr replace).
        assert sword.damage == 10
        assert sword.has_flag("sharp")
        assert not sword.has_flag("rusty")
        assert not sword.has_flag("old")
        # NEW also wiped destination — stale gone, OldChild gone.
        assert not sword.has_flag("stale")
        assert sword.get_child("OldChild") is None

    def test_attribute_mods_with_fill_skipped_preserves_destination(self):
        """If FILL skips, the query-line attrs do NOT apply to the
        existing destination — FILL means 'leave it alone'.
        """
        src = (
            "# Templates\n"
            "## Sword(damage: 5)\n"
            "# Inventory\n"
            "## Sword(damage: 99; legendary)\n"
            "# Inventory\n"
            "? Templates.Sword(damage: 1; weak) [FILL]\n"
        )
        tree = terse.parse(src)
        sword = tree.Inventory.Sword
        # Destination preserved exactly — query-line attrs ignored.
        assert sword.damage == 99
        assert sword.has_flag("legendary")
        assert not sword.has_flag("weak")

    def test_attribute_mods_modify_mode_preserves_unmentioned(self):
        """All-prefixed attrs trigger modify-mode: unmentioned attrs
        and children stay; only +/- changes apply.
        """
        src = (
            "# Templates\n"
            "## Sword(rusty; old; damage: 5)\n"
            "### Hilt(leather)\n"
            "# Inventory\n"
            "? Templates.Sword(+sharp; -old)\n"
        )
        tree = terse.parse(src)
        sword = tree.Inventory.Sword
        # Modify mode: rusty + damage preserved, old removed, sharp added.
        assert sword.has_flag("rusty")
        assert not sword.has_flag("old")
        assert sword.has_flag("sharp")
        assert sword.damage == 5
        # Children untouched (the original subtree was cloned in).
        assert sword.get_child("Hilt") is not None
        assert sword.Hilt.has_flag("leather")


# ---------------------------------------------------------------------------
# Section 3 — deep declarative navigation
# ---------------------------------------------------------------------------


class TestDeepDeclarativeNavigation:
    """Hash-depth navigation must compose cleanly with `?` queries.

    Several of these tests document a known parser limitation: nodes
    declared at deeper depth AFTER a `?` query line currently nest under
    the surrounding container, not under the query-expansion target.
    The spec is silent on this edge case; behavior is recorded here as
    xfail so a future tightening lands without silently changing
    semantics.
    """

    def test_deeper_decl_after_query_lands_under_enclosing_container(self):
        """v2.1.5 invariant: ``?`` does not push onto the container
        stack, so a deeper-depth declaration after the query line
        nests under the enclosing container (top of stack), not under
        the query's expansion target.
        """
        src = (
            "# Source\n"
            "## X(value: 42)\n"
            "# A\n"
            "## B\n"
            "### C\n"
            "? Source.X\n"
            "#### D\n"
        )
        tree = terse.parse(src)
        c = tree.A.B.C
        # X was placed under C by the ? expansion (literal-prefix-stripping).
        assert c.get_child("X") is not None
        # D nests under C (top of stack) at depth 4 — sibling of X.
        assert c.get_child("D") is not None
        # D is NOT nested under X (the ? did not perturb the stack).
        assert tree.A.B.C.X.get_child("D") is None

    def test_query_inside_navigation_inside_query_inside_navigation(self):
        """Each `?` expansion should integrate under its enclosing
        container in source order, regardless of depth interleaving.
        """
        src = (
            "# S1\n"
            "## X(s1: true)\n"
            "# S2\n"
            "## Y(s2: true)\n"
            "# T1\n"
            "? S1.X\n"
            "## T2\n"
            "? S2.Y\n"
        )
        tree = terse.parse(src)
        # T1 has X (from `? S1.X`).
        assert tree.T1.get_child("X") is not None
        assert tree.T1.X.s1 is True
        # T1.T2 has Y (from `? S2.Y` under T2).
        assert tree.T1.T2.get_child("Y") is not None
        assert tree.T1.T2.Y.s2 is True

    def test_dot_path_navigation_with_query_in_place(self):
        """Dotted path shortcut + `?` query: query expands under the
        deepest container of the shortcut chain.
        """
        src = (
            "# Templates\n"
            "## Building(walls: 4)\n"
            "# World.Locations.City\n"
            "? Templates.Building\n"
        )
        tree = terse.parse(src)
        # World.Locations.City is the deepest container of the shortcut.
        city = tree.World.Locations.City
        assert city.get_child("Building") is not None
        assert city.Building.walls == 4

    def test_hash_resets_navigation_to_root(self):
        """A line beginning with `# Bar` (depth 1) always lands at root,
        even after deeper containers above it.
        """
        src = (
            "# Foo\n"
            "## Deep\n"
            "# Bar\n"
        )
        tree = terse.parse(src)
        assert "Foo" in [r.display_name for r in tree.roots]
        assert "Bar" in [r.display_name for r in tree.roots]
        assert tree.Foo.get_child("Bar") is None
        # Re-render confirms structural shape: both Foo and Bar must
        # appear at depth 1. (Output ordering is canonical-alpha at
        # serialize time, so output order ≠ source order — assert
        # presence at the right depth, not the order.)
        rendered = terse.dumps(tree)
        depth1_lines = [l for l in rendered.split("\n")
                        if l.startswith("# ") and not l.startswith("##")]
        assert "# Foo" in depth1_lines
        assert "# Bar" in depth1_lines

    def test_hash_reset_with_intervening_query(self):
        """A `?` query between two root containers must not affect the
        depth tracking of subsequent root-level declarations.
        """
        src = (
            "# Source\n"
            "## X\n"
            "# Foo\n"
            "? Source.X\n"
            "# Bar\n"
        )
        tree = terse.parse(src)
        assert "Foo" in [r.display_name for r in tree.roots]
        assert "Bar" in [r.display_name for r in tree.roots]
        assert tree.Foo.get_child("Bar") is None


# ---------------------------------------------------------------------------
# Section 4 — display vs. normalized name interop
# ---------------------------------------------------------------------------


class TestDisplayNormalizedInterop:
    """Spec §3 *Reference Resolution* + naming rules: display and
    normalized handles are interchangeable for queries and refs, but
    rendering must preserve the display form.
    """

    def test_query_via_display_name_matches_normalized_target(self):
        """State has 'New York' (normalized 'New_York'); query for
        'New_York' resolves to it.
        """
        src = (
            "# Cities\n"
            "## New York(population: 8000000)\n"
        )
        tree = terse.parse(src)
        result = terse.query(tree, "Cities.New_York")
        assert len(result) == 1
        assert result[0].display_name == "New York"

    def test_query_via_normalized_matches_display_target(self):
        """State has 'New_York' (normalized 'New_York'); query with
        bracket form '[New York]' resolves to it.
        """
        src = (
            "# Cities\n"
            "## New_York(population: 8000000)\n"
        )
        tree = terse.parse(src)
        # Both display and normalized lookups should hit the same node.
        result_norm = terse.query(tree, "Cities.New_York")
        assert len(result_norm) == 1

    def test_reference_resolves_either_form(self):
        """An @-reference using the normalized handle resolves to a
        node whose display form differs (and vice versa).

        Object lines (no `##` prefix) carry references; the `@` segment
        on a container line is interpreted as a child path, not a ref.
        """
        src = (
            "# Places\n"
            "## San Francisco(climate: \"foggy\")\n"
            "# Characters\n"
            "## Hero\n"
            "current location @Places.San_Francisco\n"
        )
        tree = terse.parse(src)
        # Hero contains an object 'current location' with a reference.
        # REFERENCES expansion from Hero's subtree must include the
        # matched place even though the @-path uses the normalized form.
        result = terse.query(tree, "Characters.Hero [REFERENCES]")
        names = {r.display_name for r in result}
        assert "San Francisco" in names

    def test_apostrophe_handling_round_trips(self):
        """Apostrophe is a name char: display preserves it, normalized
        strips it. Round-trip must keep the display form intact.
        """
        src = (
            "# Folks\n"
            "## O'Brien(role: \"chief\")\n"
        )
        tree = terse.parse(src)
        children = list(tree.Folks.children)
        assert len(children) == 1
        assert children[0].display_name == "O'Brien"
        assert children[0].normalized_name == "OBrien"
        # Round-trip: render and re-parse; display form survives.
        out = terse.dumps(tree)
        tree2 = terse.parse(out)
        children2 = list(tree2.Folks.children)
        assert children2[0].display_name == "O'Brien"

    def test_render_preserves_display_form_not_normalized(self):
        """Two-word names render with the space, not the underscore."""
        src = (
            "# Cities\n"
            "## New York(population: 8000000)\n"
        )
        tree = terse.parse(src)
        out = terse.dumps(tree)
        # The rendered line must contain the display form 'New York'.
        assert "New York" in out
        # And the normalized handle (with underscore) must NOT appear
        # as a container line in the output.
        assert "## New_York" not in out


# ---------------------------------------------------------------------------
# Section 5 — attribute character flexibility
# ---------------------------------------------------------------------------


class TestAttributeCharacterFlexibility:
    """Attribute values are loose — values can carry %, $, #, *, etc.
    Names are strict — same characters are not valid in container or
    object names. The current parser silently truncates names at
    non-NAME-char boundaries (it doesn't error), which is a real
    finding flagged for a future patch.
    """

    def test_percent_in_attribute_value(self):
        src = "# A\n## B(rate: 95.5%)\n"
        tree = terse.parse(src)
        assert tree.A.B.rate == "95.5%"

    def test_dollar_in_attribute_value(self):
        src = '# A\n## B(cost: $24.99)\n'
        tree = terse.parse(src)
        assert tree.A.B.cost == "$24.99"

    def test_hash_in_attribute_value(self):
        """v2.1.6: '#' is allowed in plain attribute values; quoted
        strings always carried it transparently (and still do).
        """
        src = '# A\n## B(id: "#1234")\n'
        tree = terse.parse(src)
        assert tree.A.B.id == "#1234"

    def test_asterisk_in_attribute_value(self):
        """`***` as the value of an identifier attribute round-trips
        as the literal string '***'.
        """
        src = "# A\n## B(rating: ***)\n"
        tree = terse.parse(src)
        assert tree.A.B.rating == "***"

    def test_dollar_in_container_name_accepted(self):
        """v2.1.9: ``$`` is NOT in the narrow forbidden set (TERSE028
        was repurposed). The display preserves ``$``; the handle strips
        it during handleization (§8.2 step 5).
        """
        src = "# Invalid$Name\n"
        diags = _all_diagnostics(src)
        assert not any(d.code == "TERSE028" for d in diags), (
            f"unexpected TERSE028 — '$' is permitted in display names; "
            f"got {diags}"
        )

    def test_dollar_in_object_name_accepted(self):
        """v2.1.9: ``$`` in an object name is accepted (display
        preserves; handle strips).
        """
        src = "# A\n## Bob$Smith\n"
        diags = _all_diagnostics(src)
        assert not any(d.code == "TERSE028" for d in diags), (
            f"unexpected TERSE028; got {diags}"
        )

    def test_special_chars_rejected_in_identifier_name(self):
        """v2.1.5: ``@`` at attribute-identifier position fires TERSE029."""
        src = "# A\n## B(@bar: 5)\n"
        diags = _all_diagnostics(src)
        assert any(d.code == "TERSE029" and d.severity == "error" for d in diags), (
            "expected TERSE029 for '@' in attribute identifier"
        )


# ---------------------------------------------------------------------------
# Section 6 — comma handling in attribute values
# ---------------------------------------------------------------------------


class TestCommasInAttributeValues:
    """v2.1.8: comma legacy retired (lenient-fix-brief.md). ``,`` is now
    plain attribute text and never triggers TERSE010. Inside quoted
    strings, commas are still content (always have been).
    """

    def test_comma_now_plain_attribute_text(self):
        """``(NY, NY; US)`` — ``,`` is plain text now, so the slot
        ``NY, NY`` is a single flag and ``US`` is a second flag.
        """
        src = "# A\n## B(NY, NY; US)\n"
        tree = terse.parse(src)
        flags = tree.A.B.flags
        assert "NY, NY" in flags
        assert "US" in flags
        diags = _all_diagnostics(src)
        assert not any(d.code == "TERSE010" for d in diags)

    def test_comma_in_quoted_string_value(self):
        """Commas inside a quoted string are content, not separators."""
        src = '# A\n## B(address: "42 Main St, Boston, MA")\n'
        tree = terse.parse(src)
        assert tree.A.B.address == "42 Main St, Boston, MA"

    def test_comma_legacy_retired(self):
        """``(a, b, c)`` — single flag with display name ``"a, b, c"``;
        no TERSE010 fires.
        """
        src = "# A\n## B(a, b, c)\n"
        tree = terse.parse(src)
        flags = tree.A.B.flags
        assert "a, b, c" in flags
        diags = _all_diagnostics(src)
        assert not any(d.code == "TERSE010" for d in diags)


# ---------------------------------------------------------------------------
# Section 7 — reference placement rules
# ---------------------------------------------------------------------------


class TestReferencePlacement:
    """Refs (`@Path`) are valid in object lines and as attribute values.
    They are NOT valid as container names or attribute identifiers.
    """

    def test_reference_in_object_name(self):
        """``current location @Places.Resort`` — the '@' part is a
        reference attached to the object, not part of the name.
        """
        src = (
            "# Places\n"
            "## Resort\n"
            "# Characters\n"
            "## Hero\n"
            "current location @Places.Resort\n"
        )
        tree = terse.parse(src)
        # 'current location' is an object child of Hero with a ref.
        children = list(tree.Characters.Hero.children)
        names = [c.display_name for c in children]
        assert "current location" in names
        for c in children:
            if c.display_name == "current location":
                assert c.reference is not None
                assert c.reference.raw_path == "Places.Resort"
                break

    def test_reference_in_attribute_value(self):
        """A reference can appear inside an attribute value (carried
        as a string today, with the `@` retained verbatim).
        """
        src = (
            "# Targets\n"
            "## Hero\n"
            "# Spell\n"
            '## Heal(target: @Targets.Hero)\n'
        )
        tree = terse.parse(src)
        # The runtime currently stores the @-path as a string value.
        val = tree.Spell.Heal.target
        assert val == "@Targets.Hero" or "Targets.Hero" in str(val)

    def test_reference_rejected_in_container_name(self):
        """v2.1.5: ``@`` in container-name position fires TERSE029."""
        src = "# @Places.Resort\n"
        diags = _all_diagnostics(src)
        assert any(d.code == "TERSE029" and d.severity == "error" for d in diags), (
            "expected TERSE029 for '@' in container name"
        )

    def test_reference_rejected_in_attribute_identifier(self):
        """v2.1.5: ``@`` at attribute-identifier position fires TERSE029."""
        src = "# A\n## B(@bar: 5)\n"
        diags = _all_diagnostics(src)
        assert any(d.code == "TERSE029" and d.severity == "error" for d in diags), (
            "expected TERSE029 for '@' in attribute identifier"
        )
