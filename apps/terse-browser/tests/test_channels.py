"""Unit tests for channel packing + namespace resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from terse_browser.channels import (
    ChannelError,
    apply_declarations,
    run_queries,
    terse_command,
    terse_info,
)
from terse_browser.namespaces import (
    NamespaceError,
    load_browser_config,
    resolve_namespace,
)


@pytest.fixture
def cfg(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    return load_browser_config(home=str(home))


@pytest.fixture
def store(cfg) -> Path:
    """default namespace store path (materialized by load_config)."""
    p = cfg.state_file
    p.write_text("# Root\n## Seed(ok)\n", encoding="utf-8")
    return p


def test_resolve_default(cfg) -> None:
    r = resolve_namespace(cfg, "default")
    assert r.name == "default"
    assert r.path == cfg.state_file
    assert r.exists is True


def test_resolve_invalid(cfg) -> None:
    with pytest.raises(NamespaceError, match="invalid namespace"):
        resolve_namespace(cfg, "Bad.Name")


def test_declarations_and_queries_roundtrip(store: Path, cfg) -> None:
    inv = list(cfg.terse_invocation)
    r = apply_declarations(store, "## Alice(level: 3)\n", invocation=inv)
    assert r.op == "declarations"
    assert r.returncode == 0

    q = run_queries(store, "? Root.Alice\n", invocation=inv)
    assert q.op == "queries"
    assert q.returncode == 0
    assert "Alice" in q.output


def test_terse_command_both_channels(cfg, store: Path) -> None:
    r = terse_command(
        cfg,
        declarations="## Alice(level: 3)\n",
        queries="? Root.Alice\n",
        namespace="default",
    )
    assert r.op == "terse_command"
    assert r.returncode == 0
    assert r.is_error is False
    assert "Alice" in r.output
    assert r.namespace == "default"
    assert r.declarations is not None
    assert r.queries is not None


def test_terse_command_queries_only(cfg, store: Path) -> None:
    r = terse_command(cfg, queries="?\n", namespace="default")
    assert r.op == "terse_command"
    assert "Seed" in r.output


def test_terse_command_both_absent(cfg, store: Path) -> None:
    with pytest.raises(ChannelError, match="at least one channel"):
        terse_command(cfg, declarations="  \n", queries="// comment only\n")


def test_terse_command_missing_ns_queries(cfg) -> None:
    with pytest.raises(NamespaceError, match="does not exist"):
        terse_command(cfg, queries="?\n", namespace="nope-yet")


def test_info_is_terse_not_json(cfg, store: Path) -> None:
    info = terse_info(cfg)
    assert info.is_error is False
    body = info.output.lstrip()
    assert body.startswith("#")
    assert not body.startswith("{")
    assert "Terse Info" in body
    assert "Namespaces" in body
    assert "default" in body
    # No path leakage
    assert "state.terse" not in body
    assert str(cfg.home_root) not in body
