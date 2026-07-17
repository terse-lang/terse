"""End-to-end smoke test for the v2.5 Python API landing.

Exercises the full Phase A + B + C surface on a realistic sample:

    parse → traverse → clone → move/copy with position keywords →
    serialize → re-parse → assert semantic equality.
"""

from __future__ import annotations

import terse_py as terse


def test_full_stack_e2e():
    src = """
# Characters
## Kell(level: 5)
health(hp: 25; wounded)
inventory(gold: 12)
## Vera(level: 4)
health(hp: 30)
inventory(gold: 60)
"""
    tree = terse.parse(src)

    # Phase A: scalar guard + child helpers
    assert tree.Characters.has_child("Kell")
    assert tree.Characters.child("Nobody") is None
    tree.Characters.Kell.health.hp = 30
    assert tree.Characters.Kell.health.hp == 30

    # Phase B: graph surgery via public API
    # 1. Clone Vera's health under Kell as `backup_health`.
    vera_health_clone = tree.Characters.Vera.health.copy_to(
        tree.Characters.Kell, name="backup_health",
    )
    assert vera_health_clone.hp == 30
    assert tree.Characters.Kell.has_child("backup_health")

    # 2. Move Vera's inventory under Kell as `stash`.
    vera_inv = tree.Characters.Vera.inventory
    vera_inv.move_to(tree.Characters.Kell, name="stash", first=True)
    assert tree.Characters.Kell.has_child("stash")
    assert not tree.Characters.Vera.has_child("inventory")

    # 3. Deep-copy Kell for a scratch simulacrum.
    kell2 = tree.Characters.Kell.clone()
    assert kell2.parent is None
    # Mutating clone doesn't leak.
    kell2.health.hp = 99
    assert tree.Characters.Kell.health.hp == 30

    # 4. Attach clone as `Kell_shadow` under Characters.
    kell2.move_to(tree.Characters, name="Kell_shadow")
    assert tree.Characters.has_child("Kell_shadow")
    assert tree.Characters.Kell_shadow.health.hp == 99

    # 5. attrs.get soft probe.
    assert tree.Characters.Kell.health.attrs.get("hp").value == 30
    assert tree.Characters.Kell.health.attrs.get("nope") is None

    # Serialize + re-parse.
    text = terse.dumps(tree)
    tree2 = terse.parse(text)

    # Semantic invariants survive round-trip.
    assert tree2.Characters.Kell.health.hp == 30
    assert tree2.Characters.Kell.backup_health.hp == 30
    assert tree2.Characters.Kell.stash.gold == 60
    assert tree2.Characters.Kell_shadow.health.hp == 99
    assert not tree2.Characters.Vera.has_child("inventory")

    # discard_child soft form.
    detached = tree.Characters.Kell.discard_child("stash")
    assert detached is not None
    assert detached.parent is None
    assert tree.Characters.Kell.discard_child("ghost") is None

    # remove_child raises on miss.
    import pytest
    with pytest.raises(KeyError):
        tree.Characters.Kell.remove_child("ghost")


def test_scalar_guard_blocks_corruption_end_to_end():
    """The classic §3.1 corruption case — must fail loudly now."""
    import pytest
    tree = terse.parse(
        "# Characters\n## Kell(hp: 25)\n# Places\n## Resort\n"
    )
    with pytest.raises(TypeError):
        tree.Characters.NewRootParent = tree.Places.Resort


def test_add_child_merge_matches_parser_reopen():
    """Programmatic reopen of an existing container merges, matching
    the parser's re-declare behavior.
    """
    from terse_py.state import Container

    tree = terse.parse("# Root\n## Sub(a: 1)\n### Inner\n")
    reopen = Container(display_name="Sub", normalized_name="Sub", depth=2)
    reopen.attrs.add_var("b", 2)
    tree.Root.add_child(reopen)

    # Sub kept its Inner child AND its a, plus gained b.
    assert tree.Root.Sub.a == 1
    assert tree.Root.Sub.b == 2
    assert tree.Root.Sub.has_child("Inner")

    # And through re-serialize this stays coherent.
    text = terse.dumps(tree)
    tree2 = terse.parse(text)
    assert tree2.Root.Sub.a == 1
    assert tree2.Root.Sub.b == 2
    assert tree2.Root.Sub.has_child("Inner")


