"""Human and TERSE-shaped renderings of a :class:`LintReport`.

Text is the operator-facing default; ``--format terse`` produces a
re-parseable TERSE document that an agent can ingest and act on
(``[MERGED]`` fixes, ``[REMOVED]``s, and so on).
"""

from __future__ import annotations

from datetime import datetime, timezone

from .lint import LintReport


def render_text(report: LintReport) -> str:
    """Render a :class:`LintReport` as one-line-per-finding text."""
    if report.clean:
        return "lint: clean.\n"
    lines: list[str] = []
    lines.append(f"lint: {len(report.findings)} finding(s).")
    for f in report.findings:
        lines.append(f"  {f.code} {f.kind}  {f.path}")
        lines.append(f"    {f.message}")
        if f.detail:
            lines.append(f"    ({f.detail})")
    return "\n".join(lines) + "\n"


def _escape_terse_string(value: str) -> str:
    """Escape a string for a TERSE double-quoted identifier value."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def render_terse(report: LintReport) -> str:
    """Render a :class:`LintReport` as a TERSE document.

    Shape::

        # Lint(v: "0.1"; run_at: 2026-07-23T14-30-00; findings: 3)
        ## MEM-A dangling-ref
        ### @Profile.Facts.foo(msg: "reference @Bar does not resolve")

    Every finding lands as one Object under a container named for its
    check code. The document parses via ``terse_py.parse``; an agent
    can query ``? Lint`` to enumerate the findings.
    """
    lines: list[str] = []
    when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    lines.append(
        f'# Lint(v: "0.1"; run_at: {when}; findings: '
        f'{len(report.findings)})'
    )
    if report.clean:
        return "\n".join(lines) + "\n"

    # Group by code; keep code order stable by first-appearance.
    seen: dict[str, list] = {}
    for f in report.findings:
        seen.setdefault(f.code, []).append(f)

    for code in seen:
        first = seen[code][0]
        lines.append(f"## {code} {first.kind}")
        for f in seen[code]:
            attrs: list[str] = []
            attrs.append(f'msg: "{_escape_terse_string(f.message)}"')
            if f.detail:
                attrs.append(f'detail: "{_escape_terse_string(f.detail)}"')
            attr_text = "; ".join(attrs)
            # Escape any '(' in the display name so terse-py can round-
            # trip the path — findings emit @path, which for MEM-F is a
            # line pointer like `line:12` (safe already).
            lines.append(f"### {f.path}({attr_text})")
    return "\n".join(lines) + "\n"
