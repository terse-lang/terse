"""v2.7 design correction — kind-scoped ordering + normative TEXT
position.

Canonical container body: header (+ attrs) → TEXT → objects (ordered
run) → sub-containers (ordered run). No interleaving; the flat-file
grammar cannot express object-after-container without the bare-reopen
serialization hack that this correction retires.

Matrix per BRIEF_kind_scoped_ordering.md:
- Kind-scoping: cross-kind anchors emit TERSE032; FIRST / LAST scope
  to own kind-run; run rule within each kind; root-level container
  reorder unchanged.
- TEXT: emits immediately under header; round-trip fixed point; text
  under a sub-container binds to the sub-container (not the parent);
  TERSE045 last-wins unchanged.
- MOVED landings: object MOVED into a container with sub-containers
  lands at end of the OBJECT run; container MOVED lands at end of the
  container run.
- Lou's "Dead Characters" gutcheck as a verbatim conformance test.

Also cross-references the retired interleave suite in
``test_v2_5_ordering.py`` (§TestKindScopedCanonicalEmission /
§TestSerializerNeverRepeatsHeader) for the canonical-normalization
half; those tests belong there since they extend the v2.5 D2 ordering
suite.
"""

import terse_py as terse


def _child_names(container) -> list[str]:
    return [c.display_name for c in container.children]


# ---------------------------------------------------------------------------
# Kind-scoping — placement anchor must be same-kind sibling
# ---------------------------------------------------------------------------


class TestKindScopedPlacementAnchors:
    def test_object_before_container_sibling_emits_terse032(self):
        """An object with ``[BEFORE <container>]`` is a cross-kind
        anchor — TERSE032 with the extended "not the same kind"
        message. The object is authored BEFORE any sub-container so
        the grammar keeps it under Root (once a sub-container opens
        the container stack, subsequent object lines bind to that
        sub-container, not the parent)."""
        src = (
            "# Root\n"
            "obj [BEFORE SubA]\n"
            "## SubA\n"
            "## SubB\n"
        )
        diagnostics = terse.validate(src)
        codes = [d.code for d in diagnostics if d.severity == "error"]
        assert "TERSE032" in codes
        msg = next(d.message for d in diagnostics if d.code == "TERSE032")
        assert "same kind" in msg

    def test_container_after_object_sibling_emits_terse032(self):
        src = (
            "# Root\n"
            "obj1\n"
            "obj2\n"
            "## Sub [AFTER obj1]\n"
        )
        codes = [
            d.code for d in terse.validate(src) if d.severity == "error"
        ]
        assert "TERSE032" in codes

    def test_same_kind_before_still_works(self):
        """Sanity check: same-kind BEFORE remains functional."""
        src = "# Root\n## SubA\n## SubB\n## SubC [BEFORE SubB]\n"
        tree = terse.parse(src)
        assert _child_names(tree.Root) == ["SubA", "SubC", "SubB"]

    def test_same_kind_after_still_works(self):
        src = "# Root\nobjA\nobjB\nobjC [AFTER objA]\n"
        tree = terse.parse(src)
        # Object-run: objA, objC, objB.
        assert _child_names(tree.Root) == ["objA", "objC", "objB"]


