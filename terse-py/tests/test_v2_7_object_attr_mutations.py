"""v2.7 Bug 1 regression: object attribute mutations must behave the
same as container attribute mutations under re-declaration (parser
object-reopen aggregation + state ``_merge_object``).

Pre-fix: a same-handle Object re-declaration silently replaced the
standing object wholesale — MODIFY became REPLACE, ``[MERGED]`` became
REPLACE, TERSE042 wiped attrs.

The matrix covers the three brief-named repros plus the invariants the
brief explicitly requested: order preservation on upsert, multi-word
bracket mutations, `-identifier` removal, `+id: v` in-place upsert,
and the two "still works" cases (`()` clear, plain redeclare
REPLACE). Every case is duplicated for containers so the parity is
explicit.

The reference test surface is `terse.parse(...)` — mirroring the
cmd_apply concat+reparse path that MCP uses.
"""

import terse_py as terse


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _attrs(node) -> list[tuple[str, object]]:
    """Return (display_name, value) pairs preserving state order."""
    return [(a.display_name, a.value) for a in node.attributes]


def _flags(node) -> list[str]:
    return [a.display_name for a in node.attributes if a.is_flag]


def _apply(state: str, cmd: str):
    """Simulate cmd_apply: concat state + command and re-parse."""
    return terse.parse(state.rstrip() + "\n" + cmd)


# ---------------------------------------------------------------------------
# Bug 1 (a) — MODIFY (`+flag`) on an existing object no longer replaces
# ---------------------------------------------------------------------------


class TestModify:
    def test_object_modify_add_flag_preserves_existing(self):
        tree = _apply("# T\nprobe(alpha; beta)\n", "# T\nprobe(+gamma)\n")
        assert _flags(tree.T.probe) == ["alpha", "beta", "gamma"]

    def test_container_modify_add_flag_preserves_existing(self):
        tree = _apply("# T\n## Kell(alpha; beta)\n", "# T\n## Kell(+gamma)\n")
        assert _flags(tree.T.Kell) == ["alpha", "beta", "gamma"]

    def test_object_modify_upsert_id_in_place_preserves_position(self):
        """Order-preservation invariant: upserting an existing identifier
        must NOT reorder the attribute list."""
        tree = _apply(
            "# T\nprobe(a; hp: 5; b)\n",
            "# T\nprobe(+hp: 99)\n",
        )
        got = _attrs(tree.T.probe)
        # a and b are flags (value=None); hp updated in place
        assert [n for (n, _) in got] == ["a", "hp", "b"]
        assert dict(got)["hp"] == 99

    def test_container_modify_upsert_id_in_place_preserves_position(self):
        tree = _apply(
            "# T\n## Kell(a; hp: 5; b)\n",
            "# T\n## Kell(+hp: 99)\n",
        )
        got = _attrs(tree.T.Kell)
        assert [n for (n, _) in got] == ["a", "hp", "b"]
        assert dict(got)["hp"] == 99

    def test_object_modify_remove_identifier(self):
        tree = _apply("# T\nprobe(hp: 9; alpha)\n", "# T\nprobe(-hp)\n")
        assert _flags(tree.T.probe) == ["alpha"]

    def test_container_modify_remove_identifier(self):
        tree = _apply("# T\n## Kell(hp: 9; alpha)\n", "# T\n## Kell(-hp)\n")
        assert _flags(tree.T.Kell) == ["alpha"]

    def test_object_modify_bracketed_multiword_add(self):
        """Multi-word bracket mutations `(+[very confident])`."""
        tree = _apply(
            "# T\nprobe(alpha)\n",
            "# T\nprobe(+[very confident])\n",
        )
        names = _flags(tree.T.probe)
        assert names == ["alpha", "very confident"]

    def test_container_modify_bracketed_multiword_add(self):
        tree = _apply(
            "# T\n## Kell(alpha)\n",
            "# T\n## Kell(+[very confident])\n",
        )
        names = _flags(tree.T.Kell)
        assert names == ["alpha", "very confident"]


# ---------------------------------------------------------------------------
# Bug 1 (b) — `[MERGED]` on an unprefixed declaration line merges (does
# not replace)
# ---------------------------------------------------------------------------


class TestMergedDirective:
    def test_object_merged_directive_merges(self):
        tree = _apply(
            "# T\nprobe(hp: 9)\n",
            "# T\nprobe(delta) [MERGED]\n",
        )
        names = [n for (n, _) in _attrs(tree.T.probe)]
        assert names == ["hp", "delta"]

    def test_container_merged_directive_merges(self):
        tree = _apply(
            "# T\n## Kell(hp: 9)\n",
            "# T\n## Kell(delta) [MERGED]\n",
        )
        names = [n for (n, _) in _attrs(tree.T.Kell)]
        assert names == ["hp", "delta"]

    def test_object_merged_directive_with_mixed_rescue(self):
        """`[MERGED]` also rescues the TERSE042 mixed-shape trap: `(+beta;
        gamma) [MERGED]` is legal and applies as MODIFY."""
        tree = _apply(
            "# T\nprobe(alpha; hp: 5)\n",
            "# T\nprobe(+beta; gamma) [MERGED]\n",
        )
        names = [a.display_name for a in tree.T.probe.attributes]
        assert names == ["alpha", "hp", "beta", "gamma"]


