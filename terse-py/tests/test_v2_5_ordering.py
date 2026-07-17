"""v2.5 D2 (Ordering) — conformance tests.

Covers the normative rules from ``spec/SPEC_SECTION_ordering.md``:

* Serializer emits in state order (no sort).
* Interleaved-order round-trip: an object emitted after a container
  sibling round-trips because the parent's bare header is re-emitted
  first (§Serialization of Interleaved Order). **REQUIRED conformance
  test.**
* Placement directives ``[FIRST]``/``[LAST]``/``[BEFORE x]``/
  ``[AFTER x]`` with batch resolution: the run rule (shared target
  keeps declaration order), anchor errors (TERSE032), cycles
  (TERSE033), one placement per line (TERSE034), placement + removal
  (TERSE035), idempotence.
* Insertion defaults: anchor-above else append. Yields the
  file-as-command corollary — a complete state file applied to an
  empty target reproduces itself exactly, applied to an identical
  target is a no-op.
* Trap case: a bulk attribute patch listing existing items in an
  arbitrary order NEVER scrambles their order.
* Query output ordering: state order, not path tuple.
* Reopen-merge ordering: container keeps first-appearance position,
  merged children follow insertion defaults.
"""

from __future__ import annotations

import terse_py as terse
from terse_py.api import parse, query as api_query
from terse_py.errors import TerseError
from terse_py.state import StateTree, serialize


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _child_names(container) -> list[str]:
    return [c.display_name for c in container.children]


def _root_names(tree: StateTree) -> list[str]:
    return [r.display_name for r in tree.roots]


def _lines_of_kind(text: str, prefix: str) -> list[str]:
    return [
        ln.split(" ", 1)[1].split("(")[0].strip()
        for ln in text.splitlines()
        if ln.startswith(prefix + " ") and (
            prefix != "#" or not ln.startswith("## ")
        )
    ]


# ---------------------------------------------------------------------------
# 1. Serializer emits in state order
# ---------------------------------------------------------------------------

class TestSerializerStateOrder:
    def test_roots_emit_in_insertion_order(self):
        src = "# Zebra\n# Apple\n# Mango\n"
        tree = parse(src)
        out = serialize(tree)
        assert _root_names(tree) == ["Zebra", "Apple", "Mango"]
        assert _lines_of_kind(out, "#") == ["Zebra", "Apple", "Mango"]

    def test_children_emit_in_insertion_order(self):
        src = "# Root\n## Zebra\n## Apple\n## Mango\n"
        tree = parse(src)
        assert _child_names(tree.Root) == ["Zebra", "Apple", "Mango"]
        out = serialize(tree)
        assert _lines_of_kind(out, "##") == ["Zebra", "Apple", "Mango"]

    def test_case_insensitive_display_names_stay_in_source_order(self):
        src = "# Root\n## zebra\n## Apple\n## MANGO\n"
        tree = parse(src)
        out = serialize(tree)
        assert _lines_of_kind(out, "##") == ["zebra", "Apple", "MANGO"]


# ---------------------------------------------------------------------------
# 2. Kind-scoped canonical ordering (v2.7 design correction)
# ---------------------------------------------------------------------------
#
# The v2.5 "Serialization of Interleaved Order" reopen-emit rule was
# removed as part of the v2.7 kind-scoped ordering design correction
# (see SPEC_2_7_DELTA.md §D7). Canonical container body is: header,
# TEXT, objects (ordered run), sub-containers (ordered run). No
# interleaving; no bare-reopen lines in emitted source. Legacy inputs
# containing bare reopens still parse (bare mention merges; their
# objects join the parent's object run in encounter order) and emit
# in the canonical layout.


