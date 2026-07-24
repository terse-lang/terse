"""Path resolution for a terse-memory instance.

A memory store is a single ``memory.terse`` file living conventionally
at ``~/.terse/stores/memory.terse`` — the same place ``terse-mcp``
would materialize the ``memory`` namespace unmapped. Operators can
override the location with ``--store PATH`` on any subcommand; the
resolver never touches disk.

The default is deliberately **user-global** (unlike terse-brain, which
defaults to a project-local ``./brain.terse``): every host on the
machine — Claude Code, Grok, Cowork — shares one memory namespace by
convention. One store per human.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_STORE_NAME = "memory.terse"
DEFAULT_NAMESPACE = "memory"


def default_home_root() -> Path:
    """Return the terse-mcp home root the memory store lives under.

    Matches ``terse_mcp.config.default_home_root``'s rule: honor
    ``$TERSE_HOME`` when set, else ``~/.terse/`` on every OS. Kept as a
    local function so ``terse-memory`` doesn't crash if
    ``terse-mcp`` isn't importable in the current interpreter (the
    wire step deals with that; init/lint/stats never need to spawn
    it).
    """
    raw = os.environ.get("TERSE_HOME")
    if raw:
        return Path(raw).expanduser().resolve()
    return Path.home() / ".terse"


def default_store_path() -> Path:
    """Return ``<home_root>/stores/memory.terse``.

    Matches the conventional path a bare ``terse-mcp`` boot would
    resolve for the ``memory`` namespace when no ``[namespaces]``
    entry maps it elsewhere.
    """
    return default_home_root() / "stores" / DEFAULT_STORE_NAME


@dataclass(frozen=True)
class MemoryPaths:
    """Resolved location(s) for a single memory store."""

    store: Path

    @property
    def parent(self) -> Path:
        return self.store.parent


def _to_abs(p: str | Path) -> Path:
    return Path(p).expanduser().resolve(strict=False)


def resolve_paths(store: str | Path | None = None) -> MemoryPaths:
    """Compute a :class:`MemoryPaths` from the operator-supplied hint.

    ``store`` unset → the conventional ``~/.terse/stores/memory.terse``
    (respecting ``$TERSE_HOME``). Any other value is used verbatim.
    Pure function — never touches disk.
    """
    if store is None:
        return MemoryPaths(store=default_store_path())
    return MemoryPaths(store=_to_abs(store))
