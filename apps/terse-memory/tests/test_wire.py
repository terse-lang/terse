"""``terse-memory wire`` — map + primer with change detection."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from terse_memory.config import MemoryPaths
import terse_memory.wire as wire_mod
from terse_memory.wire import PRIMER_ADDENDUM, wire_memory


class _R:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


@pytest.fixture
def fake_terse_mcp(monkeypatch, tmp_path):
    """Fake terse-mcp on PATH plus a mutable "installed state" that
    map / primer subprocess calls read from and write to.

    Wire compares the current state against the target before firing
    a mutating call, so tests need to seed initial state to trigger
    the "unchanged" path.
    """
    state = {"mapping": {}, "primer": {}}
    calls: list[list[str]] = []
    fake_bin = str(tmp_path / "terse-mcp")

    monkeypatch.setattr(
        shutil, "which",
        lambda n: fake_bin if n == "terse-mcp" else None,
    )

    # Reroute _read_current_primer to our fake state so we don't
    # touch the real config.toml on disk.
    monkeypatch.setattr(
        wire_mod, "_read_current_primer",
        lambda mcp, ns: state["primer"].get(ns),
    )

    def fake_run(cmd, *args, **kwargs):
        calls.append(list(cmd))
        if len(cmd) >= 3 and cmd[1] == "map" and cmd[2] == "--list":
            body = "\n".join(
                f"  {k} = {v}" for k, v in state["mapping"].items()
            )
            return _R(stdout=body, returncode=0)
        if len(cmd) >= 4 and cmd[1] == "map":
            ns, target = cmd[2], cmd[3]
            state["mapping"][ns] = target
            return _R(stdout=f"mapped {ns} -> {target}", returncode=0)
        if len(cmd) >= 4 and cmd[1] == "primer":
            ns, text = cmd[2], cmd[3]
            state["primer"][ns] = text
            return _R(stdout=f"primer set for {ns}", returncode=0)
        return _R(returncode=0)

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    return {"state": state, "calls": calls}


def _verbs(calls):
    return [c[1] for c in calls]


# ---------------------------------------------------------------------------
# First-run wire — both mutating calls fire
# ---------------------------------------------------------------------------

class TestFreshWire:
    def test_first_wire_calls_map_and_primer(self, fake_terse_mcp, tmp_path):
        store = tmp_path / "memory.terse"
        report = wire_memory(MemoryPaths(store=store))
        assert report.ok, report.render()
        assert report.mapped
        assert report.primer_installed
        assert report.mapping_changed
        assert report.primer_changed
        assert "map" in _verbs(fake_terse_mcp["calls"])
        assert "primer" in _verbs(fake_terse_mcp["calls"])

    def test_first_wire_seeds_store(self, fake_terse_mcp, tmp_path):
        store = tmp_path / "memory.terse"
        assert not store.exists()
        report = wire_memory(MemoryPaths(store=store))
        assert report.ok
        assert store.exists()
        assert report.store_created is True
        # 7 scaffold roots landed on disk.
        assert len(report.added_roots) == 7


# ---------------------------------------------------------------------------
# Idempotent re-run — no mutating calls, no restart notice
# ---------------------------------------------------------------------------

class TestIdempotentReRun:
    def test_second_wire_skips_map_and_primer(
        self, fake_terse_mcp, tmp_path,
    ):
        store = tmp_path / "memory.terse"
        wire_memory(MemoryPaths(store=store))
        fake_terse_mcp["calls"].clear()

        report = wire_memory(MemoryPaths(store=store))
        assert report.ok
        assert report.mapped
        assert report.primer_installed
        assert report.mapping_changed is False
        assert report.primer_changed is False
        # No mutating map/primer calls; only `--list` reads allowed.
        for cmd in fake_terse_mcp["calls"]:
            if cmd[1] in ("map", "primer"):
                assert "--list" in cmd, cmd

    def test_unchanged_wire_omits_restart_notice(
        self, fake_terse_mcp, tmp_path,
    ):
        store = tmp_path / "memory.terse"
        wire_memory(MemoryPaths(store=store))
        report = wire_memory(MemoryPaths(store=store))
        text = report.render()
        assert "IMPORTANT" not in text
        assert "restart" not in text.lower()

    def test_changed_wire_emits_restart_notice(
        self, fake_terse_mcp, tmp_path,
    ):
        store = tmp_path / "memory.terse"
        report = wire_memory(MemoryPaths(store=store))
        text = report.render()
        assert "IMPORTANT" in text
        assert "restart" in text.lower()


# ---------------------------------------------------------------------------
# Selective change: only primer stale, only mapping stale
# ---------------------------------------------------------------------------

class TestSelectiveChange:
    def test_stale_mapping_triggers_map_only(
        self, fake_terse_mcp, tmp_path,
    ):
        store = tmp_path / "memory.terse"
        # Prime state so primer is correct but map points elsewhere.
        elsewhere = tmp_path / "old.terse"
        fake_terse_mcp["state"]["mapping"]["memory"] = str(elsewhere)
        fake_terse_mcp["state"]["primer"]["memory"] = PRIMER_ADDENDUM

        report = wire_memory(MemoryPaths(store=store))
        assert report.ok
        assert report.mapping_changed is True
        assert report.primer_changed is False

    def test_stale_primer_triggers_primer_only(
        self, fake_terse_mcp, tmp_path,
    ):
        store = tmp_path / "memory.terse"
        # Materialize store first so map compares against the correct
        # absolute path.
        from terse_memory.init import ensure_memory
        ensure_memory(MemoryPaths(store=store))
        store_abs = str(store.resolve(strict=False))
        fake_terse_mcp["state"]["mapping"]["memory"] = store_abs
        fake_terse_mcp["state"]["primer"]["memory"] = "OUTDATED_ADDENDUM"

        report = wire_memory(MemoryPaths(store=store))
        assert report.ok
        assert report.mapping_changed is False
        assert report.primer_changed is True


# ---------------------------------------------------------------------------
# Failure paths
# ---------------------------------------------------------------------------

class TestFailurePaths:
    def test_missing_terse_mcp(self, monkeypatch, tmp_path):
        monkeypatch.setattr(shutil, "which", lambda n: None)
        report = wire_memory(MemoryPaths(store=tmp_path / "memory.terse"))
        assert not report.ok
        assert any("terse-mcp" in e for e in report.errors)

    def test_no_ensure_errors_when_missing(
        self, fake_terse_mcp, tmp_path,
    ):
        store = tmp_path / "memory.terse"
        report = wire_memory(MemoryPaths(store=store), ensure=False)
        assert not report.ok
        assert any(
            "no store" in e and "terse-memory init" in e
            for e in report.errors
        )

    def test_map_failure_short_circuits_primer(
        self, monkeypatch, tmp_path,
    ):
        monkeypatch.setattr(
            shutil, "which",
            lambda n: "/fake/terse-mcp" if n == "terse-mcp" else None,
        )
        monkeypatch.setattr(
            wire_mod, "_read_current_primer", lambda mcp, ns: None,
        )
        monkeypatch.setattr(
            wire_mod, "_read_current_mapping",
            lambda mcp: {},   # nothing installed -> map will fire
        )
        calls = []

        def fake_run(cmd, *a, **k):
            calls.append(list(cmd))
            if cmd[1] == "map" and len(cmd) >= 4:
                return _R(stderr="bad-map", returncode=1)
            return _R(returncode=0)

        import subprocess
        monkeypatch.setattr(subprocess, "run", fake_run)
        store = tmp_path / "memory.terse"
        report = wire_memory(MemoryPaths(store=store))
        assert not report.ok
        assert not report.mapped
        assert not report.primer_installed
        # No primer call; only the failed map mutation.
        primer_mutation_calls = [
            c for c in calls if c[1] == "primer" and len(c) >= 4
            and "--list" not in c
        ]
        assert primer_mutation_calls == []

    def test_invalid_namespace_rejected(self, fake_terse_mcp, tmp_path):
        report = wire_memory(
            MemoryPaths(store=tmp_path / "memory.terse"),
            namespace="../evil",
        )
        assert not report.ok
        assert any("invalid namespace" in e for e in report.errors)


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------

class TestDryRun:
    def test_dry_run_no_subprocess(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            shutil, "which",
            lambda n: "/fake/terse-mcp" if n == "terse-mcp" else None,
        )

        def spawn_ban(*a, **k):
            raise RuntimeError("dry-run must not spawn subprocesses")

        import subprocess
        monkeypatch.setattr(subprocess, "run", spawn_ban)
        store = tmp_path / "memory.terse"
        report = wire_memory(MemoryPaths(store=store), dry_run=True)
        assert report.ok
        # Neither map/primer nor the ensure was invoked.
        assert not store.exists()


# ---------------------------------------------------------------------------
# Static invariants
# ---------------------------------------------------------------------------

class TestPrimerAddendumStaticGuards:
    def test_primer_addendum_under_cap(self):
        assert len(PRIMER_ADDENDUM) <= 1000

    def test_primer_addendum_carries_run_this_first(self):
        assert "RUN THIS FIRST" in PRIMER_ADDENDUM
        assert "Hot buttons" in PRIMER_ADDENDUM
        assert "Policy" in PRIMER_ADDENDUM
        assert "Protocol" in PRIMER_ADDENDUM