class TestKindScopedFirstLast:
    def test_object_last_stays_in_object_run(self):
        """``[LAST]`` on an object means last of the OBJECT-run — the
        containers still emit after the object run in the canonical
        body layout. Object lines are authored BEFORE any sub-
        container so the grammar keeps them under Root."""
        src = (
            "# Root\n"
            "a\nb\nc [LAST]\n"
            "## Sub\n"
        )
        tree = terse.parse(src)
        # Objects: a, b, c (c LAST within object-run). Then Sub.
        assert _child_names(tree.Root) == ["a", "b", "c", "Sub"]

    def test_container_first_stays_in_container_run(self):
        """``[FIRST]`` on a container means first of the CONTAINER-run —
        objects still emit before the container run."""
        src = (
            "# Root\n"
            "obj1\nobj2\n"
            "## SubA\n## SubB\n## SubC [FIRST]\n"
        )
        tree = terse.parse(src)
        assert _child_names(tree.Root) == [
            "obj1", "obj2", "SubC", "SubA", "SubB",
        ]

    def test_object_first_and_container_first_independent(self):
        """FIRST on an object doesn't affect the container-run; FIRST
        on a container doesn't affect the object-run."""
        src = (
            "# Root\n"
            "obj1\n"
            "obj2 [FIRST]\n"
            "## SubA\n"
            "## SubB [FIRST]\n"
        )
        tree = terse.parse(src)
        assert _child_names(tree.Root) == ["obj2", "obj1", "SubB", "SubA"]


class TestKindScopedRunRule:
    def test_multiple_last_objects_preserve_declaration_order(self):
        """Run rule within a kind: multiple ``[LAST]`` on objects
        preserve declaration order."""
        src = "# Root\na [LAST]\nb [LAST]\nc\n"
        tree = terse.parse(src)
        assert _child_names(tree.Root) == ["c", "a", "b"]

    def test_multiple_first_containers_preserve_declaration_order(self):
        src = "# Root\n## A [FIRST]\n## B [FIRST]\n## C\n"
        tree = terse.parse(src)
        # Run rule: A and B are both FIRST, declaration-order preserved
        # within the FIRST-run block.
        assert _child_names(tree.Root) == ["A", "B", "C"]


class TestKindScopedRootLevel:
    """Root-level placements only see containers (all roots ARE
    containers) — behavior unchanged."""

    def test_root_first_reorders_roots(self):
        src = "# A\n# B\n# C [FIRST]\n"
        tree = terse.parse(src)
        assert [r.display_name for r in tree.roots] == ["C", "A", "B"]

    def test_root_before_still_works(self):
        src = "# A\n# B\n# C [BEFORE B]\n"
        tree = terse.parse(src)
        assert [r.display_name for r in tree.roots] == ["A", "C", "B"]


# ---------------------------------------------------------------------------
# TEXT position — normative "emit immediately under header"
# ---------------------------------------------------------------------------


class TestNormativeTextPosition:
    def test_text_after_objects_in_source_emits_first(self):
        """TEXT declared LATER in source still emits immediately after
        the header, before the object-run."""
        src = (
            "# Kell\n"
            "health(hp: 25)\n"
            '"Survived the siege"\n'
        )
        out = terse.dumps(terse.parse(src))
        lines = out.splitlines()
        # Order: header, text, health.
        assert lines[0].startswith("# Kell")
        assert lines[1] == '"Survived the siege"'
        assert "health(hp: 25)" in lines[2]

    def test_text_block_after_objects_in_source_emits_first(self):
        src = (
            "# Home\n"
            "hearth\n"
            '"""\n'
            'a cozy fireplace\nin the corner\n'
            '"""\n'
        )
        out = terse.dumps(terse.parse(src))
        lines = out.splitlines()
        assert lines[0].startswith("# Home")
        # Triple-quoted block emits immediately under header.
        assert lines[1] == '"""'
        # Body lines follow, then closing quotes, then hearth.
        text_end = lines.index('"""', 2)
        assert lines[text_end + 1] == "hearth"

    def test_text_under_sub_container_binds_to_sub_container(self):
        """Grammar rule: a text line under a sub-container header
        binds to that sub-container, NOT to the parent. The state
        model must agree with the grammar."""
        src = (
            "# Parent\n"
            "## Sub\n"
            '"sub text here"\n'
        )
        tree = terse.parse(src)
        assert tree.Parent.text is None
        assert tree.Parent.Sub.text == "sub text here"

    def test_text_round_trip_fixed_point(self):
        """A tree with TEXT round-trips exactly."""
        src = (
            "# Kell\n"
            '"Survived the siege"\n'
            "health(hp: 25)\n"
            "## Notes\n"
            '"remembered by all"\n'
        )
        once = terse.dumps(terse.parse(src))
        twice = terse.dumps(terse.parse(once))
        assert twice == once

    def test_text_last_wins_terse045_unchanged(self):
        """Duplicate TEXT payloads still last-wins with TERSE045; the
        kind-scoped ordering change doesn't affect the diagnostic."""
        src = (
            "# X\n"
            '"first"\n'
            'obj1\n'
            '"second"\n'
        )
        diagnostics = terse.validate(src)
        codes = [d.code for d in diagnostics]
        assert "TERSE045" in codes
        tree = terse.parse(src)
        assert tree.X.text == "second"


