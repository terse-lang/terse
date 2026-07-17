"""Shared pytest fixtures for the terse-mcp test suite.

Three fixtures power the integration harness:

* ``terse_invocation`` (session) — resolves the ``terse-py`` invocation
  via ``[sys.executable, "-m", "terse_py"]`` (the production default).
  Always works because ``terse_py`` is a declared dependency.
* ``tmp_workspace`` (function) — a fresh, empty utf-8 ``state.terse``
  per test. Kept named ``tmp_workspace`` for back-compat with existing
  tests; conceptually it's now the default store inside a temp home
  root (``tmp_path``).
* ``mcp_config`` (function) — wires a real :class:`TerseMcpConfig`
  pointing at the resolved invocation, the temp home root, and a temp
  log file into the module-level ``_config`` global, via
  ``monkeypatch.setattr`` so it's reverted automatically at teardown.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from terse_mcp.config import TerseMcpConfig


@pytest.fixture(scope="session", autouse=True)
def _hermetic_pythonpath():
    """Force spawned subprocesses to resolve terse_py from this repo.

    The shell-out tests run ``sys.executable -m terse_py.cli`` in a
    child process; without this, a stale terse-py installed elsewhere
    on the machine is what would get tested.
    """
    repo = Path(__file__).resolve().parents[2]
    inject = os.pathsep.join(
        [str(repo / "terse-py"), str(repo / "terse-mcp")]
    )
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = inject + (
        os.pathsep + old if old else ""
    )
    yield
    if old is None:
        os.environ.pop("PYTHONPATH", None)
    else:
        os.environ["PYTHONPATH"] = old


@pytest.fixture(scope="session")
def terse_invocation():
    """Resolve the terse-py invocation once per session.

    Always returns ``[sys.executable, "-m", "terse_py"]`` — terse_py is
    a declared dependency, so this works in any environment where the
    test suite can be installed.
    """
    return [sys.executable, "-m", "terse_py.cli"]


@pytest.fixture
def tmp_workspace(tmp_path):
    """Empty state file in a temp dir, ready for mutation."""
    state = tmp_path / "state.terse"
    state.write_text("", encoding="utf-8")
    return state


@pytest.fixture
def mcp_config(monkeypatch, terse_invocation, tmp_workspace, tmp_path):
    """Wire a real TerseMcpConfig into the module's ``_config`` global."""
    log_file = tmp_path / "mcp.log"
    cfg = TerseMcpConfig(
        terse_invocation=terse_invocation,
        home_root=tmp_path,
        state_file=tmp_workspace,
        log_file=log_file,
        timeout_seconds=15,
        lock_timeout_seconds=5.0,
    )
    import terse_mcp.mcp_server as srv

    monkeypatch.setattr(srv, "_config", cfg)
    return cfg
