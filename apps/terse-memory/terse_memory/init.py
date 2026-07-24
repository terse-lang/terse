"""Materialize a fresh memory store on disk — FILL upsert semantics.

``ensure_memory`` treats the seven scaffold roots as *guaranteed
present*. It never touches an existing root's contents, but it does
append any missing scaffold root verbatim from ``data/scaffold.terse``.
That covers three common install shapes with one path:

- **No store yet** — everything is missing; the whole scaffold is
  written.
- **0-byte or whitespace-only store** (the `terse-mcp init --namespace
  memory` bootstrap creates one) — same as no store, but the file
  itself is preserved (rewritten with the scaffold body).
- **Partial scaffold** (a store with some roots, missing others) —
  self-heals; the missing roots are appended.
- **Fully seeded / populated store** — no-op. Every operator byte on
  disk survives.

A store the parser cannot ingest surfaces a ``terse_py.TerseError`` —
the caller turns that into exit 2. The store on disk is NEVER
overwritten in the error path (we parse first, write second).

Text is spliced, not round-tripped through parse + dump. That is
deliberate — canonicalizing the file would change formatting on
untouched roots, which the operator would (rightly) read as damage.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import terse_py

from .config import MemoryPaths
from .seed import _split_scaffold_by_root, scaffold_root_names


@dataclass(frozen=True)
class InitResult:
    """Outcome of :func:`ensure_memory`.

    ``created`` is True when the store did not exist or was empty
    before this call (a 0-byte store the operator materialized via
    ``terse-mcp init --namespace memory`` counts as ``created`` on
    the first ``ensure_memory`` that seeds it). ``added_roots`` is
    the display-name list of scaffold roots this call appended; it's
    empty on a no-op.
    """

    paths: MemoryPaths
    created: bool
    added_roots: list[str] = field(default_factory=list)


def ensure_memory(paths: MemoryPaths) -> InitResult:
    """Ensure the memory store on disk carries every scaffold root.

    Missing roots (including all seven, on a first-run 0-byte store)
    are appended verbatim from the packaged scaffold. Existing roots
    and every byte outside a missing-root append are untouched.

    Parse-then-write discipline: the existing store parses (empty text
    → empty tree), and the assembled result parses too, before the
    atomic rename commits. A store that fails to parse raises
    :class:`terse_py.TerseError` and the on-disk file is never
    touched.
    """
    paths.store.parent.mkdir(parents=True, exist_ok=True)

    existed = paths.store.exists()
    existing_text = (
        paths.store.read_text(encoding="utf-8") if existed else ""
    )

    # Parse first — a broken existing store must fail loud and leave
    # disk state untouched.
    existing_tree = terse_py.parse(existing_text)
    existing_root_names = {r.display_name for r in existing_tree.roots}

    sections = _split_scaffold_by_root()
    missing = [
        name for name in scaffold_root_names()
        if name not in existing_root_names
    ]

    empty_before = not existing_text.strip()
    created = (not existed) or empty_before

    if not missing:
        return InitResult(paths=paths, created=False, added_roots=[])

    # Assemble the new text. Existing content stays verbatim; missing
    # sections are appended in scaffold order, separated by a blank
    # line so the header of each new root lands cleanly at column 0.
    prefix = "" if empty_before else existing_text.rstrip("\n") + "\n\n"
    body = "\n".join(sections[name].rstrip("\n") for name in missing)
    new_text = prefix + body
    if not new_text.endswith("\n"):
        new_text += "\n"

    # Guard the write: if the assembled text doesn't parse, terse_py
    # raises and we never touch disk.
    terse_py.parse(new_text)

    tmp = paths.store.with_name(f"{paths.store.name}.{os.getpid()}.tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, paths.store)

    return InitResult(paths=paths, created=created, added_roots=missing)