# ---------------------------------------------------------------------------
# MOVED landings — Lou's Dead Characters gutcheck + kind-run landing
# ---------------------------------------------------------------------------


class TestMovedLandings:
    def test_object_moved_lands_in_object_run(self):
        """Object MOVED into a container with sub-containers lands at
        the end of the destination's OBJECT run — before the
        container run in emit. The query line is authored while the
        stack is at Dst (before any sub-container opens); the moved
        node lands in Dst's object-run."""
        src = (
            "# Src\n"
            "target_obj\n"
            "# Dst\n"
            "existing_obj\n"
            "? Src.target_obj [MOVED]\n"
            "## Existing_container\n"
        )
        tree = terse.parse(src)
        assert _child_names(tree.Dst) == [
            "existing_obj", "target_obj", "Existing_container",
        ]

    def test_container_moved_lands_in_container_run(self):
        src = (
            "# Src\n"
            "## Target\n"
            "# Dst\n"
            "obj\n"
            "? Src.Target [MOVED]\n"
            "## Existing\n"
        )
        tree = terse.parse(src)
        assert _child_names(tree.Dst) == ["obj", "Existing", "Target"]

    def test_dead_characters_gutcheck(self):
        """Brief's canonical example: `# Dead Characters` +
        `? Characters.Kell(+dead) [MOVED]` lands Kell in Dead
        Characters' container run with the ``dead`` flag added."""
        src = (
            "# Characters\n"
            "## Kell(alpha)\n"
            "## Rin\n"
            "# Dead Characters\n"
            "? Characters.Kell(+dead) [MOVED]\n"
        )
        tree = terse.parse(src)
        # Kell removed from Characters — only Rin remains.
        assert _child_names(tree.Characters) == ["Rin"]
        # Kell landed in Dead Characters' container run.
        dead = tree.get_root("Dead_Characters")
        assert dead is not None
        assert _child_names(dead) == ["Kell"]
        # The `dead` attribute was added via the MODIFY attribute
        # mutation on the moved node.
        kell = dead.Kell
        flag_names = [a.display_name for a in kell.attributes]
        assert "alpha" in flag_names
        assert "dead" in flag_names


# ---------------------------------------------------------------------------
# Serialization guarantee — never repeated bare parent headers
# ---------------------------------------------------------------------------


class TestSerializerContract:
    def test_no_repeated_bare_headers_in_emitted_source(self):
        """The v2.7 serializer contract: emitted source never contains
        repeated bare parent headers for ordering. Verified across a
        legacy-source matrix that would have triggered the retired
        reopen-emit rule."""
        legacy_shapes = [
            "# R\no\n## S\n# R\no2\n",
            "# R\n## A\n### B\n# R\no\n",
            "# R\n## A\nobj_under_A\n## B\nobj_under_B\n",
            "# R\n## A\n# R\n## B\n# R\n## C\n",
        ]
        for src in legacy_shapes:
            out = terse.dumps(terse.parse(src))
            # Count how many times the ``# R`` header line appears.
            r_headers = [
                line for line in out.splitlines()
                if line.strip() == "# R"
            ]
            assert len(r_headers) <= 1, (
                f"legacy source {src!r} produced multiple bare ``# R`` "
                f"headers: {out!r}"
            )
