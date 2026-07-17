"""Tests for home-root resolution, defaults, env var, and where/init.

The 0.4.0 redesign replaced the per-OS ``~/Documents/TERSE`` /
``~/TERSE`` split with a single trusted home root at ``~/.terse/``
(``$TERSE_HOME`` relocates it). This file locks the new resolution
behavior; the mapping-table semantics live in ``test_mapping.py``.

File is still named ``test_workspace.py`` for git-history continuity —
the concept is now "home root", but ``workspace`` was the pre-0.4.0
name for the same object.
"""

from __future__ import annotations

import sys
from argparse import Namespace
from pathlib import Path

import pytest

from terse_mcp.config import (
    default_home_root,
    ensure_home_root,
    resolve_home_root,
    resolve_terse_invocation,
)


@pytest.fixture(autouse=True)
def _isolate_terse_home_env(monkeypatch):
    """Never let an operator's real $TERSE_HOME leak into a unit test.

    Every test in this file drives resolution directly and must see a
    clean env — otherwise a local dev machine with `$TERSE_HOME` set
    would silently green tests that are supposed to prove the default
    branch fires. Individual tests re-set it explicitly when needed.
    """
    monkeypatch.delenv("TERSE_HOME", raising=False)


# ---------------------------------------------------------------------------
# default_home_root
# ---------------------------------------------------------------------------

