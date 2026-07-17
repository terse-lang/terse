"""Configuration loading for the shell-out terse-mcp server.

Resolves the ``terse-py`` invocation, the home root, and the store paths at
startup. The home root is the single trusted operator-owned directory
(``~/.terse/`` by default; relocatable with ``TERSE_HOME``); it holds
``config.toml``, the default store (``state.terse``), conventionally
namespaced stores (``stores/<ns>.terse``), and ``mcp.log``.

The 0.4.0 redesign centralises trust in the home root but decouples
storage: ``[namespaces] token = "path/to/store.terse"`` in ``config.toml``
lets an operator point any namespace at any file on disk. The wire never
learns paths — it still speaks only regex-validated namespace tokens.

Config discovery order (only trusted paths are searched):

1. ``--config PATH`` — explicit, wins outright.
2. ``<root>/config.toml`` — auto-discovered at the fixed trusted path.
3. Built-in defaults.

Anything else — a ``config.toml`` in the cwd, a repo-local file, a
project checkout — is ignored by design. A cloned repository must not be
able to redirect a namespace or point one at an arbitrary file.

Resolution order for the ``terse-py`` invocation:

1. Explicit ``--terse-exe PATH`` — for power users / non-default installs.
2. ``[sys.executable, "-m", "terse_py.cli"]`` — preferred. ``terse-py`` is a
   declared dependency, so it's guaranteed importable in our interpreter,
   and ``sys.executable`` is always absolute.
3. ``shutil.which("terse-py")`` — final fallback.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


# The wire-facing namespace regex is duplicated here so that config-time
# validation of the [namespaces] table can reject bad tokens before the
# server ever imports the tool module. mcp_server.py re-exports the
# canonical constant for wire use; keeping the source of truth here lets
# ``load_config`` fail loudly on a bad TOML without a circular import.
NAMESPACE_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")


@dataclass
class TerseMcpConfig:
    """Resolved configuration for one terse-mcp run.

    ``terse_invocation`` is a command prefix passed to ``subprocess.run``;
    it ends just before the subcommand name (e.g.
    ``[sys.executable, "-m", "terse_py.cli"]`` or ``["/path/to/terse-py"]``).

    ``home_root`` is the resolved absolute path to the operator's
    ``~/.terse/`` (or ``$TERSE_HOME``) directory. All conventional layout
    keys — the default store, the ``stores/`` subdir, ``mcp.log`` — live
    inside it.

    ``state_file`` is the resolved absolute path to the ``default``
    namespace's store. It defaults to ``<home_root>/state.terse`` but is
    overrideable via the ``[namespaces] default = "..."`` mapping. Kept
    as a top-level field because most of the server treats "the default
    store" as a first-class thing.

    ``log_file`` is the resolved absolute path to ``mcp.log`` inside the
    home root.

    ``namespace_map`` holds every operator-declared mapping, keyed by
    the wire token. ``default`` may appear here; when it does, the value
    is what ``state_file`` was resolved from. Mapped paths are
    operator-trusted — the containment guard exempts them by design
    (see :mod:`terse_mcp.mcp_server`).

    ``label`` and ``description`` are optional human-readable identity
    fields surfaced to the AI client via the FastMCP ``instructions=``
    handshake (the connected store's name and purpose) and via the
    ``terse_info`` tool. Both default to ``None`` so existing operator
    invocations stay one-line.
    """

    terse_invocation: list[str] = field(default_factory=list)
    home_root: Path = field(default_factory=Path)
    state_file: Path = field(default_factory=Path)
    log_file: Path = field(default_factory=Path)
    namespace_map: dict[str, Path] = field(default_factory=dict)
    timeout_seconds: int = 15
    lock_timeout_seconds: float = 5.0
    label: str | None = None
    description: str | None = None
    # Governs whether a session may implicitly create a new namespaced
    # store by writing to it. Off by default: allocating a store is a
    # resource-allocation decision that belongs to the operator, not
    # the wire. The ``default`` namespace is exempt — it is materialized
    # at boot as part of the zero-config install story. A mapped
    # namespace is also exempt (the operator consented by mapping it).
    # Toggle via ``--allow-namespace-create`` (CLI) or
    # ``allow_namespace_create`` (TOML). Never settable from the MCP wire;
    # the tool-schema guard test pins that.
    allow_namespace_create: bool = False


_DEFAULT_STATE_FILENAME = "state.terse"
_DEFAULT_LOG_FILENAME = "mcp.log"
_CONFIG_FILENAME = "config.toml"
_STORES_SUBDIR = "stores"


class ConfigError(ValueError):
    """Raised on any operator-facing config-load failure.

    Kept distinct from generic ``ValueError`` so tests (and integrators)
    can catch startup failures without accidentally trapping every other
    validation bug.
    """


def default_home_root() -> Path:
    """Return the per-OS default home root directory.

    ``~/.terse/`` on every supported OS. This is a deliberate departure
    from the 0.3.x per-OS split (``~/Documents/TERSE`` on Win/mac,
    ``~/TERSE`` on Linux) — the home root now holds trusted config +
    stores, and hiding it under a dotfile is the ergonomic convention
    for operator-owned tool state (mirrors ``~/.ssh``, ``~/.aws``,
    ``~/.config``). The directory is not required to exist —
    :func:`load_config` materializes it on first run.
    """
    return Path.home() / ".terse"


def resolve_home_root(home_input: str | os.PathLike[str] | None) -> Path:
    """Resolve ``home_input`` to an absolute home-root directory.

    - ``None`` → ``TERSE_HOME`` env var → per-OS default (``~/.terse/``).
    - Any other value is taken as the root path directly.

    The function does not create anything on disk; that is the caller's
    job (see :func:`ensure_home_root` and the ``init`` subcommand).
    """
    raw = home_input
    if raw is None:
        raw = os.environ.get("TERSE_HOME")
    if raw is None:
        return default_home_root()
    return Path(raw).expanduser().resolve()


def resolve_terse_invocation(
    explicit_terse_exe: str | None,
) -> list[str]:
    """Resolve the ``terse-py`` invocation per the order documented above.

    Returns a list usable as the prefix of a ``subprocess.run`` argv —
    callers append the subcommand and its args.
    """
    if explicit_terse_exe:
        path = Path(explicit_terse_exe).expanduser()
        if path.is_absolute():
            return [str(path)]
        which = shutil.which(explicit_terse_exe)
        if which:
            return [which]
        # Not found — return as-is and let subprocess.run raise
        # FileNotFoundError so the operator sees a clear error in the
        # log.
        return [explicit_terse_exe]

    # Preferred path: same Python interpreter, ``-m terse_py.cli``.
    # Bulletproof because terse_py is a declared dependency. We use
    # ``terse_py.cli`` (not ``terse_py``) because the package has no
    # ``__main__`` shim — the entry point is ``terse_py.cli:main``.
    return [sys.executable, "-m", "terse_py.cli"]


def _resolve_mapped_path(home_root: Path, raw_value: str) -> Path:
    """Resolve one ``[namespaces]`` value against the home root.

    Absolute paths are taken as-is (after ``expanduser``); relative
    paths anchor at the home root so an operator can write short
    ``stores/foo.terse``-style entries without pinning to their own
    ``$HOME``.
    """
    p = Path(raw_value).expanduser()
    if not p.is_absolute():
        p = home_root / p
    return p.resolve()


def _load_raw_toml(path: Path) -> dict:
    """Load ``path`` and return the merged ``[terse_mcp]`` view.

    The ``[namespaces]`` mapping table may live either nested inside
    ``[terse_mcp]`` (``[terse_mcp.namespaces]``) or at file scope
    (``[namespaces]``); this loader accepts both. Nested wins on
    collision so an explicit operator write is never clobbered by a
    stray top-level table. The ``terse-mcp map`` splice writes the
    top-level form by convention (see
    :func:`write_namespace_mapping_to_toml`).
    """
    with open(path, "rb") as f:
        data = tomllib.load(f)
    tm = dict(data.get("terse_mcp", {}) or {})
    top_ns = data.get("namespaces")
    if isinstance(top_ns, dict) and "namespaces" not in tm:
        tm["namespaces"] = dict(top_ns)
    return tm


def _validate_and_resolve_namespace_map(
    home_root: Path, raw_map: dict,
) -> dict[str, Path]:
    """Validate every token/value in the ``[terse_mcp.namespaces]`` table.

    Returns a fresh dict of ``{token: resolved_absolute_path}``. Rejects
    invalid tokens up front — the operator sees a loud startup error
    before any wire traffic can exploit a badly typed mapping.
    """
    if not isinstance(raw_map, dict):
        raise ConfigError(
            "terse-mcp configuration error: [terse_mcp.namespaces] must be "
            f"a table, got {type(raw_map).__name__}."
        )
    resolved: dict[str, Path] = {}
    for token, value in raw_map.items():
        if not isinstance(token, str) or not NAMESPACE_RE.match(token):
            raise ConfigError(
                "terse-mcp configuration error: invalid namespace token "
                f"{token!r} in [terse_mcp.namespaces]. Tokens must match "
                r"^[a-z0-9][a-z0-9_-]{0,63}$ (lowercase letters, digits, "
                "hyphens, underscores; first char alphanumeric; 1-64 chars)."
            )
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(
                "terse-mcp configuration error: mapping for namespace "
                f"{token!r} must be a non-empty string path."
            )
        resolved[token] = _resolve_mapped_path(home_root, value)
    return resolved


def ensure_home_root(
    home_root: Path, state_file: Path, *, write_config_template: bool = False,
) -> None:
    """Materialize the home root: dir, empty default store, optional config.

    Idempotent. ``state.terse`` gets ``touch()``ed only when its parent
    dir was actually the ``home_root`` (i.e. the operator hasn't
    remapped ``default`` outside the root). The ``register`` / ``init``
    subcommands set ``write_config_template=True`` so a fresh install
    lands a commented example ``config.toml`` next to the state file;
    the server-boot fallback leaves the config unwritten so a boot
    without an ``init`` still comes up cleanly against defaults.
    """
    home_root.mkdir(parents=True, exist_ok=True)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    if not state_file.exists():
        state_file.touch()
    if write_config_template:
        config_path = home_root / _CONFIG_FILENAME
        if not config_path.exists():
            config_path.write_text(
                _CONFIG_TEMPLATE, encoding="utf-8",
            )


def _resolve_state_file(
    home_root: Path, namespace_map: dict[str, Path],
) -> Path:
    """Return the resolved path of the ``default`` namespace's store."""
    mapped = namespace_map.get("default")
    if mapped is not None:
        return mapped
    return home_root / _DEFAULT_STATE_FILENAME


def load_config(args) -> TerseMcpConfig:
    """Merge trusted TOML with CLI args. CLI wins.

    Side effect: creates the home root and an empty default state file
    on first run if they don't exist. The MCP server starts up once and
    then handles many tool calls, so paying for the auto-create at boot
    is fine.

    Discovery order:

    * ``--config PATH`` (explicit) → parsed if provided.
    * ``<root>/config.toml`` (trusted, auto-discovered) → parsed if
      present at the fixed path under the resolved home root.
    * Otherwise → built-in defaults.

    A ``config.toml`` in the cwd, a repo checkout, or anywhere else is
    NEVER read. The trust boundary sits at the operator-owned home root
    on purpose (see the module docstring for the exfiltration rationale).
    """
    home_root = resolve_home_root(getattr(args, "home", None))

    raw: dict = {}
    explicit_config = getattr(args, "config", None)
    if explicit_config:
        raw = _load_raw_toml(Path(explicit_config).expanduser())
    else:
        auto = home_root / _CONFIG_FILENAME
        if auto.exists():
            raw = _load_raw_toml(auto)

    raw_map = raw.get("namespaces", {}) or {}
    namespace_map = _validate_and_resolve_namespace_map(home_root, raw_map)

    terse_exe_input = (
        getattr(args, "terse_exe", None) or raw.get("terse_executable")
    )
    invocation = resolve_terse_invocation(terse_exe_input)

    timeout = getattr(args, "timeout", None) or raw.get("timeout_seconds", 15)
    lock_timeout = (
        getattr(args, "lock_timeout", None)
        or raw.get("lock_timeout_seconds", 5.0)
    )

    # Boot invariant: the subprocess timeout must give the writer room to
    # finish parsing + writing AFTER the lock is acquired. If the two are
    # equal (or the subprocess timeout is smaller), a queued writer that
    # actually gets the lock at the last moment can still be killed while
    # writing. Fail startup loudly so the operator sees it in their host's
    # server logs rather than in a mysterious lost write later.
    if float(timeout) <= float(lock_timeout):
        raise ConfigError(
            "terse-mcp configuration error: timeout_seconds must be "
            "strictly greater than lock_timeout_seconds "
            f"(got timeout_seconds={timeout}, "
            f"lock_timeout_seconds={lock_timeout}). "
            "The subprocess timeout needs headroom above the lock wait "
            "so a writer that acquires the lock late still has time to "
            "parse and commit."
        )

    label = getattr(args, "label", None) or raw.get("label")
    description = getattr(args, "description", None) or raw.get("description")

    # Policy: same "CLI wins" pattern as the timeouts. ``store_true`` on
    # the CLI defaults to ``False``, so we only trust the CLI value when
    # it was explicitly set — otherwise fall through to the TOML value,
    # else the default (False). This lets a TOML with the flag on stay
    # on even when the operator omits the CLI switch on a given launch.
    cli_allow = getattr(args, "allow_namespace_create", False)
    if cli_allow:
        allow_ns_create = True
    else:
        allow_ns_create = bool(raw.get("allow_namespace_create", False))

    state_file = _resolve_state_file(home_root, namespace_map)
    ensure_home_root(home_root, state_file)

    log_file = home_root / _DEFAULT_LOG_FILENAME

    return TerseMcpConfig(
        terse_invocation=invocation,
        home_root=home_root,
        state_file=state_file,
        log_file=log_file,
        namespace_map=namespace_map,
        timeout_seconds=timeout,
        lock_timeout_seconds=float(lock_timeout),
        label=label,
        description=description,
        allow_namespace_create=allow_ns_create,
    )


# ---------------------------------------------------------------------------
# Commented config template written by ``register`` / ``init``
# ---------------------------------------------------------------------------
#
# Kept inline (not loaded from disk) so a wheel install without editable
# checkout still ships the template. Every key the loader reads must
# appear here, commented, with the shipping default value. Operators
# uncomment and edit; the exact same file is what
# ``terse-mcp/terse-mcp.toml.example`` mirrors verbatim.

_CONFIG_TEMPLATE = """\
# terse-mcp configuration — auto-generated by `terse-mcp init` / `register`.
#
# The trust boundary sits at this file's directory (the home root,
# `~/.terse/` by default; relocate with $TERSE_HOME). A config.toml in
# a repo checkout, cwd, or anywhere outside the home root is NEVER
# read. Rationale: a cloned repository must not be able to redirect a
# namespace or point one at an arbitrary readable file (which the
# queries channel would then happily exfiltrate).

[terse_mcp]

# Optional. Human-readable name for this store — surfaced to the AI via
# FastMCP `instructions=` at connect time and via the `terse_info` tool.
# Omit entirely to keep the AI-facing identity anonymous.
# label = "personal notes"

# Optional. Longer description surfaced to the AI alongside `label`.
# Free prose; use it to tell the model what this store is for.
# description = "Long-lived planning notes for my day-to-day."

# Optional. Path to a `terse-py` executable if you don't want the
# default `<this-python> -m terse_py.cli` invocation. Rarely needed —
# `terse-py` is a declared dependency of `terse-mcp` and is guaranteed
# importable in the same interpreter.
# terse_executable = "terse-py"

# Subprocess timeout (seconds) per tool call. Default 15. Must be
# strictly greater than `lock_timeout_seconds` — a queued writer that
# acquires the lock at the last moment still needs room to commit.
# timeout_seconds = 15

# Seconds `terse-py apply -i` waits for the sidecar write lock before
# giving up. Default 5.0. Raise under bursty multi-writer load.
# lock_timeout_seconds = 5.0

# Whether an MCP session may create a new namespaced store implicitly
# by writing to it. Default false — allocating a store is a resource-
# allocation decision that belongs to the operator, not the wire.
# Operators materialize stores with `terse-mcp init --namespace <ns>`
# or by declaring a `[namespaces]` mapping below. A mapped namespace
# is always writable (the operator consented by mapping it).
# allow_namespace_create = false

# Namespace mapping table.
#
# `token = "path/to/store.terse"` — points a wire-facing namespace at
# any file on disk. Tokens must pass the same regex the wire enforces
# (`^[a-z0-9][a-z0-9_-]{0,63}$`); startup fails loudly on a bad key.
#
# Relative paths anchor at this file's directory (the home root); use
# absolute paths to keep stores elsewhere. Mapped stores are auto-
# created on first WRITE regardless of `allow_namespace_create` — the
# mapping itself is the operator's consent. Queries against a missing
# mapped store still error; reads never allocate storage.
#
# `default` is mappable too. Unmapped namespaces fall back to the
# conventional layout: `default` → `<home_root>/state.terse`,
# others → `<home_root>/stores/<token>.terse`.
#
# [namespaces]
# default = "state.terse"
# project-a = "stores/project-a.terse"
# scratch = "/tmp/scratch.terse"
"""


# ---------------------------------------------------------------------------
# ``[namespaces]`` splice for ``terse-mcp map``
# ---------------------------------------------------------------------------
#
# ``tomllib`` is read-only, and comments outside the ``[namespaces]``
# section MUST survive a rewrite (operator prose about `label`,
# `timeout_seconds`, etc. is their notes — never clobber it). So the
# splice is a line-based operation: parse the file into "before
# [namespaces]", "the [namespaces] block", "after [namespaces]", edit
# the middle, join the three.

_SECTION_HEADER_RE = re.compile(r"^\s*\[([A-Za-z0-9_.\-]+)\s*\]\s*(#.*)?$")
_NAMESPACES_HEADER_TEXT = "[namespaces]"


def _split_namespaces_section(
    text: str,
) -> tuple[list[str], list[str], list[str]]:
    """Split TOML source into (before, in-section, after) line lists.

    "in-section" is every line from ``[namespaces]`` (inclusive) up to
    (but not including) the next top-level ``[section]`` header, or the
    end of file. The header line itself lives in ``in-section`` so a
    rewrite can regenerate it. When ``[namespaces]`` is absent, the
    middle list is empty.
    """
    lines = text.splitlines(keepends=True)
    start: int | None = None
    for i, line in enumerate(lines):
        m = _SECTION_HEADER_RE.match(line.rstrip("\n"))
        if m and m.group(1).lower() == "namespaces":
            start = i
            break
    if start is None:
        return lines, [], []

    end = len(lines)
    for j in range(start + 1, len(lines)):
        m = _SECTION_HEADER_RE.match(lines[j].rstrip("\n"))
        if m:
            end = j
            break
    return lines[:start], lines[start:end], lines[end:]


def _render_namespaces_block(mapping: dict[str, str]) -> list[str]:
    """Render an ordered ``[namespaces]`` block as a list of lines.

    Empty mapping → empty list (splice erases the section entirely).
    Otherwise emits ``[namespaces]\n`` followed by one sorted
    ``token = "value"\n`` per entry, plus a trailing blank line for
    readability.
    """
    if not mapping:
        return []
    out = [f"{_NAMESPACES_HEADER_TEXT}\n"]
    for token in sorted(mapping):
        value = mapping[token]
        # Escape backslashes + double quotes for TOML basic-string
        # syntax. That covers Windows paths (``C:\\Users\\...``) and any
        # value that legitimately contains ``"``.
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        out.append(f'{token} = "{escaped}"\n')
    out.append("\n")
    return out


def read_namespace_mapping_from_toml(path: Path) -> dict[str, str]:
    """Read the raw string values under ``[terse_mcp.namespaces]``.

    Returns a shallow copy of the section (unresolved — callers who need
    resolved paths use :func:`_validate_and_resolve_namespace_map`).
    Missing file / missing table → empty dict.
    """
    if not path.exists():
        return {}
    raw = _load_raw_toml(path)
    m = raw.get("namespaces", {}) or {}
    if not isinstance(m, dict):
        return {}
    return {str(k): str(v) for k, v in m.items()}


def write_namespace_mapping_to_toml(
    path: Path, mapping: dict[str, str],
) -> None:
    """Atomically rewrite ``path`` with a new ``[namespaces]`` section.

    Preserves every byte outside the ``[namespaces]`` section (comments,
    other tables, blank lines). Backs the file up to
    ``<path>.bak-<UTC>`` before the replace. Creates the file (with
    the template header and just the mapping appended) if it doesn't
    exist.

    The [namespaces] section lives at file scope (`[namespaces]`, NOT
    `[terse_mcp.namespaces]`) — TOML resolves it as the same table when
    the file's implicit root is `[terse_mcp]` if the operator wrote
    the file that way, but we do NOT rely on that. The template writes
    `[terse_mcp]` explicitly at the top and puts `[namespaces]` at file
    scope; loader code reads it as a top-level fallback to `[terse_mcp]
    .namespaces`.
    """
    import datetime as _dt

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        text = path.read_text(encoding="utf-8")
        before, _in_section, after = _split_namespaces_section(text)
        # Backup before overwrite. Same shape as register.py's backup.
        ts = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bak = path.with_name(f"{path.name}.bak-{ts}")
        bak.write_bytes(path.read_bytes())
    else:
        # Fresh file — start with the shipping template. The template's
        # trailing commented `[namespaces]` example lands in `before`
        # and gets pushed above the new section, so operator prose is
        # preserved from the very first write.
        text = _CONFIG_TEMPLATE
        before, _in_section, after = _split_namespaces_section(text)

    new_section = _render_namespaces_block(mapping)
    # If the surviving "before" tail doesn't end with a newline, add
    # one so the section header starts on its own line.
    if before and not before[-1].endswith("\n"):
        before[-1] = before[-1] + "\n"

    # Atomic write: write-then-rename in the same directory.
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        "".join(before) + "".join(new_section) + "".join(after),
        encoding="utf-8",
    )
    os.replace(tmp, path)


