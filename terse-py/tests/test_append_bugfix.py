"""Regression coverage for the pre-public-cut silent-loss bug cluster:
APPEND-through-apply, duplicate-TEXT (TERSE045), and indented bare
depth-marker (TERSE013).

The APPEND regression manifested three ways under the v2.5 tail
refactor: the tail parser accepted ``[APPEND ...]`` but the apply
pipeline never routed it into the container's TEXT. This file locks in
the fix for all three legal APPEND shapes across every entry point
(Python ``parse``, CLI ``apply``, and same-document reopen).

Spec references:
- Main spec §Command Directives — APPEND: single-line, pre-block, and
  post-block forms; appended content joins the standing TEXT with a
  single-newline separator; block content appends verbatim.
- syntax/01-token-catalog.md §13 / errors.py: TERSE045 (duplicate TEXT
  payload), TERSE013 (state without topic name).
"""

from __future__ import annotations

from pathlib import Path

import pytest

import terse_py as terse
from terse_py.api import parse, validate
from terse_py.ast_nodes import (
    MutationDirectiveKind,
    MutationDirectiveNode,
    TextContentNode,
)
from terse_py.cli import main as cli_main


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _codes(diags) -> list[str]:
    return [d.code for d in diags]


def _cli_apply(tmp_path: Path, state_src: str, change_src: str) -> str:
    """Drive the CLI ``apply -i`` entrypoint and return the resulting
    state file contents.

    Routes through ``terse_py.cli.main`` in-process so tests aren't at
    the mercy of platform subprocess quirks (Windows ``DuplicateHandle``
    can flake under pytest). The lock + atomic-write path is exercised
    exactly as it is at the CLI boundary.
    """
    state_path = tmp_path / "state.terse"
    change_path = tmp_path / "change.terse"
    state_path.write_text(state_src, encoding="utf-8")
    change_path.write_text(change_src, encoding="utf-8")
    rc = cli_main([
        "apply", "-i", str(state_path), str(change_path),
    ])
    assert rc == 0, f"cli apply returned {rc}"
    return state_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Bug 1 — APPEND single-line: [APPEND "text"]
# ---------------------------------------------------------------------------


class TestAppendSingleLine:
    """``[APPEND "text"]`` on a container line joins the argument to
    the standing TEXT with a newline separator."""

    def test_python_api_fresh_container(self):
        # No prior TEXT: APPEND on the first declaration seeds TEXT.
        src = '# Running Log [APPEND "second entry."]\n'
        tree = parse(src)
        assert tree.Running_Log.text == "second entry."

    def test_python_api_same_doc_reopen(self):
        # Standing TEXT + reopen with APPEND-in-tail — the exact repro
        # from the brief.
        src = (
            "# Running Log\n"
            '"first entry."\n'
            '# Running Log [APPEND "second entry."]\n'
        )
        tree = parse(src)
        assert tree.Running_Log.text == "first entry.\nsecond entry."

    def test_cli_apply_join(self, tmp_path):
        state_src = '# Running Log\n"first entry."\n'
        change_src = '# Running Log [APPEND "second entry."]\n'
        out = _cli_apply(tmp_path, state_src, change_src)
        tree = parse(out)
        assert tree.Running_Log.text == "first entry.\nsecond entry."

    def test_multi_segment_tail_routes_append(self):
        # ``[WAS Old; APPEND "extra"]`` — both segments survive: the
        # WAS marker still travels on ``container.directives``, while
        # APPEND has been consumed and re-emitted as a synthesized
        # append text child so the payload cannot be lost.
        src = '## NewName [WAS Old; APPEND "more"]\n'
        from terse_py.parser import Parser
        parser = Parser(src)
        doc = parser.parse()
        c = doc.children[0]
        kinds = [d.directive for d in c.directives
                 if isinstance(d, MutationDirectiveNode)]
        assert MutationDirectiveKind.WAS in kinds
        assert MutationDirectiveKind.APPEND not in kinds
        text_children = [
            ch for ch in c.children if isinstance(ch, TextContentNode)
        ]
        assert len(text_children) == 1
        assert text_children[0].content == "more"
        assert text_children[0].is_append is True

    def test_directive_removed_from_ast(self):
        # After routing, APPEND is consumed from ``container.directives``
        # (a synthesized ``TextContentNode(is_append=True)`` carries the
        # payload). Guards against a double-append if from-ast ever
        # gained its own APPEND-directive handler.
        src = '## Notes [APPEND "extra"]'
        from terse_py.parser import Parser
        parser = Parser(src)
        doc = parser.parse()
        c = doc.children[0]
        assert MutationDirectiveKind.APPEND not in [
            d.directive for d in c.directives
            if isinstance(d, MutationDirectiveNode)
        ]
        text_children = [
            ch for ch in c.children if isinstance(ch, TextContentNode)
        ]
        assert len(text_children) == 1
        assert text_children[0].is_append is True

    def test_escape_carrying_content_pre_block_round_trip(self):
        # Block content carries escapes verbatim per spec (only the
        # `\"""` escape is defined). An APPEND-through-block round-trip
        # preserves the payload.
        src = (
            "# Log\n"
            '"base"\n'
            "# Log [APPEND]\n"
            '"""\n'
            'a triple-quoted marker like \\""" survives\n'
            '"""\n'
        )
        tree = parse(src)
        assert tree.Log.text == (
            'base\na triple-quoted marker like """ survives'
        )
        # Round-trip: serialize + reparse yields the same text.
        redone = parse(terse.dumps(tree))
        assert redone.Log.text == tree.Log.text


