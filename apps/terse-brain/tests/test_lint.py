"""Lint verb: each defect class caught + report re-parses."""

from __future__ import annotations

from pathlib import Path

import terse_py

from terse_brain import BrainPaths, lint, register_source
from terse_brain.report import render_terse, render_text
from terse_brain.store import apply_declaration


def _apply(paths: BrainPaths, decl: str) -> None:
    """Small helper — the tests apply raw TERSE declarations directly."""
    apply_declaration(paths, decl)


class TestLintClean:
    def test_fresh_brain_lints_clean(self, initialized_paths: BrainPaths) -> None:
        report = lint(initialized_paths)
        assert report.clean, report.findings


class TestDanglingRef:
    def test_dangling_ref_caught(self, initialized_paths: BrainPaths) -> None:
        # A concept whose source points at a nonexistent Raw entry
        # triggers a parser-level dangling warning.
        _apply(initialized_paths, """
# Wiki.Concepts
## ghost concept(born: 2026-07-19; source: @Raw.missing) [MERGED]
""")
        report = lint(initialized_paths)
        # BRAIN-A comes from parser warnings; ghost concept references
        # a non-existent Raw path, so we expect at least one.
        codes = [f.code for f in report.findings]
        assert "BRAIN-A" in codes


class TestOrphan:
    def test_orphan_concept_caught(self, initialized_paths: BrainPaths) -> None:
        # A concept with no inbound @-ref → orphan (BRAIN-B). Only
        # concepts trigger BRAIN-B (see lint.WIKI_KINDS_FOR_ORPHAN).
        _apply(initialized_paths, """
# Wiki.Concepts
## detached idea(born: 2026-07-19) [MERGED]
""")
        report = lint(initialized_paths)
        b = report.by_code("BRAIN-B")
        assert len(b) == 1
        assert "detached idea" in b[0].message

    def test_entity_never_flagged_as_orphan(
        self, initialized_paths: BrainPaths,
    ) -> None:
        # Entities are self-standing; they should never trigger BRAIN-B.
        _apply(initialized_paths, """
# Wiki.Entities
## Standalone Author(born: 2026-07-19) [MERGED]
""")
        report = lint(initialized_paths)
        assert not any(
            "Standalone Author" in f.message for f in report.by_code("BRAIN-B")
        )

    def test_synthesis_is_never_orphaned(
        self, initialized_paths: BrainPaths,
    ) -> None:
        _apply(initialized_paths, """
# Wiki.Synthesis
## lonely answer(born: 2026-07-19; question: "why?") [MERGED]
""")
        report = lint(initialized_paths)
        # Synthesis nodes are exempt from the orphan check.
        b_paths = {f.path for f in report.by_code("BRAIN-B")}
        assert not any("lonely answer" in p for p in b_paths)


class TestRawDrift:
    def test_missing_origin_file_caught(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        register_source(initialized_paths, sample_source, copy=False)
        # Delete the origin behind the store's back — drift.
        sample_source.unlink()
        report = lint(initialized_paths)
        c = report.by_code("BRAIN-C")
        assert c, report.findings
        assert any("missing" in f.message for f in c)

    def test_mutated_file_flagged_as_drift(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        register_source(initialized_paths, sample_source, copy=False)
        sample_source.write_text("DRIFTED\n", encoding="utf-8")
        report = lint(initialized_paths)
        c = report.by_code("BRAIN-C")
        assert c, report.findings
        assert any("hash changed" in f.message for f in c)


class TestLogIntegrity:
    def test_out_of_order_log_caught(self, initialized_paths: BrainPaths) -> None:
        # Two log entries whose display-name timestamps are inverted.
        _apply(initialized_paths, """
# Log
## 2026-08-01T10-00-00-000000(op: note; when: 2026-08-01) [LAST]
## 2026-07-01T10-00-00-000000(op: note; when: 2026-07-01) [LAST]
""")
        report = lint(initialized_paths)
        d = report.by_code("BRAIN-D")
        # The second (later-declared) entry has an EARLIER timestamp —
        # that's the out-of-order case we want to catch.
        assert any("predates predecessor" in f.message for f in d), report.findings

    def test_missing_op_caught(self, initialized_paths: BrainPaths) -> None:
        _apply(initialized_paths, """
# Log
## 2026-07-19T14-00-00-000000(when: 2026-07-19) [LAST]
""")
        report = lint(initialized_paths)
        d = report.by_code("BRAIN-D")
        assert any("missing op" in f.message for f in d), report.findings


class TestSchemaViolation:
    def test_claim_missing_confidence_caught(
        self, initialized_paths: BrainPaths, sample_source: Path,
    ) -> None:
        register_source(initialized_paths, sample_source)
        # Claim without confidence — required per Schema.
        _apply(initialized_paths, """
# Wiki.Claims
## partial claim(born: 2026-07-19; source: @Raw.sample-notes) [MERGED]
""")
        report = lint(initialized_paths)
        e = report.by_code("BRAIN-E")
        assert any("confidence" in f.message for f in e), report.findings


class TestUnsourcedClaim:
    def test_no_source_attribute_caught(
        self, initialized_paths: BrainPaths,
    ) -> None:
        _apply(initialized_paths, """
# Wiki.Claims
## floating claim(born: 2026-07-19; confidence: 0.8) [MERGED]
""")
        report = lint(initialized_paths)
        f = report.by_code("BRAIN-F")
        assert any("no source" in x.message for x in f), report.findings

    def test_source_pointing_at_unknown_raw_caught(
        self, initialized_paths: BrainPaths,
    ) -> None:
        _apply(initialized_paths, """
# Wiki.Claims
## bad-source claim(born: 2026-07-19; confidence: 0.8; source: @Raw.nowhere) [MERGED]
""")
        report = lint(initialized_paths)
        f = report.by_code("BRAIN-F")
        # The parser will ALSO fire BRAIN-A for @Raw.nowhere; both are
        # legitimate signals. We just care that BRAIN-F fires too.
        assert any("unknown Raw entry" in x.message for x in f), report.findings


class TestReportShape:
    def test_terse_report_reparses(self, initialized_paths: BrainPaths) -> None:
        _apply(initialized_paths, """
# Wiki.Concepts
## orphan1(born: 2026-07-19) [MERGED]
""")
        report = lint(initialized_paths)
        assert not report.clean
        text = render_terse(report)
        # The rendered report is a valid TERSE document on its own.
        tree = terse_py.parse(text)
        assert tree.get_root("Lint") is not None

    def test_clean_reports_render_something_useful(
        self, initialized_paths: BrainPaths,
    ) -> None:
        report = lint(initialized_paths)
        assert "clean" in render_text(report)
        # The terse form of a clean report is also valid TERSE.
        tree = terse_py.parse(render_terse(report))
        lint_root = tree.get_root("Lint")
        assert lint_root is not None