class TestKindScopedCanonicalEmission:
    """Same inputs as the retired v2.5 interleaved round-trip suite —
    now asserting canonical normalization on emit + round-trip fixed
    point of the CANONICAL form + no bare-reopen lines in output."""

    def test_object_after_container_emits_canonically(self):
        # Same-depth interleave: Sub then object. Under v2.7 the
        # object joins Root's object-run and emits BEFORE Sub.
        src = (
            "# Root\n"
            "## Sub\n"
            "# Root\n"
            "health(hp: 25)\n"
        )
        tree = parse(src)
        out = serialize(tree)
        # Only one ``# Root`` line — the source's bare reopen is
        # normalized away; the object joins Root's own object-run.
        assert out.count("# Root") == 1
        # health (object) precedes Sub (container) in output.
        assert out.index("health(hp: 25)") < out.index("Sub")
        # Round-trip is a fixed point on the canonical form.
        assert serialize(parse(out)) == out

    def test_object_after_two_containers_emits_canonically(self):
        src = (
            "# Root\n"
            "## SubA\n"
            "## SubB\n"
            "# Root\n"
            'summary(status: "done")\n'
        )
        tree = parse(src)
        out = serialize(tree)
        assert out.count("# Root") == 1
        # summary emits before SubA / SubB.
        assert out.index('summary(status: "done")') < out.index("SubA")
        assert out.index('summary(status: "done")') < out.index("SubB")
        assert serialize(parse(out)) == out

    def test_multiple_objects_after_container_no_reopens(self):
        src = (
            "# Root\n"
            "## Sub\n"
            "# Root\n"
            "a(k: 1)\n"
            "b(k: 2)\n"
            "c(k: 3)\n"
        )
        tree = parse(src)
        out = serialize(tree)
        assert out.count("# Root") == 1
        # All objects before the container.
        assert (
            out.index("a(k: 1)")
            < out.index("b(k: 2)")
            < out.index("c(k: 3)")
            < out.index("Sub")
        )
        assert serialize(parse(out)) == out

    def test_object_between_two_containers_normalizes_to_object_run(self):
        src = (
            "# Root\n"
            "a(k: 1)\n"
            "## Sub\n"
            "# Root\n"
            "b(k: 2)\n"
        )
        tree = parse(src)
        # In the canonical model children run objects-then-containers.
        assert [c.display_name for c in tree.Root.children] == ["a", "b", "Sub"]
        out = serialize(tree)
        assert out.count("# Root") == 1
        assert serialize(parse(out)) == out

    def test_deep_interleave_round_trips_via_canonical(self):
        src = (
            "# Build\n"
            "## Artifacts\n"
            "### logs\n"
            "# Build\n"
            "summary(status: done)\n"
        )
        tree = parse(src)
        # Children of Build: object first (summary), then Artifacts.
        assert [c.display_name for c in tree.Build.children] == [
            "summary", "Artifacts",
        ]
        out = serialize(tree)
        assert out.count("# Build") == 1
        assert serialize(parse(out)) == out


class TestSerializerNeverRepeatsHeader:
    """Belt-and-suspenders for the "no bare-reopen lines in emitted
    source" contract — parametrized across container shapes the old
    reopen-emit rule would have triggered on."""

    def test_all_shapes_have_single_header_per_container(self):
        shapes = [
            "# X\no1\n## Sub\n",
            "# X\n## Sub\no1\n",  # legacy: object bound to Sub by grammar
            "# X\n## A\n# X\no1\n## B\n",
            "# X\n## A\no1\n## B\no2\n",  # objects bound to sub-containers
            "# Kell\nhealth(hp: 5)\n### Equipment\nsword\n### Weapon\naxe\n",
        ]
        for src in shapes:
            out = serialize(parse(src))
            headers = [line for line in out.splitlines()
                       if line.strip().startswith("#")]
            names = [h.strip().lstrip("#").strip() for h in headers]
            # No name appears more than once at the same effective
            # depth. (The visible test: no immediate duplicate lines.)
            for i in range(len(headers) - 1):
                assert headers[i] != headers[i + 1], (
                    f"repeated header {headers[i]!r} in canonical output "
                    f"of {src!r}"
                )


# ---------------------------------------------------------------------------
# 3. Placement directives (batch resolution)
# ---------------------------------------------------------------------------

