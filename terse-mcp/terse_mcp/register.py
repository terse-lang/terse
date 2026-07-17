"""``terse-mcp register`` — write an MCP host's config to add a server entry.

Replaces the manual JSON-surgery step from the friction report (paste-this-
snippet-and-pray) with one command per host. The command:

1. Detects the host's config location per-OS.
2. Reads the existing JSON (or starts ``{}`` if absent).
3. Merges the new entry under ``mcpServers.<key>`` while preserving every
   other top-level key — most hosts ship with unrelated user settings
   alongside ``mcpServers``, and replacing the whole file would clobber
   them (that's the silent corruption risk the friction report flagged).
4. Writes back atomically: temp file in the same directory, then
   ``os.replace`` for an atomic same-volume rename.
5. Backs up the previous config to ``<config>.bak-<timestamp>`` before
   the replace, on every register call. Cheap insurance.
6. Materializes the operator's home root (``~/.terse/`` or
   ``$TERSE_HOME``): creates the dir, an empty ``state.terse``, and a
   commented ``config.toml`` template on first run. Idempotent.

0.4.0: the host JSON entry no longer bakes in ``--workspace`` — every
per-namespace store location lives in ``~/.terse/config.toml``'s
``[namespaces]`` table instead, edited via ``terse-mcp map``. Host
entries are just ``{"command": "terse-mcp"}`` in the common case
(plus ``--label`` / ``--description`` / ``--home`` when the operator
wants a per-host override).

Hosts supported: ``claude-desktop``, ``claude-code``, ``cursor``,
``cline``, ``generic``. The ``generic`` host doesn't read or write any
file — it prints the JSON entry to stdout with explicit "merge me, don't
replace your whole config" guidance, for hosts we don't have a path for.

Idempotency: re-running with the same ``--key`` and matching args is a
no-op. ``--force`` overwrites even when the proposed entry differs from
the existing one.

The ``claude-code`` host has a known race window — Claude Code rewrites
``~/.claude.json`` periodically as it runs (the file also stores session
state, prompt history, etc.), so the success message includes a "close
Claude Code before/after register" warning.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Per-OS host config paths
# ---------------------------------------------------------------------------
#
# Verified 2026-04-30 against:
#   - modelcontextprotocol.io/quickstart/user (Claude Desktop)
#   - code.claude.com/docs/en/mcp (Claude Code, user scope)
#   - cursor.com/docs/mcp (Cursor)
#   - github.com/cline/cline + docs.cline.bot (Cline)
#
# Linux is included for ``claude-code``, ``cursor``, ``cline``. Claude
# Desktop is macOS + Windows only.

SUPPORTED_HOSTS = (
    "claude-desktop",
    "claude-code",
    "cursor",
    "cline",
    "generic",
)


def _home() -> Path:
    return Path.home()


def _appdata() -> Path:
    """Resolve ``%APPDATA%`` on Windows; raises on non-Windows callers
    (the per-host resolver only invokes this when sys.platform=='win32').
    """
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata)
    # Fallback if APPDATA isn't set (rare; happens in stripped sandboxes).
    return _home() / "AppData" / "Roaming"


def host_config_path(host: str, platform: str | None = None) -> Path:
    """Return the config file path for ``host`` on the current OS.

    ``platform`` defaults to ``sys.platform`` and is exposed for tests
    that want to verify per-OS resolution without spinning up multiple
    interpreters.

    Raises ``ValueError`` for unsupported (host, platform) combinations
    — currently just Claude Desktop on Linux.
    """
    p = platform or sys.platform
    if host == "claude-desktop":
        if p == "win32":
            return _appdata() / "Claude" / "claude_desktop_config.json"
        if p == "darwin":
            return (
                _home()
                / "Library"
                / "Application Support"
                / "Claude"
                / "claude_desktop_config.json"
            )
        raise ValueError(
            f"claude-desktop is not available on platform {p!r} "
            "(macOS + Windows only)."
        )
    if host == "claude-code":
        # User-scope MCP servers live at top-level mcpServers in
        # ~/.claude.json. Local-scope nests under projects[<cwd>] but
        # register targets the user scope so a single entry is visible
        # across all the operator's projects.
        return _home() / ".claude.json"
    if host == "cursor":
        # Cursor uses ~/.cursor/mcp.json on every platform; on Windows
        # this resolves under %USERPROFILE%, NOT %APPDATA%.
        return _home() / ".cursor" / "mcp.json"
    if host == "cline":
        # VS Code extension storage path. Same publisher.extension slug
        # ('saoudrizwan.claude-dev') across platforms; only the VS Code
        # global storage root differs by OS.
        rel = (
            Path("Code")
            / "User"
            / "globalStorage"
            / "saoudrizwan.claude-dev"
            / "settings"
            / "cline_mcp_settings.json"
        )
        if p == "win32":
            return _appdata() / rel
        if p == "darwin":
            return _home() / "Library" / "Application Support" / rel
        # Linux + everything else assumed XDG.
        return _home() / ".config" / rel
    if host == "generic":
        raise ValueError(
            "generic host has no config file path; register prints to "
            "stdout for manual merge."
        )
    raise ValueError(f"unknown host {host!r}; supported: {SUPPORTED_HOSTS}")


# ---------------------------------------------------------------------------
# Entry construction + JSON merge
# ---------------------------------------------------------------------------

def build_entry(
    label: str | None = None,
    description: str | None = None,
    home: str | None = None,
) -> dict[str, Any]:
    """Build the ``mcpServers.<key>`` entry that register writes.

    0.4.0: the host entry is just the ``terse-mcp`` command. Storage
    lives at the operator's ``~/.terse/`` (or ``$TERSE_HOME``) and
    per-namespace mappings live in ``<root>/config.toml`` — the host
    JSON does NOT bake in paths any more. That kept the workspace pin
    tied to whichever host wrote the JSON; the mapping table is a
    single trusted source instead.

    ``label`` / ``description`` still land on the CLI args when
    supplied — those are per-installation identity, not storage, and
    an operator with multiple hosts wired against the same home root
    may want the host-name-derived label to differ per host. To
    persist them across every host, set them in ``config.toml`` and
    drop the CLI flags entirely.

    ``home`` is accepted for the (rare) case where the operator wants
    THIS host to pin a non-default home root (``$TERSE_HOME``
    equivalent, baked into the JSON so restart-safe). Omit it — and
    the entry stays minimal — for the standard shared-root install.
    """
    args: list[str] = []
    if home is not None:
        args += ["--home", home]
    if label is not None:
        args += ["--label", label]
    if description is not None:
        args += ["--description", description]
    entry: dict[str, Any] = {"command": "terse-mcp"}
    if args:
        entry["args"] = args
    return entry


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(
            f"existing config at {path} is not a JSON object "
            f"(got {type(data).__name__}); refusing to clobber."
        )
    return data


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Write ``data`` to ``path`` atomically.

    Pattern: serialize → write to ``<path>.<pid>.tmp`` in the same
    directory → ``os.replace`` for an atomic same-volume rename.
    The temp lives next to the target so the rename stays on one volume
    on every supported OS (``%APPDATA%`` on Windows, ``~/Library`` on
    macOS, ``~/`` everywhere). On a different volume ``os.replace``
    would degrade to a copy-then-delete, which is no longer atomic;
    we let that bubble up rather than silently weaken the guarantee.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps(data, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _backup(path: Path) -> Path | None:
    """Copy ``path`` to ``<path>.bak-<UTCtimestamp>`` if it exists.

    Returns the backup path (or ``None`` if the original didn't exist).
    Cheap insurance against a buggy register run; matches the operator's
    observed habit (the friction-report cleanup notes a manual
    ``claude_desktop_config.json.bak-20260430-210740``).
    """
    if not path.exists():
        return None
    ts = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bak = path.with_name(f"{path.name}.bak-{ts}")
    bak.write_bytes(path.read_bytes())
    return bak


# ---------------------------------------------------------------------------
# The register command itself
# ---------------------------------------------------------------------------

_GENERIC_GUIDANCE = (
    "Merge this object under your existing `mcpServers` key. Do NOT "
    "replace your whole config — that will delete your other settings."
)


def _print_generic(key: str, entry: dict[str, Any]) -> int:
    """Emit the JSON snippet + merge guidance for ``--host generic``."""
    snippet = {"mcpServers": {key: entry}}
    print(json.dumps(snippet, indent=2))
    print()
    print(_GENERIC_GUIDANCE)
    return 0


def _claude_code_warning() -> str:
    return (
        "Note: close Claude Code before/after register to avoid clobbering "
        "its in-memory copy of ~/.claude.json. Claude Code rewrites this "
        "file periodically as it runs."
    )


def cmd_register(args: argparse.Namespace) -> int:
    """``terse-mcp register`` entry point.

    Returns a process exit code: ``0`` on success or no-op idempotent
    re-run, ``1`` on refusal-without-force or invalid arguments.

    Side effect: materializes the home root (via
    :func:`ensure_home_root`) as part of every non-generic register.
    Reg + init are the two "materialize the home root" surfaces; the
    server-boot fallback also does it. All three are idempotent.
    """
    host: str | None = getattr(args, "host", None)
    key: str | None = getattr(args, "key", None)
    home: str | None = getattr(args, "home", None)
    label = getattr(args, "label", None)
    description = getattr(args, "description", None)
    force = bool(getattr(args, "force", False))

    # Interactive form: no required args supplied → walk the user
    # through the prompts. Refuse if stdin isn't a tty (CI, scripted
    # invocation) so we don't hang silently on read().
    if host is None and key is None:
        if not sys.stdin.isatty():
            print(
                "error: register has no required arguments and stdin is "
                "not a terminal — refusing interactive prompts. Pass "
                "--host and --key explicitly.",
                file=sys.stderr,
            )
            return 1
        host, key, home, label, description = _interactive_prompts()
        force = False
    else:
        if host is None or key is None:
            print(
                "error: --host and --key are required (or pass NO "
                "arguments for the interactive form).",
                file=sys.stderr,
            )
            return 1

    if host not in SUPPORTED_HOSTS:
        print(
            f"error: unknown --host {host!r}; supported: "
            f"{', '.join(SUPPORTED_HOSTS)}",
            file=sys.stderr,
        )
        return 1

    # Materialize the home root before writing the host JSON so a
    # first-boot has an empty state.terse + commented config.toml
    # ready to edit. `register` and `init` are the two operator-
    # facing materialize surfaces; we do it here regardless of `host`
    # because even `generic` operators want the root ready.
    from .config import (
        ensure_home_root,
        read_namespace_mapping_from_toml,
        resolve_home_root,
    )
    home_root = resolve_home_root(home)
    mapping = read_namespace_mapping_from_toml(home_root / "config.toml")
    default_map = mapping.get("default")
    if default_map:
        default_store = Path(default_map).expanduser()
        if not default_store.is_absolute():
            default_store = home_root / default_store
        default_store = default_store.resolve()
    else:
        default_store = home_root / "state.terse"
    ensure_home_root(home_root, default_store, write_config_template=True)

    entry = build_entry(label=label, description=description, home=home)

    if host == "generic":
        return _print_generic(key, entry)

    config_path = host_config_path(host)
    try:
        existing = _read_json(config_path)
    except (json.JSONDecodeError, ValueError) as e:
        print(f"error: cannot read existing config at {config_path}: {e}",
              file=sys.stderr)
        return 1

    servers = existing.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        print(
            f"error: existing config has non-object 'mcpServers' "
            f"({type(servers).__name__}); refusing to clobber.",
            file=sys.stderr,
        )
        return 1

    current = servers.get(key)
    if current == entry:
        print(
            f"'{key}' already registered in {host} with matching args. "
            "No change."
        )
        return 0

    if current is not None and not force:
        print(
            f"error: key '{key}' already exists in {config_path} with a "
            "different entry. Pass --force to overwrite, or pick a "
            "different --key. Existing entry:",
            file=sys.stderr,
        )
        print(json.dumps(current, indent=2), file=sys.stderr)
        return 1

    servers[key] = entry
    _backup(config_path)
    _atomic_write_json(config_path, existing)

    print(
        f"Registered '{key}' in {host}. Restart {host} to load the "
        f"server. Home root: {home_root}."
    )
    if host == "claude-code":
        print(_claude_code_warning())
    return 0


# ---------------------------------------------------------------------------
# Interactive prompts (no-arg form)
# ---------------------------------------------------------------------------

def _interactive_prompts() -> tuple[
    str, str, str | None, str | None, str | None,
]:
    """Walk the operator through host / key / home / label / description.

    Caller has already verified stdin is a tty. Returns
    ``(host, key, home, label, description)`` with any of the three
    trailing fields possibly ``None`` (empty input skips them).
    """
    print("terse-mcp register — interactive form")
    print()
    print("Available hosts:")
    for i, h in enumerate(SUPPORTED_HOSTS, start=1):
        print(f"  {i}. {h}")
    while True:
        choice = input(f"Host [1-{len(SUPPORTED_HOSTS)}]: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(SUPPORTED_HOSTS):
            host = SUPPORTED_HOSTS[int(choice) - 1]
            break
        if choice in SUPPORTED_HOSTS:
            host = choice
            break
        print(f"  not a valid choice; pick 1-{len(SUPPORTED_HOSTS)} "
              f"or one of {', '.join(SUPPORTED_HOSTS)}")

    key = input("Key (server name) [terse]: ").strip() or "terse"

    from .config import default_home_root
    default_root = str(default_home_root())
    home = input(
        f"Home root [{default_root}, blank = default]: "
    ).strip() or None

    label = input("Label (optional, for AI identity): ").strip() or None
    description = input("Description (optional): ").strip() or None

    print()
    print("Will register:")
    print(f"  host:        {host}")
    print(f"  key:         {key}")
    print(f"  home:        {home or default_root + ' (default)'}")
    print(f"  label:       {label or '(none)'}")
    print(f"  description: {description or '(none)'}")
    confirm = input("Proceed? [y/N]: ").strip().lower()
    if confirm not in ("y", "yes"):
        print("Aborted.")
        sys.exit(0)
    return host, key, home, label, description


def add_register_subparser(sub: argparse._SubParsersAction) -> None:
    """Wire the ``register`` subcommand into the existing argparse layout.

    Called from :func:`mcp_server._build_parser`. Kept here so the
    argparse surface lives next to the implementation it dispatches to.
    """
    p = sub.add_parser(
        "register",
        help=(
            "Add a terse-mcp entry to an MCP host's config (Claude "
            "Desktop, Claude Code, Cursor, Cline, or 'generic' for a "
            "stdout snippet)."
        ),
    )
    p.add_argument(
        "--host",
        choices=SUPPORTED_HOSTS,
        help="MCP host to register with. Omit all args for the "
             "interactive form.",
    )
    p.add_argument("--key", help="Server name to register under "
                                  "(e.g. 'terse', 'search-memory').")
    p.add_argument(
        "--home",
        help="Optional home-root path for THIS host entry (baked into "
             "the host JSON as --home). Omit for the standard shared "
             "$TERSE_HOME / ~/.terse layout.",
    )
    p.add_argument("--label",
                   help="Optional human-readable name surfaced to the AI.")
    p.add_argument("--description",
                   help="Optional free-text description surfaced to the AI.")
    p.add_argument("--force", action="store_true",
                   help="Overwrite an existing entry under the same --key.")
    p.set_defaults(func=cmd_register)
