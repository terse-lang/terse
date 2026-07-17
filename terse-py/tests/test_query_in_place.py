"""Phase 1.8 — query-in-place mutation directive execution.

Behavioral tests with explicit BEFORE / APPLY / AFTER state assertions.
Each test exercises one directive (or directive combo) end-to-end:
parse a TERSE source, run the in-place query expansion, then assert
container/object/attribute presence and values on the resulting state.

Citations point to the spec sections that govern each behavior.
"""

from __future__ import annotations

import pytest

import terse_py as terse


# ---------------------------------------------------------------------------
# Default behavior (no NEW / FILL): existing apply-path semantics
# ---------------------------------------------------------------------------

class TestDefaultBehavior:
    """No conflict-resolution directive — TERSE default merge rules apply.

    Spec §6 *Mutation Semantics*: re-declared name's attributes are
    replaced (or modified per +/- prefixes); children of unmentioned
    names are preserved; new names are added. Spec §7b: query-in-place
    routes through this same apply path.
    """

    def test_default_replaces_attributes_preserves_children(self):
        """Re-declared container's attrs are replaced; existing children kept.

        BEFORE: # C / ## Foo(hi) / ### Fee1
        APPLY:  ? Replacements.Foo with Replacements.Foo(bye) / Fee2(joe)
        AFTER:  # C / ## Foo(bye) / ### Fee1 / ### Fee2(joe)
                (Foo's `hi` flag replaced with `bye`; Fee1 preserved
                because it isn't mentioned in the expansion; Fee2 added.)
        """
        src = (
            "# C\n"
            "## Foo(hi)\n"
            "### Fee1\n"
            "# Replacements\n"
            "## Foo(bye)\n"
            "### Fee2(joe)\n"
            "# C\n"
            "? Replacements.Foo\n"
        )
        tree = terse.parse(src)

        foo = tree.C.Foo
        assert foo.has_flag("bye")
        assert not foo.has_flag("hi")  # replaced wholesale
        # Fee1 preserved (not mentioned in expansion).
        assert foo.get_child("Fee1") is not None
        # Fee2 added by the merge.
        fee2 = foo.get_child("Fee2")
        assert fee2 is not None
        assert fee2.has_flag("joe")

    def test_default_merges_via_query(self):
        """Query-in-place expansion replaces target attrs but keeps subtree.

        BEFORE: # Items / ## Sword(rusty) / ### Hilt
                # Templates / ## Sword(sharp)
        APPLY:  # Items / ? Templates.Sword
        AFTER:  # Items / ## Sword(sharp) / ### Hilt
        """
        src = (
            "# Items\n"
            "## Sword(rusty)\n"
            "### Hilt\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "# Items\n"
            "? Templates.Sword\n"
        )
        tree = terse.parse(src)

        sword = tree.Items.Sword
        assert sword.has_flag("sharp")
        assert not sword.has_flag("rusty")
        assert sword.get_child("Hilt") is not None  # preserved

    def test_default_adds_new_names(self):
        """Wildcard expansion adds previously-absent names; existing kept.

        BEFORE: # Inv / ## Existing
                # Loot / ## ItemA / ## ItemB
        APPLY:  # Inv / ? Loot.*
        AFTER:  # Inv / ## Existing / ## ItemA / ## ItemB
        """
        src = (
            "# Inv\n"
            "## Existing\n"
            "# Loot\n"
            "## ItemA\n"
            "## ItemB\n"
            "# Inv\n"
            "? Loot.*\n"
        )
        tree = terse.parse(src)

        inv = tree.Inv
        assert inv.get_child("Existing") is not None
        assert inv.get_child("ItemA") is not None
        assert inv.get_child("ItemB") is not None


# ---------------------------------------------------------------------------
# NEW directive — wipe-before-copy
# ---------------------------------------------------------------------------

