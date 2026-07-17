"""Channel-model invocations of ``terse-py`` — mirrors terse-mcp.

For each call we run ``terse-py --format=plain`` and treat stdout / stderr /
exit code as three structurally separated channels (same as the MCP server).

Return codes:
  0 — success; stderr may still carry warnings (errors channel non-empty)
  1 — protocol diagnostics; stdout may still carry partial output
  2 — system/host error

The browser is an operator tool: on rc=2 we surface real stderr (unlike
MCP, which opaques host detail for the AI). Channel shape stays the same
so the operator sees what the language actually produced.

Vocabulary mirrors the MCP surface:

    terse_command(declarations, queries, namespace)
    terse_info(namespace?)

Namespaces are resolved server-side; the HTTP API never takes a store path.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .namespaces import (
    NamespaceError,
    ResolvedNamespace,
    TerseMcpConfig,
    build_info_terse,
    ensure_namespace_for_write,
    require_namespace_for_read,
    resolve_namespace,
)


# Comment lines ignored when detecting whether ``queries`` carries content
# (same rule as terse-mcp — avoid empty-query rc=2 from terse-py).
_COMMENT_LINE_RE = re.compile(r"^\s*//")


@dataclass(frozen=True)
class ChannelResult:
    """Structured result matching ``_meta.terse`` + content summary.

    Flat fields mirror the primary phase (queries when present, else
    declarations) so single-channel consumers keep working. Nested
    ``declarations`` / ``queries`` phase dicts are set when that phase ran.
    """

    output: str
    errors: str
    system: str
    returncode: int
    is_error: bool
    op: str  # terse_command | info
    declarations: dict[str, Any] | None = None
    queries: dict[str, Any] | None = None
    namespace: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ChannelError(Exception):
    """Invalid channel payload (both absent, etc.)."""


def resolve_terse_invocation(terse_exe: str | None = None) -> list[str]:
    """Resolve argv prefix for terse-py (same preference order as MCP)."""
    if terse_exe:
        return [terse_exe]
    which = shutil.which("terse-py")
    if which:
        return [which]
    return [sys.executable, "-m", "terse_py.cli"]


def channel_present(text: str | None) -> bool:
    """True when a channel string carries non-whitespace content."""
    return text is not None and bool(text.strip())


def queries_present(text: str | None) -> bool:
    """True when queries has at least one non-comment, non-blank line."""
    if text is None:
        return False
    for line in text.splitlines():
        if not line.strip():
            continue
        if _COMMENT_LINE_RE.match(line):
            continue
        return True
    return False


def run_terse(
    invocation: list[str],
    args: list[str],
    *,
    stdin_text: str | None = None,
    timeout: float = 30.0,
    op: str,
) -> ChannelResult:
    """Invoke terse-py plain mode; return channel bundle."""
    cmd = list(invocation) + ["--format=plain"] + args
    try:
        result = subprocess.run(
            cmd,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return ChannelResult(
            output="",
            errors="",
            system=f"terse-py timed out after {timeout}s",
            returncode=-1,
            is_error=True,
            op=op,
        )
    except FileNotFoundError as e:
        return ChannelResult(
            output="",
            errors="",
            system=f"terse-py not callable: {e}",
            returncode=-1,
            is_error=True,
            op=op,
        )

    rc = result.returncode
    stdout = result.stdout or ""
    stderr = result.stderr or ""

    if rc == 0:
        return ChannelResult(
            output=stdout,
            errors=stderr,
            system="",
            returncode=rc,
            is_error=False,
            op=op,
        )
    if rc == 1:
        return ChannelResult(
            output=stdout,
            errors=stderr or "(no diagnostic)",
            system="",
            returncode=rc,
            is_error=True,
            op=op,
        )
    return ChannelResult(
        output=stdout,
        errors="",
        system=stderr or f"system error (rc={rc})",
        returncode=rc,
        is_error=True,
        op=op,
    )


def _phase_meta(phase: ChannelResult) -> dict[str, Any]:
    """Nested phase block (same field names as MCP ``_meta.terse``)."""
    return {
        "output": phase.output,
        "errors": phase.errors,
        "system": phase.system,
        "returncode": phase.returncode,
    }


def apply_declarations(
    store: Path,
    text: str,
    *,
    invocation: list[str] | None = None,
    timeout: float = 30.0,
) -> ChannelResult:
    """Apply mutations — the ``declarations`` channel of ``terse_command``."""
    inv = invocation or resolve_terse_invocation()
    return run_terse(
        inv,
        ["apply", "-i", str(store), "-"],
        stdin_text=text,
        timeout=timeout,
        op="declarations",
    )


def run_queries(
    store: Path,
    text: str,
    *,
    invocation: list[str] | None = None,
    timeout: float = 30.0,
) -> ChannelResult:
    """Run one or more ``?`` reads — the ``queries`` channel of ``terse_command``."""
    inv = invocation or resolve_terse_invocation()
    return run_terse(
        inv,
        ["query", str(store), "--queries-file", "-"],
        stdin_text=text,
        timeout=timeout,
        op="queries",
    )


def _prepare_store(
    cfg: TerseMcpConfig,
    namespace: str | None,
    *,
    has_decl: bool,
    has_q: bool,
) -> ResolvedNamespace:
    """Resolve namespace; auto-create only when writing is allowed."""
    resolved = resolve_namespace(cfg, namespace)
    if has_decl:
        return ensure_namespace_for_write(cfg, resolved)
    if has_q:
        return require_namespace_for_read(resolved)
    # Caller should have rejected both-absent already.
    return require_namespace_for_read(resolved)


def terse_command(
    cfg: TerseMcpConfig,
    *,
    declarations: str | None = None,
    queries: str | None = None,
    namespace: str | None = "default",
    invocation: list[str] | None = None,
    timeout: float = 30.0,
) -> ChannelResult:
    """One call, two channels — mirrors MCP ``terse_command``.

    * ``declarations`` optional mutations (apply first)
    * ``queries`` optional post-mutation reads
    * ``namespace`` selects the store (default: ``default``)
    * at least one channel required
    """
    has_decl = channel_present(declarations)
    has_q = queries_present(queries)
    if not has_decl and not has_q:
        raise ChannelError(
            "at least one channel required: pass declarations "
            "(mutations), queries (reads), or both."
        )

    resolved = _prepare_store(cfg, namespace, has_decl=has_decl, has_q=has_q)
    store = resolved.path
    inv = invocation or list(cfg.terse_invocation) or resolve_terse_invocation()
    decl_phase: ChannelResult | None = None
    q_phase: ChannelResult | None = None

    if has_decl:
        decl_phase = apply_declarations(
            store, declarations or "", invocation=inv, timeout=timeout,
        )
        if decl_phase.system or decl_phase.returncode not in (0, 1):
            return ChannelResult(
                output=decl_phase.output,
                errors=decl_phase.errors,
                system=decl_phase.system,
                returncode=decl_phase.returncode,
                is_error=True,
                op="terse_command",
                declarations=_phase_meta(decl_phase),
                queries=None,
                namespace=resolved.name,
            )

    if has_q:
        q_phase = run_queries(
            store, queries or "", invocation=inv, timeout=timeout,
        )

    if q_phase is not None:
        primary = q_phase
        err_parts: list[str] = []
        if decl_phase is not None and decl_phase.errors.strip():
            err_parts.append(decl_phase.errors)
        if q_phase.errors.strip():
            err_parts.append(q_phase.errors)
        errors = "\n".join(err_parts)
        system = q_phase.system
        if decl_phase is not None and decl_phase.system:
            system = (
                f"{decl_phase.system}\n{system}".strip()
                if system
                else decl_phase.system
            )
    else:
        assert decl_phase is not None
        primary = decl_phase
        errors = decl_phase.errors
        system = decl_phase.system

    is_error = (
        (decl_phase is not None and decl_phase.is_error)
        or (q_phase is not None and q_phase.is_error)
    )
    return ChannelResult(
        output=primary.output,
        errors=errors,
        system=system,
        returncode=primary.returncode,
        is_error=is_error,
        op="terse_command",
        declarations=_phase_meta(decl_phase) if decl_phase is not None else None,
        queries=_phase_meta(q_phase) if q_phase is not None else None,
        namespace=resolved.name,
    )


def terse_info(
    cfg: TerseMcpConfig,
    *,
    namespace: str | None = None,
) -> ChannelResult:
    """Introspection as TERSE text — same shape as MCP ``terse_info``.

    No paths, no JSON, no tool_call_count.
    """
    try:
        body = build_info_terse(cfg, namespace=namespace)
    except NamespaceError:
        raise
    return ChannelResult(
        output=body,
        errors="",
        system="",
        returncode=0,
        is_error=False,
        op="info",
        namespace=namespace,
    )