# ---------------------------------------------------------------------------
# Bug 1 — APPEND pre-block: [APPEND] on header, block follows
# ---------------------------------------------------------------------------


class TestAppendPreBlock:
    """A bare ``[APPEND]`` on the container header marks the next
    triple-quote block (or ``"..."`` sugar) under that container for
    append semantics."""

    def test_python_api_reopen(self):
        src = (
            "# Running Log\n"
            '"first entry."\n'
            "# Running Log [APPEND]\n"
            '"""\n'
            "appending an entry\n"
            "that's multiline?\n"
            '"""\n'
        )
        tree = parse(src)
        assert tree.Running_Log.text == (
            "first entry.\n"
            "appending an entry\n"
            "that's multiline?"
        )

    def test_cli_apply_join(self, tmp_path):
        state_src = '# Running Log\n"first entry."\n'
        change_src = (
            "# Running Log [APPEND]\n"
            '"""\n'
            "appending an entry\n"
            "that's multiline?\n"
            '"""\n'
        )
        out = _cli_apply(tmp_path, state_src, change_src)
        tree = parse(out)
        assert tree.Running_Log.text == (
            "first entry.\n"
            "appending an entry\n"
            "that's multiline?"
        )

    def test_pending_signal_consumed_after_first_text(self):
        # ``[APPEND]`` marks only the NEXT text payload — a subsequent
        # text child without its own append signal falls through to
        # last-wins (and emits TERSE045).
        src = (
            "# Notes\n"
            '"first"\n'
            "# Notes [APPEND]\n"
            '"""\nsecond\n"""\n'
            '"""\nthird\n"""\n'  # No APPEND — replaces.
        )
        tree = parse(src)
        assert tree.Notes.text == "third"
        # And TERSE045 fires for the third payload.
        diags = validate(src)
        assert "TERSE045" in _codes(diags)

    def test_no_prior_text_seeds_the_container(self):
        # Pre-block APPEND against an empty container is a no-op guard:
        # the block seeds TEXT rather than joining ``None`` + block.
        src = (
            "# Notes [APPEND]\n"
            '"""\nseed\n"""\n'
        )
        tree = parse(src)
        assert tree.Notes.text == "seed"

    def test_text_sugar_after_pending_append_is_marked(self):
        # ``[APPEND]`` marks the next TextContent — sugar counts.
        src = (
            "# Log\n"
            '"base"\n'
            "# Log [APPEND]\n"
            '"more"\n'
        )
        tree = parse(src)
        assert tree.Log.text == "base\nmore"