class TestNewDirective:
    """NEW pre-wipes the destination subtree, then default-integrates.

    Spec §6: NEW on container "wipes children and attributes,
    recreates fresh."
    """

    def test_new_wipes_subtree_then_applies(self):
        """NEW deletes the named container at target, then adds the match.

        BEFORE: # Inv / ## Sword(rusty) / ### Hilt(gold)
                # Templates / ## Sword(sharp)
        APPLY:  # Inv / ? Templates.Sword NEW
        AFTER:  # Inv / ## Sword(sharp)   (Hilt is gone)
        """
        src = (
            "# Inv\n"
            "## Sword(rusty)\n"
            "### Hilt(gold)\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "# Inv\n"
            "? Templates.Sword [NEW]\n"
        )
        tree = terse.parse(src)

        sword = tree.Inv.Sword
        assert sword.has_flag("sharp")
        assert not sword.has_flag("rusty")
        # Hilt was wiped because NEW replaces the entire subtree.
        assert sword.get_child("Hilt") is None

    def test_new_on_missing_destination_just_adds(self):
        """NEW with no existing destination is a plain add (no-op pre-wipe).

        BEFORE: # Inv (empty)
                # Templates / ## Sword(sharp)
        APPLY:  # Inv / ? Templates.Sword NEW
        AFTER:  # Inv / ## Sword(sharp)
        """
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "# Inv\n"
            "? Templates.Sword [NEW]\n"
        )
        tree = terse.parse(src)
        sword = tree.Inv.get_child("Sword")
        assert sword is not None
        assert sword.has_flag("sharp")

    def test_new_with_as_rename(self):
        """NEW + AS: wipe (renamed) target, add renamed match.

        BEFORE: # Inv / ## Excalibur(stub)
                # Templates / ## Sword(sharp) / ### Hilt(gold)
        APPLY:  # Inv / ? Templates.Sword NEW AS(Excalibur)
        AFTER:  # Inv / ## Excalibur(sharp) / ### Hilt(gold)
                (Excalibur's `stub` is wiped; Hilt comes in fresh.)
        """
        src = (
            "# Inv\n"
            "## Excalibur(stub)\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "### Hilt(gold)\n"
            "# Inv\n"
            "? Templates.Sword [NEW; AS Excalibur]\n"
        )
        tree = terse.parse(src)
        ex = tree.Inv.Excalibur
        assert ex.has_flag("sharp")
        assert not ex.has_flag("stub")
        hilt = ex.get_child("Hilt")
        assert hilt is not None
        assert hilt.has_flag("gold")

    def test_new_with_moved_source_deleted(self):
        """NEW + MOVED: pre-wipe target, copy source, then delete source."""
        src = (
            "# Inv\n"
            "## Sword(rusty)\n"
            "### Hilt\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "# Inv\n"
            "? Templates.Sword [NEW; MOVED]\n"
        )
        tree = terse.parse(src)
        # Destination wiped + repopulated.
        sword = tree.Inv.Sword
        assert sword.has_flag("sharp")
        assert not sword.has_flag("rusty")
        assert sword.get_child("Hilt") is None
        # Source removed (MOVED).
        assert tree.Templates.get_child("Sword") is None


# ---------------------------------------------------------------------------
# FILL directive — skip if name already at target
# ---------------------------------------------------------------------------

