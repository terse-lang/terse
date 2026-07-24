"""terse-memory — durable agent memory as a TERSE store.

Namespace: ``memory``. One store per human per machine, conventionally
``~/.terse/stores/memory.terse`` (relocatable via
``terse-memory --store PATH``). Every host that speaks MCP and reads
TERSE is already a memory client.

The package exposes:

* :func:`terse_memory.init.ensure_memory` — FILL-semantics seeding.
* :func:`terse_memory.wire.wire_memory` — map namespace + install
  primer stanza via ``terse-mcp``.
* :func:`terse_memory.wire.doctor` — non-mutating health check.
* :func:`terse_memory.lint.lint` — MEM-A/B/F/G deterministic checks.
* :func:`terse_memory.stats.gather_stats` — count report.

The CLI (:mod:`terse_memory.cli`) is the operator surface: ``init``,
``wire``, ``doctor``, ``lint``, ``stats``.
"""

from __future__ import annotations

from .config import MemoryPaths, resolve_paths

__all__ = ["MemoryPaths", "resolve_paths"]
