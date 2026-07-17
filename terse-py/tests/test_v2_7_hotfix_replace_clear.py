"""v2.7 hotfix Item 2 — command-channel REPLACE / CLEAR conformance.

Pre-hotfix the parser aggregated attribute lists across re-declarations
of the same handle, so ``probe(alpha; beta)`` + ``probe(gamma)``
resulted in ``probe(alpha; beta; gamma)`` and ``probe()`` was a no-op.
Both are spec violations (spec §Mutations REPLACEMENT Mode + empty
``()`` clears). Post-hotfix the parser inspects the incoming
declaration's shape and picks REPLACE / CLEAR / MODIFY-aggregate /
silence-defers.

Cross-cuts also verified:
- Bare header reopen still merges (interleaved-order round-trip
  invariant the brief explicitly protects).
- Same semantics for objects AND containers.
- MODIFY / MERGED / TERSE042 behavior unchanged from v2.7 Bug 1 fix.
- Mutation hygiene: an attribute REPLACE on one node MUST NOT disturb
  unmentioned siblings.
"""

import pytest

import terse_py as terse


def _apply(state: str, cmd: str):
    """Simulate ``cmd_apply``'s concat+reparse."""
    return terse.parse(state.rstrip() + "\n" + cmd)


def _attrs(node):
    return [(a.display_name, a.value) for a in node.attributes]


# ---------------------------------------------------------------------------
# Spec worked example 1 — Bulk patch, scrambled order
# ---------------------------------------------------------------------------
#
# spec/TERSE_Specification.md §Ordering §Worked Examples §1:
#
#   State:
#     # Orchestrator.Runs.build_2114
#     fetch(status: done; elapsed: 41)
#     compile(status: running)
#     test(status: queued)
#     publish(status: queued)
#
#   Declaration:
#     # Orchestrator.Runs.build_2114
#     publish(status: queued; gated)
#     compile(status: done; elapsed: 187)
#
#   Attributes updated; order remains fetch, compile, test, publish.


_BULK_STATE = (
    "# Orchestrator.Runs.build_2114\n"
    "fetch(status: done; elapsed: 41)\n"
    "compile(status: running)\n"
    "test(status: queued)\n"
    "publish(status: queued)\n"
)

_BULK_COMMAND = (
    "# Orchestrator.Runs.build_2114\n"
    "publish(status: queued; gated)\n"
    "compile(status: done; elapsed: 187)\n"
)


class TestSpecBulkPatchWorkedExample:
    def _apply_bulk(self):
        return _apply(_BULK_STATE, _BULK_COMMAND)

    def test_order_unchanged(self):
        tree = self._apply_bulk()
        run = tree.Orchestrator.Runs.build_2114
        assert [c.display_name for c in run.children] == [
            "fetch", "compile", "test", "publish",
        ]

    def test_compile_attrs_replaced(self):
        tree = self._apply_bulk()
        compile_node = tree.Orchestrator.Runs.build_2114.compile
        assert _attrs(compile_node) == [
            ("status", "done"), ("elapsed", 187),
        ]

    def test_publish_attrs_replaced_with_flag(self):
        tree = self._apply_bulk()
        publish = tree.Orchestrator.Runs.build_2114.publish
        got = _attrs(publish)
        # status: queued still there (redeclared), and gated flag added.
        # Everything replaced wholesale — pre-hotfix behavior was to
        # aggregate, so this pins the correct spec semantic.
        assert got == [("status", "queued"), ("gated", None)]

    def test_unmentioned_siblings_untouched(self):
        """Mutation hygiene: fetch and test were NOT mentioned in the
        command, so their attribute lists must survive intact."""
        tree = self._apply_bulk()
        run = tree.Orchestrator.Runs.build_2114
        assert _attrs(run.fetch) == [("status", "done"), ("elapsed", 41)]
        assert _attrs(run.test) == [("status", "queued")]


# ---------------------------------------------------------------------------
# Empty-parens CLEAR — spec §Mutations "Remove ALL attributes with ()"
# ---------------------------------------------------------------------------


class TestEmptyParensClear:
    def test_object_empty_parens_clears(self):
        tree = _apply("# T\nprobe(alpha; beta; hp: 5)\n", "# T\nprobe()\n")
        assert _attrs(tree.T.probe) == []

    def test_container_empty_parens_clears(self):
        tree = _apply("# T\n## Kell(alpha; beta; hp: 5)\n", "# T\n## Kell()\n")
        assert _attrs(tree.T.Kell) == []

    def test_object_and_container_parity(self):
        obj = _apply("# T\nprobe(a; b)\n", "# T\nprobe()\n")
        cnt = _apply("# T\n## Kell(a; b)\n", "# T\n## Kell()\n")
        assert _attrs(obj.T.probe) == _attrs(cnt.T.Kell)


# ---------------------------------------------------------------------------
# Plain redeclare REPLACE — the case the brief opens with
# ---------------------------------------------------------------------------


class TestPlainRedeclareReplaces:
    def test_object_plain_redeclare_replaces(self):
        tree = _apply("# T\nprobe(alpha; beta)\n", "# T\nprobe(gamma)\n")
        assert [a.display_name for a in tree.T.probe.attributes] == ["gamma"]

    def test_container_plain_redeclare_replaces(self):
        tree = _apply("# T\n## Kell(alpha; beta)\n", "# T\n## Kell(gamma)\n")
        assert [a.display_name for a in tree.T.Kell.attributes] == ["gamma"]

    def test_object_replace_different_kinds(self):
        """The full incoming list wins — mixing kinds doesn't leak
        prior attrs."""
        tree = _apply(
            "# T\nprobe(alpha; hp: 5; sharpness: 3)\n",
            "# T\nprobe(new flag)\n",
        )
        assert _attrs(tree.T.probe) == [("new flag", None)]

    def test_replace_does_not_disturb_unmentioned_siblings(self):
        """Mutation-hygiene diff assert: a REPLACE on one sibling
        must leave the others byte-identical."""
        state = "# Inv\nsword(dmg: 5)\nshield(def: 3)\naxe(dmg: 8; heavy)\n"
        tree = _apply(state, "# Inv\nsword(dmg: 10)\n")
        assert _attrs(tree.Inv.sword) == [("dmg", 10)]
        assert _attrs(tree.Inv.shield) == [("def", 3)]
        assert _attrs(tree.Inv.axe) == [("dmg", 8), ("heavy", None)]


