"""Wire a memory store into the terse-mcp namespace + primer table.

An MCP host may see many TERSE namespaces (``default``, brain, project
notes, ``memory``, ...). ``memory`` is one more mapped store, plus a
primer addendum so the AI knows the store exists at handshake time
(SPEC §9). Without the map, ``terse_command(namespace="memory")`` does
not hit ``memory.terse``; without the primer, the model has to be told
about the namespace by every host separately.

This module is the deterministic half of plugin/product install:

1. Confirm ``terse-mcp`` is on PATH.
2. Ensure the memory store exists AND carries the full scaffold
   (FILL upsert via :func:`terse_memory.init.ensure_memory`).
3. Compare the current ``[namespaces]`` mapping to what we want; run
   ``terse-mcp map memory <store>`` only if it differs.
4. Compare the current ``[primer]`` addendum to what we want; run
   ``terse-mcp primer memory <addendum>`` only if it differs.

Change-detection matters: the restart-host notice on ``wire`` only
fires when the operator's config actually changed (idempotent re-runs
stay quiet). The MCP handshake picks primer text up at connect time,
so telling the operator to restart hosts is load-bearing when the
addendum is new, and pure noise when it isn't.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .config import DEFAULT_NAMESPACE, MemoryPaths
from .init import ensure_memory
from .seed import scaffold_root_names

_NAMESPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


# The primer addendum SPEC §9 authors verbatim. Kept under the 1000-char
# per-addendum cap enforced by terse-mcp.
PRIMER_ADDENDUM = (
    "Durable user memory lives in TERSE namespace `memory`. RUN THIS "
    "FIRST, once per session, before assuming anything about the user: "
    "terse_command(namespace: \"memory\", queries: "
    "\"? Hot buttons\\n? Policy\\n? Profile [DEPTH 2]"
    "\\n? [DEPTH 2; CONTAINERS]\"). "
    "Obey # Hot buttons (the user's do's and don'ts) above all, then "
    "# Policy, then # Protocol (capture, recall, and forget rules). "
    "remember / forget / recall requests act on this namespace. "
    "Declarations are fire-and-forget - do not re-query to verify a "
    "write; exceptions are forget-confirms and Policy.readback: confirm."
)


@dataclass
class WireReport:
    """Outcome of :func:`wire_memory` / :func:`doctor`.

    ``mapping_changed`` / ``primer_changed`` are set by ``wire`` when
    it actually mutated config.toml. Doctor leaves them false — it
    never mutates. The restart-host notice reads off these two flags.

    ``missing_scaffold_roots`` (doctor only) names the scaffold roots
    absent from the store, so the operator can see *which* piece of
    seed is missing rather than a generic "seed the store" hint.
    """

    ok: bool
    namespace: str
    store: Path
    terse_mcp_path: str | None = None
    store_existed: bool = False
    store_created: bool = False
    mapped: bool = False
    primer_installed: bool = False
    mapping_changed: bool = False
    primer_changed: bool = False
    missing_scaffold_roots: list[str] = field(default_factory=list)
    added_roots: list[str] = field(default_factory=list)
    map_output: str = ""
    primer_output: str = ""
    messages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def render(self, verb: str = "wire") -> str:
        lines: list[str] = []
        status = "OK" if self.ok else "NEEDS ATTENTION"
        lines.append(f"terse-memory {verb}: {status}")
        lines.append(f"  namespace: {self.namespace}")
        lines.append(f"  store:     {self.store}")
        if self.terse_mcp_path:
            lines.append(f"  terse-mcp: {self.terse_mcp_path}")
        else:
            lines.append("  terse-mcp: NOT FOUND on PATH")
        if self.mapped:
            suffix = " (changed)" if self.mapping_changed else " (unchanged)"
            lines.append(f"  mapping:   registered{suffix}")
        elif not self.ok and self.terse_mcp_path:
            lines.append("  mapping:   failed")
        else:
            lines.append("  mapping:   not applied")
        if self.primer_installed:
            suffix = " (changed)" if self.primer_changed else " (unchanged)"
            lines.append(f"  primer:    stanza installed{suffix}")
        elif not self.ok and self.mapped:
            lines.append("  primer:    failed")
        else:
            lines.append("  primer:    not applied")
        for m in self.messages:
            lines.append(f"  - {m}")
        for e in self.errors:
            lines.append(f"  ! {e}")
        if verb == "wire" and self.ok and (
            self.mapping_changed or self.primer_changed
        ):
            lines.append("")
            lines.append(
                "IMPORTANT: config changed. Restart your MCP host(s) so "
                "the FastMCP handshake picks up the new mapping / primer "
                "stanza -- the addendum only injects at connect time."
            )
        return "\n".join(lines) + "\n"


def find_terse_mcp() -> str | None:
    """Return the path to ``terse-mcp`` if it is on PATH, else None."""
    return shutil.which("terse-mcp")


def validate_namespace(token: str) -> str:
    token = token.strip()
    if not _NAMESPACE_RE.match(token):
        raise ValueError(
            f"invalid namespace {token!r}: must match "
            r"^[a-z0-9][a-z0-9_-]{0,63}$"
        )
    return token


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    """Run ``cmd`` and capture stdout/stderr as text."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _parse_mapping_listing(text: str) -> dict[str, str]:
    """Parse ``terse-mcp map --list`` output into ``{token: target}``.

    Format ships as ``  <token> = <path>`` — one per line, indented.
    Any line without ``=`` is a header / hint and is skipped.
    """
    out: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        left, _, right = line.partition("=")
        parts = left.strip().split()
        token = parts[-1] if parts else left.strip()
        out[token] = right.strip()
    return out


