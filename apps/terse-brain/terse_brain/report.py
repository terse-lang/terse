"""Serialize a :class:`LintReport` for humans and for agents.

Two formats:

* ``text`` — the operator's Unix-y form. One block per finding, keyed by
  code, easy to grep.
* ``terse`` — a valid TERSE document. Every finding becomes a child
  container under ``# Lint``, so an agent can ingest the report itself
  and reason about findings the same way it reasons about anything else
  in the store.

The terse form is deliberately regular. It is a document about the store,
not a proposal to modify it — no directive tails, no @-references into
the store's own paths that would be dangling (see below on rendering the
path field).
"""

from __future__ import annotations

from .lint import LintReport


def render_text(report: LintReport) -> str:
    """Human-friendly rendering of a lint report."""
    if report.clean:
        return "brain lint: clean\n"
    lines = [f"brain lint: {len(report.findings)} finding(s)", ""]
    for f in report.findings:
        lines.append(f"[{f.code}] {f.kind}: {f.message}")
        if f.path:
            lines.append(f"  at: {f.path}")
        if f.detail:
            lines.append(f"  note: {f.detail}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _q(s: str) -> str:
    """Quote a value for a TERSE string literal."""
    return '"' + s.replace('"', '\\"') + '"'


def render_terse(report: LintReport) -> str:
    """Re-parseable TERSE rendering of a lint report.

    Shape:

        # Lint(passed: true; findings: 0)

    or, on findings:

        # Lint(passed: false; findings: N)
        ## 001(code: "BRAIN-B"; kind: orphan; at: "@Wiki.Concepts.foo")
        "message"
        ## 002(code: "BRAIN-D"; kind: log-integrity; at: "@Log.2026...")
        "message"
        "note: predecessor is dated ..."

    The ``at:`` value is a *quoted string* rather than a bare
    ``@`` marker so a follow-up ``terse-brain lint`` on the *ingested
    report* doesn't cascade dangling-ref warnings — the value stays
    inert until an agent chooses to use it in a fix declaration.
    """
    if report.clean:
        return "# Lint(passed: true; findings: 0)\n"

    lines: list[str] = [f"# Lint(passed: false; findings: {len(report.findings)})"]
    for i, f in enumerate(report.findings, start=1):
        name = f"{i:03d}"
        attrs = [f"code: {_q(f.code)}", f"kind: {_q(f.kind)}"]
        if f.path:
            attrs.append(f"at: {_q(f.path)}")
        lines.append(f"## {name}({'; '.join(attrs)})")
        lines.append(_q(f.message))
        if f.detail:
            lines.append(_q("detail: " + f.detail))
    return "\n".join(lines) + "\n"
