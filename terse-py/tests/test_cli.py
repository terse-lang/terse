"""Tests for the terse-py CLI.

Two output formats:
    text     Unix-style: stdout = result, stderr = errors, exit code = status
    tagged   XML envelope: <OUTPUT>...</OUTPUT><ERRORS>...</ERRORS> on stdout

The tagged format wraps pure TERSE inside <OUTPUT> and TERSE-formatted
diagnostic objects inside <ERRORS>. Both envelopes are always emitted.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest

from terse_py.cli import main


SAMPLE_STATE = """\
# Characters
## Alice(level: 5; archetype: "fighter")
health(hp: 25; max hp: 80; wounded)
## Bob(level: 3)
health(hp: 18)

# Places
## Resort
beautiful
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def extract_envelope(output: str, tag: str) -> str:
    """Pull the content between <TAG> and </TAG>."""
    match = re.search(rf"<{tag}>\n?(.*?)\n?</{tag}>", output, re.DOTALL)
    return match.group(1) if match else ""


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def state_file(tmp_path: Path) -> Path:
    p = tmp_path / "state.terse"
    p.write_text(SAMPLE_STATE, encoding="utf-8")
    return p


@pytest.fixture
def broken_file(tmp_path: Path) -> Path:
    """Triggers a TERSE021 'empty handle' error during validate().

    Uses ``$$$`` as an attribute identifier: every ``$`` is stripped
    by the handleization step, leaving the empty handle and emitting
    TERSE021. This is a recoverable error (parse still produces a
    tree), so the parse subcommand still emits the state envelope --
    which the CLI tests below rely on.

    Same-display duplicate objects (the prior fixture used ``sword``
    twice) are now a silent merge per spec 05 §2a Resolution and no
    longer produce a diagnostic, so we can't use them here.
    """
    p = tmp_path / "broken.terse"
    p.write_text(
        "# Characters\n"
        "## Alice\n"
        "foo($$$: 5)\n",
        encoding="utf-8",
    )
    return p


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------

class TestValidate:
    def test_valid_file_text(self, state_file: Path, capsys: pytest.CaptureFixture):
        rc = main(["validate", str(state_file)])
        assert rc == 0
        # text mode: confirmation goes to stderr
        assert "ok" in capsys.readouterr().err

    def test_valid_file_tagged(self, state_file: Path, capsys: pytest.CaptureFixture):
        rc = main(["--format=tagged", "validate", str(state_file)])
        assert rc == 0
        out = capsys.readouterr().out
        # All three envelopes always present, in fixed order
        assert "<SYSTEM MESSAGES>" in out and "</SYSTEM MESSAGES>" in out
        assert "<OUTPUT>" in out and "</OUTPUT>" in out
        assert "<ERRORS>" in out and "</ERRORS>" in out
        sys_pos = out.index("<SYSTEM MESSAGES>")
        out_pos = out.index("<OUTPUT>")
        err_pos = out.index("<ERRORS>")
        assert sys_pos < out_pos < err_pos
        # SYSTEM and ERRORS empty for a clean validate
        assert extract_envelope(out, "SYSTEM MESSAGES").strip() == ""
        assert extract_envelope(out, "ERRORS").strip() == ""

    def test_missing_file(self, capsys: pytest.CaptureFixture):
        rc = main(["validate", "/nonexistent/path.terse"])
        assert rc == 2
        # Text-mode system error: short ``error: <exc>`` line on stderr.
        # OSError stringifies as Python's standard message (e.g.
        # "[Errno 2] No such file or directory: ..."); we just check the
        # error: prefix and that some indication of file absence is there.
        err = capsys.readouterr().err.lower()
        assert "error:" in err
        assert "no such file" in err or "not found" in err

    def test_broken_file_text_writes_to_stderr(
        self, broken_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["validate", str(broken_file)])
        assert rc == 1
        captured = capsys.readouterr()
        # Errors on stderr (Unix style), nothing important on stdout
        assert "TERSE021" in captured.err
        assert "empty" in captured.err.lower()

    def test_broken_file_tagged_emits_diagnostics(
        self, broken_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["--format=tagged", "validate", str(broken_file)])
        assert rc == 1
        out = capsys.readouterr().out
        errors_block = extract_envelope(out, "ERRORS")
        assert "TERSE021" in errors_block
        # Bare flag-form: severity is `error`, not `severity: error`
        # Diagnostic envelope shape: `# _Errors` root + `## NNN(...)` per diagnostic.
        # Attribute order is not part of the contract — match by presence.
        assert "# _Errors" in errors_block
        assert re.search(r"## \d{3}\(", errors_block)
        assert re.search(r"\berror\b", errors_block)
        # Output envelope should be empty for validate
        output_block = extract_envelope(out, "OUTPUT")
        assert output_block.strip() == ""


# ---------------------------------------------------------------------------
# parse
# ---------------------------------------------------------------------------