def test_v2_5_surface_e2e_directive_tail_placement_depth_interleave():
    """D7 Phase 8 E2E — the v2.5 surface end-to-end.

    Exercises directive tail parsing, placement directives, ``[DEPTH n]``
    tail, and interleaved container/object ordering. Round-trips through:

        parse → mutate via public API → serialize → re-parse →
        assert semantic AND order equality.

    The assert-order half is the key v2.5 conformance: v2.1 canonical
    serialization would sort and this test would fail.
    """
    src = (
        "# Runs.build_2114.Steps\n"
        "fetch(status: done; elapsed: 41)\n"
        "compile(status: running)\n"
        "test(status: queued) [AFTER fetch]\n"
        "publish(status: queued) [LAST]\n"
        "lint(status: queued) [FIRST]\n"
        "# Interleave\n"
        "## Artifacts\n"
        "### logs(count: 3)\n"
        "# Interleave\n"
        "summary(status: done)\n"
    )
    tree = terse.parse(src)

    # -- 1. Placement resolved: run order under Steps must be
    #      lint (FIRST) → fetch (existing anchor) → test (AFTER fetch) →
    #      compile (untagged, kept in state order) → publish (LAST).
    steps = tree.Runs.build_2114.Steps
    order = [c.display_name for c in steps.children]
    assert order == ["lint", "fetch", "test", "compile", "publish"], order

    # -- 2. v2.7 kind-scoped ordering (design correction): container
    #      children run OBJECTS-then-CONTAINERS in state order within
    #      each kind. Interleaved source parses cleanly; the state
    #      model normalizes to object-first regardless of source order.
    interleave = tree.Interleave
    interleave_order = [c.display_name for c in interleave.children]
    assert interleave_order == ["summary", "Artifacts"], interleave_order

    # -- 3. Mutate via public API — insert a new step with placement.
    #      Author 'typecheck' in isolation, then attach it under Steps
    #      after 'test' using the public add_child(before=/after=)
    #      keyword contract (the state-level v2.5 API surface).
    patch_src = "# Loose.Bag\ntypecheck(status: queued)\n"
    patch_tree = terse.parse(patch_src)
    typecheck = patch_tree.Loose.Bag.typecheck.clone()
    steps.add_child(typecheck, after="test")

    new_order = [c.display_name for c in steps.children]
    assert "typecheck" in new_order
    ti = new_order.index("typecheck")
    # typecheck must land immediately after 'test'.
    assert new_order[ti - 1] == "test", new_order

    # -- 4. Query with [DEPTH n] tail — ensure depth capping works.
    depth1 = terse.query(tree, "? Runs [DEPTH 1]")
    depth1_names = [n.display_name for n in depth1]
    assert "Runs" in depth1_names
    # DEPTH 1 caps at "base + 1 level" → build_2114 present, Steps not.
    assert "build_2114" in depth1_names
    assert "Steps" not in depth1_names

    # -- 5. Serialize → re-parse → order equality.
    text = terse.dumps(tree)
    tree2 = terse.parse(text)

    # Semantic equality: same handles reachable.
    assert tree2.Runs.build_2114.Steps.fetch.status == "done"
    assert tree2.Runs.build_2114.Steps.publish.status == "queued"
    assert tree2.Interleave.summary.status == "done"
    assert tree2.Interleave.Artifacts.logs.count == 3

    # Order equality: sibling orderings survive round-trip byte-for-byte.
    steps2 = tree2.Runs.build_2114.Steps
    order2 = [c.display_name for c in steps2.children]
    assert order2 == new_order, (
        f"round-trip lost sibling order: before={new_order} after={order2}"
    )
    interleave2 = tree2.Interleave
    interleave2_order = [c.display_name for c in interleave2.children]
    assert interleave2_order == interleave_order, (
        f"interleave lost order: before={interleave_order} "
        f"after={interleave2_order}"
    )

    # -- 6. Second round-trip is a fixed point.
    text2 = terse.dumps(tree2)
    tree3 = terse.parse(text2)
    assert [c.display_name for c in tree3.Runs.build_2114.Steps.children] == order2
    assert [c.display_name for c in tree3.Interleave.children] == interleave2_order