# ---------------------------------------------------------------------------
# Bare-header reopen still merges — interleaved-order regression
# ---------------------------------------------------------------------------


class TestBareReopenMergesUnchanged:
    def test_bare_reopen_leaves_attrs_alone(self):
        """A bare ``# T`` under an existing ``# T`` with attrs must
        NOT touch the standing attribute list (silence defers).
        Pre-hotfix behavior for this specific case was correct; the
        hotfix must preserve it."""
        tree = _apply("# T(marker)\n", "# T\n")
        names = [a.display_name for a in tree.T.attributes]
        assert names == ["marker"]

    def test_interleaved_object_after_container_reemits_parent(self):
        """Regression: this is the fixture that
        ``test_v2_5_ordering.py::test_object_after_container_reemits_parent_header``
        pins in the state-parser-serializer round-trip. Reproduce it
        here so a future refactor of _merge_declaration_attrs is
        obvious if it breaks."""
        src = (
            "# Kell\n"
            "### Equipment\n"
            "## Kell\n"
            "health(hp: 25)\n"
        )
        tree = terse.parse(src)
        out = terse.dumps(tree)
        # Round-trip fixed point.
        assert terse.dumps(terse.parse(out)) == out

    def test_multiple_objects_after_reopen(self):
        src = (
            "# Root\n"
            "## Sub\n"
            "# Root\n"
            "a(k: 1)\n"
            "b(k: 2)\n"
        )
        tree = terse.parse(src)
        out = terse.dumps(tree)
        assert terse.dumps(terse.parse(out)) == out


# ---------------------------------------------------------------------------
# MODIFY / MERGED / TERSE042 still work — regression from v2.7 Bug 1
# ---------------------------------------------------------------------------


class TestPriorHotfixesUnchanged:
    def test_modify_still_aggregates(self):
        tree = _apply("# T\nprobe(alpha; beta)\n", "# T\nprobe(+gamma)\n")
        assert [a.display_name for a in tree.T.probe.attributes] == [
            "alpha", "beta", "gamma",
        ]

    def test_modify_upsert_in_place(self):
        tree = _apply(
            "# T\nprobe(a; hp: 5; b)\n", "# T\nprobe(+hp: 99)\n",
        )
        got = _attrs(tree.T.probe)
        assert [n for (n, _) in got] == ["a", "hp", "b"]
        assert dict(got)["hp"] == 99

    def test_merged_directive_still_layers(self):
        tree = _apply(
            "# T\nprobe(hp: 9)\n",
            "# T\nprobe(delta) [MERGED]\n",
        )
        assert [a.display_name for a in tree.T.probe.attributes] == [
            "hp", "delta",
        ]

    def test_terse042_still_preserves_existing(self):
        tree = _apply(
            "# T\nprobe(alpha; hp: 5)\n",
            "# T\nprobe(+beta; gamma)\n",
        )
        got = _attrs(tree.T.probe)
        names = [n for (n, _) in got]
        assert names == ["alpha", "hp"]


# ---------------------------------------------------------------------------
# MERGED + REPLACE interaction
# ---------------------------------------------------------------------------


class TestMergedThenReplace:
    """A later REPLACE line beats an earlier MERGED aggregation. This
    pins the "REPLACE always wins" contract when the author explicitly
    redeclares."""

    def test_replace_after_merged(self):
        tree = _apply(
            "# T\nprobe(alpha)\n# T\nprobe(beta) [MERGED]\n",
            "# T\nprobe(gamma)\n",
        )
        assert [a.display_name for a in tree.T.probe.attributes] == ["gamma"]

    def test_clear_after_merged(self):
        tree = _apply(
            "# T\nprobe(alpha)\n# T\nprobe(beta) [MERGED]\n",
            "# T\nprobe()\n",
        )
        assert _attrs(tree.T.probe) == []


# ---------------------------------------------------------------------------
# Round-trip stability across all reopen shapes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("src,description", [
    ("# Kell(hp: 25)\n", "single container with attrs"),
    ("# Kell\n", "bare container"),
    ("# T\nprobe(a; b)\n", "object with attrs"),
    (
        "# T\nprobe(a)\n# T\nprobe(b)\n",
        "object REPLACED via cross-reopen",
    ),
    (
        "# T\nprobe(a)\n# T\nprobe(+b)\n",
        "object MODIFIED via cross-reopen",
    ),
    (
        "# T\nprobe(a; b)\n# T\nprobe()\n",
        "object CLEARED via cross-reopen",
    ),
    ("# Root\n## Sub\n# Root\nleaf\n", "interleaved order"),
])
class TestRoundTripAcrossReopenShapes:
    """serialize(parse(src)) must be a fixed point for every reopen
    shape the hotfix touches. This is the sanity check that no
    reopen path silently loses or duplicates state."""

    def test_round_trip_is_fixed_point(self, src, description):
        once = terse.dumps(terse.parse(src))
        twice = terse.dumps(terse.parse(once))
        assert twice == once, description