class TestPlacementFIRST:
    def test_first_moves_child_to_start(self):
        src = "# Root\n## A\n## B\n## C [FIRST]\n"
        tree = parse(src)
        assert _child_names(tree.Root) == ["C", "A", "B"]

    def test_run_rule_multiple_FIRST_keeps_declaration_order(self):
        # Exhaustive reorder example from the spec.
        src = (
            "# Holds\n"
            "card 88231 [FIRST]\n"
            "card 90417 [FIRST]\n"
            "card 77502 [FIRST]\n"
        )
        tree = parse(src)
        assert _child_names(tree.Holds) == [
            "card 88231", "card 90417", "card 77502",
        ]

    def test_first_on_root_reorders_roots(self):
        src = "# Alice\n# Bob\n# Carol [FIRST]\n"
        tree = parse(src)
        assert _root_names(tree) == ["Carol", "Alice", "Bob"]


class TestPlacementLAST:
    def test_last_moves_child_to_end(self):
        src = "# Root\n## A [LAST]\n## B\n## C\n"
        tree = parse(src)
        assert _child_names(tree.Root) == ["B", "C", "A"]

    def test_run_rule_multiple_LAST_keeps_declaration_order(self):
        src = (
            "# Root\n"
            "## A [LAST]\n"
            "## B [LAST]\n"
            "## C\n"
        )
        tree = parse(src)
        assert _child_names(tree.Root) == ["C", "A", "B"]


class TestPlacementBEFORE:
    def test_before_places_child_immediately_before_anchor(self):
        src = "# Root\n## A\n## B\n## C [BEFORE B]\n"
        tree = parse(src)
        assert _child_names(tree.Root) == ["A", "C", "B"]

    def test_run_rule_multiple_BEFORE_same_target_keeps_declaration_order(self):
        src = (
            "# Runs\n"
            "fetch\n"
            "compile\n"
            "publish\n"
            "lint [BEFORE compile]\n"
            "typecheck [BEFORE compile]\n"
        )
        tree = parse(src)
        assert _child_names(tree.Runs) == [
            "fetch", "lint", "typecheck", "compile", "publish",
        ]


class TestPlacementAFTER:
    def test_after_places_child_immediately_after_anchor(self):
        src = "# Root\n## A\n## B\n## C\n## D [AFTER A]\n"
        tree = parse(src)
        assert _child_names(tree.Root) == ["A", "D", "B", "C"]

    def test_run_rule_multiple_AFTER_same_target_keeps_declaration_order(self):
        # Block insertion example from the spec.
        src = (
            "# Steps\n"
            "fetch\n"
            "compile\n"
            "publish\n"
            "lint [AFTER fetch]\n"
            "typecheck [AFTER fetch]\n"
        )
        tree = parse(src)
        assert _child_names(tree.Steps) == [
            "fetch", "lint", "typecheck", "compile", "publish",
        ]


class TestPlacementDiagnostics:
    def test_TERSE032_unknown_anchor(self):
        src = "# Root\n## A\n## B [BEFORE Nonexistent]\n"
        diagnostics = terse.validate(src)
        codes = [d.code for d in diagnostics if d.severity == "error"]
        assert "TERSE032" in codes

    def test_TERSE032_anchor_is_self(self):
        src = "# Root\n## A\n## B [BEFORE B]\n"
        diagnostics = terse.validate(src)
        codes = [d.code for d in diagnostics if d.severity == "error"]
        assert "TERSE032" in codes

    def test_TERSE033_placement_cycle(self):
        src = "# Root\n## A [AFTER B]\n## B [AFTER A]\n"
        diagnostics = terse.validate(src)
        codes = [d.code for d in diagnostics if d.severity == "error"]
        assert "TERSE033" in codes

    def test_TERSE034_multiple_placement_directives(self):
        src = "# Root\n## A [FIRST; LAST]\n"
        diagnostics = terse.validate(src)
        codes = [d.code for d in diagnostics if d.severity == "error"]
        assert "TERSE034" in codes

    def test_TERSE035_placement_with_removal(self):
        src = "# Root\n## A [REMOVED; FIRST]\n"
        diagnostics = terse.validate(src)
        codes = [d.code for d in diagnostics if d.severity == "error"]
        assert "TERSE035" in codes


class TestPlacementIdempotence:
    def test_reapplying_same_placement_is_no_op(self):
        src1 = "# Root\n## A\n## B\n## C [FIRST]\n"
        tree1 = parse(src1)
        state1 = serialize(tree1)
        # Apply the SAME declaration again: state stays identical.
        combined = state1 + "\n" + src1
        tree2 = parse(combined)
        assert _child_names(tree2.Root) == ["C", "A", "B"]