class TestParse:
    def test_parse_text_emits_canonical_terse(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["parse", str(state_file)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "# Characters" in out
        assert "Alice" in out
        assert "Bob" in out

    def test_parse_tagged_wraps_state_in_output(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["--format=tagged", "parse", str(state_file)])
        assert rc == 0
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        # OUTPUT contains pure TERSE — pipeable into other TERSE tools
        assert "# Characters" in output_block
        assert "Alice" in output_block
        # ERRORS is empty when parse succeeded cleanly
        errors_block = extract_envelope(out, "ERRORS")
        assert errors_block.strip() == ""

    def test_parse_broken_file_returns_state_and_errors(
        self, broken_file: Path, capsys: pytest.CaptureFixture
    ):
        """Parser is recoverable — both envelopes populated."""
        rc = main(["--format=tagged", "parse", str(broken_file)])
        assert rc == 1
        out = capsys.readouterr().out
        # State is still emitted (best effort)
        output_block = extract_envelope(out, "OUTPUT")
        assert "Alice" in output_block
        # Errors are surfaced
        errors_block = extract_envelope(out, "ERRORS")
        assert "TERSE021" in errors_block
        # Diagnostic envelope shape: `# _Errors` root + `## NNN(...)` per diagnostic.
        # Attribute order is not part of the contract — match by presence.
        assert "# _Errors" in errors_block
        assert re.search(r"## \d{3}\(", errors_block)
        assert re.search(r"\berror\b", errors_block)


# ---------------------------------------------------------------------------
# fmt
# ---------------------------------------------------------------------------

class TestFmt:
    def test_fmt_text_outputs_clean_terse(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["fmt", str(state_file)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "# Characters" in out
        assert "Alice" in out

    def test_fmt_in_place(self, state_file: Path):
        rc = main(["fmt", "-i", str(state_file)])
        assert rc == 0
        assert "Alice" in state_file.read_text()

    def test_fmt_tagged(self, state_file: Path, capsys: pytest.CaptureFixture):
        rc = main(["--format=tagged", "fmt", str(state_file)])
        assert rc == 0
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        assert "Alice" in output_block

    def test_fmt_in_place_uses_atomic_write(
        self, state_file: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """``fmt -i`` must go through os.replace, not a direct truncate-write."""
        import os as _os
        from terse_py import _atomic as _atomic_mod

        replace_calls: list[tuple[str, str]] = []
        real_replace = _os.replace

        def spy_replace(src, dst):
            replace_calls.append((str(src), str(dst)))
            return real_replace(src, dst)

        monkeypatch.setattr(_atomic_mod.os, "replace", spy_replace)

        rc = main(["fmt", "-i", str(state_file)])
        assert rc == 0
        assert replace_calls, "expected os.replace to be called for atomic write"
        assert replace_calls[-1][1] == str(state_file)
        assert Path(replace_calls[-1][0]).parent == state_file.parent


# ---------------------------------------------------------------------------
# query — the mixed-results case is the headline test
# ---------------------------------------------------------------------------

class TestQuery:
    """Query output contract per v2.1 spec/syntax/05-semantic-rules.md §7:
    no shaping (no synthetic wrapper, no per-query labels), always
    unioned across multi-query input, ancestors preserved.
    """

    def test_query_single_match_text(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(state_file), "? Characters.Alice"])
        assert rc == 0
        out = capsys.readouterr().out
        # Ancestors preserved: Characters header is emitted above Alice.
        assert "# Characters" in out
        assert "## Alice" in out
        # No shaping: no synthetic wrapper or per-query label.
        assert "_QueryResults" not in out
        assert "Query_" not in out

    def test_query_single_match_tagged(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["--format=tagged", "query", str(state_file), "? Characters.Alice"])
        assert rc == 0
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        # Raw matched TERSE — re-parseable, no synthetic wrapper.
        assert "# Characters" in output_block
        assert "## Alice" in output_block
        assert "_QueryResults" not in output_block
        assert "Query_" not in output_block
        # ERRORS empty for a clean valid query
        errors_block = extract_envelope(out, "ERRORS")
        assert errors_block.strip() == ""

    def test_query_no_match_is_not_an_error(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        """Empty result set is a valid answer; OUTPUT is empty, no error."""
        rc = main(["--format=tagged", "query", str(state_file), "? Nonexistent.Path"])
        assert rc == 0  # zero matches != error
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        assert output_block.strip() == ""
        errors_block = extract_envelope(out, "ERRORS")
        assert errors_block.strip() == ""

    def test_query_multiple_from_file_unioned(
        self, state_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture
    ):
        """Multi-query: a single deduplicated, hierarchically-sorted union.

        Per v2.1 *Query Output Contract* (spec §7.2): no per-query labels;
        overlapping matches are deduplicated by path; ancestors preserved
        for every match.
        """
        queries = tmp_path / "queries.terse"
        queries.write_text(
            "? Characters.Alice\n"
            "? Characters.Bob\n"
            "? Nonexistent.Path\n",
            encoding="utf-8",
        )
        rc = main([
            "--format=tagged", "query", str(state_file),
            "--queries-file", str(queries),
        ])
        assert rc == 0
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        # Unioned: Alice and Bob both present under a single `# Characters`.
        assert output_block.count("# Characters") == 1
        assert "## Alice" in output_block
        assert "## Bob" in output_block
        # No shaping: no per-query labels or synthetic wrapper.
        assert "Query_" not in output_block
        assert "_QueryResults" not in output_block
        assert "expression:" not in output_block

    def test_query_bare_question_returns_entire_state(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        """Bare '?' = AllState (entire state, no depth limit) per
        StateModeler.Query.cs:409–415. Required-change #1 from the
        Phase 1 brief.
        """
        rc = main(["--format=tagged", "query", str(state_file), "?"])
        assert rc == 0
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        # Whole state is in the output: both root containers and their
        # descendants.
        assert "# Characters" in output_block
        assert "## Alice" in output_block
        assert "## Bob" in output_block
        assert "# Places" in output_block
        assert "## Resort" in output_block
        # And '? *' (path-segment wildcard at root) is identical:
        rc2 = main(["--format=tagged", "query", str(state_file), "? *"])
        assert rc2 == 0
        out2 = capsys.readouterr().out
        assert extract_envelope(out2, "OUTPUT") == output_block

    def test_query_no_expression_errors(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(state_file)])
        assert rc == 2


class TestQueryFilterDirectiveEmission:
    """CLI-level coverage for the round-2 query-emission contract.

    The library returns a closure of every node that should appear in
    output for filter-directive queries (DepthSpec / CONTAINERS); the
    CLI serializer must respect that closure instead of re-walking the
    live tree. Round-1 had no CLI-level coverage for these — the bug
    landed because every CLI test asserted only on direct-match
    properties, never on what was emitted under a depth-bounded match.
    """

    @pytest.fixture
    def depth_state(self, tmp_path: Path) -> Path:
        p = tmp_path / "depth.terse"
        p.write_text(
            "# A\n"
            "## B\n"
            "### C\n"
            "#### D\n"
            "# E\n"
            "## F\n",
            encoding="utf-8",
        )
        return p

    @pytest.fixture
    def containers_state(self, tmp_path: Path) -> Path:
        p = tmp_path / "containers.terse"
        p.write_text(
            "# World\n"
            "## Region\n"
            "## Other\n"
            "city\n"
            "mountain\n",
            encoding="utf-8",
        )
        return p

    def test_path_depth_one_does_not_leak_deeper_nodes(
        self, depth_state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(depth_state), "? A.B [DEPTH 1]"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "# A" in out
        assert "## B" in out
        assert "### C" in out
        assert "D" not in out

    def test_root_depth_emits_roots_only(
        self, depth_state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(depth_state), "? [DEPTH 1]"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "# A" in out
        assert "# E" in out
        assert "## B" not in out
        assert "## F" not in out
        assert "### C" not in out
        assert "#### D" not in out

    def test_root_depth_two_emits_two_levels(
        self, depth_state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(depth_state), "? [DEPTH 2]"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "# A" in out
        assert "## B" in out
        assert "# E" in out
        assert "## F" in out
        assert "### C" not in out
        assert "#### D" not in out

    def test_containers_drops_object_children_of_match(
        self, containers_state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(containers_state), "? World.* [CONTAINERS]"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "# World" in out
        assert "## Region" in out
        assert "## Other" in out
        assert "city" not in out
        assert "mountain" not in out

    def test_unfiltered_path_query_keeps_full_subtree(
        self, depth_state: Path, capsys: pytest.CaptureFixture
    ):
        """Decision A: `?Path` MUST keep its subtree (no filter directive)."""
        rc = main(["query", str(depth_state), "? A"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "# A" in out
        assert "## B" in out
        assert "### C" in out
        assert "#### D" in out


class TestQueryWhitespaceRequired:
    """Round-2 Fix #1: the CLI rejects `?` followed by a non-whitespace
    byte as TERSE_QUERY_ERR. Bare `?` and `? <body>` still work."""

    @pytest.fixture
    def state(self, tmp_path: Path) -> Path:
        p = tmp_path / "state.terse"
        p.write_text(SAMPLE_STATE, encoding="utf-8")
        return p

    def test_question_hash_errors(
        self, state: Path, capsys: pytest.CaptureFixture
    ):
        """v2.5: whitespace-after-``?`` is still enforced. ``?#`` fails
        on that guard (TERSE_QUERY_ERR); the ``#`` byte itself would
        also fail as TERSE037 (legacy depth marker) if it reached that
        stage — the whitespace guard just fires first."""
        rc = main(["query", str(state), "?#"])
        assert rc == 1
        err = capsys.readouterr().err
        assert "TERSE_QUERY_ERR" in err

    def test_question_star_errors(
        self, state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(state), "?*"])
        assert rc == 1
        err = capsys.readouterr().err
        assert "TERSE_QUERY_ERR" in err

    def test_question_name_errors(
        self, state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(state), "?Foo"])
        assert rc == 1
        err = capsys.readouterr().err
        assert "TERSE_QUERY_ERR" in err

    def test_question_space_hash_ok(
        self, state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(state), "? [DEPTH 1]"])
        assert rc == 0

    def test_bare_question_ok(
        self, state: Path, capsys: pytest.CaptureFixture
    ):
        rc = main(["query", str(state), "?"])
        assert rc == 0

    def test_question_tab_ok(
        self, state: Path, capsys: pytest.CaptureFixture
    ):
        """v2.5: bare ``?\\t`` (whitespace after `?`) is legal; the
        legacy ``#`` byte would fire TERSE037 now, so exercise the
        whitespace rule with the ``[DEPTH n]`` tail form instead."""
        rc = main(["query", str(state), "?\t[DEPTH 1]"])
        assert rc == 0


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------

class TestApply:
    def test_apply_simple_mutation_text(
        self, state_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture
    ):
        change = tmp_path / "change.terse"
        change.write_text(
            "# Characters\n"
            "## Alice(level: 6)\n",
            encoding="utf-8",
        )
        rc = main(["apply", str(state_file), str(change)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Alice" in out
        assert "6" in out

    def test_apply_tagged(
        self, state_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture
    ):
        change = tmp_path / "change.terse"
        change.write_text(
            "# Characters\n"
            "## Alice(level: 6)\n",
            encoding="utf-8",
        )
        rc = main(["--format=tagged", "apply", str(state_file), str(change)])
        assert rc == 0
        out = capsys.readouterr().out
        from re import search, DOTALL
        m = search(r"<OUTPUT>\n?(.*?)\n?</OUTPUT>", out, DOTALL)
        assert m is not None
        assert "Alice" in m.group(1)

    def test_apply_in_place(self, state_file: Path, tmp_path: Path):
        change = tmp_path / "change.terse"
        change.write_text(
            "# Characters\n"
            "## Alice(level: 7)\n",
            encoding="utf-8",
        )
        rc = main(["apply", "-i", str(state_file), str(change)])
        assert rc == 0
        assert "7" in state_file.read_text()

    def test_apply_in_place_uses_atomic_write(
        self, state_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """``apply -i`` must go through os.replace, not a direct truncate-write."""
        import os as _os
        from terse_py import _atomic as _atomic_mod

        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 11)\n", encoding="utf-8")

        replace_calls: list[tuple[str, str]] = []
        real_replace = _os.replace

        def spy_replace(src, dst):
            replace_calls.append((str(src), str(dst)))
            return real_replace(src, dst)

        monkeypatch.setattr(_atomic_mod.os, "replace", spy_replace)

        rc = main(["apply", "-i", str(state_file), str(change)])
        assert rc == 0
        assert replace_calls, "expected os.replace to be called for atomic write"
        # The destination of the replace must be the state file we asked to mutate
        assert replace_calls[-1][1] == str(state_file)
        # And the source must be a temp file in the same directory
        assert Path(replace_calls[-1][0]).parent == state_file.parent

    def test_apply_in_place_failure_leaves_original_intact(
        self, state_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """If the rename fails, the original state file content is unchanged."""
        from terse_py import _atomic as _atomic_mod

        original = state_file.read_text(encoding="utf-8")
        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 99)\n", encoding="utf-8")

        def boom(src, dst):
            raise OSError("simulated rename failure")

        monkeypatch.setattr(_atomic_mod.os, "replace", boom)

        # main() catches unhandled exceptions and returns 2
        rc = main(["apply", "-i", str(state_file), str(change)])
        assert rc == 2

        # Original bytes survive untouched
        assert state_file.read_text(encoding="utf-8") == original

    def test_apply_in_place_temp_file_cleaned_on_failure(
        self, state_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A failed atomic write must not leak ``.terse-tmp-*`` files."""
        from terse_py import _atomic as _atomic_mod

        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 99)\n", encoding="utf-8")

        def boom(src, dst):
            raise OSError("simulated rename failure")

        monkeypatch.setattr(_atomic_mod.os, "replace", boom)

        rc = main(["apply", "-i", str(state_file), str(change)])
        assert rc == 2

        leftovers = list(state_file.parent.glob(".terse-tmp-*"))
        assert leftovers == [], f"temp files leaked: {leftovers}"


# ---------------------------------------------------------------------------
# locking
# ---------------------------------------------------------------------------

class TestApplyLock:
    def test_lock_sidecar_path(
        self, state_file: Path, tmp_path: Path
    ):
        """Lock file lives next to the state file with .lock suffix."""
        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 6)\n", encoding="utf-8")
        rc = main(["apply", "-i", str(state_file), str(change)])
        assert rc == 0
        # Sidecar is created on first lock acquisition; not deleted on release
        # (file persists, only the OS-level lock is released).
        expected = Path(str(state_file) + ".lock")
        assert expected.exists()

    def test_lock_timeout_emits_terse_sys_001_in_system_envelope(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
    ):
        """Lock timeout routes to SYSTEM MESSAGES, not ERRORS, in bare-flag form."""
        from terse_py import _lock as _lock_mod

        def always_busy(self):
            return False

        monkeypatch.setattr(_lock_mod.FileLock, "_try_acquire", always_busy)

        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 6)\n", encoding="utf-8")
        rc = main([
            "--format=tagged", "apply", "-i",
            "--lock-timeout=0", str(state_file), str(change),
        ])
        # rc=2 across formats per Phase 2 brief: system-level error class.
        assert rc == 2
        out = capsys.readouterr().out
        system_block = extract_envelope(out, "SYSTEM MESSAGES")
        assert "TERSE_SYS_001" in system_block
        assert "# _SystemMessages" in system_block
        # Bare flag-form, 3-digit index. Attribute order is not part of the contract.
        assert re.search(r"## \d{3}\(", system_block)
        assert re.search(r"\berror\b", system_block)
        # ERRORS envelope is empty — disembodied conditions don't go there
        errors_block = extract_envelope(out, "ERRORS")
        assert errors_block.strip() == ""
        # State file is NOT mutated when the lock fails
        assert "level: 5" in state_file.read_text(encoding="utf-8")

    def test_lock_timeout_text_mode(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
    ):
        """Text mode: stderr gets ``error: <exc>``; rc=2 (system-level error)."""
        from terse_py import _lock as _lock_mod
        monkeypatch.setattr(_lock_mod.FileLock, "_try_acquire",
                            lambda self: False)
        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 6)\n", encoding="utf-8")
        rc = main([
            "apply", "-i", "--lock-timeout=0",
            str(state_file), str(change),
        ])
        assert rc == 2
        captured = capsys.readouterr()
        # TERSE_SYS_001 is logged to the host log (not stderr) by design.
        # Stderr only carries a short error: <exc> line for human readers.
        assert "error:" in captured.err
        assert "lock" in captured.err.lower() or "acquire" in captured.err.lower()

    def test_no_lock_taken_for_non_in_place(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
    ):
        """Non-in-place apply must not touch the lock — read-only path."""
        from terse_py import _lock as _lock_mod

        enter_calls: list[str] = []
        real_enter = _lock_mod.FileLock.__enter__

        def spy_enter(self):
            enter_calls.append(str(self.path))
            return real_enter(self)

        monkeypatch.setattr(_lock_mod.FileLock, "__enter__", spy_enter)

        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 6)\n", encoding="utf-8")
        rc = main(["apply", str(state_file), str(change)])
        assert rc == 0
        assert enter_calls == [], f"unexpected lock acquisition: {enter_calls}"

    def test_concurrent_writers_serialized(
        self, state_file: Path, tmp_path: Path,
    ):
        """Two threads racing apply -i must produce a deterministic final state.

        Both writes succeed (timeout high enough) and the final state file
        contains the value from whichever ran second — never a half-written
        file or a lost rename.
        """
        import threading

        change_a = tmp_path / "a.terse"
        change_a.write_text("# Characters\n## Alice(level: 100)\n", encoding="utf-8")
        change_b = tmp_path / "b.terse"
        change_b.write_text("# Characters\n## Alice(level: 200)\n", encoding="utf-8")

        results: list[int] = []

        def runner(change: Path):
            results.append(main([
                "apply", "-i", "--lock-timeout=10",
                str(state_file), str(change),
            ]))

        t1 = threading.Thread(target=runner, args=(change_a,))
        t2 = threading.Thread(target=runner, args=(change_b,))
        t1.start(); t2.start()
        t1.join(); t2.join()
        assert results == [0, 0]
        final = state_file.read_text(encoding="utf-8")
        # The final write wins; its level value must be intact
        assert ("level: 100" in final) or ("level: 200" in final)
        # And no torn write — both values cannot coexist
        assert not ("level: 100" in final and "level: 200" in final)

    def test_concurrent_subprocess_writers_no_lost_updates(
        self, state_file: Path, tmp_path: Path,
    ):
        """Spawn two real subprocesses racing apply -i.

        Each subprocess gets its own Python interpreter, exercising the
        lock at the OS level (not inside the same process). Final state
        must contain exactly one of the two writes — never a half-merged
        intermediate, never the original 'level: 5'.
        """
        import subprocess
        import sys as _sys

        change_a = tmp_path / "a.terse"
        change_a.write_text("# Characters\n## Alice(level: 1100)\n", encoding="utf-8")
        change_b = tmp_path / "b.terse"
        change_b.write_text("# Characters\n## Alice(level: 2200)\n", encoding="utf-8")

        cmd_base = [_sys.executable, "-m", "terse_py.cli",
                    "--format=tagged", "apply", "-i",
                    "--lock-timeout=15", str(state_file)]
        # Send subprocess stdout/stderr to DEVNULL so they don't bleed
        # into pytest output and don't risk pipe-buffer deadlock.
        # Hermeticity: force the children to import THIS repo's
        # terse_py, not whatever is installed in site-packages (a
        # stale editable install would silently test the wrong code).
        import os as _os
        import time as _time
        pkg_root = str(Path(__file__).resolve().parents[1])
        env = dict(_os.environ)
        env["PYTHONPATH"] = pkg_root + (
            _os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        # stdin must ALSO be redirected: pytest captures/closes the
        # real stdin, so letting the child inherit it makes Popen call
        # GetStdHandle on a dead slot -> intermittent WinError 6/50.
        kwargs = {"stdin": subprocess.DEVNULL,
                  "stdout": subprocess.DEVNULL,
                  "stderr": subprocess.DEVNULL, "env": env}

        def _spawn(cmd):
            # Windows can transiently refuse CreateProcess with
            # WinError 50 ("request is not supported") under AV /
            # handle pressure when interpreters spawn back-to-back.
            # Machine noise, not the behavior under test - retry.
            for attempt in range(3):
                try:
                    return subprocess.Popen(cmd, **kwargs)
                except OSError:
                    if attempt == 2:
                        raise
                    _time.sleep(0.2)

        proc_a = _spawn(cmd_base + [str(change_a)])
        proc_b = _spawn(cmd_base + [str(change_b)])
        rc_a = proc_a.wait(timeout=30)
        rc_b = proc_b.wait(timeout=30)
        assert rc_a == 0 and rc_b == 0, (rc_a, rc_b)

        final = state_file.read_text(encoding="utf-8")
        # Exactly one of the two writes persisted
        seen = ("level: 1100" in final, "level: 2200" in final)
        assert sum(seen) == 1, f"expected exactly one survivor, saw {seen}"
        # And the original was not preserved
        assert "level: 5" not in final

    def test_lock_actually_held_blocks_apply(
        self, state_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture,
    ):
        """A genuinely-held FileLock blocks a competing apply -i.

        Acquires the lock from the test (different fd, same process), then
        runs apply -i with a short timeout. The competing acquire must
        time out and emit TERSE_SYS_001; state file is left untouched.
        """
        from terse_py._lock import FileLock

        lock_path = Path(str(state_file) + ".lock")
        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 999)\n", encoding="utf-8")

        held = FileLock(lock_path, timeout=10.0)
        held.__enter__()
        try:
            rc = main([
                "--format=tagged", "apply", "-i", "--lock-timeout=0.1",
                str(state_file), str(change),
            ])
        finally:
            held.__exit__(None, None, None)

        # rc=2 across formats per Phase 2 brief: system-level error class.
        assert rc == 2
        out = capsys.readouterr().out
        system_block = extract_envelope(out, "SYSTEM MESSAGES")
        assert "TERSE_SYS_001" in system_block
        # Original state preserved — competing write did not land
        assert "level: 999" not in state_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# host-side logging
# ---------------------------------------------------------------------------

class TestLogging:
    def test_log_file_flag_writes_invocation(
        self, state_file: Path, tmp_path: Path,
        capsys: pytest.CaptureFixture,
    ):
        log_path = tmp_path / "terse.log"
        rc = main(["--log-file", str(log_path), "validate", str(state_file)])
        assert rc == 0
        assert log_path.exists()
        contents = log_path.read_text(encoding="utf-8")
        assert "invoke cmd=validate" in contents
        assert "exit cmd=validate rc=0" in contents

    def test_log_env_var_used_when_flag_absent(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
    ):
        log_path = tmp_path / "from_env.log"
        monkeypatch.setenv("TERSE_LOG_FILE", str(log_path))
        rc = main(["validate", str(state_file)])
        assert rc == 0
        assert log_path.exists()
        assert "invoke" in log_path.read_text(encoding="utf-8")

    def test_log_flag_overrides_env(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ):
        env_path = tmp_path / "env.log"
        flag_path = tmp_path / "flag.log"
        monkeypatch.setenv("TERSE_LOG_FILE", str(env_path))
        rc = main(["--log-file", str(flag_path), "validate", str(state_file)])
        assert rc == 0
        assert flag_path.exists()
        assert not env_path.exists()

    def test_lock_timeout_is_logged(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
    ):
        from terse_py import _lock as _lock_mod
        monkeypatch.setattr(_lock_mod.FileLock, "_try_acquire",
                            lambda self: False)
        log_path = tmp_path / "lock.log"
        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 6)\n", encoding="utf-8")
        rc = main([
            "--log-file", str(log_path),
            "apply", "-i", "--lock-timeout=0",
            str(state_file), str(change),
        ])
        # Plain/text mode rc=2 per Phase 2 brief: system-level error class.
        assert rc == 2
        contents = log_path.read_text(encoding="utf-8")
        # Sanitizer logs full detail with context + traceback; the
        # LockTimeout exception text is part of that record.
        assert "system error" in contents
        assert "LockTimeout" in contents or "could not acquire lock" in contents

    def test_tagged_mode_never_writes_to_stderr(
        self, state_file: Path, tmp_path: Path,
        capsys: pytest.CaptureFixture,
    ):
        """Disembodiment: tagged mode produces zero stderr output across cmds."""
        # Successful validate
        rc = main(["--format=tagged", "validate", str(state_file)])
        assert rc == 0
        assert capsys.readouterr().err == ""

        # Failing validate (broken file). ``foo($$$: 5)`` normalizes the
        # attribute identifier to empty and raises TERSE021 -- a
        # recoverable error. (Same-display duplicates like ``x\nx`` are
        # now a silent merge, so they no longer trigger validate rc=1.)
        broken = tmp_path / "bad.terse"
        broken.write_text("# C\n## A\nfoo($$$: 5)\n", encoding="utf-8")
        rc = main(["--format=tagged", "validate", str(broken)])
        assert rc == 1
        assert capsys.readouterr().err == ""

        # Missing file (system error → TERSE_SYS_001 in SYSTEM, no stderr)
        rc = main(["--format=tagged", "validate", str(tmp_path / "nope.terse")])
        assert rc == 1
        assert capsys.readouterr().err == ""

        # cmd_query with an all-comment queries file (no actual queries) —
        # must be silent on stderr with the full envelope shape.
        comments_only = tmp_path / "comments.queries"
        comments_only.write_text("// only a comment\n", encoding="utf-8")
        rc = main([
            "--format=tagged", "query",
            str(state_file), "--queries-file", str(comments_only),
        ])
        assert rc == 2
        captured = capsys.readouterr()
        assert captured.err == ""
        assert "<SYSTEM MESSAGES>" in captured.out
        assert "<OUTPUT>" in captured.out
        assert "<ERRORS>" in captured.out

    def test_log_setup_failure_does_not_crash(
        self, state_file: Path, tmp_path: Path,
        capsys: pytest.CaptureFixture,
    ):
        """An unwritable log path must not break the command."""
        # Pass a path whose parent is a regular file — mkdir(exist_ok=True)
        # will raise NotADirectoryError, exercising the OSError fallback.
        sentinel = tmp_path / "blocker"
        sentinel.write_text("not a dir", encoding="utf-8")
        bad_log = sentinel / "child.log"
        rc = main(["--log-file", str(bad_log), "validate", str(state_file)])
        assert rc == 0


# ---------------------------------------------------------------------------
# stdin support — apply and query both accept "-" to read from stdin
# ---------------------------------------------------------------------------

class TestStdin:
    def test_apply_from_stdin(
        self,
        state_file: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        monkeypatch.setattr(
            "sys.stdin",
            io.StringIO("# Characters\n## Alice(level: 8)\n"),
        )
        rc = main(["apply", str(state_file), "-"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Alice" in out
        assert "8" in out

    def test_apply_stdin_tagged(
        self,
        state_file: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        monkeypatch.setattr(
            "sys.stdin",
            io.StringIO("# Characters\n## Alice(level: 9)\n"),
        )
        rc = main(["--format=tagged", "apply", str(state_file), "-"])
        assert rc == 0
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        assert "Alice" in output_block
        assert "9" in output_block

    def test_apply_stdin_unicode(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """Non-ASCII string values must round-trip via stdin (utf-8)."""
        empty_state = tmp_path / "state.terse"
        empty_state.write_text("", encoding="utf-8")
        monkeypatch.setattr(
            "sys.stdin",
            io.StringIO('# Places\n## Cafe(name: "Café"; owner: "主人")\n'),
        )
        rc = main(["apply", str(empty_state), "-"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Café" in out
        assert "主人" in out

    def test_query_from_stdin(
        self,
        state_file: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        monkeypatch.setattr("sys.stdin", io.StringIO("? Characters.Alice\n"))
        rc = main(["query", str(state_file), "--queries-file", "-"])
        assert rc == 0
        out = capsys.readouterr().out
        # Raw matched TERSE: no per-query labels, ancestors preserved.
        assert "# Characters" in out
        assert "## Alice" in out

    def test_query_stdin_tagged(
        self,
        state_file: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        monkeypatch.setattr(
            "sys.stdin",
            io.StringIO("? Characters.Alice\n? Characters.Bob\n"),
        )
        rc = main([
            "--format=tagged",
            "query",
            str(state_file),
            "--queries-file",
            "-",
        ])
        assert rc == 0
        out = capsys.readouterr().out
        output_block = extract_envelope(out, "OUTPUT")
        # v2.1 union semantics: single deduplicated result set under one
        # `# Characters` header; no per-query labels.
        assert output_block.count("# Characters") == 1
        assert "## Alice" in output_block
        assert "## Bob" in output_block
        assert "Query_" not in output_block

    def test_apply_stdin_strips_leading_bom(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """A leading UTF-8 BOM on piped stdin must not poison the first
        line. PowerShell prepends a BOM to byte streams when the source
        encoder is UTF-8-with-BOM; without stripping, the BOM lands at
        column 0 of the first container header and triggers TERSE028 on
        what should have been a clean ``# Container`` declaration. Fix:
        ``_read_stdin_utf8`` decodes via the ``utf-8-sig`` codec on the
        bytes path and explicitly strips ``\\ufeff`` on the StringIO
        fallback path.
        """
        empty_state = tmp_path / "state.terse"
        empty_state.write_text("", encoding="utf-8")
        # Leading BOM (\ufeff) — exercises the StringIO fallback strip.
        monkeypatch.setattr(
            "sys.stdin",
            io.StringIO("\ufeff# Characters\n## Alice(level: 8)\n"),
        )
        rc = main(["apply", str(empty_state), "-"])
        assert rc == 0, (
            "BOM-prefixed stdin must not produce a parse error; "
            f"got exit code {rc}. stderr={capsys.readouterr().err!r}"
        )
        out = capsys.readouterr().out
        assert "Characters" in out
        assert "Alice" in out
        # The BOM byte itself must not survive into the persisted state.
        assert "\ufeff" not in empty_state.read_text(encoding="utf-8")

    def test_apply_stdin_strips_multiple_leading_boms(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """PowerShell on Windows can emit TWO leading UTF-8 BOMs when
        ``$OutputEncoding`` is UTF8Encoding-with-preamble and a here-string
        is piped to a native exe. ``utf-8-sig`` strips only the first;
        the second decodes to ``\\ufeff`` and would otherwise land at
        column 0 of the first content line and trigger TERSE028. The fix
        ``lstrip``s any leading run of ``\\ufeff`` so the wild Windows
        scenario behaves identically to a single-BOM input.
        """
        empty_state = tmp_path / "state.terse"
        empty_state.write_text("", encoding="utf-8")
        # Two leading BOMs — built via repetition so the source file
        # itself stays free of literal BOM bytes.
        payload = "\ufeff" * 2 + "# Characters\n## Alice(level: 9)\n"
        monkeypatch.setattr("sys.stdin", io.StringIO(payload))
        rc = main(["apply", str(empty_state), "-"])
        assert rc == 0, (
            "Multi-BOM stdin must not produce a parse error; "
            f"got exit code {rc}. stderr={capsys.readouterr().err!r}"
        )
        out = capsys.readouterr().out
        assert "Characters" in out
        assert "Alice" in out
        assert "\ufeff" not in empty_state.read_text(encoding="utf-8")

    def test_apply_stdin_bytes_path_strips_double_bom(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """The bytes path (``sys.stdin.buffer``) must also tolerate the
        PowerShell double-BOM scenario. ``utf-8-sig`` consumes the first
        BOM; the post-decode ``lstrip`` removes the survivor. Mocks
        ``sys.stdin`` with an object that exposes a ``buffer`` attribute
        so ``_read_stdin_utf8`` takes the production code path, not the
        StringIO fallback.
        """
        empty_state = tmp_path / "state.terse"
        empty_state.write_text("", encoding="utf-8")

        class _BytesStdin:
            def __init__(self, payload: bytes) -> None:
                self.buffer = io.BytesIO(payload)

        # Hex of a PowerShell double-BOM payload per the friction-report
        # repro: EF BB BF EF BB BF 23 20 ... ('# Characters...').
        payload = (
            b"\xef\xbb\xbf\xef\xbb\xbf"
            b"# Characters\n## Alice(level: 11)\n"
        )
        monkeypatch.setattr("sys.stdin", _BytesStdin(payload))
        rc = main(["apply", str(empty_state), "-"])
        assert rc == 0, (
            "Double-BOM bytes-path stdin must not produce a parse error; "
            f"got exit code {rc}. stderr={capsys.readouterr().err!r}"
        )
        out = capsys.readouterr().out
        assert "Characters" in out
        assert "Alice" in out
        assert "\ufeff" not in empty_state.read_text(encoding="utf-8")

    def test_tagged_envelope_on_stdout_when_error(
        self,
        state_file: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """Bad mutation must still produce the tagged envelope on stdout (not stderr)."""
        # ``foo($$$: 5)`` triggers TERSE021 (empty handle) at validate.
        # Prior version used ``sword\nsword`` (duplicate object), which is
        # now a silent merge per spec 05 §2a Resolution.
        monkeypatch.setattr(
            "sys.stdin",
            io.StringIO("# Characters\n## Alice\nfoo($$$: 5)\n"),
        )
        rc = main(["--format=tagged", "apply", str(state_file), "-"])
        assert rc == 1
        captured = capsys.readouterr()
        assert "<OUTPUT>" in captured.out
        assert "</OUTPUT>" in captured.out
        assert "<ERRORS>" in captured.out
        assert "</ERRORS>" in captured.out
        errors_block = extract_envelope(captured.out, "ERRORS")
        assert errors_block.strip() != ""
        assert re.search(r"## \d{3}\(", errors_block)
        assert re.search(r"\bTERSE\d+\b", errors_block)
        assert re.search(r"\berror\b", errors_block)
        assert "<OUTPUT>" not in captured.err
        assert "<ERRORS>" not in captured.err


# ---------------------------------------------------------------------------
# Disembodiment scrub & envelope roundtrip
# ---------------------------------------------------------------------------

class TestDisembodimentScrub:
    def test_sanitize_does_not_leak_paths_or_excs(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
    ):
        """Tagged-mode envelope MUST NOT carry path / exception / OS detail.

        Forces an OSError with a deliberately-leaky message during the
        atomic-write step, then asserts:
          - The TERSE_SYS_001 envelope contains only the fixed sanitized
            message (no leak strings).
          - The host log contains the full detail (errno, path, traceback
            including the exception type 'OSError').
        """
        from terse_py import _atomic as _atomic_mod

        leaky_path = "/home/secret-operator/private-state.terse"
        leaky_msg = "disk full while writing"

        def boom(src, dst):
            raise OSError(28, f"{leaky_msg}", leaky_path)

        monkeypatch.setattr(_atomic_mod.os, "replace", boom)

        log_path = tmp_path / "scrub.log"
        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 99)\n", encoding="utf-8")

        rc = main([
            "--log-file", str(log_path), "--format=tagged",
            "apply", "-i", str(state_file), str(change),
        ])
        assert rc == 1

        captured = capsys.readouterr()
        # No stderr writes under tagged mode
        assert captured.err == ""

        full_stdout = captured.out
        # Leak strings must NEVER appear anywhere in the envelope
        for leak in (
            leaky_msg,
            leaky_path,
            "/home",
            "private-state",
            "OSError",
            "Errno",
            "Traceback",
            "_atomic",
            "terse_py.",
        ):
            assert leak not in full_stdout, f"leaked '{leak}' into envelope"

        # The fixed sanitized message is present in SYSTEM MESSAGES
        sys_block = extract_envelope(full_stdout, "SYSTEM MESSAGES")
        assert "TERSE_SYS_001" in sys_block
        assert "A critical system-level error occurred" in sys_block

        # The host log contains the full detail (where it belongs)
        log_content = log_path.read_text(encoding="utf-8")
        assert "OSError" in log_content
        assert leaky_msg in log_content
        # Logger format includes the file path of the failure
        assert leaky_path in log_content


class TestEnvelopeRoundtrip:
    def test_system_envelope_body_reparses_via_parse(
        self, state_file: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
    ):
        """The <SYSTEM MESSAGES> body must itself be valid TERSE.

        Capture the envelope content from a deliberate failure, strip
        the wrapper tags, hand the inner block to ``parse()`` —
        the result must be a clean StateTree with no error-severity
        diagnostics. This is the roundtrip claim: any conforming TERSE
        parser can read the diagnostic envelope back.
        """
        import terse_py as terse
        from terse_py import _atomic as _atomic_mod

        def boom(src, dst):
            raise OSError("forced envelope-roundtrip test")

        monkeypatch.setattr(_atomic_mod.os, "replace", boom)
        change = tmp_path / "change.terse"
        change.write_text("# Characters\n## Alice(level: 1)\n", encoding="utf-8")
        rc = main([
            "--format=tagged", "apply", "-i",
            str(state_file), str(change),
        ])
        assert rc == 1
        out = capsys.readouterr().out
        sys_body = extract_envelope(out, "SYSTEM MESSAGES")
        assert sys_body.strip() != ""

        # Re-parse the inner content with the public API
        reparsed = terse.parse(sys_body)
        diags = terse.validate(sys_body)
        assert not any(d.severity == "error" for d in diags), (
            f"envelope body produced error diagnostics on reparse: {diags}"
        )
        # Sanity: structure preserved
        sysmsgs = reparsed["_SystemMessages"]
        diag_handles = [c.normalized_name for c in sysmsgs.children]
        assert "_001" in diag_handles, diag_handles


class TestLeadingDigitIdentifierRoundtrip:
    def test_leading_digit_via_cli_fmt(self, tmp_path: Path):
        """`## 001(...)` survives a `fmt -i` round-trip; handle is `_001`."""
        import terse_py as terse

        src = tmp_path / "items.terse"
        src.write_text(
            "# Items\n"
            "## 001(level: 5)\n"
            "## 2024 Trial Results(rank: 1)\n",
            encoding="utf-8",
        )
        rc = main(["fmt", "-i", str(src)])
        assert rc == 0

        formatted = src.read_text(encoding="utf-8")
        # Display name preserved with leading digit intact
        assert "## 001" in formatted
        assert "## 2024 Trial Results" in formatted
        # Handle is NOT used as the display name
        assert "## _001" not in formatted

        # Handle resolution via the API: leading-digit names get '_'
        tree = terse.parse(formatted)
        items = tree["Items"]
        handles = [c.normalized_name for c in items.children]
        assert "_001" in handles
        assert "_2024_Trial_Results" in handles


# ---------------------------------------------------------------------------
# argparse
# ---------------------------------------------------------------------------

class TestCliStreamsPhase2:
    """Phase 2 — CLI Output Streams contract.

    Locks the format flag default (plain), the plain-mode diagnostic
    shape (`error: line N, col M: ...`), tagged-mode preservation, the
    --strict flag, and the exit-code split (0/1/2).
    """

    def test_query_plain_format_default(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        """Default --format=plain: clean state on stdout, no stderr, exit 0."""
        rc = main(["query", str(state_file), "?"])
        assert rc == 0
        captured = capsys.readouterr()
        # Stdout is raw matched TERSE — no envelope tags.
        assert "<OUTPUT>" not in captured.out
        assert "</OUTPUT>" not in captured.out
        assert "<ERRORS>" not in captured.out
        assert "<SYSTEM MESSAGES>" not in captured.out
        # Whole state is present
        assert "# Characters" in captured.out
        assert "## Alice" in captured.out
        assert "# Places" in captured.out
        # No diagnostics for a clean valid query
        assert captured.err == ""

    def test_query_plain_format_with_error(
        self,
        state_file: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """Query error in plain mode: empty stdout, single 'error: line N, col M:' line on stderr, exit 1.

        The Phase 1 query engine is fully lenient on path syntax (no
        TerseError raised for the brief's `?bad..path` example), so we
        force the failure path by monkeypatching the CLI's evaluator
        entry point to raise. This exercises the exact diagnostic-
        emission and exit-code wiring that the brief locks down.
        """
        from terse_py.errors import TerseError, SourceSpan

        def boom(tree, qnode, **_kw):
            raise TerseError(
                "bad query path: ?bad..path",
                SourceSpan(line=1, col=3, length=0),
                "TERSE_QUERY_ERR",
            )

        monkeypatch.setattr("terse_py.cli.evaluate_query_with_emission", boom)

        rc = main(["query", str(state_file), "? bad..path"])
        assert rc == 1
        captured = capsys.readouterr()
        # No partial output for a single failing query
        assert captured.out == ""
        # No XML-ish tags
        assert "<OUTPUT>" not in captured.err
        assert "<ERRORS>" not in captured.err
        # One diagnostic line on stderr in the brief's plain format
        err_lines = [ln for ln in captured.err.splitlines() if ln.strip()]
        assert len(err_lines) == 1, err_lines
        assert re.match(r"^error: line \d+, col \d+: ", err_lines[0]), err_lines[0]
        assert "bad query path" in err_lines[0]

    def test_query_tagged_format_unchanged(
        self, state_file: Path, capsys: pytest.CaptureFixture
    ):
        """Regression guard for terse-mcp: --format=tagged still emits the envelope."""
        rc = main(["--format=tagged", "query", str(state_file), "?"])
        assert rc == 0
        captured = capsys.readouterr()
        # All three envelopes on stdout, in fixed order
        assert "<SYSTEM MESSAGES>" in captured.out
        assert "</SYSTEM MESSAGES>" in captured.out
        assert "<OUTPUT>" in captured.out
        assert "</OUTPUT>" in captured.out
        assert "<ERRORS>" in captured.out
        assert "</ERRORS>" in captured.out
        sys_pos = captured.out.index("<SYSTEM MESSAGES>")
        out_pos = captured.out.index("<OUTPUT>")
        err_pos = captured.out.index("<ERRORS>")
        assert sys_pos < out_pos < err_pos
        # OUTPUT carries the matched state
        output_block = extract_envelope(captured.out, "OUTPUT")
        assert "# Characters" in output_block
        assert "## Alice" in output_block
        # stderr unused under tagged mode
        assert captured.err == ""

    def test_strict_halt_on_first_error(
        self,
        state_file: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """--strict: first failing query halts, no partial output emitted, exit 1.

        Two queries: the first would have produced output, the second
        raises. Strict mode discards the partial result and exits 1.
        """
        from terse_py.errors import TerseError, SourceSpan
        from terse_py import cli as _cli

        real_eval = _cli.evaluate_query_with_emission

        def selective(tree, qnode, **kw):
            for seg in qnode.path.segments:
                if hasattr(seg, "value") and "bad" in seg.value.lower():
                    raise TerseError(
                        "bad query path: " + seg.value,
                        SourceSpan(line=1, col=1, length=0),
                        "TERSE_QUERY_ERR",
                    )
            return real_eval(tree, qnode, **kw)

        monkeypatch.setattr(
            "terse_py.cli.evaluate_query_with_emission", selective,
        )

        queries_file = tmp_path / "queries.terse"
        queries_file.write_text(
            "? Characters.Alice\n"
            "? Bad.Path\n",
            encoding="utf-8",
        )
        rc = main([
            "--strict", "query", str(state_file),
            "--queries-file", str(queries_file),
        ])
        assert rc == 1
        captured = capsys.readouterr()
        # Strict: stdout is empty even though Alice would have matched
        assert captured.out == ""
        # Stderr has the diagnostic
        assert re.search(r"^error: line \d+, col \d+: ", captured.err, re.M), captured.err
        assert "bad query path" in captured.err

    def test_lenient_emits_partial_output(
        self,
        state_file: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        """Lenient (default): partial result on stdout, diagnostic on stderr, exit 1.

        Same input as the strict test — without --strict, the successful
        first query's output survives alongside the second query's
        diagnostic.
        """
        from terse_py.errors import TerseError, SourceSpan
        from terse_py import cli as _cli

        real_eval = _cli.evaluate_query_with_emission

        def selective(tree, qnode, **kw):
            for seg in qnode.path.segments:
                if hasattr(seg, "value") and "bad" in seg.value.lower():
                    raise TerseError(
                        "bad query path: " + seg.value,
                        SourceSpan(line=1, col=1, length=0),
                        "TERSE_QUERY_ERR",
                    )
            return real_eval(tree, qnode, **kw)

        monkeypatch.setattr(
            "terse_py.cli.evaluate_query_with_emission", selective,
        )

        queries_file = tmp_path / "queries.terse"
        queries_file.write_text(
            "? Characters.Alice\n"
            "? Bad.Path\n",
            encoding="utf-8",
        )
        rc = main([
            "query", str(state_file),
            "--queries-file", str(queries_file),
        ])
        assert rc == 1
        captured = capsys.readouterr()
        # Lenient: Alice's match survived
        assert "# Characters" in captured.out
        assert "## Alice" in captured.out
        # And the diagnostic for the bad query landed on stderr
        assert re.search(r"^error: line \d+, col \d+: ", captured.err, re.M)
        assert "bad query path" in captured.err

    def test_exit_code_2_for_missing_state_file(
        self, tmp_path: Path, capsys: pytest.CaptureFixture
    ):
        """Missing state file is a system error: exit code 2."""
        missing = tmp_path / "nonexistent.terse"
        rc = main(["query", str(missing), "?"])
        assert rc == 2
        captured = capsys.readouterr()
        # Plain-mode system error: short ``error: <exc>`` line on stderr
        assert "error:" in captured.err.lower()
        # No partial state on stdout
        assert "# " not in captured.out

    def test_cli_query_with_reserved_directive_exit_1(
        self, state_file: Path, capsys: pytest.CaptureFixture,
    ):
        """Reserved future directive 'AUTONUMBER' rejects with TERSE023."""
        rc = main(["query", str(state_file), "? Characters.* [AUTONUMBER]"])
        assert rc == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert re.search(r"^error: line \d+, col \d+: ", captured.err, re.M), captured.err
        assert "TERSE023" in captured.err


class TestArgParsing:
    def test_no_subcommand_errors(self, capsys: pytest.CaptureFixture):
        with pytest.raises(SystemExit) as exc:
            main([])
        assert exc.value.code != 0

    def test_help_flag(self, capsys: pytest.CaptureFixture):
        with pytest.raises(SystemExit) as exc:
            main(["--help"])
        assert exc.value.code == 0

    def test_version_flag_prints_and_exits_zero(self, capsys: pytest.CaptureFixture):
        """--version prints 'terse-py <version>' and exits 0."""
        with pytest.raises(SystemExit) as exc:
            main(["--version"])
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert out.startswith("terse-py "), f"unexpected version line: {out!r}"
        # The version token must be non-empty (PEP 440 version OR 'unknown' fallback).
        version_token = out.strip().split(" ", 1)[1]
        assert version_token, "version token is empty"
        # Shape: digits-and-dots OR the explicit 'unknown' fallback.
        assert re.match(r"^\d", version_token) or version_token == "unknown"

    def test_format_json_rejected(self, state_file: Path, capsys: pytest.CaptureFixture):
        """JSON is intentionally not supported on the CLI."""
        with pytest.raises(SystemExit) as exc:
            main(["--format=json", "validate", str(state_file)])
        assert exc.value.code != 0
