"""terse-brain — the 1:1 Karpathy llm-wiki brain on TERSE.

Public surface:

    init_brain(store_path, raw_dir)   -> BrainPaths
    register_source(paths, file, ...) -> RegistrationResult
    lint(paths)                       -> LintReport
    stats(paths)                      -> Stats

CLI entry point: ``terse-brain`` (see ``terse_brain.cli``).
"""

from __future__ import annotations

from .config import BrainPaths, resolve_paths
from .diagram import BrainGraph, build_graph, render_html, write_diagram
from .ingest import RegistrationResult, register_source
from .lint import Finding, LintReport, lint
from .seed import SCHEMA_VERSION, seed_document
from .stats import Stats, gather_stats
from .wire import DEFAULT_NAMESPACE, WireReport, doctor, wire_brain

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "BrainGraph",
    "BrainPaths",
    "DEFAULT_NAMESPACE",
    "Finding",
    "LintReport",
    "RegistrationResult",
    "SCHEMA_VERSION",
    "Stats",
    "WireReport",
    "build_graph",
    "doctor",
    "gather_stats",
    "init_brain",
    "lint",
    "register_source",
    "render_html",
    "resolve_paths",
    "seed_document",
    "wire_brain",
    "write_diagram",
]


def init_brain(
    store_path: str | None = None,
    raw_dir: str | None = None,
) -> BrainPaths:
    """Materialize a fresh brain: store file + raw directory.

    FILL semantics: an existing brain is never clobbered. Missing pieces
    are added. Returns the resolved :class:`BrainPaths`.
    """
    # Deferred import to avoid a circular reference through cli.py.
    from .init import ensure_brain

    paths = resolve_paths(store_path, raw_dir)
    ensure_brain(paths)
    return paths