# ---------------------------------------------------------------------------
# 4. Insertion defaults & the file-as-command corollary
# ---------------------------------------------------------------------------

class TestFileAsCommand:
    """A complete state file is itself a valid declaration:
    applied to an empty target it reproduces itself exactly; applied
    to an identical target it is a no-op.
    """

    def test_state_file_applied_to_empty_reproduces_itself(self):
        # The file becomes the state on parse — no directives needed.
        src = (
            "# Runs\n"
            "## build_2114\n"
            "fetch(status: done; elapsed: 41)\n"
            "compile(status: running)\n"
            "test(status: queued)\n"
            "publish(status: queued)\n"
        )
        tree = parse(src)
        out = serialize(tree)
        # The re-serialized output is a fixed point of parse+serialize.
        out2 = serialize(parse(out))
        assert out == out2
        # Order is preserved exactly.
        assert _child_names(tree.Runs.build_2114) == [
            "fetch", "compile", "test", "publish",
        ]

    def test_state_file_applied_to_identical_target_is_noop(self):
        src = (
            "# Root\n"
            "## A\n"
            "## B\n"
            "## C\n"
        )
        tree_before = parse(src)
        state_text = serialize(tree_before)
        # Applying the same declaration on top of the standing state
        # (concatenation is how apply / MCP command channel work).
        tree_after = parse(state_text + "\n" + src)
        assert _child_names(tree_after.Root) == _child_names(tree_before.Root)
        assert serialize(tree_after) == state_text


class TestAnchorAboveInsertion:
    def test_new_child_inserts_after_prev_declared_sibling(self):
        # Standing state has A and C. A change reopens Root and
        # declares B between A and C — B lands right after A (anchor
        # above) rather than at the end.
        state_src = "# Root\n## A\n## C\n"
        change_src = "# Root\n## A\n## B\n"
        tree = parse(state_src + "\n" + change_src)
        assert _child_names(tree.Root) == ["A", "B", "C"]

    def test_new_child_appends_when_prev_line_is_not_a_sibling(self):
        # First-declared child in a reopen has no "line above at this
        # level" — it appends.
        state_src = "# Root\n## A\n## B\n"
        change_src = "# Root\n## C\n"
        tree = parse(state_src + "\n" + change_src)
        assert _child_names(tree.Root) == ["A", "B", "C"]


# ---------------------------------------------------------------------------
# 5. The TRAP CASE — bulk attribute patch never scrambles order
# ---------------------------------------------------------------------------

class TestTrapCase:
    """The trap case from the spec: a bulk attribute patch that lists
    existing items in arbitrary order MUST NOT reorder them. A bare
    mention preserves standing attributes; bare order preserves
    standing order.
    """

    def test_bulk_attr_patch_preserves_original_order(self):
        state_src = (
            "# Runs\n"
            "## build_2114\n"
            "fetch(status: done; elapsed: 41)\n"
            "compile(status: running)\n"
            "test(status: queued)\n"
            "publish(status: queued)\n"
        )
        # Patch lists publish and compile — in a DIFFERENT order than
        # they appear in state. Order must NOT scramble.
        patch = (
            "# Runs.build_2114\n"
            "publish(status: queued; gated)\n"
            "compile(status: done; elapsed: 187)\n"
        )
        tree = parse(state_src + "\n" + patch)
        assert _child_names(tree.Runs.build_2114) == [
            "fetch", "compile", "test", "publish",
        ]
        # Attribute updates applied.
        publish = [c for c in tree.Runs.build_2114.children
                   if c.display_name == "publish"][0]
        assert publish.get_identifier("status") == "queued"
        assert "gated" in [a.display_name for a in publish.attributes
                           if a.is_marker]
        compile_ = [c for c in tree.Runs.build_2114.children
                    if c.display_name == "compile"][0]
        assert compile_.get_identifier("elapsed") == 187


# ---------------------------------------------------------------------------
# 6. Query output in document order
# ---------------------------------------------------------------------------