def _read_current_mapping(mcp: str) -> dict[str, str]:
    proc = _run([mcp, "map", "--list"])
    return _parse_mapping_listing(
        (proc.stdout or "") + (proc.stderr or ""),
    )


def _read_current_primer(mcp: str, ns: str) -> str | None:
    """Return the raw addendum body for ``ns`` if one is installed.

    We can't get the full body from ``primer --list`` (it prints a
    preview), so we read the config file directly via the same helper
    the MCP loader uses. Doctor + wire both need the exact byte string
    to detect change.
    """
    from terse_mcp.config import (
        default_home_root,
        read_primer_map_from_toml,
        resolve_home_root,
    )
    home_root = resolve_home_root(None)
    mapping = read_primer_map_from_toml(home_root / "config.toml")
    return mapping.get(ns)


def _current_terse_home_config() -> Path:
    """Return the config.toml path terse-mcp will read at boot.

    Honors ``$TERSE_HOME`` -> `~/.terse/`; matches
    :func:`terse_mcp.config.resolve_home_root`. Used by doctor to
    read the current primer / mapping state without an extra
    subprocess.
    """
    from terse_mcp.config import resolve_home_root
    return resolve_home_root(None) / "config.toml"


def _paths_equal(a: str, b: str) -> bool:
    """Two path strings are equivalent for our purposes when normalized.

    We compare with forward slashes and case-insensitively (Windows
    filesystems are case-insensitive), and we accept a substring match
    on either side so ``C:\\...\\stores\\memory.terse`` and
    ``stores\\memory.terse`` (relative to home) both count as the
    same target.
    """
    a_norm = str(Path(a).expanduser()).replace("\\", "/").lower()
    b_norm = str(Path(b).expanduser()).replace("\\", "/").lower()
    if a_norm == b_norm:
        return True
    return a_norm.endswith(b_norm) or b_norm.endswith(a_norm)


def _check_scaffold_roots(store: Path) -> list[str]:
    """Return the ordered list of scaffold roots absent from ``store``.

    Empty list = fully seeded. Missing file / unparseable file both
    surface as "everything missing"; the caller distinguishes by
    checking ``store.exists()`` / catching TerseError beforehand.
    """
    import terse_py
    if not store.exists():
        return list(scaffold_root_names())
    try:
        tree = terse_py.parse(store.read_text(encoding="utf-8"))
    except terse_py.TerseError:
        return list(scaffold_root_names())
    present = {r.display_name for r in tree.roots}
    return [n for n in scaffold_root_names() if n not in present]