class TestDefaultHomeRoot:
    """The root is ``~/.terse`` on every supported OS — deliberate
    departure from 0.3.x's per-OS split. Dotfile-in-home mirrors the
    convention operators already recognise (``~/.ssh``, ``~/.aws``).
    """

    def test_windows_default_is_dot_terse(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(Path, "home", lambda: Path("C:/Users/Alice"))
        d = default_home_root()
        assert d == Path("C:/Users/Alice/.terse")

    def test_macos_default_is_dot_terse(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(Path, "home", lambda: Path("/Users/alice"))
        d = default_home_root()
        assert d == Path("/Users/alice/.terse")

    def test_linux_default_is_dot_terse(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(Path, "home", lambda: Path("/home/alice"))
        d = default_home_root()
        assert d == Path("/home/alice/.terse")


# ---------------------------------------------------------------------------
# resolve_home_root
# ---------------------------------------------------------------------------

class TestResolveHomeRoot:
    def test_none_falls_back_to_env_then_default(self, monkeypatch):
        # No env set (autouse fixture cleared it).
        got = resolve_home_root(None)
        assert got == default_home_root()

    def test_env_var_overrides_default(self, monkeypatch, tmp_path):
        env_root = tmp_path / "env-root"
        env_root.mkdir()
        monkeypatch.setenv("TERSE_HOME", str(env_root))
        got = resolve_home_root(None)
        assert got == env_root.resolve()

    def test_explicit_arg_overrides_env(self, monkeypatch, tmp_path):
        env_root = tmp_path / "env-root"
        env_root.mkdir()
        cli_root = tmp_path / "cli-root"
        cli_root.mkdir()
        monkeypatch.setenv("TERSE_HOME", str(env_root))
        got = resolve_home_root(str(cli_root))
        assert got == cli_root.resolve()

    def test_relative_arg_resolves_to_absolute(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "rel-root").mkdir()
        got = resolve_home_root("./rel-root")
        assert got.is_absolute()
        assert got == (tmp_path / "rel-root").resolve()

    def test_tilde_expanded(self, tmp_path, monkeypatch):
        # ``expanduser`` on Windows reads $USERPROFILE (not Path.home()
        # under a monkeypatch); set both for portability.
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        got = resolve_home_root("~/mine")
        assert got == (tmp_path / "mine").resolve()

    def test_does_not_create_anything(self, tmp_path):
        d = tmp_path / "should-not-appear"
        resolve_home_root(str(d))
        assert not d.exists()


# ---------------------------------------------------------------------------
# resolve_terse_invocation — unchanged from 0.3.x, kept covered
# ---------------------------------------------------------------------------

class TestResolveTerseInvocation:
    def test_default_uses_sys_executable_dash_m(self):
        inv = resolve_terse_invocation(None)
        assert inv == [sys.executable, "-m", "terse_py.cli"]

    def test_explicit_absolute_path_used_as_is(self, tmp_path):
        fake = tmp_path / "myterse"
        fake.write_text("", encoding="utf-8")
        inv = resolve_terse_invocation(str(fake))
        assert inv == [str(fake)]

    def test_explicit_relative_resolves_via_which(self, monkeypatch):
        import terse_mcp.config as cfg_mod

        monkeypatch.setattr(
            cfg_mod.shutil, "which", lambda name: f"/fake/bin/{name}",
        )
        inv = resolve_terse_invocation("terse-py")
        assert inv == ["/fake/bin/terse-py"]

    def test_explicit_unresolvable_returns_input(self, monkeypatch):
        import terse_mcp.config as cfg_mod

        monkeypatch.setattr(cfg_mod.shutil, "which", lambda name: None)
        inv = resolve_terse_invocation("definitely-not-on-path")
        assert inv == ["definitely-not-on-path"]


# ---------------------------------------------------------------------------
# ensure_home_root
# ---------------------------------------------------------------------------

class TestEnsureHomeRoot:
    def test_creates_dir_and_empty_state_file(self, tmp_path):
        d = tmp_path / "root"
        s = d / "state.terse"
        ensure_home_root(d, s)
        assert d.is_dir()
        assert s.is_file()
        assert s.read_text(encoding="utf-8") == ""

    def test_idempotent_preserves_existing_state(self, tmp_path):
        d = tmp_path / "root"
        d.mkdir()
        s = d / "state.terse"
        s.write_text("# Existing\n## Data(yes)\n", encoding="utf-8")
        ensure_home_root(d, s)
        assert s.read_text(encoding="utf-8") == "# Existing\n## Data(yes)\n"

    def test_creates_intermediate_parents(self, tmp_path):
        d = tmp_path / "deeply" / "nested" / "root"
        s = d / "state.terse"
        ensure_home_root(d, s)
        assert s.is_file()

    def test_config_template_written_when_requested(self, tmp_path):
        d = tmp_path / "root"
        s = d / "state.terse"
        ensure_home_root(d, s, write_config_template=True)
        config = d / "config.toml"
        assert config.is_file()
        body = config.read_text(encoding="utf-8")
        # Template exposes every key the loader reads — including the
        # label/description fields the pre-0.4 example file omitted.
        for key in (
            "label",
            "description",
            "terse_executable",
            "timeout_seconds",
            "lock_timeout_seconds",
            "allow_namespace_create",
            "namespaces",
        ):
            assert key in body, f"config template missing {key!r}"

    def test_config_template_not_overwritten_when_present(self, tmp_path):
        d = tmp_path / "root"
        s = d / "state.terse"
        d.mkdir()
        (d / "config.toml").write_text(
            "[terse_mcp]\nlabel = \"kept\"\n", encoding="utf-8",
        )
        ensure_home_root(d, s, write_config_template=True)
        assert (d / "config.toml").read_text(
            encoding="utf-8",
        ) == "[terse_mcp]\nlabel = \"kept\"\n"

    def test_config_template_absent_by_default(self, tmp_path):
        d = tmp_path / "root"
        s = d / "state.terse"
        ensure_home_root(d, s)  # no write_config_template=True
        assert not (d / "config.toml").exists()


# ---------------------------------------------------------------------------
# `terse-mcp where` and `terse-mcp init` subcommands (in-process)
# ---------------------------------------------------------------------------

from terse_mcp.mcp_server import cmd_init, cmd_where


def _ns(**overrides):
    base = dict(home=None, namespace=None)
    base.update(overrides)
    return Namespace(**base)


class TestWhereSubcommand:
    def test_where_prints_home_root_no_creation(
        self, tmp_path, monkeypatch, capsys,
    ):
        target = tmp_path / "where-root"
        monkeypatch.setenv("TERSE_HOME", str(target))
        rc = cmd_where(_ns())
        assert rc == 0
        out = capsys.readouterr().out
        assert str(target) in out
        assert "home root" in out
        # `where` MUST NOT create the directory.
        assert not target.exists()

    def test_where_explicit_home_overrides_env(
        self, tmp_path, monkeypatch, capsys,
    ):
        env_root = tmp_path / "env-root"
        cli_root = tmp_path / "cli-root"
        monkeypatch.setenv("TERSE_HOME", str(env_root))
        rc = cmd_where(_ns(home=str(cli_root)))
        assert rc == 0
        out = capsys.readouterr().out
        assert str(cli_root) in out
        assert str(env_root) not in out

    def test_where_lists_no_mappings_hint(
        self, tmp_path, monkeypatch, capsys,
    ):
        monkeypatch.setenv("TERSE_HOME", str(tmp_path / "root"))
        cmd_where(_ns())
        out = capsys.readouterr().out
        # A fresh install has no mappings; the operator should see that
        # clearly, not an empty spot.
        assert "(none)" in out

    def test_where_lists_mappings(
        self, tmp_path, monkeypatch, capsys,
    ):
        root = tmp_path / "root"
        root.mkdir()
        (root / "config.toml").write_text(
            "[namespaces]\nproj-a = \"stores/proj-a.terse\"\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("TERSE_HOME", str(root))
        cmd_where(_ns())
        out = capsys.readouterr().out
        assert "proj-a" in out
        assert "stores/proj-a.terse" in out


class TestInitSubcommand:
    def test_init_creates_home_root_and_state_file(
        self, tmp_path, monkeypatch, capsys,
    ):
        target = tmp_path / "init-root"
        monkeypatch.setenv("TERSE_HOME", str(target))
        rc = cmd_init(_ns())
        assert rc == 0
        assert target.is_dir()
        assert (target / "state.terse").is_file()
        assert (target / "config.toml").is_file()
        out = capsys.readouterr().out
        assert str(target) in out

    def test_init_is_idempotent(self, tmp_path, monkeypatch, capsys):
        target = tmp_path / "init-root"
        target.mkdir()
        (target / "state.terse").write_text("# Existing\n", encoding="utf-8")
        monkeypatch.setenv("TERSE_HOME", str(target))
        rc = cmd_init(_ns())
        assert rc == 0
        assert (target / "state.terse").read_text(
            encoding="utf-8",
        ) == "# Existing\n"

    def test_init_writes_config_template_with_label_and_description(
        self, tmp_path, monkeypatch,
    ):
        target = tmp_path / "init-root"
        monkeypatch.setenv("TERSE_HOME", str(target))
        cmd_init(_ns())
        body = (target / "config.toml").read_text(encoding="utf-8")
        # The pre-0.4 example file omitted these two keys even though
        # the loader read them. The 0.4 template must cover them.
        assert "label" in body
        assert "description" in body

    def test_init_home_flag_overrides_env(
        self, tmp_path, monkeypatch, capsys,
    ):
        env_root = tmp_path / "env-root"
        cli_root = tmp_path / "cli-root"
        monkeypatch.setenv("TERSE_HOME", str(env_root))
        rc = cmd_init(_ns(home=str(cli_root)))
        assert rc == 0
        assert cli_root.is_dir()
        assert not env_root.exists()


class TestInitNamespaceFlag:
    """``terse-mcp init --namespace <ns>`` — operator-facing store
    materialization. Respects mappings from config.toml when present.
    """

    def test_creates_conventional_namespaced_store(
        self, tmp_path, monkeypatch, capsys,
    ):
        target = tmp_path / "ns-root"
        monkeypatch.setenv("TERSE_HOME", str(target))
        rc = cmd_init(_ns(namespace="proj-a"))
        assert rc == 0
        assert (target / "stores" / "proj-a.terse").is_file()
        # Home root + default state file are also ensured.
        assert (target / "state.terse").is_file()
        out = capsys.readouterr().out
        assert "proj-a" in out

    def test_respects_mapped_target(self, tmp_path, monkeypatch, capsys):
        root = tmp_path / "ns-root"
        root.mkdir()
        mapped = tmp_path / "elsewhere" / "custom.terse"
        (root / "config.toml").write_text(
            f'[namespaces]\nproj-a = "{mapped.as_posix()}"\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("TERSE_HOME", str(root))
        rc = cmd_init(_ns(namespace="proj-a"))
        assert rc == 0
        # Mapped target created, NOT the conventional stores/proj-a.terse.
        assert mapped.is_file()
        assert not (root / "stores" / "proj-a.terse").exists()

    def test_idempotent_preserves_data(self, tmp_path, monkeypatch, capsys):
        target = tmp_path / "ns-root"
        monkeypatch.setenv("TERSE_HOME", str(target))
        cmd_init(_ns(namespace="proj-a"))
        store = target / "stores" / "proj-a.terse"
        store.write_text("## Kept(v: 1)\n", encoding="utf-8")
        rc = cmd_init(_ns(namespace="proj-a"))
        assert rc == 0
        assert store.read_text(encoding="utf-8") == "## Kept(v: 1)\n"

    def test_default_namespace_is_noop(self, tmp_path, monkeypatch, capsys):
        target = tmp_path / "ns-root"
        monkeypatch.setenv("TERSE_HOME", str(target))
        rc = cmd_init(_ns(namespace="default"))
        assert rc == 0
        assert (target / "state.terse").is_file()
        assert not (target / "stores").exists()

    @pytest.mark.parametrize("bad", [
        "../evil", "A", "foo.bar", "a/b", "-x", "",
    ])
    def test_rejects_invalid_token(
        self, tmp_path, monkeypatch, capsys, bad,
    ):
        target = tmp_path / "ns-root"
        monkeypatch.setenv("TERSE_HOME", str(target))
        rc = cmd_init(_ns(namespace=bad))
        assert rc == 1
        # Reject BEFORE materializing anything under stores/.
        assert not (target / "stores").exists()
        err = capsys.readouterr().err
        assert "namespace" in err.lower()
