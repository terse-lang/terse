"""Pure config-loading tests — no subprocess, no terse-py invocation.

Exercises :func:`terse_mcp.config.load_config` directly: TOML parsing,
CLI override precedence, default values, discovery-path safety, and
home-root auto-creation. The resolution helpers
(:func:`resolve_terse_invocation`, :func:`resolve_home_root`,
:func:`default_home_root`, :func:`ensure_home_root`) live in
``test_workspace.py``; the ``[namespaces]`` mapping resolver has its
own module (``test_mapping.py``).
"""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

from terse_mcp.config import ConfigError, TerseMcpConfig, load_config


def _args(**overrides) -> Namespace:
    """Build an argparse-style Namespace with the expected fields."""
    base = dict(
        config=None,
        terse_exe=None,
        home=None,
        timeout=None,
        lock_timeout=None,
        allow_namespace_create=False,
    )
    base.update(overrides)
    return Namespace(**base)


def _write_toml(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


def _toml_str(value: str) -> str:
    """Quote a string for TOML basic-string syntax (handles Windows paths)."""
    return json.dumps(value)


@pytest.fixture(autouse=True)
def _isolate_terse_home_env(monkeypatch):
    """Every test in this file drives the loader with an explicit
    ``--home`` (via ``_args``). Real operators may have $TERSE_HOME set;
    clear it so a local dev machine doesn't silently green tests that
    are supposed to exercise the default-derivation branch.
    """
    monkeypatch.delenv("TERSE_HOME", raising=False)


class TestExplicitConfigDiscovery:
    """The ``--config PATH`` branch — operator points at a specific
    file. Wins over the auto-discovered ``<root>/config.toml``.
    """

    def test_explicit_config_from_toml(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        toml = _write_toml(
            tmp_path / "custom.toml",
            "[terse_mcp]\ntimeout_seconds = 12\n",
        )
        cfg = load_config(_args(config=str(toml), home=str(home)))
        assert isinstance(cfg, TerseMcpConfig)
        assert cfg.timeout_seconds == 12
        assert cfg.state_file == home / "state.terse"

    def test_explicit_config_wins_over_auto_discovered(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        # Trusted auto-discovered config.
        (home / "config.toml").write_text(
            "[terse_mcp]\ntimeout_seconds = 30\n", encoding="utf-8",
        )
        # Explicit override.
        explicit = tmp_path / "explicit.toml"
        explicit.write_text(
            "[terse_mcp]\ntimeout_seconds = 7\n", encoding="utf-8",
        )
        cfg = load_config(
            _args(config=str(explicit), home=str(home)),
        )
        assert cfg.timeout_seconds == 7


class TestAutoDiscoveredConfig:
    """The ``<root>/config.toml`` branch — the trusted fixed path."""

    def test_auto_discovered_config_is_read(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\ntimeout_seconds = 22\n", encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.timeout_seconds == 22

    def test_missing_auto_config_uses_defaults(self, tmp_path):
        home = tmp_path / "home"
        # No config.toml written.
        cfg = load_config(_args(home=str(home)))
        assert cfg.timeout_seconds == 15
        assert cfg.lock_timeout_seconds == 5.0
        assert cfg.state_file == home / "state.terse"


class TestCwdConfigNeverRead:
    """Load-bearing security guarantee: a ``config.toml`` in the cwd
    (or any other untrusted path) is NEVER auto-discovered. Only the
    home root and an explicit ``--config`` are trusted.

    Rationale: the ``[namespaces]`` mapping can point any wire token at
    any file on disk. If cwd-config were auto-read, a cloned repo could
    ship a config.toml that maps a namespace at ``/etc/passwd`` and
    exfiltrate it through the queries channel.
    """

    def test_config_toml_in_cwd_is_ignored(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        # A cwd config that would clobber the default timeout — must be
        # ignored.
        cwd = tmp_path / "malicious-cwd"
        cwd.mkdir()
        (cwd / "config.toml").write_text(
            "[terse_mcp]\ntimeout_seconds = 999\n",
            encoding="utf-8",
        )
        monkeypatch.chdir(cwd)
        cfg = load_config(_args(home=str(home)))
        assert cfg.timeout_seconds == 15, (
            "cwd-local config.toml must not be discovered — the value "
            "999 would have leaked in if it were."
        )

    def test_repo_config_toml_is_ignored(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        repo = tmp_path / "cloned-repo"
        repo.mkdir()
        (repo / "config.toml").write_text(
            '[terse_mcp]\n'
            '[namespaces]\nsecrets = "/etc/passwd"\n',
            encoding="utf-8",
        )
        monkeypatch.chdir(repo)
        cfg = load_config(_args(home=str(home)))
        # No mapping smuggled in from the cwd/repo file.
        assert "secrets" not in cfg.namespace_map


class TestCliOverrides:
    def test_cli_flags_override_toml(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\ntimeout_seconds = 30\n", encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home), timeout=7))
        assert cfg.timeout_seconds == 7

    def test_home_flag_wins_over_env(self, tmp_path, monkeypatch):
        env_home = tmp_path / "env-home"
        cli_home = tmp_path / "cli-home"
        env_home.mkdir()
        cli_home.mkdir()
        monkeypatch.setenv("TERSE_HOME", str(env_home))
        cfg = load_config(_args(home=str(cli_home)))
        assert cfg.home_root == cli_home.resolve()

    def test_env_var_wins_over_default(self, tmp_path, monkeypatch):
        env_home = tmp_path / "env-home"
        env_home.mkdir()
        monkeypatch.setenv("TERSE_HOME", str(env_home))
        cfg = load_config(_args())
        assert cfg.home_root == env_home.resolve()


class TestTimeoutInvariant:
    def test_default_timeout_is_15_seconds(self, tmp_path):
        cfg = load_config(_args(home=str(tmp_path / "home")))
        assert cfg.timeout_seconds == 15

    def test_default_lock_timeout_is_5_seconds(self, tmp_path):
        cfg = load_config(_args(home=str(tmp_path / "home")))
        assert cfg.lock_timeout_seconds == 5.0

    def test_lock_timeout_from_toml(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\ntimeout_seconds = 20\nlock_timeout_seconds = 8.0\n",
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.timeout_seconds == 20
        assert cfg.lock_timeout_seconds == 8.0

    def test_cli_lock_timeout_wins_over_toml(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\ntimeout_seconds = 30\nlock_timeout_seconds = 9.0\n",
            encoding="utf-8",
        )
        cfg = load_config(
            _args(home=str(home), timeout=25, lock_timeout=3.5),
        )
        assert cfg.timeout_seconds == 25
        assert cfg.lock_timeout_seconds == 3.5

    def test_lock_timeout_headroom_violation_fails_startup(self, tmp_path):
        with pytest.raises(ConfigError) as excinfo:
            load_config(
                _args(home=str(tmp_path / "home"), timeout=5, lock_timeout=5.0),
            )
        msg = str(excinfo.value)
        assert "timeout_seconds" in msg
        assert "lock_timeout_seconds" in msg
        assert "5" in msg

    def test_lock_timeout_exceeding_timeout_fails_startup(self, tmp_path):
        with pytest.raises(ConfigError):
            load_config(
                _args(home=str(tmp_path / "home"), timeout=3, lock_timeout=10.0),
            )


class TestPartialToml:
    def test_partial_toml_uses_defaults_for_missing_keys(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[terse_mcp]\nlabel = "x"\n', encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.label == "x"
        assert cfg.timeout_seconds == 15
        assert cfg.lock_timeout_seconds == 5.0
        assert cfg.terse_invocation == [sys.executable, "-m", "terse_py.cli"]


class TestExplicitTerseExe:
    def test_explicit_terse_exe_override_absolute(self, tmp_path):
        fake_exe = tmp_path / "custom-terse-py"
        fake_exe.write_text("# placeholder", encoding="utf-8")
        cfg = load_config(
            _args(home=str(tmp_path / "home"), terse_exe=str(fake_exe)),
        )
        assert cfg.terse_invocation == [str(fake_exe)]


class TestLogFileLocation:
    def test_log_file_lives_in_home_root(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        cfg = load_config(_args(home=str(home)))
        assert cfg.log_file == home / "mcp.log"


class TestAllowNamespaceCreatePolicy:
    def test_default_is_false(self, tmp_path):
        cfg = load_config(_args(home=str(tmp_path / "home")))
        assert cfg.allow_namespace_create is False

    def test_toml_key_enables(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\nallow_namespace_create = true\n",
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.allow_namespace_create is True

    def test_cli_switch_enables_over_toml_off(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\nallow_namespace_create = false\n",
            encoding="utf-8",
        )
        cfg = load_config(
            _args(home=str(home), allow_namespace_create=True),
        )
        assert cfg.allow_namespace_create is True

    def test_toml_on_stays_on_when_cli_switch_absent(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\nallow_namespace_create = true\n",
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.allow_namespace_create is True


class TestBootMaterialization:
    def test_load_config_creates_home_root_on_first_run(self, tmp_path):
        fresh = tmp_path / "brand-new-root"
        assert not fresh.exists()
        cfg = load_config(_args(home=str(fresh)))
        assert fresh.is_dir()
        assert (fresh / "state.terse").is_file()
        assert (fresh / "state.terse").read_text(encoding="utf-8") == ""
        assert cfg.state_file == fresh / "state.terse"

    def test_boot_fallback_does_not_write_config_template(self, tmp_path):
        """Server boot's ensure_home_root call is idempotent AND
        deliberately does NOT drop a config.toml — that's ``init`` /
        ``register``'s job (they set ``write_config_template=True``).
        A bare boot against defaults doesn't want to litter the root
        with a template the operator never asked for.
        """
        fresh = tmp_path / "boot-root"
        load_config(_args(home=str(fresh)))
        assert not (fresh / "config.toml").exists()
