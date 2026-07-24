"""CLI subprocess smoke tests.

Mirrors terse-py's test_cli.py style: spawn ``terse-brain`` as a real
subprocess and read stdout / stderr / exit code as the operator would.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Invoke ``python -m terse_brain <args>`` under the current interpreter.

    Using ``python -m terse_brain`` (rather than the ``terse-brain``
    script) means the tests work identically whether the package is
    installed system-wide or as an editable checkout.
    """
    return subprocess.run(
        [sys.executable, "-m", "terse_brain", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class TestCli:
    def test_init_creates_brain(self, tmp_path: Path) -> None:
        proc = _run(["init"], cwd=tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert (tmp_path / "brain.terse").exists()
        assert (tmp_path / "raw").is_dir()

    def test_init_idempotent(self, tmp_path: Path) -> None:
        _run(["init"], cwd=tmp_path)
        before = (tmp_path / "brain.terse").read_bytes()
        proc = _run(["init"], cwd=tmp_path)
        assert proc.returncode == 0
        after = (tmp_path / "brain.terse").read_bytes()
        assert before == after

    def test_register_source_then_stats(self, tmp_path: Path) -> None:
        _run(["init"], cwd=tmp_path)
        src = tmp_path / "n.md"
        src.write_text("hello\n", encoding="utf-8")
        proc = _run(["register-source", str(src)], cwd=tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "registered" in proc.stdout

        proc = _run(["stats"], cwd=tmp_path)
        assert proc.returncode == 0
        assert "raw sources:    1" in proc.stdout
        assert "log entries:    1" in proc.stdout

    def test_lint_clean_after_init(self, tmp_path: Path) -> None:
        _run(["init"], cwd=tmp_path)
        proc = _run(["lint"], cwd=tmp_path)
        assert proc.returncode == 0
        assert "clean" in proc.stdout

    def test_lint_terse_format(self, tmp_path: Path) -> None:
        _run(["init"], cwd=tmp_path)
        proc = _run(["lint", "--format", "terse"], cwd=tmp_path)
        assert proc.returncode == 0
        # First non-empty line is the Lint container header.
        first = next((ln for ln in proc.stdout.splitlines() if ln.strip()), "")
        assert first.startswith("# Lint")

    def test_dry_run_touches_nothing(self, tmp_path: Path) -> None:
        _run(["init"], cwd=tmp_path)
        src = tmp_path / "n.md"
        src.write_text("hello\n", encoding="utf-8")
        before = (tmp_path / "brain.terse").read_bytes()
        proc = _run(
            ["register-source", str(src), "--dry-run"], cwd=tmp_path,
        )
        assert proc.returncode == 0
        assert "would apply" in proc.stdout
        after = (tmp_path / "brain.terse").read_bytes()
        assert before == after

    def test_register_without_init_errors(self, tmp_path: Path) -> None:
        src = tmp_path / "n.md"
        src.write_text("hi\n", encoding="utf-8")
        proc = _run(["register-source", str(src)], cwd=tmp_path)
        assert proc.returncode == 2
        assert "no brain" in proc.stderr