class TestFillDirective:
    """FILL skips the entire declaration block when target name exists.

    Spec §7b: FILL is a per-top-level-name guard. New in v2.1.3 — not
    present in C# reference (which silently strips unknown directives).
    """

    def test_fill_skips_when_destination_exists(self):
        """Existing target name → entire block skipped (whole subtree).

        BEFORE: # Places / ## Resort / ### Reception
                # Templates / ## Resort(pretty) / ### Entryway
        APPLY:  # Places / ? Templates.Resort FILL
        AFTER:  unchanged from BEFORE — Resort untouched.
        """
        src = (
            "# Places\n"
            "## Resort\n"
            "### Reception\n"
            "# Templates\n"
            "## Resort(pretty)\n"
            "### Entryway\n"
            "# Places\n"
            "? Templates.Resort [FILL]\n"
        )
        tree = terse.parse(src)
        resort = tree.Places.Resort
        assert not resort.has_flag("pretty")
        assert resort.get_child("Reception") is not None
        # Entryway was NOT integrated — FILL skipped the whole block.
        assert resort.get_child("Entryway") is None

    def test_fill_applies_when_destination_absent(self):
        """No existing target name → FILL behaves like default add.

        BEFORE: # Places (empty) / # Templates / ## Resort(pretty) / ### Entryway
        APPLY:  # Places / ? Templates.Resort FILL
        AFTER:  # Places / ## Resort(pretty) / ### Entryway
        """
        src = (
            "# Places\n"
            "# Templates\n"
            "## Resort(pretty)\n"
            "### Entryway\n"
            "# Places\n"
            "? Templates.Resort [FILL]\n"
        )
        tree = terse.parse(src)
        resort = tree.Places.get_child("Resort")
        assert resort is not None
        assert resort.has_flag("pretty")
        assert resort.get_child("Entryway") is not None

    def test_fill_with_attribute_mod_on_query_line(self):
        """User's example: ? Templates.Room(+fancy) FILL AS(Living Room).

        BEFORE: # Places (empty) / # Templates / ## Room(square) / ### Furniture
        APPLY:  # Places / ? Templates.Room(+fancy) FILL AS(Living Room)
        AFTER:  # Places / ## Living Room(square; fancy) / ### Furniture
        """
        src = (
            "# Places\n"
            "# Templates\n"
            "## Room(square)\n"
            "### Furniture\n"
            "# Places\n"
            "? Templates.Room(+fancy) [FILL; AS Living Room]\n"
        )
        tree = terse.parse(src)
        living = tree.Places.get_child("Living_Room")
        assert living is not None
        assert living.has_flag("square")  # preserved (modify mode via +)
        assert living.has_flag("fancy")  # added
        assert living.get_child("Furniture") is not None

    def test_fill_with_as_skips_when_renamed_target_exists(self):
        """FILL checks the *renamed* name at target, not the source name.

        BEFORE: # Places / ## Living Room(orig)
                # Templates / ## Room(template)
        APPLY:  # Places / ? Templates.Room FILL AS(Living Room)
        AFTER:  Living Room untouched (FILL saw the renamed name exists).
        """
        src = (
            "# Places\n"
            "## Living Room(orig)\n"
            "# Templates\n"
            "## Room(template)\n"
            "# Places\n"
            "? Templates.Room [FILL; AS Living Room]\n"
        )
        tree = terse.parse(src)
        living = tree.Places.Living_Room
        assert living.has_flag("orig")
        assert not living.has_flag("template")
        # FILL'd against renamed target — no Room appears.
        assert tree.Places.get_child("Room") is None

    def test_fill_skip_does_not_trigger_moved_source_delete(self):
        """MOVED + FILL: when FILL skips, source must NOT be deleted.

        Spec brief §E: 'MOVED's effect is after the move completes. If
        FILL skipped, no move happened, source stays.'
        """
        src = (
            "# Places\n"
            "## Resort\n"
            "# Templates\n"
            "## Resort(pretty)\n"
            "# Places\n"
            "? Templates.Resort [FILL; MOVED]\n"
        )
        tree = terse.parse(src)
        # FILL skipped — destination unchanged.
        assert not tree.Places.Resort.has_flag("pretty")
        # Source preserved because no move happened.
        assert tree.Templates.get_child("Resort") is not None

    def test_new_and_fill_combination_is_error(self):
        """NEW and FILL are mutually exclusive — TERSE_QUERY_ERR raised."""
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword\n"
            "# Inv\n"
            "? Templates.Sword [NEW; FILL]\n"
        )
        with pytest.raises(terse.TerseError) as exc_info:
            terse.parse(src)
        assert exc_info.value.code == "TERSE_QUERY_ERR"
        assert "mutually exclusive" in str(exc_info.value).lower() or \
               "NEW" in str(exc_info.value)


# ---------------------------------------------------------------------------
# AS directive — rename during expansion
# ---------------------------------------------------------------------------

