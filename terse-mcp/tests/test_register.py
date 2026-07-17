"""Tests for the ``terse-mcp register`` subcommand.

Coverage:
- Per-OS path resolution for each supported host.
- Atomic write preserves unrelated top-level keys.
- ``--force`` semantics: refuse without it when key exists; overwrite with it.
- Idempotency: same args → no-op exit 0.
- ``--host generic`` writes nothing, prints JSON + merge guidance.
- Backup file is created on every write.
- The claude-code success message includes the race-window warning.
- Interactive form refuses non-tty stdin.
- 0.4.0: entries are bare `terse-mcp` (no `--workspace` baked in).
- 0.4.0: register materializes the home root (config.toml template +
  empty state.terse) as a side effect.
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

import pytest

import terse_mcp.register as reg


def _ns(**overrides) -> argparse.Namespace:
    base = dict(
        cmd="register",
        host=None,
        key=None,
        home=None,
        label=None,
        description=None,
        force=False,
    )
    base.update(overrides)
    return argparse.Namespace(**base)


@pytest.fixture(autouse=True)
def _isolate_terse_home(monkeypatch, tmp_path):
    """Every register test that runs the real cmd_register side-effect
    should target a temp home root, never the operator's real one.

    Individual tests may override by passing an explicit ``home=`` to
    ``_ns`` — but the default env pin catches accidental writes to
    ``~/.terse/``.
    """
    monkeypatch.setenv("TERSE_HOME", str(tmp_path / "test-home"))


# ---------------------------------------------------------------------------
# Per-OS path resolution
# ---------------------------------------------------------------------------

class TestHostConfigPath:
    def test_claude_desktop_windows(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("APPDATA", r"C:\Users\Foo\AppData\Roaming")
        p = reg.host_config_path("claude-desktop", platform="win32")
        assert p == Path(
            r"C:\Users\Foo\AppData\Roaming\Claude\claude_desktop_config.json"
        )

    def test_claude_desktop_macos(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(reg, "_home", lambda: Path("/Users/foo"))
        p = reg.host_config_path("claude-desktop", platform="darwin")
        assert p == Path(
            "/Users/foo/Library/Application Support/Claude/"
            "claude_desktop_config.json"
        )

    def test_claude_desktop_linux_unsupported(self):
        with pytest.raises(ValueError, match="not available on platform"):
            reg.host_config_path("claude-desktop", platform="linux")

    def test_claude_code_uniform_across_platforms(
        self, monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(reg, "_home", lambda: Path("/h/foo"))
        for plat in ("win32", "darwin", "linux"):
            p = reg.host_config_path("claude-code", platform=plat)
            assert p == Path("/h/foo/.claude.json"), (
                f"claude-code path differs on {plat}: {p}"
            )

    def test_cursor_uses_home_dotfile_on_windows(
        self, monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(reg, "_home", lambda: Path(r"C:\Users\Foo"))
        p = reg.host_config_path("cursor", platform="win32")
        assert p == Path(r"C:\Users\Foo\.cursor\mcp.json")

    def test_cline_uses_publisher_extension_slug(
        self, monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(reg, "_home", lambda: Path("/h/foo"))
        monkeypatch.setenv("APPDATA", r"C:\Users\Foo\AppData\Roaming")
        for plat in ("win32", "darwin", "linux"):
            p = reg.host_config_path("cline", platform=plat)
            assert "saoudrizwan.claude-dev" in str(p)
            assert p.name == "cline_mcp_settings.json"

    def test_generic_has_no_path(self):
        with pytest.raises(ValueError, match="generic"):
            reg.host_config_path("generic")

    def test_unknown_host_raises(self):
        with pytest.raises(ValueError, match="unknown host"):
            reg.host_config_path("nonexistent")


# ---------------------------------------------------------------------------
# Entry construction — 0.4.0 shape (bare `terse-mcp`)
# ---------------------------------------------------------------------------

class TestBuildEntry:
    def test_minimal_entry_has_no_args(self):
        e = reg.build_entry()
        assert e == {"command": "terse-mcp"}, (
            "0.4.0: default entry must be bare — the shared home root "
            "carries every per-namespace path in config.toml."
        )

    def test_entry_with_label_and_description(self):
        e = reg.build_entry(label="My Label", description="My Desc")
        assert e["args"] == [
            "--label", "My Label",
            "--description", "My Desc",
        ]

    def test_entry_with_home_pinning(self):
        e = reg.build_entry(home="/custom/root")
        assert e["args"] == ["--home", "/custom/root"]

    def test_entry_with_all_three(self):
        e = reg.build_entry(
            label="L", description="D", home="/custom",
        )
        assert e["args"] == [
            "--home", "/custom", "--label", "L", "--description", "D",
        ]

    def test_omits_label_and_description_when_none(self):
        e = reg.build_entry()
        assert "args" not in e or "--label" not in e.get("args", [])

    def test_no_workspace_flag_ever_emitted(self):
        """Load-bearing guard: 0.4.0 host entries must not carry the
        pre-4 ``--workspace`` flag. If a future refactor re-introduces
        it, this test catches the regression at PR time.
        """
        for kwargs in ({}, {"label": "x"}, {"home": "/y"}):
            e = reg.build_entry(**kwargs)
            args = e.get("args", [])
            assert "--workspace" not in args


# ---------------------------------------------------------------------------
# cmd_register — file behavior
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect ``host_config_path`` to a tmp file for any host."""
    config = tmp_path / "host_config.json"
    monkeypatch.setattr(
        reg, "host_config_path",
        lambda host, platform=None: config,
    )
    return config


