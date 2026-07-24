"""wire / doctor: MCP namespace registration helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from terse_brain import resolve_paths
from terse_brain.wire import (
    DEFAULT_NAMESPACE,
    doctor,
    find_terse_mcp,
    validate_namespace,
    wire_brain,
)


class TestValidateNamespace:
    def test_default_token_ok(self) -> None:
        assert validate_namespace(DEFAULT_NAMESPACE) == "brain"

    def test_rejects_bad_token(self) -> None:
        try:
            validate_namespace("Brain!")  # uppercase + bang
            raise AssertionError("expected ValueError")
        except ValueError:
            pass


class TestWireDryRun:
    def test_dry_run_without_mcp_fails(self, tmp_path: Path) -> None:
        paths = resolve_paths(tmp_path / "brain.terse", tmp_path / "raw")
        with patch("terse_brain.wire.find_terse_mcp", return_value=None):
            report = wire_brain(paths, dry_run=True)
        assert report.ok is False
        assert any("terse-mcp" in e for e in report.errors)

    def test_dry_run_with_mcp_ok(self, tmp_path: Path) -> None:
        paths = resolve_paths(tmp_path / "brain.terse", tmp_path / "raw")
        with patch("terse_brain.wire.find_terse_mcp", return_value="/bin/terse-mcp"):
            report = wire_brain(paths, dry_run=True, ensure=True)
        assert report.ok is True
        assert report.mapped is False
        assert any("would run: terse-mcp map brain" in m for m in report.messages)

    def test_wire_calls_map(self, tmp_path: Path) -> None:
        paths = resolve_paths(tmp_path / "brain.terse", tmp_path / "raw")
        fake = tmp_path / "fake-terse-mcp"
        fake.write_text("", encoding="utf-8")

        class Result:
            returncode = 0
            stdout = "mapped 'brain'\n"
            stderr = ""

        with (
            patch("terse_brain.wire.find_terse_mcp", return_value=str(fake)),
            patch("terse_brain.wire.subprocess.run", return_value=Result()) as run,
        ):
            report = wire_brain(paths, ensure=True)

        assert report.ok is True
        assert report.mapped is True
        assert paths.store.exists()
        args = run.call_args[0][0]
        assert args[0] == str(fake)
        assert args[1] == "map"
        assert args[2] == "brain"
        assert Path(args[3]) == paths.store.resolve(strict=False)


class TestDoctor:
    def test_doctor_missing_mcp(self, tmp_path: Path) -> None:
        store = tmp_path / "brain.terse"
        store.write_text("# Schema\n", encoding="utf-8")
        paths = resolve_paths(store, tmp_path / "raw")
        with patch("terse_brain.wire.find_terse_mcp", return_value=None):
            report = doctor(paths)
        assert report.ok is False
        assert any("terse-mcp" in e for e in report.errors)
