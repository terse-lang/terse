"""Phase 3 — invariant tests that lock down cross-cutting safety properties.

These tests guard properties whose regression would silently corrupt
state. They are intentionally broad: each runs a battery of inputs
through one API surface and asserts the invariant after each. The point
is to fail fast if a future change wires a mutation directive into a
read path (e.g., re-introducing query-position APPEND).
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

import terse_py as terse
from terse_py.cli import main as cli_main


def _structural_signature(tree: terse.StateTree) -> str:
    """Render a tree to a deterministic string for structural comparison.

    Two trees that produce the same signature are equal up to attribute
    iteration order (which the renderer canonicalizes).
    """
    return terse.dumps(tree)


_SAMPLE_STATE = """\
# Characters
## Kell(level: 5; class: "fighter"; alignment: "good")
health(hp: 25; max hp: 80; wounded)
current location @Places.Resort
### Mind
current thought(urgency: "high")
#### Memories(confused)
"""

# Birthday is in 2024; used by WHEN tests.
_DATED_STATE = """\
# Events
## Trip(when: 06/15/2023)
## Gala(when: 11/20/2024)
## Picnic(when: 07/04/2024)
"""

_REF_STATE = """\
# Places
## Resort(climate: "tropical")
# Characters
## Kell @Places.Resort
"""


class TestPureQueryNoMutation:
    """Invariant: ``api.query()`` never mutates state under any directive form.

    Pure queries are read-only by design. This test snapshots a tree,
    runs every read-only directive form (and a few combinations) through
    ``api.query()``, and asserts the tree is structurally unchanged
    after each call. A regression that wires a mutation directive into
    the read path would fail this test immediately.
    """

    @pytest.fixture
    def tree_and_snapshot(self):
        tree = terse.parse(_SAMPLE_STATE)
        snapshot = _structural_signature(tree)
        return tree, snapshot

    def test_api_query_does_not_mutate_tree(self, tree_and_snapshot):
        tree, snapshot = tree_and_snapshot
        # Battery of read-only query forms (v2.5 tail syntax).
        forms = [
            "Characters",
            "Characters.Kell",
            "Characters.Kell.health",
            "Characters.*",
            "Characters.Kell.*",
            "Characters.Kell [DEPTH 1]",
            "Characters.Kell [DEPTH 2]",
            "?",
            "? [DEPTH 1]",
            "? [DEPTH 2]",
            "Characters.Kell [WHERE Its.level > 0]",
            "Characters.Kell [WHERE Its.level == 5]",
            "Characters.Kell [WHERE Its.class == \"fighter\"]",
            "Characters.Kell [WHERE NOT Its.alignment == \"evil\"]",
            "Characters [CONTAINERS]",
            "Characters.* [CONTAINERS]",
        ]
        for form in forms:
            terse.query(tree, form)
            assert _structural_signature(tree) == snapshot, (
                f"api.query({form!r}) mutated the tree"
            )

    def test_api_query_with_references_directive_no_mutation(self):
        tree = terse.parse(_REF_STATE)
        snapshot = _structural_signature(tree)
        terse.query(tree, "Characters.Kell [REFERENCES]")
        assert _structural_signature(tree) == snapshot

    def test_api_query_with_when_directive_no_mutation(self):
        tree = terse.parse(_DATED_STATE)
        snapshot = _structural_signature(tree)
        for form in [
            "Events.* [WHEN 2023]",
            "Events.* [WHEN 2024]",
            "Events.* [WHEN June 2023]",
            "Events.* [WHEN November 2024]",
            "Events.* [WHEN 11/20/2024]",
        ]:
            terse.query(tree, form)
            assert _structural_signature(tree) == snapshot, (
                f"api.query({form!r}) with WHEN mutated the tree"
            )

    def test_api_query_repeated_calls_idempotent(self, tree_and_snapshot):
        """Running the same read-only query twice must not drift."""
        tree, snapshot = tree_and_snapshot
        for _ in range(5):
            terse.query(tree, "Characters.* [WHERE Its.level > 0]")
        assert _structural_signature(tree) == snapshot

    def test_api_query_with_compound_directives_no_mutation(self):
        """WHERE + CONTAINERS, WHERE + REFERENCES, etc. — all read-only."""
        src = (
            "# Inventory\n"
            "## Sword(damage: 10; sharp)\n"
            "## Shield(defense: 5)\n"
            "# Characters\n"
            "## Hero @Inventory.Sword\n"
        )
        tree = terse.parse(src)
        snapshot = _structural_signature(tree)
        forms = [
            "Inventory.* [WHERE Its.damage > 0; CONTAINERS]",
            "Characters.Hero [REFERENCES]",
            "Inventory.* [WHERE Its.sharp == true]",
        ]
        for form in forms:
            terse.query(tree, form)
            assert _structural_signature(tree) == snapshot, (
                f"compound query {form!r} mutated the tree"
            )


class TestCLIQuerySubcommandPure:
    """Same invariant at the CLI surface.

    ``terse-py query <file> "?"`` must never write to <file>. We verify
    by snapshotting mtime and content around the call.
    """

    def _write_temp_state(self, source: str) -> Path:
        tmp = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".terse", delete=False,
        )
        tmp.write(source)
        tmp.close()
        return Path(tmp.name)

    def _run_query_cli(self, state_path: Path, query: str) -> int:
        """Invoke the CLI query subcommand in-process.

        We call ``cli.main`` directly (rather than spawning a subprocess)
        because the test only cares whether the file was modified, not
        about isolation. Stdout/stderr are captured to avoid bleeding
        into pytest output.
        """
        old_stdout, old_stderr = sys.stdout, sys.stderr
        sys.stdout = io.StringIO()
        sys.stderr = io.StringIO()
        try:
            return cli_main(["query", str(state_path), query])
        finally:
            sys.stdout, sys.stderr = old_stdout, old_stderr

    def test_cli_query_subcommand_does_not_mutate_state_file(self):
        state_path = self._write_temp_state(_SAMPLE_STATE)
        try:
            mtime_before = state_path.stat().st_mtime_ns
            content_before = state_path.read_text(encoding="utf-8")
            # A small sleep so any rewrite would produce a distinct mtime
            # on filesystems with low-resolution timestamps.
            time.sleep(0.05)

            self._run_query_cli(state_path, "Characters.Kell")

            mtime_after = state_path.stat().st_mtime_ns
            content_after = state_path.read_text(encoding="utf-8")

            assert mtime_after == mtime_before, (
                "CLI query subcommand modified the state file's mtime"
            )
            assert content_after == content_before, (
                "CLI query subcommand modified the state file's content"
            )
        finally:
            os.unlink(state_path)

    def test_cli_query_with_directives_does_not_mutate_state_file(self):
        state_path = self._write_temp_state(_SAMPLE_STATE)
        try:
            content_before = state_path.read_text(encoding="utf-8")
            time.sleep(0.05)

            self._run_query_cli(state_path, "Characters.* WHERE(Its.level > 0)")

            content_after = state_path.read_text(encoding="utf-8")
            assert content_after == content_before, (
                "CLI query with WHERE directive modified the state file"
            )
        finally:
            os.unlink(state_path)

    def test_cli_query_bare_question_does_not_mutate_state_file(self):
        state_path = self._write_temp_state(_SAMPLE_STATE)
        try:
            content_before = state_path.read_text(encoding="utf-8")
            time.sleep(0.05)

            self._run_query_cli(state_path, "?")

            content_after = state_path.read_text(encoding="utf-8")
            assert content_after == content_before
        finally:
            os.unlink(state_path)