class TestRegisterAtomicMerge:
    def test_preserves_unrelated_top_level_keys(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        fake_config_path.write_text(json.dumps({
            "preferences": {"theme": "dark"},
            "telemetry_opt_out": True,
            "mcpServers": {
                "other-server": {"command": "other", "args": []},
            },
        }), encoding="utf-8")

        rc = reg.cmd_register(_ns(host="claude-desktop", key="terse"))
        assert rc == 0

        result = json.loads(fake_config_path.read_text(encoding="utf-8"))
        # Unrelated keys preserved verbatim.
        assert result["preferences"] == {"theme": "dark"}
        assert result["telemetry_opt_out"] is True
        assert "other-server" in result["mcpServers"]
        # New entry added.
        assert "terse" in result["mcpServers"]
        assert result["mcpServers"]["terse"]["command"] == "terse-mcp"
        # 0.4.0: no --workspace baked in.
        args = result["mcpServers"]["terse"].get("args", [])
        assert "--workspace" not in args

    def test_creates_config_when_missing(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        assert not fake_config_path.exists()
        rc = reg.cmd_register(_ns(host="claude-desktop", key="terse"))
        assert rc == 0
        result = json.loads(fake_config_path.read_text(encoding="utf-8"))
        assert "terse" in result["mcpServers"]

    def test_writes_backup_before_replace(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        fake_config_path.write_text(json.dumps({"existing": True}),
                                     encoding="utf-8")
        reg.cmd_register(_ns(host="claude-desktop", key="terse"))
        backups = list(fake_config_path.parent.glob(
            f"{fake_config_path.name}.bak-*"
        ))
        assert len(backups) == 1
        backup_data = json.loads(backups[0].read_text(encoding="utf-8"))
        assert backup_data == {"existing": True}

    def test_no_tmp_file_left_behind(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        reg.cmd_register(_ns(host="claude-desktop", key="terse"))
        leftovers = list(fake_config_path.parent.glob(
            f"{fake_config_path.name}.*.tmp"
        ))
        assert leftovers == []


class TestRegisterMaterializesHomeRoot:
    """0.4.0: register creates the home root (dir + state.terse +
    commented config.toml) as a side effect. This is one of two
    materialize surfaces (the other is ``init``); the server-boot
    fallback covers the case where neither has run yet.
    """

    def test_default_home_created_with_config_template(
        self, tmp_path, monkeypatch, fake_config_path, capsys,
    ):
        target = tmp_path / "reg-home"
        monkeypatch.setenv("TERSE_HOME", str(target))
        rc = reg.cmd_register(_ns(host="claude-desktop", key="terse"))
        assert rc == 0
        assert target.is_dir()
        assert (target / "state.terse").is_file()
        # register writes the config template (unlike bare boot).
        assert (target / "config.toml").is_file()

    def test_explicit_home_created(
        self, tmp_path, monkeypatch, fake_config_path, capsys,
    ):
        target = tmp_path / "explicit-reg-home"
        rc = reg.cmd_register(_ns(
            host="claude-desktop", key="terse", home=str(target),
        ))
        assert rc == 0
        assert target.is_dir()
        assert (target / "state.terse").is_file()
        assert (target / "config.toml").is_file()


class TestRegisterForceSemantics:
    def test_refuses_overwrite_without_force(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        fake_config_path.write_text(json.dumps({
            "mcpServers": {
                "terse": {"command": "terse-mcp", "args": ["--home", "/old"]},
            },
        }), encoding="utf-8")
        rc = reg.cmd_register(_ns(
            host="claude-desktop", key="terse", home="/new",
        ))
        assert rc == 1
        # Original entry untouched.
        result = json.loads(fake_config_path.read_text(encoding="utf-8"))
        assert result["mcpServers"]["terse"]["args"] == ["--home", "/old"]
        err = capsys.readouterr().err
        assert "--force" in err

    def test_force_overwrites(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        fake_config_path.write_text(json.dumps({
            "mcpServers": {
                "terse": {"command": "terse-mcp", "args": ["--home", "/old"]},
            },
        }), encoding="utf-8")
        rc = reg.cmd_register(_ns(
            host="claude-desktop", key="terse", home="/new", force=True,
        ))
        assert rc == 0
        result = json.loads(fake_config_path.read_text(encoding="utf-8"))
        assert result["mcpServers"]["terse"]["args"] == ["--home", "/new"]


class TestRegisterIdempotency:
    def test_matching_args_is_noop(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        rc = reg.cmd_register(_ns(
            host="claude-desktop", key="terse", label="L", description="D",
        ))
        assert rc == 0
        capsys.readouterr()

        rc = reg.cmd_register(_ns(
            host="claude-desktop", key="terse", label="L", description="D",
        ))
        assert rc == 0
        out = capsys.readouterr().out
        assert "already registered" in out


class TestRegisterGenericHost:
    def test_generic_writes_no_file(
        self, tmp_path: Path, capsys: pytest.CaptureFixture,
    ):
        rc = reg.cmd_register(_ns(host="generic", key="terse"))
        assert rc == 0
        out = capsys.readouterr().out
        assert '"mcpServers"' in out
        assert '"terse"' in out
        assert "Do NOT replace your whole config" in out


class TestRegisterClaudeCodeWarning:
    def test_success_message_includes_race_warning(
        self, fake_config_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        monkeypatch.setattr(
            reg, "host_config_path",
            lambda host, platform=None: fake_config_path,
        )
        rc = reg.cmd_register(_ns(host="claude-code", key="terse"))
        assert rc == 0
        out = capsys.readouterr().out
        assert "close Claude Code" in out

    def test_other_hosts_dont_get_warning(
        self, fake_config_path: Path, capsys: pytest.CaptureFixture,
    ):
        rc = reg.cmd_register(_ns(host="claude-desktop", key="terse"))
        assert rc == 0
        out = capsys.readouterr().out
        assert "close Claude Code" not in out


class TestRegisterInteractive:
    def test_refuses_non_tty_stdin(
        self, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
    ):
        class _NonTtyStdin:
            def isatty(self): return False
        monkeypatch.setattr(reg.sys, "stdin", _NonTtyStdin())
        rc = reg.cmd_register(_ns())
        assert rc == 1
        err = capsys.readouterr().err
        assert "not a terminal" in err