def wire_memory(
    paths: MemoryPaths,
    *,
    namespace: str = DEFAULT_NAMESPACE,
    ensure: bool = True,
    dry_run: bool = False,
    addendum: str = PRIMER_ADDENDUM,
) -> WireReport:
    """Ensure store + map + install primer stanza via ``terse-mcp``.

    ``ensure`` runs :func:`ensure_memory` first so a fresh install
    can ``wire`` without a separate ``init`` (and self-heals partial
    scaffolds). ``dry_run`` reports what would happen without
    touching disk or config.

    Change-detection: ``map`` and ``primer`` are invoked ONLY when
    the current state differs from the target. Set
    ``report.mapping_changed`` / ``report.primer_changed`` for the
    restart-host notice.
    """
    try:
        ns = validate_namespace(namespace)
    except ValueError as e:
        report = WireReport(
            ok=False, namespace=namespace, store=paths.store,
        )
        report.errors.append(str(e))
        return report

    report = WireReport(
        ok=False,
        namespace=ns,
        store=paths.store,
        store_existed=paths.store.exists(),
    )

    mcp = find_terse_mcp()
    report.terse_mcp_path = mcp
    if mcp is None:
        report.errors.append(
            "terse-mcp is not on PATH. Install it first "
            "(`pip install terse-mcp`), then re-run "
            "`terse-memory wire`. The memory product talks to the "
            "same MCP server as other TERSE namespaces."
        )
        return report

    if ensure and not dry_run:
        try:
            result = ensure_memory(paths)
        except Exception as e:
            report.errors.append(f"init failed: {e}")
            return report
        report.store_created = result.created
        report.added_roots = list(result.added_roots)
        if result.created:
            report.messages.append(
                f"seeded store ({len(result.added_roots)} roots): "
                f"{paths.store}"
            )
        elif result.added_roots:
            report.messages.append(
                f"extended store (+{', '.join(result.added_roots)}): "
                f"{paths.store}"
            )
        else:
            report.messages.append(f"store ready: {paths.store}")
    elif not paths.store.exists() and not dry_run:
        report.errors.append(
            f"no store at {paths.store}. Run: terse-memory init "
            f"--store {paths.store}"
        )
        return report
    elif dry_run and not paths.store.exists():
        report.messages.append(
            f"would create store at {paths.store} (ensure)"
        )

    store_abs = str(paths.store.resolve(strict=False))
    if dry_run:
        report.messages.append(f"would run: terse-mcp map {ns} {store_abs}")
        report.messages.append(
            f"would run: terse-mcp primer {ns} <{len(addendum)}-char "
            "addendum>"
        )
        report.ok = True
        return report

    # Read current state so we can skip no-op calls (and know whether
    # the operator needs a host restart).
    current_mapping = _read_current_mapping(mcp)
    current_target = current_mapping.get(ns)
    if current_target is not None and _paths_equal(current_target, store_abs):
        report.mapped = True
        report.mapping_changed = False
        report.messages.append(
            f"mapping already correct: {ns} = {current_target}"
        )
    else:
        map_proc = _run([mcp, "map", ns, store_abs])
        report.map_output = (
            (map_proc.stdout or "") + (map_proc.stderr or "")
        )
        if map_proc.returncode != 0:
            report.errors.append(
                f"terse-mcp map failed (exit {map_proc.returncode}): "
                f"{report.map_output.strip() or '(no output)'}"
            )
            return report
        report.mapped = True
        report.mapping_changed = True
        report.messages.append(f"mapped {ns!r} -> {store_abs}")
        if map_proc.stdout.strip():
            report.messages.append(map_proc.stdout.strip())

    current_primer = _read_current_primer(mcp, ns)
    if current_primer == addendum:
        report.primer_installed = True
        report.primer_changed = False
        report.messages.append("primer stanza already correct")
    else:
        primer_proc = _run([mcp, "primer", ns, addendum])
        report.primer_output = (
            (primer_proc.stdout or "") + (primer_proc.stderr or "")
        )
        if primer_proc.returncode != 0:
            report.errors.append(
                f"terse-mcp primer failed (exit "
                f"{primer_proc.returncode}): "
                f"{report.primer_output.strip() or '(no output)'}"
            )
            return report
        report.primer_installed = True
        report.primer_changed = True
        report.messages.append(f"installed primer stanza for {ns!r}")
        if primer_proc.stdout.strip():
            report.messages.append(primer_proc.stdout.strip())

    report.ok = True
    return report