class TestAsDirective:
    """AS(NewName) renames the matched node during the copy.

    Spec §6 + §8: requires a single-match query.
    """

    def test_as_renames_during_expansion(self):
        """The renamed node is integrated; the original name does NOT appear.

        BEFORE: # Inv (empty) / # Templates / ## Sword(sharp) / ### Hilt(gold)
        APPLY:  # Inv / ? Templates.Sword AS(Excalibur)
        AFTER:  # Inv / ## Excalibur(sharp) / ### Hilt(gold)
        """
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "### Hilt(gold)\n"
            "# Inv\n"
            "? Templates.Sword [AS Excalibur]\n"
        )
        tree = terse.parse(src)
        ex = tree.Inv.get_child("Excalibur")
        assert ex is not None
        assert ex.has_flag("sharp")
        hilt = ex.get_child("Hilt")
        assert hilt is not None
        assert hilt.has_flag("gold")
        # Original name did NOT slip through — Inv has no `Sword`.
        assert tree.Inv.get_child("Sword") is None
        # Source unchanged (AS doesn't move).
        assert tree.Templates.get_child("Sword") is not None

    def test_as_on_multi_match_is_error(self):
        """AS requires a single-match query (spec §8)."""
        src = (
            "# Inv\n"
            "# Templates\n"
            "## ItemA\n"
            "## ItemB\n"
            "# Inv\n"
            "? Templates.* [AS Renamed]\n"
        )
        with pytest.raises(terse.TerseError) as exc_info:
            terse.parse(src)
        assert exc_info.value.code == "TERSE_QUERY_ERR"

    def test_as_combined_with_moved(self):
        """AS + MOVED: rename and delete source.

        BEFORE: # Inv / # Templates / ## Sword
        APPLY:  # Inv / ? Templates.Sword MOVED AS(Excalibur)
        AFTER:  # Inv / ## Excalibur ; Templates.Sword deleted.
        """
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "# Inv\n"
            "? Templates.Sword [MOVED; AS Excalibur]\n"
        )
        tree = terse.parse(src)
        assert tree.Inv.get_child("Excalibur") is not None
        assert tree.Inv.get_child("Sword") is None
        assert tree.Templates.get_child("Sword") is None


# ---------------------------------------------------------------------------
# MOVED directive — delete source after integration
# ---------------------------------------------------------------------------

class TestMovedDirective:
    """MOVED deletes the source node from its original parent after copy.

    Spec §6 + §7b: source-side deletion happens *after* integration.
    """

    def test_moved_deletes_source_after_integration(self):
        """Standard MOVED: target gets the node, source loses it."""
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "### Hilt(gold)\n"
            "# Inv\n"
            "? Templates.Sword [MOVED]\n"
        )
        tree = terse.parse(src)
        # Target has the moved node + its subtree.
        sword = tree.Inv.get_child("Sword")
        assert sword is not None
        assert sword.has_flag("sharp")
        assert sword.get_child("Hilt") is not None
        # Source gone.
        assert tree.Templates.get_child("Sword") is None

    def test_moved_keeps_source_on_fill_skip(self):
        """If FILL skips integration, MOVED must NOT delete the source."""
        src = (
            "# Places\n"
            "## Resort(orig)\n"
            "# Templates\n"
            "## Resort(template)\n"
            "# Places\n"
            "? Templates.Resort [FILL; MOVED]\n"
        )
        tree = terse.parse(src)
        # FILL skipped — source preserved.
        assert tree.Templates.get_child("Resort") is not None
        # Destination preserved.
        assert tree.Places.Resort.has_flag("orig")

    def test_moved_with_fill_skip_does_not_delete_source(self):
        """Mirror of above — duplicated for clarity per the brief."""
        src = (
            "# Inv\n"
            "## Sword(orig)\n"
            "# Templates\n"
            "## Sword(template)\n"
            "# Inv\n"
            "? Templates.Sword [FILL; MOVED]\n"
        )
        tree = terse.parse(src)
        assert tree.Templates.get_child("Sword") is not None
        assert tree.Inv.Sword.has_flag("orig")

    def test_moved_with_new(self):
        """MOVED + NEW: pre-wipe at target, then copy + delete source."""
        src = (
            "# Inv\n"
            "## Sword(rusty)\n"
            "### Hilt\n"
            "# Templates\n"
            "## Sword(sharp)\n"
            "# Inv\n"
            "? Templates.Sword [NEW; MOVED]\n"
        )
        tree = terse.parse(src)
        sword = tree.Inv.Sword
        assert sword.has_flag("sharp")
        assert not sword.has_flag("rusty")
        assert sword.get_child("Hilt") is None
        assert tree.Templates.get_child("Sword") is None


