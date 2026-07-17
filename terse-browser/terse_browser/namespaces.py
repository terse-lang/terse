"""Namespace resolution for TERSE Browser — same rules as terse-mcp.

The UI and HTTP API speak only **namespace tokens**. On-disk paths are
resolved server-side from the operator home root (``~/.terse/`` or
``$TERSE_HOME``) and the ``[namespaces]`` table in ``config.toml``.

We load config through ``terse_mcp.config.load_config`` so the browser
and MCP never drift on home-root / mapping semantics.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from terse_mcp.config import (
    NAMESPACE_RE,
    TerseMcpConfig,
    load_config,
)
from terse_py import Container, Object, StateTree, dumps

# Re-export for callers / type hints.
__all__ = [
    "NAMESPACE_RE",
    "NamespaceError",
    "ResolvedNamespace",
    "TerseMcpConfig",
    "build_info_terse",
    "ensure_namespace_for_write",
    "list_known_stores",
    "load_browser_config",
    "operator_where",
    "require_namespace_for_read",
    "resolve_namespace",
    "resolve_store_path",
    "validate_namespace",
]

# Same rule text as MCP wire errors (AI-safe / operator-safe either way).
_NAMESPACE_RULE_TEXT = (
    "namespace must match ^[a-z0-9][a-z0-9_-]{0,63}$ (lowercase letters, "
    "digits, hyphens, underscores; first char alphanumeric; 1-64 chars)."
)


class NamespaceError(Exception):
    """Invalid or unusable namespace (message has no filesystem path)."""


@dataclass(frozen=True)
class ResolvedNamespace:
    """A validated namespace and its resolved store path (server-only)."""

    name: str
    path: Path
    mapped: bool
    exists: bool


def load_browser_config(
    *,
    home: str | None = None,
    config: str | None = None,
) -> TerseMcpConfig:
    """Load the same home-root config MCP uses.

    Materializes ``~/.terse/`` + default ``state.terse`` on first run
    (via ``load_config`` → ``ensure_home_root``).
    """
    args = SimpleNamespace(
        home=home,
        config=config,
        terse_exe=None,
        timeout=None,
        lock_timeout=None,
        label=None,
        description=None,
        allow_namespace_create=False,
    )
    return load_config(args)


def validate_namespace(ns: str) -> str:
    """Return ``ns`` if it matches the wire regex; else raise NamespaceError."""
    if not isinstance(ns, str) or not NAMESPACE_RE.match(ns):
        raise NamespaceError(
            f"invalid namespace {ns!r}. {_NAMESPACE_RULE_TEXT}"
        )
    return ns


def resolve_store_path(cfg: TerseMcpConfig, ns: str) -> tuple[Path, bool]:
    """Map a validated namespace to (path, is_mapped)."""
    mapped = cfg.namespace_map.get(ns)
    if mapped is not None:
        return mapped, True
    if ns == "default":
        return cfg.state_file, False
    return cfg.home_root / "stores" / f"{ns}.terse", False


def resolve_namespace(
    cfg: TerseMcpConfig,
    namespace: str | None = "default",
) -> ResolvedNamespace:
    """Validate + resolve. Does not create missing non-default stores."""
    name = validate_namespace(namespace or "default")
    path, mapped = resolve_store_path(cfg, name)
    return ResolvedNamespace(
        name=name,
        path=path,
        mapped=mapped,
        exists=path.is_file(),
    )


def ensure_namespace_for_write(
    cfg: TerseMcpConfig,
    resolved: ResolvedNamespace,
) -> ResolvedNamespace:
    """Materialize store file when writing is allowed (MCP auto-create rules).

    * ``default`` — always available (boot materializes it).
    * mapped namespaces — always writable (operator consented via map).
    * other namespaces — only if ``allow_namespace_create``.
    """
    if resolved.exists:
        return resolved
    if resolved.name == "default":
        resolved.path.parent.mkdir(parents=True, exist_ok=True)
        resolved.path.touch()
        return ResolvedNamespace(
            name=resolved.name,
            path=resolved.path,
            mapped=resolved.mapped,
            exists=True,
        )
    if resolved.mapped or cfg.allow_namespace_create:
        resolved.path.parent.mkdir(parents=True, exist_ok=True)
        resolved.path.touch()
        return ResolvedNamespace(
            name=resolved.name,
            path=resolved.path,
            mapped=resolved.mapped,
            exists=True,
        )
    raise NamespaceError(
        f"namespace {resolved.name!r} does not exist. "
        "The terse namespace must be created first in order to use — "
        "ask the operator to create it (or to enable automatic "
        "namespace creation)."
    )


def require_namespace_for_read(
    resolved: ResolvedNamespace,
) -> ResolvedNamespace:
    """Reads never materialize storage."""
    if resolved.exists:
        return resolved
    if resolved.name == "default":
        # default should exist after load_config; treat missing as error
        raise NamespaceError(
            f"namespace {resolved.name!r} does not exist."
        )
    raise NamespaceError(
        f"namespace {resolved.name!r} does not exist. "
        "The terse namespace must be created first in order to use — "
        "ask the operator to create it (or to enable automatic "
        "namespace creation)."
    )


def list_known_stores(cfg: TerseMcpConfig) -> list[tuple[str, Path]]:
    """Union of default + mapped + conventional stores/*.terse (MCP shape)."""
    collected: dict[str, Path] = {"default": cfg.state_file}
    for token, mapped_path in cfg.namespace_map.items():
        collected[token] = mapped_path

    stores_dir = cfg.home_root / "stores"
    if stores_dir.is_dir():
        for path in sorted(stores_dir.iterdir()):
            if not (path.is_file() and path.suffix == ".terse"):
                continue
            name = path.stem
            if not NAMESPACE_RE.match(name) or name == "default":
                continue
            collected.setdefault(name, path)

    default_path = collected.pop("default")
    entries: list[tuple[str, Path]] = [("default", default_path)]
    for name in sorted(collected):
        entries.append((name, collected[name]))
    return entries


def _namespace_object(name: str, path: Path) -> Object:
    """One ``## Namespaces`` child — size/modified or absent (no path)."""
    obj = Object(display_name=name)
    if path.exists() and path.is_file():
        stat = path.stat()
        obj.set_identifier("size bytes", stat.st_size)
        obj.set_identifier(
            "modified",
            dt.datetime.fromtimestamp(
                stat.st_mtime, tz=dt.timezone.utc,
            ).replace(tzinfo=None),
        )
    else:
        obj.add_flag("absent")
    return obj


def build_info_terse(
    cfg: TerseMcpConfig,
    *,
    namespace: str | None = None,
) -> str:
    """Build MCP-shaped ``terse_info`` body as TERSE text (no paths)."""
    if namespace is not None:
        ns = validate_namespace(namespace)
        path, _mapped = resolve_store_path(cfg, ns)
        entries = [(ns, path)]
    else:
        entries = list_known_stores(cfg)

    tree = StateTree()
    root = Container(display_name="Terse Info", depth=1)
    if cfg.label is not None:
        root.set_identifier("label", cfg.label)
    root.set_identifier("allow_namespace_create", cfg.allow_namespace_create)
    if cfg.description is not None:
        root.text = cfg.description
    namespaces = Container(display_name="Namespaces", depth=2)
    for name, path in entries:
        namespaces.add_child(_namespace_object(name, path))
    root.add_child(namespaces)
    tree.add_root(root)
    return dumps(tree)


def operator_where(cfg: TerseMcpConfig) -> dict[str, Any]:
    """Operator-only summary (paths OK) — for /api/health, not info body."""
    return {
        "home_root": str(cfg.home_root),
        "default_store": str(cfg.state_file),
        "label": cfg.label,
        "description": cfg.description,
        "allow_namespace_create": cfg.allow_namespace_create,
        "mapped_namespaces": {
            k: str(v) for k, v in sorted(cfg.namespace_map.items())
        },
    }
