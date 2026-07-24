"""The seed document that ``terse-memory init`` writes into a fresh store.

The seven root containers of SPEC §3 live in ``data/scaffold.terse``
so the definitive spelling is auditable in a regular text editor and
diffable byte-for-byte between versions. The Python side is a thin
loader — the seed is FILL-only, so ``ensure_memory`` never overwrites
an existing memory store.
"""

from __future__ import annotations

import importlib.resources as _resources
from functools import lru_cache


SCAFFOLD_VERSION = "0.1"


@lru_cache(maxsize=1)
def scaffold_text() -> str:
    """Return the packaged ``scaffold.terse`` text.

    Cached because the file is small and read on every ``init`` and
    every ``test_scaffold`` run.
    """
    return (
        _resources.files("terse_memory.data") / "scaffold.terse"
    ).read_text(encoding="utf-8")


def seed_document() -> str:
    """Alias for :func:`scaffold_text` — semantic name for callers."""
    return scaffold_text()


def scaffold_root_names() -> list[str]:
    """Return the seven scaffold root display names in file order.

    Order matters for FILL-append: missing roots are added at the end
    of the store in the same order the scaffold declares them, so a
    fresh seed lands identical to a hand-authored scaffold write.
    """
    return list(_split_scaffold_by_root().keys())


def split_sections_by_root(text: str) -> dict[str, str]:
    """Split a TERSE document into ``{root_name: verbatim_text}``.

    Line-based splitter with a triple-quote state machine so a ``# ``
    line inside a container TEXT body is not mistaken for a new root.
    Each returned block includes the leading root header line and
    every following line up to (but not including) the next root
    header, with a trailing newline preserved so blocks concatenate
    cleanly.

    The block text is what FILL-append writes onto disk verbatim —
    NEVER re-canonicalized through parse+dump — so operator bytes
    survive an ``init`` (or a targeted ops refresh) untouched.
    """
    sections: dict[str, str] = {}
    current_name: str | None = None
    current_lines: list[str] = []
    in_triple = False
    for line in text.splitlines(keepends=True):
        # Toggle before the split-decision so a line that IS the
        # triple-quote is treated as inside-block content, not a
        # potential root header.
        toggles_triple = line.strip() == '"""'
        if not in_triple and not toggles_triple and (
            line.startswith("# ") and not line.startswith("# .")
        ):
            if current_name is not None:
                sections[current_name] = "".join(current_lines)
            header = line[2:].rstrip("\n").rstrip()
            paren_at = header.find("(")
            name = header[:paren_at].strip() if paren_at >= 0 else header
            current_name = name
            current_lines = [line]
        else:
            if current_name is not None:
                current_lines.append(line)
        if toggles_triple:
            in_triple = not in_triple
    if current_name is not None:
        sections[current_name] = "".join(current_lines)
    return sections


@lru_cache(maxsize=1)
def _split_scaffold_by_root() -> dict[str, str]:
    """Cached scaffold-source view of :func:`split_sections_by_root`."""
    return split_sections_by_root(scaffold_text())


def scaffold_section(name: str) -> str:
    """Return the verbatim scaffold block for one root name."""
    return _split_scaffold_by_root()[name]