# ---------------------------------------------------------------------------
# REMOVED in query position — short-circuit deletion
# ---------------------------------------------------------------------------

class TestRemovedInQueryPosition:
    """REMOVED in query position deletes each matched node from its parent.

    Spec §6c, §6d, §8: REMOVED is always standalone — it cannot
    combine with MOVED, AS, NEW, FILL, etc.
    """

    def test_removed_in_query_position_deletes_matches(self):
        """? Path REMOVED removes the matched node."""
        src = (
            "# Targets\n"
            "## A\n"
            "## B\n"
            "## C\n"
            "# Targets\n"
            "? Targets.A [REMOVED]\n"
        )
        tree = terse.parse(src)
        assert tree.Targets.get_child("A") is None
        assert tree.Targets.get_child("B") is not None
        assert tree.Targets.get_child("C") is not None

    def test_removed_alone_no_other_directives(self):
        """REMOVED works without any other directive present."""
        src = (
            "# Items\n"
            "## Bauble\n"
            "# Items\n"
            "? Items.Bauble [REMOVED]\n"
        )
        tree = terse.parse(src)
        assert tree.Items.get_child("Bauble") is None

    def test_removed_with_other_directive_is_error(self):
        """REMOVED + MOVED is a TERSE_QUERY_ERR (REMOVED is standalone)."""
        src = (
            "# Items\n"
            "## Bauble\n"
            "# Items\n"
            "? Items.Bauble [REMOVED; MOVED]\n"
        )
        with pytest.raises(terse.TerseError) as exc_info:
            terse.parse(src)
        assert exc_info.value.code == "TERSE_QUERY_ERR"


# ---------------------------------------------------------------------------
# APPEND — text mutation on container
# ---------------------------------------------------------------------------

class TestAppend:
    """APPEND appends text to a container's TEXT.

    Phase 3 (spec v2.1.4): query-position APPEND (``? path APPEND
    "text"``) is rejected. Pure queries cannot mutate state; the prior
    Phase 1.8 carve-out for APPEND was retired by the user. APPEND now
    requires a container-level declaration. The three container-line
    forms (``## Notes APPEND "..."``, pre-block, post-block) remain
    xfail pending the lexer patch tracked elsewhere.
    """

    def test_append_query_position_rejected_creates_text_when_absent(self):
        """``? Notes APPEND "text"`` is rejected with TERSE_QUERY_ERR.

        Pre-Phase 3 this directive form created TEXT on the matched
        container. The new invariant is that pure queries (``?`` lines)
        never mutate state — APPEND must arrive through a container-
        level declaration.
        """
        src = (
            "# Notes\n"
            "# Notes\n"
            '? Notes [APPEND "First observation"]\n'
        )
        with pytest.raises(terse.TerseError) as exc_info:
            terse.parse(src)
        assert exc_info.value.code == "TERSE_QUERY_ERR"
        assert "query-position APPEND" in str(exc_info.value)
        assert "container-level declaration" in str(exc_info.value)

    def test_append_query_position_rejected_concatenates_existing_text(self):
        """``? Notes APPEND "text"`` is rejected even when TEXT exists.

        Pre-Phase 3 this concatenated with the existing container TEXT.
        Phase 3 rejects the form regardless of prior TEXT state.
        """
        src = (
            "# Notes\n"
            '"Existing"\n'
            "# Notes\n"
            '? Notes [APPEND "Second observation"]\n'
        )
        with pytest.raises(terse.TerseError) as exc_info:
            terse.parse(src)
        assert exc_info.value.code == "TERSE_QUERY_ERR"
        assert "query-position APPEND" in str(exc_info.value)

    def test_append_query_position_rejected_appends_to_each_match(self):
        """``? Section.* APPEND "..."`` is rejected on wildcard match.

        Pre-Phase 3 this fired APPEND once per matched container. Phase
        3 rejects the directive form before the matches are even
        traversed.
        """
        src = (
            "# Section\n"
            "## A\n"
            "## B\n"
            "# Section\n"
            '? Section.* [APPEND "appended"]\n'
        )
        with pytest.raises(terse.TerseError) as exc_info:
            terse.parse(src)
        assert exc_info.value.code == "TERSE_QUERY_ERR"
        assert "query-position APPEND" in str(exc_info.value)

    def test_append_single_line_form(self):
        # v2.5 form: bracketed tail. Bug-fix cluster wires the
        # container-line APPEND through to text-append at parse time.
        src = (
            "# Notes\n"
            '## Inner [APPEND "Single-line append"]\n'
        )
        tree = terse.parse(src)
        assert tree.Notes.Inner.text == "Single-line append"

    def test_append_pre_block_form(self):
        # ``## Inner`` first sets TEXT "First"; the reopen with a bare
        # ``[APPEND]`` tail marks the following triple-quote block for
        # append, yielding "First\nmulti-line\nmulti-line2".
        src = (
            "# Notes\n"
            "## Inner\n"
            '"First"\n'
            "## Inner [APPEND]\n"
            '"""\n'
            "multi-line\n"
            "multi-line2\n"
            '"""\n'
        )
        tree = terse.parse(src)
        assert tree.Notes.Inner.text == "First\nmulti-line\nmulti-line2"

    def test_append_post_block_form(self):
        # Post-block form: the triple-quote close line carries the
        # ``[APPEND]`` tail. The block joins the standing TEXT with a
        # single-newline separator.
        src = (
            "# Notes\n"
            "## Inner\n"
            '"pre-existing"\n'
            "## Inner\n"
            '"""\n'
            "text content\n"
            '""" [APPEND]\n'
        )
        tree = terse.parse(src)
        assert tree.Notes.Inner.text == "pre-existing\ntext content"


