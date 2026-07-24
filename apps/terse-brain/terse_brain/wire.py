"""Wire a brain store into the TERSE MCP namespace map.

An agent may see many TERSE namespaces (``default``, project notes,
``memory``, …). The brain is **one more mapped store**. Without an
explicit mapping, ``terse_command(namespace="brain")`` does not hit
``brain.terse``.

This module is the **deterministic** half of plugin/product install:

1. Confirm ``terse-mcp`` is on PATH (the shared MCP server).
2. Ensure the brain store exists (optional ``ensure``).
3. Run ``terse-mcp map <namespace> <store-path>`` so the operator's
   ``~/.terse/config.toml`` (or ``$TERSE_HOME``) points the token at
   this file.

Re-running is safe: map replace is idempotent for the same path.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .config import BrainPaths
from .init import ensure_brain

DEFAULT_NAMESPACE = "brain"
_NAMESPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass
class WireReport:
    """Outcome of :func:`wire_brain` / :func:`doctor`."""

    ok: bool
    namespace: str
    store: Path
    raw_dir: Path
    terse_mcp_path: str | None = None
    store_existed: bool = False
    store_created: bool = False
    mapped: bool = False
    map_output: str = ""
    messages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def render(self) -> str:
        lines: list[str] = []
        status = "OK" if self.ok else "NEEDS ATTENTION"
        lines.append(f"terse-brain wire: {status}")
        lines.append(f"  namespace:  {self.namespace}")
        lines.append(f"  store:     {self.store}")
        lines.append(f"  raw dir:   {self.raw_dir}")
        if self.terse_mcp_path:
            lines.append(f"  terse-mcp: {self.terse_mcp_path}")
        else:
            lines.append("  terse-mcp: NOT FOUND on PATH")
        if self.mapped:
            lines.append("  mapping:   registered")
        elif self.ok is False and self.terse_mcp_path:
            lines.append("  mapping:   failed")
        else:
            lines.append("  mapping:   not applied")
        for m in self.messages:
            lines.append(f"  · {m}")
        for e in self.errors:
            lines.append(f"  ! {e}")
        if self.ok:
            lines.append("")
            lines.append(
                f"Agents must call terse_command / terse_info with "
                f'namespace="{self.namespace}" for this brain.'
            )
            lines.append(
                "Other namespaces (default, memory, …) are separate stores — "
                "do not mix them with brain work."
            )
        return "\n".join(lines) + "\n"


def find_terse_mcp() -> str | None:
    """Return the path to ``terse-mcp`` if it is on PATH, else None."""
    return shutil.which("terse-mcp")


def validate_namespace(token: str) -> str:
    """Normalize/validate a namespace token; raise ValueError if illegal."""
    token = token.strip()
    if not _NAMESPACE_RE.match(token):
        raise ValueError(
            f"invalid namespace {token!r}: must match "
            r"^[a-z0-9][a-z0-9_-]{0,63}$"
        )
    return token


def wire_brain(
    paths: BrainPaths,
    *,
    namespace: str = DEFAULT_NAMESPACE,
    ensure: bool = True,
    dry_run: bool = False,
) -> WireReport:
    """Ensure store + map ``namespace`` → ``paths.store`` via terse-mcp.

    ``ensure`` runs :func:`ensure_brain` first so a fresh install can
    ``wire`` without a separate ``init``.

    ``dry_run`` reports what would happen without calling map or writing
    the store (still checks for terse-mcp on PATH).
    """
    try:
        ns = validate_namespace(namespace)
    except ValueError as e:
        report = WireReport(
            ok=False,
            namespace=namespace,
            store=paths.store,
            raw_dir=paths.raw_dir,
        )
        report.errors.append(str(e))
        return report

    report = WireReport(
        ok=False,
        namespace=ns,
        store=paths.store,
        raw_dir=paths.raw_dir,
        store_existed=paths.store.exists(),
    )

    mcp = find_terse_mcp()
    report.terse_mcp_path = mcp
    if mcp is None:
        report.errors.append(
            "terse-mcp is not on PATH. Install it first "
            "(`pip install terse-mcp`), then re-run "
            "`terse-brain wire`. The brain plugin talks to the same "
            "MCP server as other TERSE namespaces."
        )
        return report

    if ensure and not dry_run:
        result = ensure_brain(paths)
        report.store_created = result.created
        if result.created:
            report.messages.append(f"created store {paths.store}")
        else:
            report.messages.append(f"store already present: {paths.store}")
    elif not paths.store.exists() and not dry_run:
        report.errors.append(
            f"no store at {paths.store}. Run `terse-brain init` or "
            f"`terse-brain wire` without --no-ensure."
        )
        return report
    elif dry_run and not paths.store.exists():
        report.messages.append(
            f"would create store at {paths.store} (ensure)"
        )

    store_abs = str(paths.store.resolve(strict=False))
    if dry_run:
        report.messages.append(
            f"would run: terse-mcp map {ns} {store_abs}"
        )
        report.ok = True
        report.mapped = False
        return report

    proc = subprocess.run(
        [mcp, "map", ns, store_abs],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    report.map_output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        report.errors.append(
            f"terse-mcp map failed (exit {proc.returncode}): "
            f"{report.map_output.strip() or '(no output)'}"
        )
        return report

    report.mapped = True
    report.messages.append(f"mapped namespace {ns!r} -> {store_abs}")
    if proc.stdout.strip():
        report.messages.append(proc.stdout.strip())
    report.ok = True
    return report


def doctor(paths: BrainPaths, *, namespace: str = DEFAULT_NAMESPACE) -> WireReport:
    """Non-mutating health check: mcp binary, store file, map listing."""
    try:
        ns = validate_namespace(namespace)
    except ValueError as e:
        r = WireReport(
            ok=False, namespace=namespace, store=paths.store, raw_dir=paths.raw_dir
        )
        r.errors.append(str(e))
        return r

    report = WireReport(
        ok=True,
        namespace=ns,
        store=paths.store,
        raw_dir=paths.raw_dir,
        store_existed=paths.store.exists(),
    )
    mcp = find_terse_mcp()
    report.terse_mcp_path = mcp
    if mcp is None:
        report.ok = False
        report.errors.append("terse-mcp not on PATH")
    else:
        report.messages.append(f"terse-mcp found: {mcp}")

    if not paths.store.exists():
        report.ok = False
        report.errors.append(f"store missing: {paths.store}")
    else:
        size = paths.store.stat().st_size
        report.messages.append(f"store exists ({size} bytes)")

    if not paths.raw_dir.exists():
        report.messages.append(f"raw dir missing (will be created on init): {paths.raw_dir}")
    else:
        report.messages.append(f"raw dir exists: {paths.raw_dir}")

    if mcp is not None:
        proc = subprocess.run(
            [mcp, "map", "--list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        listing = (proc.stdout or "") + (proc.stderr or "")
        store_s = str(paths.store.resolve(strict=False)).replace("\\", "/")
        mapped_here = False
        for line in listing.splitlines():
            # map list lines look like:  brain = C:/path/brain.terse
            if "=" not in line:
                continue
            left, _, right = line.partition("=")
            token = left.strip().lstrip()
            # strip leading "token" from "  brain = path"
            parts = token.split()
            token = parts[-1] if parts else token
            target = right.strip().replace("\\", "/")
            if token == ns:
                report.messages.append(f"mapping line: {token} = {right.strip()}")
                if store_s.lower() in target.lower() or target.lower() in store_s.lower():
                    mapped_here = True
                else:
                    report.ok = False
                    report.errors.append(
                        f"namespace {ns!r} is mapped to a different path: "
                        f"{right.strip()} (expected {paths.store})"
                    )
                break
        report.mapped = mapped_here
        if not mapped_here and not any(
            e.startswith("namespace") for e in report.errors
        ):
            report.ok = False
            report.errors.append(
                f"namespace {ns!r} is not mapped to this store. "
                f"Run: terse-brain wire --store {paths.store}"
            )
    return report
