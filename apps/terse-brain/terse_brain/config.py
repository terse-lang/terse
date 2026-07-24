"""Path resolution for a terse-brain instance.

A brain is just two things on disk:

* A ``brain.terse`` store file — the queryable state.
* A ``raw/`` directory — the immutable provenance layer (copies of every
  source the brain has been told about, addressable by hash).

The store path and raw dir can be overridden independently; by default
the raw dir sits alongside the store as ``<store-parent>/raw/``. Both
resolvers accept a ``str``, a :class:`~pathlib.Path`, or ``None`` (in
which case the CWD default kicks in). Every function here is
side-effect-free — creation lives in ``init.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


DEFAULT_STORE_NAME = "brain.terse"
DEFAULT_RAW_SUBDIR = "raw"


@dataclass(frozen=True)
class BrainPaths:
    """Resolved locations for a single brain instance.

    Both paths are absolute and lexically normalized (``resolve(strict=False)``)
    so a downstream caller can compare paths without worrying about
    trailing slashes or relative segments. Neither field guarantees the
    file / dir exists on disk — see :func:`terse_brain.init.ensure_brain`.
    """

    store: Path
    raw_dir: Path

    @property
    def parent(self) -> Path:
        """Directory containing the store file."""
        return self.store.parent


def _to_abs(p: str | Path) -> Path:
    return Path(p).expanduser().resolve(strict=False)


def resolve_paths(
    store: str | Path | None = None,
    raw_dir: str | Path | None = None,
) -> BrainPaths:
    """Compute a :class:`BrainPaths` from the two operator-supplied hints.

    Rules:

    * ``store`` unset → ``<cwd>/brain.terse``.
    * ``store`` set → use verbatim (absolute-ized).
    * ``raw_dir`` unset → sibling ``raw/`` of the store.
    * ``raw_dir`` set → use verbatim.

    The result is deterministic given the same inputs and the same CWD.
    Pure function — never touches disk.
    """
    if store is None:
        store_path = _to_abs(Path.cwd() / DEFAULT_STORE_NAME)
    else:
        store_path = _to_abs(store)

    if raw_dir is None:
        raw_path = store_path.parent / DEFAULT_RAW_SUBDIR
    else:
        raw_path = _to_abs(raw_dir)

    return BrainPaths(store=store_path, raw_dir=raw_path)
