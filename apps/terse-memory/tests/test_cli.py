"""CLI dispatch smoke tests."""

from __future__ import annotations

import shutil

import pytest

import terse_memory.wire as wire_mod
from terse_memory.cli import main


class _R:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def test_help_prints_all_verbs(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    for verb in ("setup", "init", "wire", "doctor", "lint", "stats"):
        assert verb in out


def test_init_creates_store(tmp_path, capsys):
    store = tmp_path / "memory.terse"
    rc = main(["init", "--store", str(store)])
    assert rc == 0
    assert store.exists()
    out = capsys.readouterr().out
    assert "seeded (7 roots)" in out


def test_init_wire_flag_runs_wire(monkeypatch, tmp_path, capsys):
    """`terse-memory init --wire` invokes the wire path.

    Wire now change-detects, so with an empty fake state both `map`
    and `primer` mutate on the first call.
    """
    state = {"mapping": {}, "primer": {}}
    calls: list[list[str]] = []
    monkeypatch.setattr(
        shutil, "which",
        lambda n: "/fake" if n == "terse-mcp" else None,
    )
    monkeypatch.setattr(
        wire_mod, "_read_current_primer",
        lambda mcp, ns: state["primer"].get(ns),
    )

    def fake_run(cmd, *a, **k):
        calls.append(list(cmd))
        if len(cmd) >= 3 and cmd[1] == "map" and cmd[2] == "--list":
            body = "\n".join(
                f"  {k} = {v}" for k, v in state["mapping"].items()
            )
            return _R(stdout=body)
        if len(cmd) >= 4 and cmd[1] == "map":
            state["mapping"][cmd[2]] = cmd[3]
        if len(cmd) >= 4 and cmd[1] == "primer":
            state["primer"][cmd[2]] = cmd[3]
        return _R()

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    store = tmp_path / "memory.terse"
    rc = main(["init", "--wire", "--store", str(store)])
    assert rc == 0
    mutating_verbs = [
        c[1] for c in calls if c[1] in ("map", "primer") and "--list" not in c
    ]
    assert "map" in mutating_verbs
    assert "primer" in mutating_verbs


def test_wire_dry_run_smoke(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(
        shutil, "which",
        lambda n: "/fake" if n == "terse-mcp" else None,
    )
    store = tmp_path / "memory.terse"
    rc = main(["wire", "--store", str(store), "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "wire" in out


def test_lint_terse_format(tmp_path, capsys):
    from terse_memory.init import ensure_memory
    from terse_memory.config import MemoryPaths
    paths = MemoryPaths(store=tmp_path / "memory.terse")
    ensure_memory(paths)
    rc = main(["lint", "--store", str(paths.store), "--format", "terse"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "# Lint" in out