# ---------------------------------------------------------------------------
# Bug 1 (c) — TERSE042 mixed list preserves existing attributes
# ---------------------------------------------------------------------------


class TestTerse042Preservation:
    def test_object_terse042_preserves_existing_attrs(self):
        tree = _apply(
            "# T\nprobe(alpha; hp: 5)\n",
            "# T\nprobe(+beta; gamma)\n",
        )
        got = _attrs(tree.T.probe)
        names = [n for (n, _) in got]
        # existing alpha + hp preserved; incoming list discarded
        assert names == ["alpha", "hp"]
        assert dict(got)["hp"] == 5

    def test_container_terse042_preserves_existing_attrs(self):
        tree = _apply(
            "# T\n## Kell(alpha; hp: 5)\n",
            "# T\n## Kell(+beta; gamma)\n",
        )
        got = _attrs(tree.T.Kell)
        names = [n for (n, _) in got]
        assert names == ["alpha", "hp"]
        assert dict(got)["hp"] == 5

    def test_object_terse042_fires_diagnostic(self):
        diagnostics = terse.validate(
            "# T\nprobe(alpha; hp: 5)\n# T\nprobe(+beta; gamma)\n"
        )
        codes = [d.code for d in diagnostics]
        assert "TERSE042" in codes

    def test_object_terse042_survives_line_structural_effects(self):
        """The line that fires TERSE042 still creates the OBJECT if it
        wasn't already there. Structural effects survive."""
        tree = _apply(
            "# T\n",
            "# T\nfresh(+beta; gamma)\n",
        )
        assert "fresh" in [c.display_name for c in tree.T.children]


# ---------------------------------------------------------------------------
# Bug 1 REPLACE — plain (unprefixed) declaration REPLACES; empty () CLEARS
# ---------------------------------------------------------------------------
# v2.7 hotfix Item 2 landed the command-channel REPLACE/CLEAR
# semantics that the initial Bug 1 fix intentionally deferred. Objects
# and containers behave identically. See
# ``test_v2_7_hotfix_replace_clear.py`` for the full conformance
# matrix — these two tests just pin the object/container parity here
# so the Bug 1 matrix stays complete.


class TestRedeclareParity:
    def test_plain_redeclare_object_replaces(self):
        obj_tree = _apply(
            "# T\nprobe(alpha; beta)\n",
            "# T\nprobe(delta)\n",
        )
        cnt_tree = _apply(
            "# T\n## Kell(alpha; beta)\n",
            "# T\n## Kell(delta)\n",
        )
        obj_names = [a.display_name for a in obj_tree.T.probe.attributes]
        cnt_names = [a.display_name for a in cnt_tree.T.Kell.attributes]
        assert obj_names == ["delta"]
        assert obj_names == cnt_names

    def test_empty_parens_clears(self):
        obj_tree = _apply(
            "# T\nprobe(alpha; beta)\n",
            "# T\nprobe()\n",
        )
        cnt_tree = _apply(
            "# T\n## Kell(alpha; beta)\n",
            "# T\n## Kell()\n",
        )
        obj_names = [a.display_name for a in obj_tree.T.probe.attributes]
        cnt_names = [a.display_name for a in cnt_tree.T.Kell.attributes]
        assert obj_names == []
        assert obj_names == cnt_names

    def test_bare_reopen_silence_defers(self):
        """A bare header/name reopen (no ``(`` on the source line) does
        NOT touch standing attrs — this is the interleaved-order
        round-trip case the hotfix explicitly protects."""
        obj_tree = _apply(
            "# T\nprobe(alpha; beta)\n",
            "# T\nprobe\n",
        )
        cnt_tree = _apply(
            "# T\n## Kell(alpha; beta)\n",
            "# T\n## Kell\n",
        )
        obj_names = [a.display_name for a in obj_tree.T.probe.attributes]
        cnt_names = [a.display_name for a in cnt_tree.T.Kell.attributes]
        assert obj_names == ["alpha", "beta"]
        assert obj_names == cnt_names


# ---------------------------------------------------------------------------
# State-side API path (Container.add_child) — v2.7 _merge_object
# ---------------------------------------------------------------------------


class TestAddChildMerge:
    def test_add_child_same_handle_object_merges(self):
        """Programmatic reopen via ``Container.add_child`` mirrors the
        parser-side reopen: same-handle Object×Object aggregates the
        incoming attributes into the standing object instead of
        replacing wholesale."""
        from terse_py.state import Object, Container

        parent = Container(display_name="T", normalized_name="T")
        first = Object(display_name="probe", normalized_name="probe")
        first.attrs.add_marker("alpha")
        first.attrs.add_marker("beta")
        parent.add_child(first)

        second = Object(display_name="probe", normalized_name="probe")
        second.attrs.add_marker("gamma")
        result = parent.add_child(second)

        # Returned reference is the standing object (merged into).
        assert result is first
        names = [a.display_name for a in first.attributes]
        assert names == ["alpha", "beta", "gamma"]
