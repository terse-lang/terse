"""Regression: a pure query submitted as a *command* must not mutate state.

Core principle (Lou, 2026-07):

    A ``?`` command returns all state. Sending that state back exactly is a
    redeclaration and changes nothing -- "a lot of fury but changes no state."
    By extension, submitting the ``?`` introducer itself as a command means
    "the entire state, redeclared", which must *also* be a no-op.

Findings pinned here:

* ``test_reapplying_full_state_is_content_noop`` -- the principle at the level
  of STATE CONTENT. Passes today: feeding the exact ``?`` output back in
  leaves the serialized state byte-identical.

* ``test_reapplying_full_state_is_clean_noop`` -- the principle at the level
  of DIAGNOSTICS. Same-display bare objects (e.g. ``health(...)``) redeclare
  cleanly by MERGING (spec 05 §2a Resolution), exactly like containers, so a
  literal state round-trip is both content-identical and clean (rc=0, zero
  diagnostics).

* ``test_bare_question_command_is_noop`` /
  ``test_path_question_command_is_noop`` (xfail) -- the bug Lou flagged.
  ``apply`` concatenates the change onto the state text and reparses
  (``cli._apply_read_modify_write``). A top-level ``?`` line in the change is
  lexically absorbed as an *in-place query* under the LAST pre-existing
  container; in-place expansion then clones the matched subtree (for bare
  ``?``: every root) and nests it there -- so ``?`` as a command appends a
  copy of the whole state instead of being a no-op.

When a bug is fixed, delete its ``xfail`` marker: ``strict=True`` fails the
suite on the unexpected pass, which is the reminder to do so.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

import terse_py as terse
from terse_py.cli import main

# Mirrors tests/test_cli.py::SAMPLE_STATE so this file is self-contained:
# two top-level containers, the second (Places) ending the document. Both
# containers hold bare objects (health, beautiful).
SAMPLE_STATE = """# Characters
## Alice(level: 5; archetype: "fighter")
health(hp: 25; max hp: 80; wounded)
## Bob(level: 3)
health(hp: 18)

# Places
## Resort
beautiful
"""


@pytest.fixture
def state_file(tmp_path: Path) -> Path:
    p = tmp_path / "state.terse"
    p.write_text(SAMPLE_STATE, encoding="utf-8")
    return p


def _apply_stdin(state_file: Path, change_text: str) -> int:
    """Run ``apply -i <state> -`` with ``change_text`` on stdin.

    This is exactly the path terse-mcp's ``terse_command`` tool drives.
    """
    old_stdin = sys.stdin
    sys.stdin = io.StringIO(change_text)
    try:
        return main(["--format=plain", "apply", "-i", str(state_file), "-"])
    finally:
        sys.stdin = old_stdin


def _canonical(text: str) -> str:
    """Normalize through parse+dumps so comparisons are about state content,
    not incidental whitespace."""
    return terse.dumps(terse.parse(text)).strip()


# ---------------------------------------------------------------------------
# Part 1 -- the core principle
# ---------------------------------------------------------------------------

def test_reapplying_full_state_is_content_noop(state_file: Path):
    """Feeding the exact ``?`` output back in as a command leaves the state
    content unchanged. This is Lou's core principle at the content level."""
    before = _canonical(state_file.read_text(encoding="utf-8"))

    # The literal text a ``?`` query returns: the whole serialized state.
    full_state = terse.dumps(terse.parse(SAMPLE_STATE))

    _apply_stdin(state_file, full_state)

    assert _canonical(state_file.read_text(encoding="utf-8")) == before


def test_reapplying_full_state_is_clean_noop(state_file: Path):
    """A literal state round-trip should also be diagnostically clean
    (rc=0, no errors), not just content-preserving."""
    rc = _apply_stdin(state_file, terse.dumps(terse.parse(SAMPLE_STATE)))
    assert rc == 0


# ---------------------------------------------------------------------------
# Part 2 -- the bug: the query *introducer* as a command must be a no-op
# ---------------------------------------------------------------------------

def test_bare_question_command_is_noop(state_file: Path):
    before = _canonical(state_file.read_text(encoding="utf-8"))

    _apply_stdin(state_file, "?")

    assert _canonical(state_file.read_text(encoding="utf-8")) == before


def test_path_question_command_is_noop(state_file: Path):
    before = _canonical(state_file.read_text(encoding="utf-8"))

    _apply_stdin(state_file, "? Characters")

    assert _canonical(state_file.read_text(encoding="utf-8")) == before