class TestQueryOrder:
    def test_wildcard_query_emits_in_state_order(self):
        # Roots in non-alpha state order — the query result must
        # follow state order, not alpha order.
        src = "# Zebra\n# Apple\n# Mango\n"
        tree = parse(src)
        results = api_query(tree, "?*")
        # api.query returns evaluator results — check state order.
        assert [r.display_name for r in results] == ["Zebra", "Apple", "Mango"]

    def test_child_query_emits_in_state_order(self):
        src = (
            "# Root\n"
            "## Zebra\n"
            "## Apple\n"
            "## Mango\n"
        )
        tree = parse(src)
        results = api_query(tree, "?Root.*")
        assert [r.display_name for r in results] == ["Zebra", "Apple", "Mango"]


# ---------------------------------------------------------------------------
# 7. Reopen-merge ordering
# ---------------------------------------------------------------------------

class TestReopenMerge:
    def test_reopened_container_keeps_first_appearance_position(self):
        # First appearance sets position. A later bare reopen doesn't
        # move it (no placement directive → position preserved).
        src = (
            "# A\n"
            "## X\n"
            "# B\n"
            "# A\n"
            "## Y\n"
        )
        tree = parse(src)
        # A appeared first, so A comes before B in the root order.
        assert _root_names(tree) == ["A", "B"]
        # X and Y both under A, in AST declaration order.
        assert _child_names(tree.A) == ["X", "Y"]

    def test_reopen_with_placement_moves_the_container(self):
        # A explicit placement directive on the reopen moves it.
        src = (
            "# A\n"
            "# B\n"
            "# A [LAST]\n"
        )
        tree = parse(src)
        # Even though A first appeared before B, `A [LAST]` moves it.
        assert _root_names(tree) == ["B", "A"]

    def test_merged_children_follow_insertion_defaults(self):
        # Merged-in NEW children use anchor-above; existing children
        # keep their standing position.
        state_src = (
            "# Root\n"
            "## A\n"
            "## B\n"
            "## C\n"
        )
        change_src = (
            "# Root\n"
            "## A\n"        # existing, no move
            "## D\n"        # new — anchor above is A, so goes after A
            "## E\n"        # new — anchor above is D, so goes after D
        )
        tree = parse(state_src + "\n" + change_src)
        assert _child_names(tree.Root) == ["A", "D", "E", "B", "C"]


# ---------------------------------------------------------------------------
# 8. Attribute ordering rules
# ---------------------------------------------------------------------------

class TestAttributeOrdering:
    """v2.5 D2 (Attributes): variables and markers upsert in place;
    new attributes append at back; raws always append. Tests target
    container reopens — the code path that carries MODIFY mode semantics
    for a reopened declaration. (Object-level attribute mutation on
    reopen is a separate story; the parser's object-reopen semantics
    are governed by REPLACEMENT mode which is already covered by
    ``TestTrapCase``.)
    """

    def test_variables_upsert_in_place(self):
        state_src = "# X(a: 1; b: 2; c: 3)\n"
        change_src = "# X(+b: 20)\n"
        tree = parse(state_src + "\n" + change_src)
        kinds_names = [(a.normalized_name, a.value) for a in tree.X.attributes
                       if a.is_variable]
        assert kinds_names == [("a", 1), ("b", 20), ("c", 3)]

    def test_markers_upsert_in_place(self):
        state_src = "# X(m1; m2; m3)\n"
        change_src = "# X(+m2)\n"
        tree = parse(state_src + "\n" + change_src)
        names = [a.display_name for a in tree.X.attributes if a.is_marker]
        assert names == ["m1", "m2", "m3"]

    def test_new_attributes_append(self):
        state_src = "# X(a: 1; b: 2)\n"
        change_src = "# X(+c: 3; +m)\n"
        tree = parse(state_src + "\n" + change_src)
        # a, b (existing) + c (new var) + m (new marker) at end.
        names = [a.display_name for a in tree.X.attributes]
        assert names == ["a", "b", "c", "m"]

    def test_raws_always_append(self):
        state_src = '# X(a: 1; "raw1")\n'
        change_src = '# X(+a: 10; "raw2")\n'
        tree = parse(state_src + "\n" + change_src)
        raws = [a for a in tree.X.attributes if a.is_raw]
        assert [r.value for r in raws] == ["raw1", "raw2"]