# ---------------------------------------------------------------------------
# Attribute modifications on the query line
# ---------------------------------------------------------------------------

class TestAttributeModificationsOnQueryLine:
    """Spec §6a + §H: query-line attrs apply to each match before integration.

    Replacement mode (no prefixes) wipes the matched node's attrs;
    modify mode (all prefixed, OR MERGED present) surgically edits.
    """

    def test_replacement_mode_attrs_on_match(self):
        """Unprefixed attrs replace the matched node's attrs wholesale."""
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword(rusty; old)\n"
            "# Inv\n"
            "? Templates.Sword(damage: 10; sharp)\n"
        )
        tree = terse.parse(src)
        sword = tree.Inv.get_child("Sword")
        assert sword is not None
        # Original `rusty`, `old` flags wiped (replacement mode).
        assert not sword.has_flag("rusty")
        assert not sword.has_flag("old")
        assert sword.has_flag("sharp")
        assert sword.get_identifier("damage") == 10

    def test_modify_mode_attrs_on_match(self):
        """All-prefixed attrs surgically modify the matched node's attrs."""
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword(rusty; old; damage: 5)\n"
            "# Inv\n"
            "? Templates.Sword(+sharp; -old)\n"
        )
        tree = terse.parse(src)
        sword = tree.Inv.get_child("Sword")
        assert sword is not None
        # Unmentioned `rusty` preserved (modify mode).
        assert sword.has_flag("rusty")
        # `old` removed via -old.
        assert not sword.has_flag("old")
        # `sharp` added via +sharp.
        assert sword.has_flag("sharp")
        # Unmentioned `damage` preserved.
        assert sword.get_identifier("damage") == 5

    def test_merged_directive_forces_modify_mode(self):
        """MERGED makes unprefixed attrs behave as add-only (modify mode)."""
        src = (
            "# Inv\n"
            "# Templates\n"
            "## Sword(rusty; damage: 5)\n"
            "# Inv\n"
            "? Templates.Sword(sharp) [MERGED]\n"
        )
        tree = terse.parse(src)
        sword = tree.Inv.get_child("Sword")
        assert sword is not None
        # `rusty` preserved because MERGED forced modify mode.
        assert sword.has_flag("rusty")
        assert sword.has_flag("sharp")
        assert sword.get_identifier("damage") == 5

    def test_attribute_mods_combine_with_fill(self):
        """Attr mods + FILL: when FILL doesn't skip, attrs apply to clone."""
        src = (
            "# Places\n"
            "# Templates\n"
            "## Resort(plain)\n"
            "# Places\n"
            "? Templates.Resort(+fancy) [FILL]\n"
        )
        tree = terse.parse(src)
        resort = tree.Places.get_child("Resort")
        assert resort is not None
        assert resort.has_flag("plain")  # preserved (modify via +)
        assert resort.has_flag("fancy")

    def test_attribute_mods_combine_with_as_and_new(self):
        """Attr mods apply to the clone; AS renames; NEW pre-wipes target."""
        src = (
            "# Inv\n"
            "## Excalibur(stub; old)\n"
            "# Templates\n"
            "## Sword(magical)\n"
            "# Inv\n"
            "? Templates.Sword(damage: 100; sharp) [NEW; AS Excalibur]\n"
        )
        tree = terse.parse(src)
        ex = tree.Inv.Excalibur
        assert not ex.has_flag("stub")  # NEW wiped
        assert not ex.has_flag("old")  # NEW wiped
        # Replacement-mode attrs replace the source's attrs on the clone:
        # only `damage` and `sharp` survive on Excalibur.
        assert not ex.has_flag("magical")
        assert ex.has_flag("sharp")
        assert ex.get_identifier("damage") == 100