# ---------------------------------------------------------------------------
# Bug 1 — APPEND post-block: """ [APPEND]
# ---------------------------------------------------------------------------


class TestAppendPostBlock:
    """The triple-quote close line may carry a trailing ``[APPEND]`` tail;
    the block joins the standing TEXT with a single-newline separator."""

    def test_python_api_reopen(self):
        src = (
            "# Running Log\n"
            '"first entry."\n'
            "# Running Log\n"
            '"""\n'
            "post-block entry\n"
            "also multiline\n"
            '""" [APPEND]\n'
        )
        tree = parse(src)
        assert tree.Running_Log.text == (
            "first entry.\n"
            "post-block entry\n"
            "also multiline"
        )

    def test_cli_apply_join(self, tmp_path):
        state_src = '# Running Log\n"first entry."\n'
        change_src = (
            "# Running Log\n"
            '"""\n'
            "post-block entry\n"
            "also multiline\n"
            '""" [APPEND]\n'
        )
        out = _cli_apply(tmp_path, state_src, change_src)
        tree = parse(out)
        assert tree.Running_Log.text == (
            "first entry.\n"
            "post-block entry\n"
            "also multiline"
        )

    def test_close_tail_unknown_directive_flags_terse040(self):
        # Anything other than ``[APPEND]`` after the close is TERSE040 —
        # the payload should NOT silently replace when the author wrote
        # a misspelled or unsupported tail.
        src = (
            "# Log\n"
            '"first"\n'
            "# Log\n"
            '"""\nsecond\n""" [NEW]\n'
        )
        diags = validate(src)
        assert "TERSE040" in _codes(diags)

    def test_bracketless_tail_flags_terse040(self):
        # Legacy bare ``""" APPEND`` (no brackets) is not the v2.5 form
        # — the tail must be bracketed. Emits TERSE040 so authors see
        # the misuse.
        src = (
            "# Log\n"
            '"first"\n'
            "# Log\n"
            '"""\nsecond\n""" APPEND\n'
        )
        diags = validate(src)
        assert "TERSE040" in _codes(diags)


# ---------------------------------------------------------------------------
# Bug 1 — Same-document reopen
# ---------------------------------------------------------------------------


class TestSameDocumentReopen:
    """A ``# Same`` container that reopens *within the same file* must
    honor its APPEND directive. Supervisor testing indicated this route
    was broken; lock it in for all three forms."""

    def test_single_line_reopen(self):
        # Two APPENDs across three reopens accumulate in order.
        src = (
            "# Log\n"
            '"base"\n'
            '# Log [APPEND "second"]\n'
            '# Log [APPEND "third"]\n'
        )
        tree = parse(src)
        assert tree.Log.text == "base\nsecond\nthird"

    def test_pre_block_reopen(self):
        src = (
            "# Log\n"
            '"base"\n'
            "# Log [APPEND]\n"
            '"""\nsecond\n"""\n'
            "# Log [APPEND]\n"
            '"""\nthird\n"""\n'
        )
        tree = parse(src)
        assert tree.Log.text == "base\nsecond\nthird"

    def test_post_block_reopen(self):
        src = (
            "# Log\n"
            '"base"\n'
            "# Log\n"
            '"""\nsecond\n""" [APPEND]\n'
            "# Log\n"
            '"""\nthird\n""" [APPEND]\n'
        )
        tree = parse(src)
        assert tree.Log.text == "base\nsecond\nthird"

    def test_mixed_forms_accumulate(self):
        # All three legal shapes interleave under the same container.
        src = (
            "# Log\n"
            '"a"\n'
            '# Log [APPEND "b"]\n'
            "# Log [APPEND]\n"
            '"""\nc\n"""\n'
            "# Log\n"
            '"""\nd\n""" [APPEND]\n'
        )
        tree = parse(src)
        assert tree.Log.text == "a\nb\nc\nd"


# ---------------------------------------------------------------------------
# Bug 2 — TERSE045 duplicate TEXT payload
# ---------------------------------------------------------------------------


