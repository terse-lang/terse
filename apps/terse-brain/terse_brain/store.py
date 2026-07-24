"""Thin adapter over ``terse-py`` for the two brain operations that
touch disk:

* :func:`read_tree` — load and parse the store file.
* :func:`apply_declaration` — the ``cmd_apply`` pattern (state + decl →
  parse → dump), executed atomically via ``terse_py.dump``.

No private ``terse_py`` symbols are used — the whole point of terse-brain
is to prove the public surface is sufficient for a real agent workflow.
"""

from __future__ import annotations

from pathlib import Path

import terse_py

from .config import BrainPaths


def read_text(paths: BrainPaths) -> str:
    """Return the raw file text of the store (UTF-8, BOM tolerated)."""
    return paths.store.read_text(encoding="utf-8-sig")


def read_tree(paths: BrainPaths) -> terse_py.StateTree:
    """Load and parse the store file into a :class:`StateTree`.

    Raises ``FileNotFoundError`` if the brain hasn't been initialized;
    ``terse_py.TerseError`` on a fatal parse error.
    """
    return terse_py.load(paths.store)


def apply_declaration(paths: BrainPaths, declaration: str) -> terse_py.StateTree:
    """Concatenate ``declaration`` onto the current store text, reparse,
    and atomically write the result back.

    Mirrors ``terse-py``'s ``cmd_apply`` pattern so the semantics of a
    brain mutation match the semantics of a mutation applied via
    ``terse-mcp``'s ``terse_command`` — an agent that goes through MCP
    and an operator that goes through this function land at the same
    canonical form.

    Returns the fresh :class:`StateTree`.
    """
    state_src = read_text(paths) if paths.store.exists() else ""
    combined = state_src.rstrip() + "\n" + declaration
    if not combined.strip():
        combined = declaration  # first-write / empty seed edge case
    tree = terse_py.parse(combined)
    terse_py.dump(tree, paths.store)
    return tree


def dry_run(paths: BrainPaths, declaration: str) -> tuple[terse_py.StateTree, str]:
    """Compute what :func:`apply_declaration` would produce without writing.

    Returns the fresh tree and its canonical serialization — useful for
    ``register-source --dry-run`` and for tests that want to assert an
    output without the disk hop.
    """
    state_src = read_text(paths) if paths.store.exists() else ""
    combined = state_src.rstrip() + "\n" + declaration
    if not combined.strip():
        combined = declaration
    tree = terse_py.parse(combined)
    return tree, terse_py.dumps(tree)


def store_size(paths: BrainPaths) -> int:
    """Return the store file's size in bytes (0 if it doesn't exist)."""
    try:
        return paths.store.stat().st_size
    except FileNotFoundError:
        return 0
