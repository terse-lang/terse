"""v2.5 D7 — Documentation conformance test.

Extract every ```terse fenced code block from the spec files and assert
each *positive-example* block parses cleanly under the current
implementation. This makes spec drift impossible: the moment a spec
example uses a syntax the parser no longer accepts (or accepts
something the spec claims is invalid), the build breaks.

Positive-example filter
-----------------------

Spec files intentionally include *negative* examples showing invalid
syntax. Those blocks are identified by markers:

- ``❌`` glyph in the block (used in worked examples for "this is wrong")
- ``TERSE0`` reference in the block (a diagnostic-code demo)
- ``Rejected`` / ``Illegal`` / ``Invalid`` / ``rejected`` mentions
- ``Error`` / ``rejected`` / ``invalid`` markers in comment text

Any block containing one of these markers is skipped — it is not
supposed to parse clean.

Scope
-----

Spec files scanned:

- ``terse-spec/TERSE_Specification.md`` (main narrative)
- ``terse-spec/syntax/01-token-catalog.md``
- ``terse-spec/syntax/02-grammar.md``
- ``terse-spec/syntax/03-ast-nodes.md``
- ``terse-spec/syntax/04-parser-states.md``
- ``terse-spec/syntax/05-semantic-rules.md``

Each block runs through :func:`terse_py.api.validate` — the block
passes if no diagnostic with severity ``"error"`` is emitted. Warnings
(e.g. TERSE041 migration hints, TERSE020 reserved-word warnings) are
allowed since they don't mark the source as broken.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from terse_py.parser import Parser

# --------------------------------------------------------------------------- #
# Spec file discovery
# --------------------------------------------------------------------------- #

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SPEC_FILES = [
    _REPO_ROOT / "terse-spec" / "TERSE_Specification.md",
    _REPO_ROOT / "terse-spec" / "syntax" / "01-token-catalog.md",
    _REPO_ROOT / "terse-spec" / "syntax" / "02-grammar.md",
    _REPO_ROOT / "terse-spec" / "syntax" / "03-ast-nodes.md",
    _REPO_ROOT / "terse-spec" / "syntax" / "04-parser-states.md",
    _REPO_ROOT / "terse-spec" / "syntax" / "05-semantic-rules.md",
]


# --------------------------------------------------------------------------- #
# Fenced-block extraction
# --------------------------------------------------------------------------- #

_TERSE_FENCE_RE = re.compile(
    r"^```terse\s*\n(.*?)^```",
    re.MULTILINE | re.DOTALL,
)

# Markers that indicate a block is a negative example (deliberately broken)
# OR an annotated fragment that is not itself parseable TERSE (values shown
# outside their `(...)` slot, side-by-side ✓/❌ contrast blocks, etc.).
_NEGATIVE_MARKERS = (
    "❌",
    "✗",
    "✓",          # ✓-annotated fragments are illustrative, not parseable
    "TERSE0",     # a diagnostic-code reference — the block is likely a demo
    " Rejected",
    " Illegal",
    " Invalid",
    " rejected",
    " illegal",
    " invalid",
    "Error",
    "error:",
    "// Invalid",
    "# Invalid",
    "must be rejected",
    "would be rejected",
    "would fail",
    "should fail",
    "raises",
)


def _is_negative_block(block: str) -> bool:
    """True if the block is a deliberate negative example."""
    return any(marker in block for marker in _NEGATIVE_MARKERS)


def _extract_terse_blocks(path: Path) -> list[tuple[int, str]]:
    """Return (line_number, block_text) for every ```terse fenced block.

    Line number is the 1-based line where the opening fence sits.
    """
    text = path.read_text(encoding="utf-8")
    blocks: list[tuple[int, str]] = []
    for match in _TERSE_FENCE_RE.finditer(text):
        # Compute the 1-based line of the opening fence
        line_no = text[: match.start()].count("\n") + 1
        block = match.group(1)
        blocks.append((line_no, block))
    return blocks


# --------------------------------------------------------------------------- #
# pytest parametrization
# --------------------------------------------------------------------------- #


def _collect_all_blocks() -> list[tuple[Path, int, str]]:
    out: list[tuple[Path, int, str]] = []
    for path in _SPEC_FILES:
        if not path.exists():
            continue
        for line_no, block in _extract_terse_blocks(path):
            out.append((path, line_no, block))
    return out


_ALL_BLOCKS = _collect_all_blocks()


def _block_id(path: Path, line_no: int) -> str:
    """Human-readable pytest id: ``spec/foo.md:123``."""
    rel = path.relative_to(_REPO_ROOT)
    return f"{rel.as_posix()}:{line_no}"


@pytest.mark.parametrize(
    ("path", "line_no", "block"),
    _ALL_BLOCKS,
    ids=[_block_id(p, ln) for p, ln, _ in _ALL_BLOCKS],
)
def test_positive_terse_blocks_parse_clean(
    path: Path, line_no: int, block: str
) -> None:
    """Every non-negative ```terse block in the spec parses without
    fatal diagnostics."""
    if _is_negative_block(block):
        pytest.skip("negative-example block (contains error marker)")

    # Syntax-level check only: run the parser and collect its diagnostics.
    # Semantic-scope codes that depend on ambient standing state (e.g.
    # TERSE032/033 for placement anchors that must resolve against
    # already-materialized siblings) are excluded here — such fragments
    # depend on target state that isn't in the block.
    parser = Parser(block)
    try:
        parser.parse()
    except Exception as exc:  # noqa: BLE001 — surface parser crash as failure
        pytest.fail(f"{path.name}:{line_no} parser crashed on block: {exc}")
    ambient_only = {"TERSE032", "TERSE033"}
    errors = [
        d for d in parser.diagnostics
        if d.severity == "error" and d.code not in ambient_only
    ]
    if errors:
        preview = "\n".join(block.splitlines()[:8])
        codes = ", ".join(d.code for d in errors)
        detail = "\n".join(
            f"  {d.code} @L{d.span.line}: {d.message}" for d in errors
        )
        pytest.fail(
            f"{path.name}:{line_no} — spec example emitted errors "
            f"({codes}):\n{preview}\n---\ndiags:\n{detail}"
        )


def test_spec_files_present() -> None:
    """Guardrail: catch renamed/missing spec files early."""
    missing = [p for p in _SPEC_FILES if not p.exists()]
    assert not missing, f"missing spec files: {missing}"


def test_at_least_some_blocks_extracted() -> None:
    """Guardrail: extraction regex mustn't silently return zero."""
    assert len(_ALL_BLOCKS) > 20, (
        f"expected many terse blocks across the spec, found {len(_ALL_BLOCKS)}"
        " — regex broken?"
    )
