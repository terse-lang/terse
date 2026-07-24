"""Shared pytest fixtures.

Every test that touches a brain gets a fresh temp-dir home; nothing
leaks between tests, and no test ever writes into the developer's real
brain.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from terse_brain import BrainPaths, resolve_paths
from terse_brain.init import ensure_brain


@pytest.fixture
def fresh_paths(tmp_path: Path) -> BrainPaths:
    """A resolved :class:`BrainPaths` pointing into ``tmp_path``.

    The store file is NOT created yet — use ``initialized_paths`` when
    you want a seeded brain.
    """
    return resolve_paths(tmp_path / "brain.terse")


@pytest.fixture
def initialized_paths(fresh_paths: BrainPaths) -> BrainPaths:
    """A seeded brain in ``tmp_path``."""
    ensure_brain(fresh_paths)
    return fresh_paths


@pytest.fixture
def sample_source(tmp_path: Path) -> Path:
    """A small text file to hand to ``register_source``."""
    src = tmp_path / "sources" / "sample-notes.md"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(
        "# Sample\n\nA short note used by tests.\n",
        encoding="utf-8",
    )
    return src


@pytest.fixture
def second_source(tmp_path: Path) -> Path:
    """A second, distinct source file for multi-source tests."""
    src = tmp_path / "sources" / "second-notes.md"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(
        "# Second\n\nAnother small note.\n",
        encoding="utf-8",
    )
    return src
