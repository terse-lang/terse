"""Deterministic lint checks (MEM-A / MEM-B / MEM-F / MEM-G)."""

from __future__ import annotations

import pytest

from terse_memory.config import MemoryPaths
from terse_memory.init import ensure_memory
from terse_memory.lint import (
    HOT_BUTTONS_MAX,
    LintReport,
    _check_dangling,
    _check_hot_buttons_bloat,
    _check_schema_conformance,
    _check_secret_leak,
    lint,
)
from terse_memory.report import render_terse, render_text
import terse_py


def _paths(tmp_path):
    return MemoryPaths(store=tmp_path / "memory.terse")


def _seed(tmp_path) -> MemoryPaths:
    p = _paths(tmp_path)
    ensure_memory(p)
    return p


class TestFreshSeedIsClean:
    def test_fresh_seed_lint_is_clean(self, tmp_path):
        paths = _seed(tmp_path)
        report = lint(paths)
        assert report.clean, [
            (f.code, f.message) for f in report.findings
        ]


class TestMemADangling:
    def test_dangling_ref_flagged(self, tmp_path):
        paths = _seed(tmp_path)
        # Append a Profile.Fact object that references a missing Person.
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                '## worked at Acme(as_of: 2026-07-19; where: @Profile.People.NonExistent)\n'
            )
        report = lint(paths)
        assert not report.clean
        codes = [f.code for f in report.findings]
        assert "MEM-A" in codes

    def test_ref_that_resolves_is_ok(self, tmp_path):
        paths = _seed(tmp_path)
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.People\n"
                '## Alice(as_of: 2026-07-19)\n'
                "\n# Profile.Facts\n"
                '## worked with Alice(as_of: 2026-07-19; who: @Profile.People.Alice)\n'
            )
        report = lint(paths)
        assert not report.by_code("MEM-A"), report.findings


class TestMemBSchema:
    def test_missing_required_attr_flagged(self, tmp_path):
        paths = _seed(tmp_path)
        # Fact requires `as-of` per the seeded Schema; omit it.
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                "## incomplete fact(pet: cat)\n"
            )
        report = lint(paths)
        codes = [f.code for f in report.findings]
        assert "MEM-B" in codes

    def test_decision_needs_status(self, tmp_path):
        paths = _seed(tmp_path)
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Projects\n## acme\n### Decisions\n"
                "#### use postgres(as_of: 2026-07-19)\n"
            )
        report = lint(paths)
        # Missing `status` required by Decision.
        assert any(
            f.code == "MEM-B" and "status" in f.message
            for f in report.findings
        )

    def test_kind_with_all_required_attrs_ok(self, tmp_path):
        paths = _seed(tmp_path)
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Preferences\n"
                "## likes tabs(as_of: 2026-07-19)\n"
            )
        report = lint(paths)
        assert not report.by_code("MEM-B"), report.findings