# ---------------------------------------------------------------------------
# Guard -- the legitimate in-place query must keep working (it is a real
# mutation, NOT a no-op). This is the behavior the fix must not regress.
# ---------------------------------------------------------------------------

def test_in_place_query_under_declared_container_still_mutates(state_file: Path):
    """``# Mirror`` + ``? Characters`` places a copy of Characters under the
    change-declared Mirror container. This is lexically identical to the bug
    case except that the enclosing container is declared by the change, not by
    the prior state -- so the fix must keep it working."""
    rc = _apply_stdin(state_file, "# Mirror\n? Characters")

    assert rc == 0
    result = state_file.read_text(encoding="utf-8")
    assert "Mirror" in result
    tree = terse.parse(result)
    # Mirror received a nested copy of Characters (with Alice under it).
    assert terse.query(tree, "Mirror.Characters.Alice")


# ---------------------------------------------------------------------------
# Run-through semantics (Lou's ruling): "?" in command mode is a legitimate
# command -- expand the state, issue the command. It must NOT be a shortcut
# that silently drops the line. The observable proof: "?" as a command
# behaves EXACTLY like pasting the "?" output back in -- same resulting
# content AND the same diagnostics (same rc). A drop-based fix passes the
# content checks but returns rc=0 where a real resend returns rc=1, so this
# test distinguishes run-through (b) from shortcut (a).
# ---------------------------------------------------------------------------

def test_bare_question_command_runs_through_like_a_resend(tmp_path: Path):
    st_q = tmp_path / "via_question.terse"
    st_q.write_text(SAMPLE_STATE, encoding="utf-8")
    st_resend = tmp_path / "via_resend.terse"
    st_resend.write_text(SAMPLE_STATE, encoding="utf-8")

    rc_q = _apply_stdin(st_q, "?")
    rc_resend = _apply_stdin(st_resend, terse.dumps(terse.parse(SAMPLE_STATE)))

    before = _canonical(SAMPLE_STATE)
    # Both are no-ops on content.
    assert _canonical(st_q.read_text(encoding="utf-8")) == before
    assert _canonical(st_resend.read_text(encoding="utf-8")) == before
    # Run-through, not shortcut: "?" reports exactly what a resend reports.
    assert rc_q == rc_resend


# ---------------------------------------------------------------------------
# Same-display object redeclaration must MERGE silently (spec 05 sec 2a
# Resolution), exactly like containers -- not raise TERSE014. Re-sending an
# object-heavy state as a command must therefore be a clean no-op: same
# content, rc=0, and ZERO diagnostics (no warnings, no errors).
# ---------------------------------------------------------------------------

OBJECT_HEAVY_STATE = '''# _Test
## Brackets(min_TI; max_TI; rate; prior_tax)
### Single(deduction 16100)
b1(0; 11925; 0.10)
b2(11926; 48475; 0.12; 1192.50)
# TERSE OSS
## Releases
v2_5(shipped: 2026-07-02; directive tails; ordering is state)
v2_6(shipped: 2026-07-08; adds CONTAINS; adds HAS predicate; ISO dates; mixed-mode guard TERSE042; unquoted strings normative)
## Status
test suites(terse-py: 1299; terse-mcp: 93)
git(pending: "commit split"; v2.5 landing still staged in sub-repos)
# Smoke
## Node(flag)
# Characters
## Kell(testing attribute; healthy)
'''


def test_resending_object_heavy_state_is_clean(tmp_path: Path, capsys):
    """Re-sending a state full of bare objects (b1, v2_5, 'test suites', git)
    as a command is a clean no-op: identical content, rc=0, and NO diagnostics.
    Same-display object redeclaration merges (spec sec 2a Resolution); the
    spurious TERSE014 'duplicate object' must not fire."""
    sf = tmp_path / "state.terse"
    sf.write_text(OBJECT_HEAVY_STATE, encoding="utf-8")
    before = _canonical(OBJECT_HEAVY_STATE)

    rc = _apply_stdin(sf, OBJECT_HEAVY_STATE)
    captured = capsys.readouterr()

    assert _canonical(sf.read_text(encoding="utf-8")) == before
    assert rc == 0, f"expected clean rc=0, got {rc}; stderr:\n{captured.err}"
    assert captured.err.strip() == "", f"expected no diagnostics, got:\n{captured.err}"