def doctor(
    paths: MemoryPaths, *, namespace: str = DEFAULT_NAMESPACE,
) -> WireReport:
    """Non-mutating health check.

    Checks: ``terse-mcp`` on PATH; store file exists, parses, and
    carries every scaffold root; the ``memory`` namespace maps to
    this store; primer stanza is installed AND matches the addendum
    shipped with this version.

    Every error line carries its exact remediation command so the
    operator (or agent) can just run it and re-check.
    """
    import terse_py

    try:
        ns = validate_namespace(namespace)
    except ValueError as e:
        r = WireReport(ok=False, namespace=namespace, store=paths.store)
        r.errors.append(str(e))
        return r

    report = WireReport(
        ok=True,
        namespace=ns,
        store=paths.store,
        store_existed=paths.store.exists(),
    )

    mcp = find_terse_mcp()
    report.terse_mcp_path = mcp
    if mcp is None:
        report.ok = False
        report.errors.append(
            "terse-mcp not on PATH. "
            "Run: pip install terse-mcp"
        )
    else:
        report.messages.append(f"terse-mcp found: {mcp}")

    # Store existence + parseability + scaffold coverage.
    parseable = False
    if not paths.store.exists():
        report.ok = False
        report.errors.append(
            f"store missing: {paths.store}. "
            f"Run: terse-memory init --store {paths.store}"
        )
    else:
        try:
            terse_py.parse(paths.store.read_text(encoding="utf-8"))
            parseable = True
            size = paths.store.stat().st_size
            report.messages.append(
                f"store parses ({size} bytes): {paths.store}"
            )
        except terse_py.TerseError as e:
            report.ok = False
            report.errors.append(
                f"store failed to parse: {e}. "
                "Back the file up and re-run: terse-memory init "
                f"--store {paths.store} "
                "(init refuses to overwrite an unparseable store, so "
                "you'll need to move the bad file aside first)."
            )

    if parseable:
        missing = _check_scaffold_roots(paths.store)
        report.missing_scaffold_roots = missing
        if missing:
            report.ok = False
            report.errors.append(
                f"scaffold incomplete; missing root(s): "
                f"{', '.join(missing)}. "
                f"Run: terse-memory init --store {paths.store}"
            )
        else:
            report.messages.append(
                "scaffold complete (7/7 roots present)"
            )

    if mcp is None:
        return report

    mapping = _read_current_mapping(mcp)
    store_abs = str(paths.store.resolve(strict=False))
    current_target = mapping.get(ns)
    if current_target is None:
        report.ok = False
        report.errors.append(
            f"namespace {ns!r} is not mapped. "
            f"Run: terse-memory wire --store {paths.store}"
        )
    elif not _paths_equal(current_target, store_abs):
        report.ok = False
        report.errors.append(
            f"namespace {ns!r} is mapped to a different path: "
            f"{current_target} (expected {paths.store}). "
            f"Run: terse-memory wire --store {paths.store}"
        )
    else:
        report.mapped = True
        report.messages.append(f"map: {ns} = {current_target}")

    current_primer = _read_current_primer(mcp, ns)
    if current_primer is None:
        report.ok = False
        report.errors.append(
            f"no primer addendum for namespace {ns!r}. "
            f"Run: terse-memory wire --store {paths.store}"
        )
    elif current_primer != PRIMER_ADDENDUM:
        report.primer_installed = True
        # Text differs (older version, hand-edited). Non-fatal; note
        # it. Wire will overwrite on the next run.
        report.messages.append(
            "primer: stanza present but differs from the shipping "
            f"addendum ({len(current_primer)} chars on disk vs "
            f"{len(PRIMER_ADDENDUM)} shipped). "
            f"Run to refresh: terse-memory wire --store {paths.store}"
        )
    else:
        report.primer_installed = True
        report.messages.append(
            f"primer: stanza present ({len(current_primer)} chars, "
            "matches shipping addendum)"
        )

    return report
