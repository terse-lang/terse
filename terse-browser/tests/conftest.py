"""Shared fixtures — isolated TERSE_HOME per test session for the app."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Fresh home root; reload app config to point at it."""
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("TERSE_HOME", str(root))
    # Reload modules that cached config at import time.
    import importlib

    import terse_browser.main as main
    import terse_browser.namespaces as ns

    cfg = ns.load_browser_config(home=str(root))
    main._cfg = cfg
    main._invocation = list(cfg.terse_invocation)
    return root