class TestMemFSecret:
    # Secret-shaped fixtures are assembled at runtime (string
    # concatenation) so no literal token-shaped string exists in this
    # file. GitHub push protection — and any org-level secret scanner —
    # would otherwise flag the fixtures themselves. MEM-F still sees the
    # assembled strings once they land in the temp store; that is the
    # behavior under test.

    def test_aws_access_key_flagged(self, tmp_path):
        paths = _seed(tmp_path)
        fake_key = "AKIA" + "ABCDEFGHIJKLMNOP"
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                f'## aws creds(as_of: 2026-07-19; key: "{fake_key}")\n'
            )
        report = lint(paths)
        assert any(
            f.code == "MEM-F" and "aws-access-key" in f.message
            for f in report.findings
        )

    def test_github_pat_flagged(self, tmp_path):
        paths = _seed(tmp_path)
        fake_pat = "ghp_" + "1234567890abcdefghijklmnopqrstuvwxyz123456"
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                f'## gh token(as_of: 2026-07-19; token: "{fake_pat}")\n'
            )
        report = lint(paths)
        assert any(
            f.code == "MEM-F" and "github-token" in f.message
            for f in report.findings
        )

    def test_pem_private_key_flagged(self, tmp_path):
        paths = _seed(tmp_path)
        pem_header = "-----BEGIN RSA " + "PRIVATE KEY-----"
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                '\n# Profile.Facts\n## key body\n'
                '"""\n'
                f'{pem_header}\n'
                '"""\n'
            )
        report = lint(paths)
        assert any(
            f.code == "MEM-F" and "pem-private-key" in f.message
            for f in report.findings
        )

    def test_clean_seed_has_no_secret_findings(self, tmp_path):
        paths = _seed(tmp_path)
        report = lint(paths)
        assert not report.by_code("MEM-F")

    def test_random_base64_without_context_not_flagged(self, tmp_path):
        """Bare 40-char base64 without an 'aws' / 'secret' context
        window must not trip the AWS secret detector — false-positive
        tolerance is the whole reason for the context gate.
        """
        paths = _seed(tmp_path)
        fake_sha = "abcdefghijklmnopqrst" + "uvwxyz0123456789ABCD"
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                f'## build hash(as_of: 2026-07-19; sha: "{fake_sha}")\n'
            )
        report = lint(paths)
        aws_findings = [
            f for f in report.findings
            if f.code == "MEM-F" and "aws-secret-key" in f.message
        ]
        assert not aws_findings


class TestMemGHotButtonsBloat:
    def test_under_cap_ok(self, tmp_path):
        paths = _seed(tmp_path)
        # Seed already has 5 objects — under the 20 cap.
        report = lint(paths)
        assert not report.by_code("MEM-G")

    def test_over_cap_flags(self, tmp_path):
        paths = _seed(tmp_path)
        extras = "\n".join(
            f"extra rule number {i}" for i in range(HOT_BUTTONS_MAX + 1)
        )
        # Add enough Do entries to blow the cap.
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(f"\n# Hot buttons.Do\n{extras}\n")
        report = lint(paths)
        assert any(f.code == "MEM-G" for f in report.findings)


class TestRender:
    def test_text_clean(self, tmp_path):
        report = LintReport()
        assert "clean" in render_text(report)

    def test_text_with_findings(self, tmp_path):
        paths = _seed(tmp_path)
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                "## broken(pet: cat)\n"
            )
        report = lint(paths)
        text = render_text(report)
        assert "finding" in text
        assert "MEM-B" in text

    def test_terse_output_parses(self, tmp_path):
        paths = _seed(tmp_path)
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                "## broken(pet: cat)\n"
            )
        report = lint(paths)
        terse_body = render_terse(report)
        # The lint report itself must parse as TERSE — SPEC §10:
        # `--format terse` emits a re-parseable report.
        tree = terse_py.parse(terse_body)
        assert tree.get_root("Lint") is not None

    def test_terse_clean_report_parses(self, tmp_path):
        report = LintReport()
        tree = terse_py.parse(render_terse(report))
        assert tree.get_root("Lint") is not None


class TestLintExitCodesViaCLI:
    def test_lint_clean_exits_zero(self, tmp_path, monkeypatch, capsys):
        from terse_memory.cli import main
        paths = _seed(tmp_path)
        rc = main(["lint", "--store", str(paths.store)])
        assert rc == 0

    def test_lint_findings_exit_one(self, tmp_path, capsys):
        from terse_memory.cli import main
        paths = _seed(tmp_path)
        with paths.store.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Profile.Facts\n"
                "## missing(pet: cat)\n"
            )
        rc = main(["lint", "--store", str(paths.store)])
        assert rc == 1

    def test_lint_missing_store_exits_two(self, tmp_path, capsys):
        from terse_memory.cli import main
        rc = main(["lint", "--store", str(tmp_path / "nope.terse")])
        assert rc == 2
