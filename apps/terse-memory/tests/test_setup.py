"""`terse-memory setup` — one-shot init + wire + doctor."""

from __future__ import annotations

import shutil

import pytest

from terse_memory.config import MemoryPaths
from terse_memory.cli import main
import terse_memory.wire as wire_mod
from terse_memory.wire import PRIMER_ADDENDUM


class _R:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


@pytest.fixture
def fake_terse_mcp(monkeypatch, tmp_path):
    state = {"mapping": {}, "primer": {}}
    monkeypatch.setattr(
        shutil, "which",
        lambda n: "/fake" if n == "terse-mcp" else None,
    )
    monkeypatch.setattr(
        wire_mod, "_read_current_primer",
        lambda mcp, ns: state["primer"].get(ns),
    )

    def fake_run(cmd, *a, **k):
        if len(cmd) >= 3 and cmd[1] == "map" and cmd[2] == "--list":
            body = "\n".join(
                f"  {k} = {v}" for k, v in state["mapping"].items()
            )
            return _R(stdout=body, returncode=0)
        if len(cmd) >= 4 and cmd[1] == "map":
            state["mapping"][cmd[2]] = cmd[3]
            return _R(returncode=0)
        if len(cmd) >= 4 and cmd[1] == "primer":
            state["primer"][cmd[2]] = cmd[3]
            return _R(returncode=0)
        return _R(returncode=0)

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    return state


def test_setup_runs_all_three_verbs(fake_terse_mcp, tmp_path, capsys):
    store = tmp_path / "memory.terse"
    rc = main(["setup", "--store", str(store)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[1/3 init]" in out
    assert "[2/3 wire]" in out
    assert "[3/3 doctor]" in out
    assert store.exists()


def test_setup_first_run_shows_restart_notice(
    fake_terse_mcp, tmp_path, capsys,
):
    store = tmp_path / "memory.terse"
    main(["setup", "--store", str(store)])
    out = capsys.readouterr().out
    assert "restart" in out.lower()


def test_setup_second_run_omits_restart_notice(
    fake_terse_mcp, tmp_path, capsys,
):
    store = tmp_path / "memory.terse"
    main(["setup", "--store", str(store)])
    capsys.readouterr()
    rc = main(["setup", "--store", str(store)])
    assert rc == 0
    out = capsys.readouterr().out
    # Idempotent second run — the wire block reports "unchanged" and
    # never emits the restart line.
    wire_block_end = out.find("[3/3 doctor]")
    assert wire_block_end > 0
    wire_only = out[:wire_block_end]
    assert "restart" not in wire_only.lower()


def test_setup_short_circuits_on_wire_failure(monkeypatch, tmp_path, capsys):
    # No terse-mcp on PATH → wire fails; setup returns 1 and never
    # reaches doctor.
    monkeypatch.setattr(shutil, "which", lambda n: None)
    store = tmp_path / "memory.terse"
    rc = main(["setup", "--store", str(store)])
    assert rc == 1
    out = capsys.readouterr().out
    assert "[1/3 init]" in out
    assert "[2/3 wire]" in out
    assert "[3/3 doctor]" not in out


def test_setup_exit_two_on_unparseable_store(monkeypatch, tmp_path, capsys):
    import terse_py
    store = tmp_path / "memory.terse"
    store.write_text("# Anything\n", encoding="utf-8")

    def raising(*a, **k):
        raise terse_py.TerseError("simulated parse failure")

    import terse_memory.init as init_mod
    monkeypatch.setattr(init_mod.terse_py, "parse", raising)
    rc = main(["setup", "--store", str(store)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "failed to parse" in err