class TestDuplicateTextPayload:
    """Non-append double-TEXT resolves last-wins and emits TERSE045
    (warning); an ``[APPEND]`` tail on the later payload silences the
    warning and joins both — the pointer-text hint in the diagnostic."""

    def test_quoted_line_then_block_emits_terse045(self):
        src = (
            "# C\n"
            "## Notes\n"
            '"one quoted line"\n'
            '"""\nblock\n"""\n'
        )
        diags = validate(src)
        codes = _codes(diags)
        assert "TERSE045" in codes
        # Warning severity — non-blocking, mirrors TERSE014.
        terse045 = next(d for d in diags if d.code == "TERSE045")
        assert terse045.severity == "warning"
        # Last-wins is preserved.
        tree = parse(src)
        assert tree.C.Notes.text == "block"

    def test_two_blocks_emits_terse045(self):
        src = (
            "# C\n"
            "## Notes\n"
            '"""\nblock1\n"""\n'
            '"""\nblock2\n"""\n'
        )
        diags = validate(src)
        assert "TERSE045" in _codes(diags)
        tree = parse(src)
        assert tree.C.Notes.text == "block2"

    def test_append_on_later_payload_silences_warning(self):
        src = (
            "# C\n"
            "## Notes\n"
            '"one quoted line"\n'
            "## Notes [APPEND]\n"
            '"""\nblock content\n"""\n'
        )
        diags = validate(src)
        assert "TERSE045" not in _codes(diags)
        tree = parse(src)
        assert tree.C.Notes.text == "one quoted line\nblock content"

    def test_single_text_payload_no_warning(self):
        # Guard: a container with one text payload never fires TERSE045.
        src = '# C\n"just one"\n'
        diags = validate(src)
        assert "TERSE045" not in _codes(diags)

    def test_terse045_registered_in_errors_module(self):
        # The registry constant exists (spec §13 mirror).
        from terse_py import errors
        assert errors.TERSE045 == "TERSE045"


# ---------------------------------------------------------------------------
# Bug 3 — TERSE013 for indented bare depth marker
# ---------------------------------------------------------------------------


class TestIndentedBareDepthMarker:
    """A bare ``#``/``##``/``###`` on a line with no topic name — whether
    it starts at column 1 or after leading whitespace — must fire
    TERSE013 rather than silently vanishing between object lines."""

    def test_indented_bare_hash_fires_terse013(self):
        src = "# alpha\nfoo\n #\nbar\n"
        diags = validate(src)
        assert "TERSE013" in _codes(diags)

    def test_indented_bare_double_hash_fires_terse013(self):
        src = "# alpha\nfoo\n  ##\nbar\n"
        diags = validate(src)
        assert "TERSE013" in _codes(diags)

    def test_indented_bare_triple_hash_fires_terse013(self):
        src = "# alpha\n## beta\nfoo\n   ###\nbar\n"
        diags = validate(src)
        assert "TERSE013" in _codes(diags)

    def test_unindented_bare_hash_still_fires_terse013(self):
        # Locking in that the unindented case also fires (it was
        # silently swallowed too — the brief's "correctly fires" was a
        # misremembering; we fix both cases in one pass).
        src = "# alpha\nfoo\n#\nbar\n"
        diags = validate(src)
        assert "TERSE013" in _codes(diags)

    def test_hash_with_name_is_ok(self):
        # Regression guard: normal headers still parse cleanly.
        src = "# alpha\nfoo\n # bare\nbar\n"
        # Depth-1 ``# bare`` at BOL (leading whitespace lstripped) is a
        # legal container header.
        diags = validate(src)
        assert "TERSE013" not in _codes(diags)

    def test_indented_bare_line_is_dropped_loudly(self):
        # ``foo`` and ``bar`` still parse as siblings of the outer
        # container — the bare-hash line drops, but the surrounding
        # state does not disappear.
        src = "# alpha\nfoo\n #\nbar\n"
        tree = parse(src)
        names = [child.display_name for child in tree.alpha.objects]
        assert "foo" in names and "bar" in names
