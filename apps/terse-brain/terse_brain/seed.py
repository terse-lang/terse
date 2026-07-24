"""The seed document that ``terse-brain init`` writes into a fresh store.

Kept text-first (a TERSE string) so the schema itself is auditable in a
regular text editor and can be diffed byte-for-byte between versions.
The schema container is loaded from packaged data
(``terse_brain/data/schema.terse``) so the definitive spelling lives in
one file; the scaffolding (empty Raw / Wiki / Log branches) is appended
here at emit time.

The seed is FILL-only: ``ensure_brain`` never overwrites an existing
brain. If new node kinds appear in a future ``schema.terse``, an operator
can merge them in by hand — this is intentional: the state IS the
schema, so silently rewriting Schema would rewrite state.
"""

from __future__ import annotations

import importlib.resources as _resources
from functools import lru_cache


SCHEMA_VERSION = "0.1"

_SCAFFOLD = """\
# Raw
"Immutable provenance layer. Managed by `terse-brain register-source`."

# Wiki
"The LLM-owned layer. Agent writes here."
## Entities
## Concepts
## Claims
## Synthesis

# Log
"Append-only journal. New entries land with [LAST]."
"""


@lru_cache(maxsize=1)
def _schema_text() -> str:
    """Return the packaged ``schema.terse`` text.

    Cached because the file is small and read on every ``init`` /
    ``lint`` invocation that touches the seed.
    """
    return (
        _resources.files("terse_brain.data") / "schema.terse"
    ).read_text(encoding="utf-8")


def seed_document() -> str:
    """Return the full TERSE seed as a single string.

    Order is Schema first, then Raw / Wiki / Log — mirrors the canonical
    body order of the store when it lands on disk.
    """
    return _schema_text().rstrip() + "\n\n" + _SCAFFOLD
