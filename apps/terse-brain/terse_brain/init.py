"""Materialize a fresh brain on disk (FILL semantics).

``ensure_brain`` never clobbers an existing store. When the store file
is missing it is created from ``seed.seed_document()``; when it exists
the seed is skipped entirely. The raw directory is created idempotently.

The intentional consequence: an operator can run ``terse-brain init``
against an already-populated brain and get an ``ensured`` verdict rather
than a scary "your data is gone" moment. Additions to the packaged
Schema are NOT merged in automatically — the state IS the schema, so
silently rewriting Schema would rewrite state.
"""

from __future__ import annotations

from dataclasses import dataclass

import terse_py

from .config import BrainPaths
from .seed import seed_document


@dataclass(frozen=True)
class InitResult:
    """Outcome of :func:`ensure_brain`.

    ``created`` is True on first-write; False when the store already
    existed. ``raw_dir_created`` is True when the raw subdirectory was
    newly created. Both flags are useful for the CLI's operator-facing
    print-out and for tests that assert idempotency.
    """

    paths: BrainPaths
    created: bool
    raw_dir_created: bool


def ensure_brain(paths: BrainPaths) -> InitResult:
    """Create the store file and raw dir if absent.

    Idempotent: repeat calls are a no-op after the first success. The
    store file is parsed once via ``terse_py.parse`` before landing on
    disk so a corrupt seed never ships. The seed is written through
    ``terse_py.dump`` (atomic rename) so a crash mid-init leaves either
    no store or a valid one.
    """
    raw_created = False
    if not paths.raw_dir.exists():
        paths.raw_dir.mkdir(parents=True, exist_ok=True)
        raw_created = True

    if paths.store.exists():
        return InitResult(paths=paths, created=False, raw_dir_created=raw_created)

    paths.store.parent.mkdir(parents=True, exist_ok=True)
    seed_text = seed_document()
    # Parse-then-dump — proves the seed is well-formed TERSE before the
    # atomic write commits it, and gives us canonical formatting on
    # disk from turn one.
    tree = terse_py.parse(seed_text)
    terse_py.dump(tree, paths.store)
    return InitResult(paths=paths, created=True, raw_dir_created=raw_created)