# ---------------------------------------------------------------------------
# Reserved (de-scoped in v2.1.3) directives
# ---------------------------------------------------------------------------

class TestReserveDeScopedDirectives:
    """v2.1.3: ALL_OBJECTS, ALL_CONTAINERS, SOURCE are reserved (TERSE023).

    Spec/syntax/01-token-catalog.md §2d adds these to the reserved
    list. Conforming parsers must reject with TERSE023.
    """

    def test_all_objects_emits_terse023(self):
        diags = terse.validate(
            "# T\n? Region.* [ALL_OBJECTS visible: true]\n"
        )
        assert any(
            d.code == "TERSE023" and "ALL_OBJECTS" in d.message
            for d in diags
        )

    def test_all_containers_emits_terse023(self):
        diags = terse.validate(
            "# T\n? Region.* [ALL_CONTAINERS visible: true]\n"
        )
        assert any(
            d.code == "TERSE023" and "ALL_CONTAINERS" in d.message
            for d in diags
        )

    def test_source_emits_terse023(self):
        diags = terse.validate(
            "# T\n? Data.* [SOURCE path]\n"
        )
        assert any(
            d.code == "TERSE023" and "SOURCE" in d.message
            for d in diags
        )


# ---------------------------------------------------------------------------
# End-to-end: pipeline mental model
# ---------------------------------------------------------------------------

class TestPipelineMentalModel:
    """The user's 'expand as typed' framing — query result equals inline state.

    Spec §7b + brief §B mental model: in-place query expansion is
    equivalent to typing the resolved subtree inline at the target.
    """

    def test_expansion_equivalent_to_inline_declaration(self):
        """Two equivalent state trees: one via query, one via inline decl."""
        # Tree A — built via in-place query expansion.
        src_query = (
            "# Templates\n"
            "## Sword(sharp)\n"
            "### Hilt(gold)\n"
            "# Inv\n"
            "? Templates.Sword\n"
        )
        tree_a = terse.parse(src_query)

        # Tree B — built by typing the resolved subtree inline.
        src_inline = (
            "# Templates\n"
            "## Sword(sharp)\n"
            "### Hilt(gold)\n"
            "# Inv\n"
            "## Sword(sharp)\n"
            "### Hilt(gold)\n"
        )
        tree_b = terse.parse(src_inline)

        # Both trees should have an Inv.Sword(sharp) with Hilt(gold) child.
        for tree in (tree_a, tree_b):
            sword = tree.Inv.Sword
            assert sword.has_flag("sharp")
            hilt = sword.get_child("Hilt")
            assert hilt is not None
            assert hilt.has_flag("gold")
        # And both have Templates.Sword unchanged.
        for tree in (tree_a, tree_b):
            tpl = tree.Templates.Sword
            assert tpl.has_flag("sharp")
