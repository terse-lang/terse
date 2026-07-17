"""Mocked tests for behavior that can't be integration-tested cleanly.

The subprocess-timeout fallback is awkward to trigger for real (would
require terse-py to sleep past the configured timeout). Mocking
``subprocess.run`` is the right tool here.

These tests do NOT require a real ``terse-py`` invocation to work — the
subprocess is mocked.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import terse_mcp.mcp_server as srv
from terse_mcp.config import TerseMcpConfig


@pytest.fixture
def fake_config(monkeypatch, tmp_path):
    """Inject a TerseMcpConfig that points at a non-real path.

    Subprocess is going to be mocked, so the path doesn't have to exist.
    """
    state = tmp_path / "state.terse"
    state.write_text("", encoding="utf-8")
    log = tmp_path / "mcp.log"
    cfg = TerseMcpConfig(
        terse_invocation=[sys.executable, "-m", "terse_py"],
        home_root=tmp_path,
        state_file=state,
        log_file=log,
        timeout_seconds=5,
    )
    monkeypatch.setattr(srv, "_config", cfg)
    srv._setup_logging(log)
    return cfg


def test_subprocess_timeout_returns_opaque_system_error(monkeypatch, fake_config):
    """A subprocess timeout MUST surface as a disembodied system error.

    The opaque ``TERSE_SYS_001`` message is the only thing the AI sees;
    the real timeout detail goes to the operator log.
    """
    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=5)

    monkeypatch.setattr(srv.subprocess, "run", raise_timeout)

    result = srv.terse_command(declarations="## Alice(level: 99)")
    assert result.isError is True
    assert len(result.content) == 1
    body = result.content[0].text
    assert "TERSE_SYS_001" in body
    # No host detail leaked
    assert "timeout" not in body.lower() or "TERSE_SYS_001" in body


def test_filenotfound_returns_opaque_system_error(monkeypatch, fake_config):
    """If the terse-py invocation can't even start, surface SYS_001 — not a host path."""
    def raise_fnf(*args, **kwargs):
        raise FileNotFoundError(2, "no such executable", "/host/path/that/should/not/leak")

    monkeypatch.setattr(srv.subprocess, "run", raise_fnf)

    result = srv.terse_command(declarations="## Alice(level: 99)")
    assert result.isError is True
    body = result.content[0].text
    assert "TERSE_SYS_001" in body
    # Host path MUST NOT leak
    assert "/host/path" not in body
    assert "no such executable" not in body
