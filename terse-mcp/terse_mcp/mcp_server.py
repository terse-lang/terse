"""TERSE MCP Server — single-tool middleware around ``terse-py``.

Governing principle (namespaces + AI surface):

    The MCP tool surface must NEVER expose disk or filename information
    to the LLM: no paths, no filenames, no drive letters — in tool
    params, tool results, resource text, or the FastMCP instructions
    handshake. The AI speaks only "namespace" vocabulary. Operators get
    paths via ``terse-mcp where`` / the operator log.

For each tool call, ``terse-mcp`` runs ``terse-py --format=plain`` as a
subprocess and reads ``stdout`` / ``stderr`` / ``exit code`` as three
structurally-separated channels, then packs them into the MCP response.

Why channels and not the tagged envelope:

The CLI's ``--format=tagged`` packs three streams into a single stdout
payload using ``<SYSTEM MESSAGES>`` / ``<OUTPUT>`` / ``<ERRORS>`` tags.
That works for human users piping the CLI, but on the MCP path it would
let arbitrary state content (which can legitimately contain literal
``<OUTPUT>...</OUTPUT>`` text) confuse a tag-parser. Reading three
discrete OS-level streams sidesteps that injection vector entirely.

Disembodiment on system errors:

When ``terse-py`` exits 2 (system error: missing file, lock timeout,
unhandled OSError), its plain-mode stderr legitimately leaks host
detail — paths, errnos — for the human operator. terse-mcp must NOT
forward that to the AI. We substitute a fixed opaque message and the
real stderr goes to the local log file only.

Namespaces (server-side only, never surfaced by name → disk):

* ``default`` (or an omitted param) → the operator-configured state
  file (``<home_root>/state.terse`` unmapped, or the ``[namespaces]
  default = "..."`` target).
* any operator-mapped token → its ``[namespaces]`` target on disk
  (may live anywhere; the mapping IS the operator's consent).
* any other lowercase token → ``<home_root>/stores/<ns>.terse``. The
  ``stores/`` subdir keeps namespaced files from colliding with
  ``state.terse`` / ``mcp.log`` / ``.lock`` sidecars in the home root.
* Validation runs BEFORE any path resolution so an invalid token can
  never leak a resolved path in an error message.
* A containment assertion runs AFTER resolution as defense-in-depth:
  a derived (unmapped) path must equal the operator-configured
  ``state_file`` or be strictly inside ``<home_root>/stores/``. Mapped
  paths are exempted by design (see :func:`_assert_contained`).

Single-tool surface:

Only two tools are wired: ``terse_command(declarations, queries,
namespace)`` and ``terse_info``. Both channels of ``terse_command``
are optional strings; presence detection (empty / whitespace-only /
``//``-comment-only queries) happens at this layer so terse-py never
receives an empty stdin that would surface as its rc=2 opaque
"no queries provided" message.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import importlib.resources as _resources
import logging
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Importing terse_py at module load proves it's installed and importable
# in this interpreter — replaces the previous eager subprocess
# verification. terse-py is a declared dependency, so this should always
# succeed; if it doesn't, FastMCP startup fails loudly, which is what we
# want. The direct symbols back the terse_info builder.
from terse_py import Container, Object, StateTree, dumps

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from .config import (
    NAMESPACE_RE as _CONFIG_NAMESPACE_RE,
    ConfigError,
    TerseMcpConfig,
    default_home_root,
    ensure_home_root,
    load_config,
    read_namespace_mapping_from_toml,
    read_primer_map_from_toml,
    resolve_home_root,
    write_namespace_mapping_to_toml,
    write_primer_map_to_toml,
    _PRIMER_MAX_CHARS,
)
from .primer import build_primer
from .register import add_register_subparser


_SYS_OPAQUE_MESSAGE = (
    "TERSE_SYS_001 — A critical system-level error occurred while "
    "running terse-py. The operator log has details. Notify the user."
)


# FastMCP construction is deferred into ``main()`` so the server's
# ``instructions=`` handshake can carry the primer text rendered with the
# operator-supplied label / description. The tool functions below stay
# as plain Python callables and are registered onto the instance via
# ``mcp.add_tool(...)`` at boot time; this keeps them importable for the
# test suite (which calls them directly without going through the MCP
# wire).
_config: TerseMcpConfig | None = None
_log = logging.getLogger("terse_mcp")


# ---------------------------------------------------------------------------
# Namespace validation + path resolution
# ---------------------------------------------------------------------------
#
# The regex is deliberately narrow. It rejects:
#
# * uppercase       — Windows filenames are case-insensitive; allowing
#                     ``Foo`` would alias ``foo`` on Windows but not on
#                     Linux, breaking isolation on one platform silently.
# * dots            — no ``..``, no path traversal, no extension games
#                     (``.terse`` is added by the resolver, not the AI).
# * path separators — ``/`` and ``\`` are the direct traversal vectors.
# * leading ``-``   — would be swallowed as an argparse-style flag if a
#                     namespace ever leaked into a command line.
# * leading ``_``   — mirrors many "private" conventions; reserved for
#                     future server-owned namespaces if we ever need
#                     them.
# * empty string    — no default-by-empty; ``default`` is the explicit
#                     spelling.
# * over 64 chars   — an arbitrary but sane filename budget on every
#                     supported filesystem.
# Anchors are ``\A`` / ``\Z`` (not ``^`` / ``$``) on purpose. In default
# (non-MULTILINE) mode, ``$`` matches end-of-string *or* right before a
# trailing ``\n`` — which would let a token like ``"foo\n"`` sneak past
# validation and reach path resolution as ``foo\n.terse``.
_NAMESPACE_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")

_NAMESPACE_RULE_TEXT = (
    "namespace must match ^[a-z0-9][a-z0-9_-]{0,63}$ (lowercase letters, "
    "digits, hyphens, underscores; first char alphanumeric; 1-64 chars). "
    "Reserved: 'default'."
)


# Absence markers ignored when detecting whether the ``queries`` channel
# carries content: ``//`` comment lines and pure whitespace. If every
# non-blank line of the payload matches this pattern the queries channel
# is considered absent — the same treatment as an omitted / empty
# parameter — so terse-py's ``query`` subcommand never sees an empty
# queries list (which would surface as its opaque rc=2 message).
_COMMENT_LINE_RE = re.compile(r"^\s*//")


class _NamespaceError(Exception):
    """Raised by the namespace validator; carries an AI-safe message.

    The message names the offending token literally but NEVER contains
    a filesystem path — the whole point of validating before resolution.
    """


def _validate_namespace(ns: str) -> str:
    """Return ``ns`` unchanged if it is a valid namespace token.

    Raises :class:`_NamespaceError` with an AI-safe message otherwise.
    The offending token is included verbatim so the AI can self-correct;
    no resolved path can appear in the message because validation runs
    before path resolution.
    """
    if not isinstance(ns, str):
        # FastMCP already type-checks, but this stays defensive against
        # direct in-process calls (tests, future integrations). Cite the
        # rule text but NEVER interpolate the offending value — a
        # non-string could stringify into anything (repr of a Path, a
        # dict with paths inside, etc.).
        raise _NamespaceError(
            f"invalid namespace (not a string). {_NAMESPACE_RULE_TEXT}"
        )
    if not _NAMESPACE_RE.match(ns):
        # Show the token verbatim in single quotes so the AI can diff it
        # against the rule without any ambiguity. No path text appears —
        # validation runs before path resolution.
        raise _NamespaceError(
            f"invalid namespace {ns!r}. {_NAMESPACE_RULE_TEXT}"
        )
    return ns


def _resolve_store_path(ns: str) -> Path:
    """Resolve a validated namespace to its on-disk state file.

    Resolution order:

    1. If ``ns`` is in :attr:`TerseMcpConfig.namespace_map` (the
       operator declared it in ``config.toml``'s ``[namespaces]``
       table), use the mapped path. The mapping is the operator's
       consent — the containment guard exempts it by design.
    2. ``default`` (the reserved token) maps to
       :attr:`TerseMcpConfig.state_file`, which itself is either the
       mapped ``default`` value or ``<home_root>/state.terse``.
    3. Anything else maps to the conventional
       ``<home_root>/stores/<ns>.terse`` under the home root — and
       that derived path is still guarded by :func:`_assert_contained`.

    Precondition: ``ns`` has already been through
    :func:`_validate_namespace`. Postcondition (enforced separately):
    the return value is either mapped-and-normalized, the
    operator-configured ``state_file``, or strictly inside
    ``<home_root>/stores/``.
    """
    assert _config is not None, "_config must be loaded before tool calls"
    mapped = _config.namespace_map.get(ns)
    if mapped is not None:
        return mapped
    if ns == "default":
        return _config.state_file
    return _config.home_root / "stores" / f"{ns}.terse"


def _is_mapped(ns: str) -> bool:
    """Return whether ``ns`` is operator-mapped in ``config.toml``."""
    assert _config is not None, "_config must be loaded before tool calls"
    return ns in _config.namespace_map


def _assert_contained(path: Path, *, mapped: bool = False) -> None:
    """Defense-in-depth: prove a resolved store path lives where it should.

    ``_validate_namespace`` already rejects every traversal vector we
    know how to name. This assertion catches the class of bug where a
    future refactor weakens the regex or the resolver — a derived
    (unmapped) path must be exactly :attr:`TerseMcpConfig.state_file`
    (the default-namespace target) or strictly inside
    ``<home_root>/stores/`` (every non-default namespace's target).

    Mapped paths are EXEMPT by design: the operator declared them in
    ``config.toml``, which IS the trust boundary — pointing a store
    anywhere on disk is the feature. Callers still pass mapped paths
    through this function with ``mapped=True`` so the path can be
    ``resolve()``d (symlinks, ``..``) before it reaches a subprocess;
    an unresolvable mapped path is still a containment violation.

    Both sides are compared as absolute, symlink-resolved paths so a
    symlinked home root doesn't produce a spurious mismatch. A
    violation raises :class:`_NamespaceError` with an AI-safe message
    (no path text) — the AI's next move is to ask the operator; the
    real path lands only in the operator log.
    """
    assert _config is not None, "_config must be loaded before tool calls"
    try:
        resolved = path.resolve(strict=False)
    except OSError:
        _log.error("containment: path resolution failed for %r", path)
        raise _NamespaceError(
            "TERSE_SYS_002 — store path failed containment check; "
            "the operator log has details."
        )
    if mapped:
        # Operator-trusted. Normalize + return; no wrapping guard —
        # that IS the point of the mapping table.
        return
    try:
        allowed_state = _config.state_file.resolve(strict=False)
        allowed_stores = (_config.home_root / "stores").resolve(strict=False)
    except OSError:
        _log.error("containment: root resolution failed")
        raise _NamespaceError(
            "TERSE_SYS_002 — store path failed containment check; "
            "the operator log has details."
        )
    if resolved == allowed_state:
        return
    if resolved.is_relative_to(allowed_stores):
        return
    _log.error(
        "containment: rejected path %r (allowed: %r or under %r)",
        resolved, allowed_state, allowed_stores,
    )
    raise _NamespaceError(
        "TERSE_SYS_002 — store path failed containment check; "
        "the operator log has details."
    )


def _list_existing_stores() -> list[tuple[str, Path]]:
    """Enumerate the (name, path) pairs of every store known to the info tool.

    Inventory = union of two sources, ``default`` always first:

    * Every entry in :attr:`TerseMcpConfig.namespace_map` (operator
      mappings) — surfaced even when the target file is missing so an
      operator's declared intent is always visible; the terse_info
      builder marks missing entries with the ``absent`` flag.
    * Every ``.terse`` file under ``<home_root>/stores/`` whose stem
      passes the wire regex — the conventional layout. Files whose
      names couldn't survive validation are skipped; the AI could not
      legally spell them back to us.

    Duplicates (a mapped token that also has a conventional file) are
    collapsed to the mapped entry — the mapping wins by design. The
    result is deterministic (``default`` first, everything else sorted
    lexicographically by name).

    Returning ``(name, path)`` pairs (rather than pre-rendered dicts)
    lets the caller build whatever shape it needs — the TERSE builder
    in ``terse_info`` reads absence off ``path.exists()`` directly.
    """
    assert _config is not None, "_config must be loaded before tool calls"

    collected: dict[str, Path] = {"default": _config.state_file}
    for token, mapped_path in _config.namespace_map.items():
        collected[token] = mapped_path

    stores_dir = _config.home_root / "stores"
    if stores_dir.is_dir():
        for path in sorted(stores_dir.iterdir()):
            if not (path.is_file() and path.suffix == ".terse"):
                continue
            name = path.stem
            if not _NAMESPACE_RE.match(name) or name == "default":
                continue
            collected.setdefault(name, path)

    # Sort everything except `default`, then prepend `default`.
    default_path = collected.pop("default")
    entries: list[tuple[str, Path]] = [("default", default_path)]
    for name in sorted(collected):
        entries.append((name, collected[name]))
    return entries


def _namespace_object(name: str, path: Path) -> Object:
    """Build one ``Namespaces`` child Object for the ``terse_info`` tree.

    Present store → ``name(size bytes: N; modified: YYYY-MM-DDTHH:MM:SS)``.
    Missing store → ``name(absent)`` — TERSE has no null, so absence is a
    flag rather than a size-0 / modified-null identifier soup. The
    ``modified`` value is a naive UTC ``datetime`` so terse-py's
    canonical ISO formatter emits it without fractional seconds or an
    offset marker (both would fail to re-lex as a TERSE date literal).
    """
    obj = Object(display_name=name)
    if path.exists():
        stat = path.stat()
        obj.set_identifier("size bytes", stat.st_size)
        obj.set_identifier(
            "modified",
            _dt.datetime.fromtimestamp(
                stat.st_mtime, tz=_dt.timezone.utc,
            ).replace(tzinfo=None),
        )
    else:
        obj.add_flag("absent")
    return obj


def _build_info_tree(entries: list[tuple[str, Path]]) -> StateTree:
    """Assemble the ``terse_info`` state tree from a namespace list.

    Modeling choices (see commit for full rationale):

    * ``label`` and ``allow_namespace_create`` sit as identifier
      attributes on the root — atomic identity/policy fields of the
      store belong on the store's own node, not as pseudo-objects.
    * ``description`` becomes the root container's TEXT body when set —
      it can be prose, and TERSE has a first-class TEXT slot for prose
      right after the header.
    * Unset ``label`` / ``description``: TERSE has no null, so unset
      fields are omitted entirely (documented in the tool's description).
    * Namespaces are things → objects under ``## Namespaces``.
    """
    assert _config is not None, "_config must be loaded before tool calls"
    tree = StateTree()
    root = Container(display_name="Terse Info", depth=1)
    if _config.label is not None:
        root.set_identifier("label", _config.label)
    root.set_identifier(
        "allow_namespace_create", _config.allow_namespace_create,
    )
    if _config.description is not None:
        root.text = _config.description
    namespaces = Container(display_name="Namespaces", depth=2)
    for name, path in entries:
        namespaces.add_child(_namespace_object(name, path))
    root.add_child(namespaces)
    tree.add_root(root)
    return tree


def _protocol_error(message: str) -> CallToolResult:
    """Build a protocol-style error result (``isError=True``).

    Used for validator failures and other AI-fixable input problems.
    The content block carries ``message`` verbatim; ``_meta.terse``
    stays consistent with the shell-out error shape so downstream
    callers can branch uniformly.
    """
    return CallToolResult(
        content=[TextContent(type="text", text=message)],
        isError=True,
        **{"_meta": {
            "terse": {
                "output": "",
                "errors": message,
                "system": "",
                "returncode": 1,
            }
        }},
    )


def _setup_logging(log_file: Path) -> None:
    """Wire the ``terse_mcp`` logger to write to ``log_file``.

    Best-effort: if the log file cannot be opened, the server keeps
    running silently rather than crashing the operator's session.
    """
    _log.setLevel(logging.INFO)
    # Clear any pre-existing handlers (re-init under tests).
    for h in list(_log.handlers):
        _log.removeHandler(h)
    try:
        handler = logging.FileHandler(log_file, encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    _log.addHandler(handler)


@dataclass
class _PhaseResult:
    """Raw structured output of one ``terse-py`` subprocess invocation.

    Only ``_run_terse_phase`` produces these; higher-level builders
    consume them to assemble ``CallToolResult`` payloads. Keeping the
    raw fields off the wire lets callers decide whether a system-error
    scrub applies (declarations-only invocations surface the opaque
    message immediately; two-channel invocations record the
    declarations phase's error state per-phase and skip the queries
    phase).
    """
    output: str
    errors: str        # raw stderr (safe on rc in {0,1}; blanked on rc==2)
    returncode: int
    is_system_error: bool  # rc==2, timeout, spawn failure, or unexpected rc


def _run_terse_phase(
    args: list[str], stdin_text: str | None = None,
) -> _PhaseResult:
    """Invoke terse-py once and return the three channels as structured data.

    Branches on the subprocess exit code:

    - ``0`` → success (``stdout`` = body, ``stderr`` = warnings).
    - ``1`` → protocol error (``stderr`` = diagnostic the AI can act on).
    - ``2`` or timeout / spawn failure / unexpected rc → system error.
      The real ``stderr`` may legitimately carry host detail (paths,
      errnos) for the human operator, so it is scrubbed here — the raw
      text lands in the operator log only — and ``errors`` is set to
      the empty string. Callers may surface the opaque
      ``TERSE_SYS_001`` substitute on top.
    """
    assert _config is not None, "_config must be loaded before tool calls"
    cmd = list(_config.terse_invocation) + ["--format=plain"] + args
    try:
        result = subprocess.run(
            cmd,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_config.timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        _log.error(
            "terse-py timed out after %ss (cmd=%s)",
            _config.timeout_seconds, cmd[:-len(args) - 1] + ["..."],
        )
        return _PhaseResult(output="", errors="", returncode=-1,
                            is_system_error=True)
    except FileNotFoundError as e:
        _log.exception("terse-py not callable: %s", e)
        return _PhaseResult(output="", errors="", returncode=-1,
                            is_system_error=True)

    rc = result.returncode
    stdout = result.stdout or ""
    stderr = result.stderr or ""

    if rc in (0, 1):
        return _PhaseResult(output=stdout, errors=stderr, returncode=rc,
                            is_system_error=False)

    # rc == 2, or any unexpected non-zero code → system error. The real
    # stderr may legitimately contain host paths / errno text for the
    # human CLI user — never forward it to the AI surface.
    _log.error("terse-py system error rc=%d stderr=%r", rc, stderr)
    return _PhaseResult(output=stdout, errors="", returncode=rc,
                        is_system_error=True)


def _phase_meta(phase: _PhaseResult) -> dict:
    """Structured ``_meta.terse.declarations`` / ``_meta.terse.queries`` block.

    Mirrors the flat pre-0.3.0 fields (``output``, ``errors``, ``system``,
    ``returncode``) — one nested block per phase actually run — so
    downstream tooling that already reads the flat shape can adopt the
    two-channel shape by re-pointing at ``.declarations`` / ``.queries``
    without changing its field vocabulary.
    """
    return {
        "output": phase.output,
        "errors": phase.errors,
        "system": _SYS_OPAQUE_MESSAGE if phase.is_system_error else "",
        "returncode": phase.returncode,
    }


def _build_two_channel_result(
    decl: _PhaseResult | None, q: _PhaseResult | None,
) -> CallToolResult:
    """Assemble the ``CallToolResult`` for a ``terse_command`` invocation.

    Response shape (see the module docstring and README for the
    published contract):

    * Primary content block — the queries output when the queries phase
      ran, else the empty declarations-phase stdout. On a
      declarations-phase system error the primary block is the opaque
      ``TERSE_SYS_001`` message and the queries phase is skipped.
    * Additional blocks — warnings / diagnostics from either phase, in
      declarations-then-queries order. A rc=1 declarations still runs
      the queries phase (lenient partial apply landed something on
      disk) so the AI sees the diagnostics AND the queries result.
    * ``isError`` — true if either phase errored (protocol or system).
    * ``_meta.terse`` — extends the pre-0.3.0 flat shape with nested
      ``declarations`` and ``queries`` blocks. The flat fields mirror
      whichever phase produced the primary content block so
      single-channel consumers keep working.

    ``decl`` is ``None`` when the caller supplied only ``queries``;
    ``q`` is ``None`` when the caller supplied only ``declarations`` or
    when the declarations phase hit a system error.
    """
    if decl is not None and decl.is_system_error:
        primary = _SYS_OPAQUE_MESSAGE
        extras: list[str] = []
        assert q is None, "queries phase must be skipped on declarations system error"
    elif q is not None:
        primary = q.output
        extras = []
        if decl is not None and decl.errors.strip():
            extras.append(decl.errors)
        if q.errors.strip():
            extras.append(q.errors)
    else:
        # declarations-only, non-system-error path — commands never
        # return results, so the primary block is the (typically empty)
        # apply stdout. Warnings still ride along as extras.
        assert decl is not None, "at least one phase must have run"
        primary = decl.output
        extras = []
        if decl.errors.strip():
            extras.append(decl.errors)

    content: list[TextContent] = [TextContent(type="text", text=primary)]
    for text in extras:
        content.append(TextContent(type="text", text=text))

    is_error = (
        (decl is not None and (decl.is_system_error or decl.returncode == 1))
        or (q is not None and (q.is_system_error or q.returncode == 1))
    )

    # Flat mirror for pre-0.3.0 consumers. When the queries phase ran
    # (with or without a declarations-phase error), it produced the
    # primary block, so the flat fields reflect the queries phase.
    # Otherwise the declarations phase drove everything.
    if q is not None:
        mirror = q
    else:
        assert decl is not None
        mirror = decl
    meta = {
        "output": "" if mirror.is_system_error else mirror.output,
        "errors": mirror.errors,
        "system": _SYS_OPAQUE_MESSAGE if mirror.is_system_error else "",
        "returncode": mirror.returncode,
        "declarations": _phase_meta(decl) if decl is not None else None,
        "queries": _phase_meta(q) if q is not None else None,
    }

    return CallToolResult(
        content=content,
        isError=is_error,
        **{"_meta": {"terse": meta}},
    )


def _missing_ns_hint() -> str:
    """Return the policy-aligned tail for 'namespace does not exist'.

    When auto-create is on, the AI can materialize the store itself by
    writing to it; when off, the AI must ask the operator (either to
    create the store, or to flip the policy). Keeping the hint aligned
    with the active mode means the AI doesn't try the wrong recovery
    path.
    """
    assert _config is not None, "_config must be loaded before tool calls"
    if _config.allow_namespace_create:
        return "it is created on first write via terse_command"
    return (
        "The terse namespace must be created first in order to use — "
        "ask the operator to create it (or to enable automatic "
        "namespace creation)"
    )


def _channel_present(text: str | None) -> bool:
    """Detect whether a raw channel string carries actionable content.

    A channel is ABSENT if it is ``None`` or has no non-whitespace
    characters. For the queries channel only, ``//`` comment lines also
    do not count (see :func:`_queries_present`) — declarations pass
    through this general check.

    Handling absence at the MCP layer means terse-py never receives an
    empty stdin that its ``query`` subcommand would surface as an
    opaque rc=2 message.
    """
    return text is not None and bool(text.strip())


def _queries_present(text: str | None) -> bool:
    """Detect whether the queries channel carries at least one ``?`` line.

    A comment-only payload (``//`` lines, whitespace) does NOT count as
    present — feeding it to ``terse-py query`` would exit rc=2 with the
    opaque "no queries provided" message. Any non-comment,
    non-whitespace line makes the channel present; validation of the
    ``?`` syntax itself stays with terse-py.
    """
    if text is None:
        return False
    for line in text.splitlines():
        if not line.strip():
            continue
        if _COMMENT_LINE_RE.match(line):
            continue
        return True
    return False


def terse_command(
    declarations: str | None = None,
    queries: str | None = None,
    namespace: str = "default",
) -> CallToolResult:
    """Apply TERSE mutations and/or run discovery queries against a store.

    A single ``terse_command`` call carries **two optional channels**:
    ``declarations`` for mutations, and ``queries`` for discovery reads
    (one or more ``?`` expressions, one per line, ``//`` comments
    allowed). Both channels are multiline strings; at least one must be
    supplied. When both are present, ``declarations`` always runs
    first and ``queries`` runs AFTER, against the same namespace.

    **Declarations are fire-and-forget.** A declaration that parses
    ALWAYS applies — without exception. Do not re-query to "confirm" a
    write. A syntax error is returned on the tool path; fix and
    resubmit. Parsable state that was already loaded remains loaded.

    **Queries are for discovery only** (answer a question, cold
    orientation, recovery) — not write verification. Prefer
    declarations-only calls when you are only mutating. Prefer
    queries-only (or targeted queries) when you need to find
    information. You may still combine both channels when a turn
    truly needs a write *and* an unrelated discovery read; never
    attach queries solely to prove a declaration landed.

    Commands never return results of their own — the ``queries`` channel
    is the only content-bearing read path in this call (errors on
    declarations still surface). Batch every mutation for a turn into
    one ``declarations`` payload.

    Under the hood the two channels map to two ``terse-py`` CLI verbs
    in order: ``apply`` for the declarations channel, then (if provided)
    ``query`` for the queries channel. The two are separate subprocesses
    against the same file on disk; on a local store the atomic rename
    that finalizes ``apply`` gives the ``query`` a consistent read
    (the between-process race is acceptable for the single-user
    workflow this server targets).

    Channel-presence rules (evaluated at this layer before any
    subprocess spawn):

    * A channel is ABSENT if omitted, ``None``, empty, or whitespace-only.
    * ``queries`` is also ABSENT if only ``//`` comment lines remain
      after filtering (feeding that to terse-py would surface as the
      opaque "no queries provided" system error).
    * Both channels absent is a protocol error — "at least one channel
      required: pass declarations (mutations), queries (reads), or both."

    Auto-create only fires when the ``declarations`` channel is present.
    A queries-only call against a missing non-default namespace returns
    a protocol error regardless of ``allow_namespace_create`` — reads
    should never materialize storage.

    Error handling per phase:

    * Declarations-phase protocol error (rc=1, e.g. TERSE001 syntax
      violation): terse-py is lenient — partial mutations still land
      on disk. The queries phase runs anyway so the caller sees
      *what actually landed*. The response carries both the
      diagnostics AND the queries result, with ``isError=true``.
    * Declarations-phase system error (rc=2, timeout, unexpected rc):
      the opaque ``TERSE_SYS_001`` message replaces both the content
      body and the ``_meta.terse.declarations.system`` field. The
      queries phase is skipped.
    * Queries-phase errors surface as usual (rc=1 diagnostic, rc=2
      opaque). ``isError`` is true if either phase errored.

    ``namespace`` picks which store to write / read. Omitted (or
    ``"default"``) targets the operator-configured state file — always
    available, even at zero config. Any other lowercase token targets
    an independent per-namespace store. When the target namespace does
    not exist and ``allow_namespace_create=True``, the store is
    auto-created on first write (declarations-present only); when the
    policy is off (the default), a hard protocol error is returned
    before either phase runs.

    In-document ``?`` lines inside the declarations text keep their
    in-place state-copy mutation semantics (expansion under the
    enclosing container). They are a mutation mechanism, NOT a read
    channel, and never return results. Use the ``queries`` parameter
    for reads.
    """
    has_decl = _channel_present(declarations)
    has_q = _queries_present(queries)
    if not has_decl and not has_q:
        return _protocol_error(
            "at least one channel required: pass declarations "
            "(mutations), queries (reads), or both."
        )

    try:
        ns = _validate_namespace(namespace)
    except _NamespaceError as e:
        return _protocol_error(str(e))
    mapped = _is_mapped(ns)
    try:
        store = _resolve_store_path(ns)
        _assert_contained(store, mapped=mapped)
    except _NamespaceError as e:
        return _protocol_error(str(e))
    if not store.exists() and ns != "default":
        # Auto-create only fires when writing — a queries-only call
        # against a missing namespace is always an error.
        if not has_decl:
            return _protocol_error(
                f"namespace {ns!r} does not exist. {_missing_ns_hint()}."
            )
        # A mapped namespace is auto-writable — the operator consented
        # by mapping it in config.toml. An unmapped namespace still
        # respects the ``allow_namespace_create`` policy.
        if not mapped and not _config.allow_namespace_create:
            return _protocol_error(
                f"namespace {ns!r} does not exist. {_missing_ns_hint()}."
            )
        # Auto-create the parent + empty file on first write. The
        # ``default`` branch is exempted above because default is
        # materialized at boot; touching it here would be redundant.
        store.parent.mkdir(parents=True, exist_ok=True)
        store.touch()

    decl_phase: _PhaseResult | None = None
    q_phase: _PhaseResult | None = None

    if has_decl:
        decl_phase = _run_terse_phase(
            [
                "apply", "-i", str(store),
                "--lock-timeout", str(_config.lock_timeout_seconds),
                "-",
            ],
            stdin_text=declarations,
        )
        # On a declarations-phase system error, skip the queries phase
        # entirely — a query against a store we couldn't safely apply
        # against is not a useful signal, and running it would double
        # the risk of leaking host detail through some other rc=2 path.
        if decl_phase.is_system_error:
            return _build_two_channel_result(decl_phase, None)

    if has_q:
        q_phase = _run_terse_phase(
            ["query", str(store), "--queries-file", "-"],
            stdin_text=queries,
        )

    return _build_two_channel_result(decl_phase, q_phase)


def terse_info(namespace: str | None = None) -> CallToolResult:
    """Report the connected TERSE store's identity and namespace inventory.

    Returns one ``TextContent`` block whose text is a TERSE document
    (dogfood: the introspection tool answers in its own language,
    which also gives every response a round-trip conformance guarantee).
    Shape::

        # Terse Info(label: "…"; allow_namespace_create: false)
        "operator-supplied description, when set"
        ## Namespaces
        default(size bytes: 552; modified: 2026-07-10T04:20:28)
        proj-x(absent)

    Fields:

    - ``label`` — operator-supplied identity; **omitted entirely when
      unset** (TERSE has no null).
    - ``description`` — operator-supplied prose; emitted as the root
      container's TEXT body when set, omitted otherwise.
    - ``allow_namespace_create`` — bool. When ``true`` the session may
      create new namespaces implicitly by writing to them; when
      ``false`` (the default), the AI must ask the operator to create
      a namespace before use.
    - ``## Namespaces`` — one child object per known store, ``default``
      first. Present stores carry ``size bytes:`` and ``modified:``
      (ISO 8601 datetime, UTC); a store the wire probes but that does
      not yet exist carries the ``absent`` flag.

    When ``namespace`` is supplied, the ``Namespaces`` container holds
    exactly that one entry. Invalid namespace tokens return a
    protocol-style (``isError=True``) error — unchanged from the JSON
    era. A valid but nonexistent namespace surfaces as ``name(absent)``
    so an agent can confirm "not there yet" without a separate probe.

    Disk vocabulary — home root, state file path, mapping targets — is
    intentionally absent. Operators inspect paths via ``terse-mcp where``
    and the operator log; the AI surface only ever sees the namespace
    name.
    """
    assert _config is not None, "_config must be loaded before tool calls"
    if namespace is not None:
        try:
            ns = _validate_namespace(namespace)
        except _NamespaceError as e:
            return _protocol_error(str(e))
        try:
            entry_path = _resolve_store_path(ns)
            _assert_contained(entry_path, mapped=_is_mapped(ns))
        except _NamespaceError as e:
            return _protocol_error(str(e))
        entries = [(ns, entry_path)]
    else:
        entries = _list_existing_stores()
    tree = _build_info_tree(entries)
    return CallToolResult(
        content=[TextContent(type="text", text=dumps(tree))],
        isError=False,
    )


# ---------------------------------------------------------------------------
# Subcommands: where, init
# ---------------------------------------------------------------------------

def _home_root_for_cli(args: argparse.Namespace) -> Path:
    """Resolve the home root for an operator subcommand.

    Precedence matches the server's own loader: ``--home`` flag >
    ``TERSE_HOME`` env > per-OS default (``~/.terse/``).
    """
    return resolve_home_root(getattr(args, "home", None))


def _read_default_mapping(home_root: Path) -> dict[str, str]:
    """Read the current ``[namespaces]`` mapping from ``<root>/config.toml``.

    Missing file → empty dict. Returns raw string values so the
    operator's ``~``/relative-path spelling round-trips cleanly.
    """
    return read_namespace_mapping_from_toml(home_root / "config.toml")


def cmd_where(args: argparse.Namespace) -> int:
    """Print the resolved home root, config, default store, mappings; exit 0.

    Does NOT create anything — that's ``init``'s job. This is the
    operator-facing surface, so paths are printed here on purpose. The
    AI surface never touches this code path.
    """
    home_root = _home_root_for_cli(args)
    config_path = home_root / "config.toml"
    stores_dir = home_root / "stores"
    mapping = _read_default_mapping(home_root)
    default_store = mapping.get("default")
    if default_store:
        # Show the raw operator spelling first, then the resolved form.
        raw = default_store
        resolved = Path(raw).expanduser()
        if not resolved.is_absolute():
            resolved = home_root / resolved
        default_line = f"{raw}  ({resolved.resolve()})"
    else:
        default_line = str(home_root / "state.terse")

    print(f"home root: {home_root}")
    print(f"config file: {config_path}"
          f"{'' if config_path.exists() else '  (not created yet)'}")
    print(f"default store: {default_line}")
    print(f"conventional stores dir: {stores_dir}")
    if mapping:
        print("mapped namespaces:")
        for token in sorted(mapping):
            value = mapping[token]
            resolved = Path(value).expanduser()
            if not resolved.is_absolute():
                resolved = home_root / resolved
            print(f"  {token} = {value}  ({resolved.resolve()})")
    else:
        print("mapped namespaces: (none)")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    """Materialize the home root: dir, default state file, config template.

    Resolution order for the home root: ``--home`` > ``TERSE_HOME`` env
    > per-OS default (``~/.terse/``). Always writes a commented
    ``config.toml`` template on first run — the operator gets a
    documented file to edit instead of having to hand-craft one.

    With ``--namespace <ns>``, instead materializes a specific
    namespaced store. If the operator has already mapped the token in
    ``config.toml``, the mapped target is what gets created (parent
    dirs too); otherwise the conventional
    ``<home_root>/stores/<ns>.terse`` is used. The home root and
    default state file are ensured first — an operator can reasonably
    init a namespace on a fresh install without a separate ``init``
    pass. Idempotent — re-running preserves data. The token is
    validated with the same regex the MCP wire uses.
    """
    home_root = _home_root_for_cli(args)
    mapping = _read_default_mapping(home_root)
    default_map = mapping.get("default")
    if default_map:
        default_store = Path(default_map).expanduser()
        if not default_store.is_absolute():
            default_store = home_root / default_store
        default_store = default_store.resolve()
    else:
        default_store = home_root / "state.terse"

    ensure_home_root(home_root, default_store, write_config_template=True)

    ns = getattr(args, "namespace", None)
    if ns is not None:
        try:
            ns = _validate_namespace(ns)
        except _NamespaceError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        if ns == "default":
            print(f"home root ready: {home_root}")
            print(f"default store: {default_store}")
            print("namespace 'default' is the home-root state file "
                  "(already ensured).")
            return 0
        mapped = mapping.get(ns)
        if mapped is not None:
            store = Path(mapped).expanduser()
            if not store.is_absolute():
                store = home_root / store
            store = store.resolve()
        else:
            store = home_root / "stores" / f"{ns}.terse"
        store.parent.mkdir(parents=True, exist_ok=True)
        if not store.exists():
            store.touch()
        print(f"home root ready: {home_root}")
        print(f"namespace ready: {ns}")
        print(f"store file: {store}")
        return 0
    print(f"home root ready: {home_root}")
    print(f"default store: {default_store}")
    return 0


# ---------------------------------------------------------------------------
# `terse-mcp map` — manage [namespaces] mappings in config.toml
# ---------------------------------------------------------------------------

def cmd_map(args: argparse.Namespace) -> int:
    """Add / list / remove entries in the ``[namespaces]`` mapping table.

    UX (three shapes; all mutually exclusive):

    * ``terse-mcp map`` → list current mappings, or (with no mappings)
      print "no mappings" and hint at the add form.
    * ``terse-mcp map --list`` → same as above, explicit.
    * ``terse-mcp map <ns> <path>`` → add or replace the mapping for
      ``<ns>``. Validates the token, then atomically rewrites the
      ``[namespaces]`` section of ``config.toml`` (or creates the file
      from the template).
    * ``terse-mcp map --remove <ns>`` → delete the mapping.

    All mutating shapes back up ``config.toml`` to
    ``<name>.bak-<UTC>`` before overwriting (same pattern as
    :mod:`terse_mcp.register`).
    """
    home_root = _home_root_for_cli(args)
    config_path = home_root / "config.toml"
    mapping = read_namespace_mapping_from_toml(config_path)

    remove = getattr(args, "remove", None)
    list_only = getattr(args, "list", False)
    ns_arg = getattr(args, "namespace", None)
    path_arg = getattr(args, "target", None)

    if list_only or (
        remove is None and ns_arg is None and path_arg is None
    ):
        if not mapping:
            print(f"config: {config_path}")
            print("no mappings configured.")
            print("add one with: terse-mcp map <namespace> <path>")
            return 0
        print(f"config: {config_path}")
        print("mappings:")
        for token in sorted(mapping):
            print(f"  {token} = {mapping[token]}")
        return 0

    if remove is not None:
        if not _CONFIG_NAMESPACE_RE.match(remove):
            print(
                f"error: invalid namespace token {remove!r}. Tokens must "
                r"match ^[a-z0-9][a-z0-9_-]{0,63}$.",
                file=sys.stderr,
            )
            return 1
        if remove not in mapping:
            print(f"namespace {remove!r} is not mapped in {config_path}. "
                  "No change.")
            return 0
        del mapping[remove]
        write_namespace_mapping_to_toml(config_path, mapping)
        print(f"removed mapping for {remove!r} in {config_path}.")
        return 0

    if ns_arg is None or path_arg is None:
        print(
            "error: pass both <namespace> and <path> to add a mapping, or "
            "use --list / --remove <namespace>.",
            file=sys.stderr,
        )
        return 1

    if not _CONFIG_NAMESPACE_RE.match(ns_arg):
        print(
            f"error: invalid namespace token {ns_arg!r}. Tokens must "
            r"match ^[a-z0-9][a-z0-9_-]{0,63}$.",
            file=sys.stderr,
        )
        return 1

    mapping[ns_arg] = path_arg
    # Ensure the home root exists before we drop the config file in.
    home_root.mkdir(parents=True, exist_ok=True)
    write_namespace_mapping_to_toml(config_path, mapping)
    print(f"mapped {ns_arg!r} -> {path_arg} in {config_path}.")
    return 0


# ---------------------------------------------------------------------------
# `terse-mcp primer` — manage [primer] addenda in config.toml
# ---------------------------------------------------------------------------

def cmd_primer(args: argparse.Namespace) -> int:
    """Add / list / remove entries in the ``[primer]`` addenda table.

    UX mirrors ``terse-mcp map``:

    * ``terse-mcp primer`` / ``--list`` → list current addenda (short
      preview per entry so a listing stays scannable).
    * ``terse-mcp primer <ns> <text>`` → add or replace the addendum
      for ``<ns>``. Validates the token, enforces the per-addendum char
      cap, then atomically rewrites the ``[primer]`` section of
      ``config.toml``.
    * ``terse-mcp primer --remove <ns>`` → delete the addendum.

    All mutating shapes back up ``config.toml`` before overwriting
    (same pattern as :func:`cmd_map`). Comments and every other
    section survive the splice byte-for-byte.
    """
    home_root = _home_root_for_cli(args)
    config_path = home_root / "config.toml"
    mapping = read_primer_map_from_toml(config_path)

    remove = getattr(args, "remove", None)
    list_only = getattr(args, "list", False)
    ns_arg = getattr(args, "namespace", None)
    text_arg = getattr(args, "text", None)

    if list_only or (
        remove is None and ns_arg is None and text_arg is None
    ):
        if not mapping:
            print(f"config: {config_path}")
            print("no primer addenda configured.")
            print("add one with: terse-mcp primer <namespace> <text>")
            return 0
        print(f"config: {config_path}")
        print("primer addenda:")
        for token in sorted(mapping):
            body = mapping[token]
            first_line = body.strip().splitlines()[0] if body.strip() else ""
            preview = first_line if len(first_line) <= 72 else (
                first_line[:69] + "..."
            )
            print(f"  {token} ({len(body)} chars) -- {preview}")
        return 0

    if remove is not None:
        if not _CONFIG_NAMESPACE_RE.match(remove):
            print(
                f"error: invalid namespace token {remove!r}. Tokens must "
                r"match ^[a-z0-9][a-z0-9_-]{0,63}$.",
                file=sys.stderr,
            )
            return 1
        if remove not in mapping:
            print(f"namespace {remove!r} has no primer addendum in "
                  f"{config_path}. No change.")
            return 0
        del mapping[remove]
        write_primer_map_to_toml(config_path, mapping)
        print(f"removed primer addendum for {remove!r} in {config_path}.")
        return 0

    if ns_arg is None or text_arg is None:
        print(
            "error: pass both <namespace> and <text> to add an "
            "addendum, or use --list / --remove <namespace>.",
            file=sys.stderr,
        )
        return 1

    if not _CONFIG_NAMESPACE_RE.match(ns_arg):
        print(
            f"error: invalid namespace token {ns_arg!r}. Tokens must "
            r"match ^[a-z0-9][a-z0-9_-]{0,63}$.",
            file=sys.stderr,
        )
        return 1

    if not text_arg.strip():
        print(
            "error: addendum text must be non-empty (use --remove to "
            "delete an addendum).",
            file=sys.stderr,
        )
        return 1

    if len(text_arg) > _PRIMER_MAX_CHARS:
        print(
            f"error: addendum for {ns_arg!r} is {len(text_arg)} "
            f"characters, which exceeds the per-addendum cap of "
            f"{_PRIMER_MAX_CHARS}. Trim the text before re-running.",
            file=sys.stderr,
        )
        return 1

    mapping[ns_arg] = text_arg
    home_root.mkdir(parents=True, exist_ok=True)
    write_primer_map_to_toml(config_path, mapping)
    print(f"primer addendum set for {ns_arg!r} in {config_path} "
          f"({len(text_arg)} chars).")
    return 0


# ---------------------------------------------------------------------------
# Argparse / entry point
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="terse-mcp",
        description="MCP server for the TERSE state language. With no "
                    "subcommand, starts the stdio server.",
    )
    parser.add_argument(
        "--config",
        help="Path to an explicit config.toml. Wins over the trusted "
             "auto-discovered <home_root>/config.toml. A config.toml in "
             "cwd or a repo checkout is NEVER read.",
    )
    parser.add_argument(
        "--terse-exe",
        help="Path to a terse-py executable (overrides the default "
             "`<this-python> -m terse_py` invocation).",
    )
    parser.add_argument(
        "--home",
        help="Path to the terse home root (contains config.toml, "
             "state.terse, stores/, mcp.log). Defaults: $TERSE_HOME env "
             "var, else ~/.terse/.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        help="Subprocess timeout in seconds (default 15).",
    )
    parser.add_argument(
        "--lock-timeout",
        type=float,
        dest="lock_timeout",
        help=(
            "Seconds terse-py waits for the sidecar write lock during "
            "apply. Default 5.0. Operator-only: this cannot be set from "
            "the MCP wire. Must be strictly less than --timeout so a "
            "writer that acquires the lock late still has room to commit."
        ),
    )
    parser.add_argument(
        "--label",
        help="Human-readable name for this state store, surfaced to the "
             "AI client via FastMCP instructions and the terse_info tool.",
    )
    parser.add_argument(
        "--description",
        help="Free-text description of what this state store is for. "
             "Surfaced to the AI alongside --label.",
    )
    parser.add_argument(
        "--allow-namespace-create",
        dest="allow_namespace_create",
        action="store_true",
        help=(
            "Let the MCP session create new namespaces implicitly by "
            "writing to them. OFF by default: allocating a store is a "
            "resource-allocation decision that belongs to the operator, "
            "not the wire. Operator-only — cannot be set from the MCP "
            "wire. Overrides ``allow_namespace_create = true`` in TOML."
        ),
    )

    sub = parser.add_subparsers(dest="cmd")

    where_p = sub.add_parser(
        "where",
        help="Print the resolved home root, config path, default store, "
             "conventional stores dir, and every mapped namespace. Does "
             "not create anything.",
    )
    where_p.set_defaults(func=cmd_where)

    init_p = sub.add_parser(
        "init",
        help="Materialize the home root: dir, empty default state file, "
             "commented config.toml template. Idempotent. Pass "
             "``--namespace <ns>`` to also create a specific store — "
             "the mapped target when the namespace is in config.toml, "
             "else the conventional ``<home_root>/stores/<ns>.terse``.",
    )
    init_p.add_argument(
        "--namespace",
        help=(
            "Also materialize a specific namespaced store (validated "
            "against the same regex the MCP wire uses). Idempotent — "
            "re-running preserves data. Respects operator mappings from "
            "config.toml. This is the operator-facing counterpart to "
            "the wire's implicit auto-create — the intended path when "
            "``allow_namespace_create`` is off (the default)."
        ),
    )
    init_p.set_defaults(func=cmd_init)

    map_p = sub.add_parser(
        "map",
        help="Manage the [namespaces] mapping table in config.toml. "
             "Bare form (or --list) prints the current mappings; "
             "``<namespace> <path>`` adds or replaces; ``--remove <ns>`` "
             "deletes. Config-toml is rewritten atomically with a "
             "timestamped backup; comments outside [namespaces] are "
             "preserved.",
    )
    map_p.add_argument(
        "namespace",
        nargs="?",
        help="Wire token to map (e.g. 'project-a'). Validated against "
             "the same regex the MCP wire uses.",
    )
    map_p.add_argument(
        "target",
        nargs="?",
        help="Store path for the namespace. Absolute paths are used as-"
             "is; relative paths anchor at the home root.",
    )
    map_p.add_argument(
        "--list",
        action="store_true",
        help="List current mappings and exit. Same as bare `map` with "
             "no arguments.",
    )
    map_p.add_argument(
        "--remove",
        metavar="NS",
        help="Remove the mapping for NS. No-op if NS is not mapped.",
    )
    map_p.set_defaults(func=cmd_map)

    primer_p = sub.add_parser(
        "primer",
        help="Manage the [primer] addenda table in config.toml. Bare "
             "form (or --list) prints the current addenda; "
             "``<namespace> <text>`` adds or replaces (≤1000 chars); "
             "``--remove <ns>`` deletes. An addendum is appended to "
             "the FastMCP handshake for its namespace only when the "
             "store exists on disk.",
    )
    primer_p.add_argument(
        "namespace",
        nargs="?",
        help="Wire token whose primer addendum you want to set. "
             "Validated against the same regex the MCP wire uses.",
    )
    primer_p.add_argument(
        "text",
        nargs="?",
        help="Addendum body, ≤1000 characters. Wrap in quotes if it "
             "contains shell metacharacters.",
    )
    primer_p.add_argument(
        "--list",
        action="store_true",
        help="List current addenda (short preview per entry) and exit. "
             "Same as bare `primer` with no arguments.",
    )
    primer_p.add_argument(
        "--remove",
        metavar="NS",
        help="Remove the addendum for NS. No-op if NS has no addendum.",
    )
    primer_p.set_defaults(func=cmd_primer)

    add_register_subparser(sub)

    return parser


def _spec_text() -> str:
    """Read the bundled language guide ``spec/TERSE.md``.

    Returns a short hint string if the guide wasn't bundled into this
    wheel — keeps ``terse://spec/full`` reachable as a registered
    resource even in editable-install scenarios where
    ``tools/sync-spec.py`` hasn't been run yet (model gets a clear
    hint rather than a 500). Production wheels carry the file via the
    ``[tool.setuptools.package-data]`` declaration in pyproject.toml.
    """
    try:
        return (
            _resources.files("terse_mcp.spec") / "TERSE.md"
        ).read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        return (
            "(TERSE language guide not bundled in this build. Run "
            "tools/sync-spec.py before packaging, or fetch TERSE.md "
            "from the spec repository directly.)"
        )


def _resolve_primer_addenda(
    config: TerseMcpConfig,
) -> list[tuple[str, str]]:
    """Return the ordered ``(namespace, addendum)`` list to inject.

    A stanza is emitted only when the namespace resolves to an
    existing store on disk — a namespace the operator has declared but
    never created yet is silently skipped so an install-in-progress
    doesn't leak stale prompts to the AI. The store path is derived
    the same way :func:`_resolve_store_path` does at wire time so a
    mapped-namespace addendum honors the operator's mapping.

    Iteration order is the sorted key order (deterministic across
    boots so the primer text hashes stably in tests).
    """
    if not config.primer_map:
        return []
    stores_dir = config.home_root / "stores"
    out: list[tuple[str, str]] = []
    for token in sorted(config.primer_map):
        mapped = config.namespace_map.get(token)
        if mapped is not None:
            path = mapped
        elif token == "default":
            path = config.state_file
        else:
            path = stores_dir / f"{token}.terse"
        if path.exists():
            out.append((token, config.primer_map[token]))
    return out


def build_mcp(config: TerseMcpConfig) -> FastMCP:
    """Construct a FastMCP instance wired with the primer, tools, and
    spec resources. Extracted so tests can build an isolated server
    against a synthetic config without going through ``main()``.

    The primer is deliberately path-free — see :func:`terse_mcp.primer.build_primer`.
    """
    addenda = _resolve_primer_addenda(config)
    primer = build_primer(config.label, config.description, addenda=addenda)
    mcp = FastMCP(name="terse", instructions=primer)

    mcp.add_tool(
        terse_command,
        name="terse_command",
        description=(
            "One-call, two-channel surface for a TERSE store. Both "
            "channels are optional multiline strings; at least one "
            "must be supplied. 'declarations' carries mutations "
            "(apply); 'queries' carries one or more '?' expressions "
            "for discovery, one per line, '//' comments allowed. "
            "When both are present, declarations run first and "
            "queries run AFTER against the same store. "
            "IRON RULE: declarations that parse ALWAYS apply — do "
            "not re-query to verify a write. Use declarations-only "
            "for fire-and-forget mutations; use queries only to "
            "discover state (answer questions, orient cold, recover "
            "from empty results). A syntax error is returned on the "
            "tool path — fix and resubmit; parsable state remains. "
            "Commands never return mutation results — the queries "
            "channel is the only content-bearing read path, and its "
            "output (deduplicated union across every '?', state "
            "order, ancestors preserved) is the returned content "
            "when queries are supplied. Batch mutations for a turn "
            "into one 'declarations' payload. Optional 'namespace' "
            "picks the store (default: 'default'); a missing "
            "namespace is created on write when the operator has "
            "enabled that policy — a queries-only call against a "
            "missing namespace always errors regardless of policy. "
            "In-document '?' lines inside 'declarations' are the "
            "in-place state-copy mutation idiom, NOT a read channel "
            "— use the 'queries' parameter for reads. If unsure of "
            "TERSE syntax, read the terse://spec/quickstart resource "
            "first (terse://spec/full for the complete guide)."
        ),
    )
    mcp.add_tool(
        terse_info,
        name="terse_info",
        description=(
            "Report the connected TERSE store's identity (label, "
            "description, allow_namespace_create policy) and the "
            "inventory of existing namespaces. Response body is TERSE "
            "text — not JSON — so this tool doubles as a conformance "
            "sample. Unset label/description are omitted (TERSE has "
            "no null). Optional 'namespace' narrows the listing to "
            "one entry; a probed namespace that does not yet exist "
            "appears as 'name(absent)'. If unsure of TERSE syntax, "
            "read the terse://spec/quickstart resource first "
            "(terse://spec/full for the complete guide)."
        ),
    )

    @mcp.resource("terse://spec/quickstart")
    def _quickstart() -> str:
        """The ~700-token primer also delivered via FastMCP instructions=.

        Pull this on demand when the model wants the cheat sheet without
        paying for it on every turn.
        """
        return primer

    @mcp.resource("terse://spec/full")
    def _full_spec() -> str:
        """Current TERSE language guide (TERSE.md), bundled into the wheel."""
        return _spec_text()

    return mcp


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    if getattr(args, "cmd", None) in (
        "where", "init", "register", "map", "primer",
    ):
        rc = args.func(args)
        sys.exit(rc)

    global _config
    _config = load_config(args)

    _setup_logging(_config.log_file)
    _log.info(
        "terse-mcp boot: invocation=%s home_root=%s state_file=%s "
        "timeout=%ss lock_timeout=%ss label=%r description=%r "
        "mappings=%s primer=%s",
        _config.terse_invocation,
        _config.home_root,
        _config.state_file,
        _config.timeout_seconds,
        _config.lock_timeout_seconds,
        _config.label,
        _config.description,
        sorted(_config.namespace_map),
        sorted(_config.primer_map),
    )

    mcp = build_mcp(_config)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
