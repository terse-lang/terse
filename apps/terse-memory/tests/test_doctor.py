"""``terse-memory doctor`` — non-mutating health check with scaffold
coverage and actionable "run: ..." remediation lines.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from terse_memory.config import MemoryPaths
from terse_memory.init import ensure_memory
import terse_memory.wire as wire_mod
from terse_memory.wire import PRIMER_ADDENDUM, doctor


class _R:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def _install_fakes(
    monkeypatch, *,
    mcp_present: bool = True,
    mapping: dict[str, str] | None = None,
    primer: dict[str, str] | None = None,
):
    monkeypatch.setattr(
        shutil, "which",
        lambda n: "/fake/terse-mcp" if (mcp_present and n == "terse-mcp") else None,
    )
    mapping = mapping or {}
    primer = primer or {}

    def fake_run(cmd, *a, **k):
        if len(cmd) >= 3 and cmd[1] == "map" and cmd[2] == "--list":
            body = "\n".join(f"  {k} = {v}" for k, v in mapping.items())
            return _R(stdout=body, returncode=0)
        return _R(returncode=0)

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(
        wire_mod, "_read_current_primer",
        lambda mcp, ns: primer.get(ns),
    )


class TestAllGreen:
    def test_all_green(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={"memory": PRIMER_ADDENDUM},
        )
        report = doctor(MemoryPaths(store=store))
        assert report.ok, report.errors
        assert report.mapped
        assert report.primer_installed
        assert report.missing_scaffold_roots == []


class TestActionableFindings:
    """Every error line must carry its exact fix command."""

    def test_missing_mcp_says_pip_install(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        _install_fakes(monkeypatch, mcp_present=False)
        report = doctor(MemoryPaths(store=store))
        assert any(
            "terse-mcp" in e and "pip install" in e
            for e in report.errors
        )

    def test_missing_store_says_init(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        _install_fakes(monkeypatch, mapping={}, primer={})
        report = doctor(MemoryPaths(store=store))
        assert any(
            "store missing" in e and "terse-memory init" in e
            for e in report.errors
        )

    def test_missing_mapping_says_wire(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        _install_fakes(
            monkeypatch, mapping={}, primer={"memory": PRIMER_ADDENDUM},
        )
        report = doctor(MemoryPaths(store=store))
        assert any(
            "not mapped" in e and "terse-memory wire" in e
            for e in report.errors
        )

    def test_wrong_mapping_says_wire(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        other = tmp_path / "someone-elses.terse"
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(other)},
            primer={"memory": PRIMER_ADDENDUM},
        )
        report = doctor(MemoryPaths(store=store))
        assert any(
            "mapped to a different" in e and "terse-memory wire" in e
            for e in report.errors
        )

    def test_missing_primer_says_wire(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={},
        )
        report = doctor(MemoryPaths(store=store))
        assert any(
            "primer" in e and "terse-memory wire" in e
            for e in report.errors
        )

    def test_stale_primer_is_a_message_not_an_error(
        self, monkeypatch, tmp_path,
    ):
        """A primer stanza that exists but differs from the shipped
        addendum is a soft message (not fatal); doctor stays OK on
        the primer axis. Wire will overwrite it on the next run.
        """
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={"memory": "OLDER_VERSION_OF_ADDENDUM"},
        )
        report = doctor(MemoryPaths(store=store))
        # No `no primer addendum` error, though a soft message
        # about the differing text should appear.
        primer_errors = [
            e for e in report.errors if "primer" in e.lower()
        ]
        assert primer_errors == []
        assert any(
            "differs from the shipping addendum" in m
            for m in report.messages
        )

    def test_broken_store_says_backup(self, monkeypatch, tmp_path):
        import terse_py
        store = tmp_path / "memory.terse"
        store.write_text("# Anything\n", encoding="utf-8")
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={"memory": PRIMER_ADDENDUM},
        )

        def raising(*a, **k):
            raise terse_py.TerseError("simulated parse failure")

        monkeypatch.setattr(terse_py, "parse", raising)
        report = doctor(MemoryPaths(store=store))
        assert not report.ok
        assert any(
            "parse" in e and "terse-memory init" in e
            for e in report.errors
        )


class TestScaffoldCoverage:
    """New in this round: doctor MUST report an unseeded store as
    NEEDS ATTENTION, and MUST name the missing roots.
    """

    def test_empty_store_flagged_as_incomplete_scaffold(
        self, monkeypatch, tmp_path,
    ):
        store = tmp_path / "memory.terse"
        store.write_text("", encoding="utf-8")
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={"memory": PRIMER_ADDENDUM},
        )
        report = doctor(MemoryPaths(store=store))
        assert not report.ok, "empty store must not report OK"
        assert set(report.missing_scaffold_roots) == {
            "Hot buttons", "Policy", "Protocol", "Schema",
            "Profile", "Projects", "Sessions",
        }
        assert any(
            "scaffold incomplete" in e and "terse-memory init" in e
            for e in report.errors
        )

    def test_partial_scaffold_named_in_error(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        store.write_text(
            "# Profile\n\n# Projects\n\n# Sessions\n", encoding="utf-8",
        )
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={"memory": PRIMER_ADDENDUM},
        )
        report = doctor(MemoryPaths(store=store))
        assert not report.ok
        assert set(report.missing_scaffold_roots) == {
            "Hot buttons", "Policy", "Protocol", "Schema",
        }
        # Missing names appear in the actionable error message.
        err = next(
            e for e in report.errors if "scaffold incomplete" in e
        )
        for name in ("Hot buttons", "Policy", "Protocol", "Schema"):
            assert name in err

    def test_fully_seeded_scaffold_is_ok(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={"memory": PRIMER_ADDENDUM},
        )
        report = doctor(MemoryPaths(store=store))
        assert report.missing_scaffold_roots == []


class TestDoctorHeader:
    def test_doctor_header_uses_doctor_verb(self, monkeypatch, tmp_path):
        store = tmp_path / "memory.terse"
        ensure_memory(MemoryPaths(store=store))
        _install_fakes(
            monkeypatch,
            mapping={"memory": str(store)},
            primer={"memory": PRIMER_ADDENDUM},
        )
        report = doctor(MemoryPaths(store=store))
        text = report.render(verb="doctor")
        assert text.splitlines()[0].startswith("terse-memory doctor:")
        # Doctor never mutates -> never emits the restart notice.
        assert "restart" not in text.lower()
