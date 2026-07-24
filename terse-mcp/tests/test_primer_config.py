"""Tests for the ``[primer]`` addenda table (SPEC §9).

Covers three surfaces:

1. Load-time validation — bad tokens, oversize bodies, non-strings
   fail startup loudly (same doctrine as ``[namespaces]``).
2. Handshake injection — an addendum whose namespace resolves to an
   existing store lands in the FastMCP ``instructions=`` primer; a
   stanza for a missing store is silently skipped.
3. CLI `terse-mcp primer` — list / add / remove / --list with
   comment preservation, backup, and idempotency.
"""

from __future__ import annotations

import sys
from argparse import Namespace
from pathlib import Path

import pytest

import terse_mcp.mcp_server as srv
from terse_mcp.config import (
    ConfigError,
    TerseMcpConfig,
    load_config,
    read_primer_map_from_toml,
    write_primer_map_to_toml,
)
from terse_mcp.mcp_server import (
    _resolve_primer_addenda,
    build_mcp,
    cmd_primer,
)


def _args(**overrides) -> Namespace:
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


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setenv("TERSE_HOME", str(tmp_path / "auto-home"))


# ---------------------------------------------------------------------------
# 1. Load-time validation
# ---------------------------------------------------------------------------

class TestPrimerLoadValidation:

    def test_valid_addendum_loads(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[primer]\n'
            'memory = "some short addendum"\n',
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.primer_map == {"memory": "some short addendum"}

    def test_nested_table_also_accepted(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[terse_mcp]\n"
            "[terse_mcp.primer]\n"
            'brain = "a nested addendum"\n',
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.primer_map == {"brain": "a nested addendum"}

    @pytest.mark.parametrize("bad", [
        "../evil", "A", "foo.bar", "a/b", "-x", "_x", "",
        "a" + "b" * 64, "café",
    ])
    def test_invalid_token_fails_startup(self, tmp_path, bad):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            f'[primer]\n"{bad}" = "text"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError) as ei:
            load_config(_args(home=str(home)))
        assert "primer" in str(ei.value).lower()

    def test_empty_body_fails_startup(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[primer]\nmemory = ""\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError):
            load_config(_args(home=str(home)))

    def test_whitespace_only_body_fails_startup(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[primer]\nmemory = "   \\n   "\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError):
            load_config(_args(home=str(home)))

    def test_oversize_body_fails_startup(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        big = "x" * 1001
        (home / "config.toml").write_text(
            f'[primer]\nmemory = "{big}"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError) as ei:
            load_config(_args(home=str(home)))
        assert "1000" in str(ei.value)

    def test_non_table_primer_under_terse_mcp_fails_startup(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[terse_mcp]\n'
            'primer = "wrong-shape"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError):
            load_config(_args(home=str(home)))

    def test_missing_primer_table_is_ok(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        # No [primer] at all — loads cleanly with an empty map.
        cfg = load_config(_args(home=str(home)))
        assert cfg.primer_map == {}


# ---------------------------------------------------------------------------
# 2. Handshake injection
# ---------------------------------------------------------------------------

def _cfg_with(
    tmp_path, *, primer_map=None, namespace_map=None,
) -> TerseMcpConfig:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "stores").mkdir(exist_ok=True)
    state = home / "state.terse"
    state.write_text("", encoding="utf-8")
    return TerseMcpConfig(
        terse_invocation=[sys.executable, "-m", "terse_py.cli"],
        home_root=home,
        state_file=state,
        log_file=home / "mcp.log",
        namespace_map=dict(namespace_map or {}),
        primer_map=dict(primer_map or {}),
    )


class TestPrimerHandshakeInjection:

    def test_addendum_injected_when_store_exists(self, tmp_path):
        cfg = _cfg_with(
            tmp_path, primer_map={"memory": "REMEMBER_TOKEN"},
        )
        # Materialize the conventional store so the addendum fires.
        (cfg.home_root / "stores" / "memory.terse").write_text(
            "", encoding="utf-8",
        )
        addenda = _resolve_primer_addenda(cfg)
        assert addenda == [("memory", "REMEMBER_TOKEN")]
        mcp = build_mcp(cfg)
        assert "REMEMBER_TOKEN" in (mcp.instructions or "")

    def test_addendum_skipped_when_store_missing(self, tmp_path):
        cfg = _cfg_with(
            tmp_path, primer_map={"memory": "REMEMBER_TOKEN"},
        )
        # No store for `memory` → addendum silently skipped.
        addenda = _resolve_primer_addenda(cfg)
        assert addenda == []
        mcp = build_mcp(cfg)
        assert "REMEMBER_TOKEN" not in (mcp.instructions or "")

    def test_addendum_uses_mapped_path(self, tmp_path):
        elsewhere = tmp_path / "elsewhere.terse"
        elsewhere.write_text("", encoding="utf-8")
        cfg = _cfg_with(
            tmp_path,
            primer_map={"proj": "PROJ_TOKEN"},
            namespace_map={"proj": elsewhere},
        )
        addenda = _resolve_primer_addenda(cfg)
        assert addenda == [("proj", "PROJ_TOKEN")]

    def test_default_namespace_uses_state_file(self, tmp_path):
        cfg = _cfg_with(
            tmp_path, primer_map={"default": "DEFAULT_TOKEN"},
        )
        # state.terse exists (created by _cfg_with).
        addenda = _resolve_primer_addenda(cfg)
        assert addenda == [("default", "DEFAULT_TOKEN")]

    def test_addenda_are_sorted_deterministically(self, tmp_path):
        cfg = _cfg_with(
            tmp_path,
            primer_map={
                "z-store": "Z_TEXT",
                "a-store": "A_TEXT",
            },
        )
        for token in ("z-store", "a-store"):
            (cfg.home_root / "stores" / f"{token}.terse").write_text(
                "", encoding="utf-8",
            )
        addenda = _resolve_primer_addenda(cfg)
        assert [t for t, _ in addenda] == ["a-store", "z-store"]

    def test_addendum_after_identity_block(self, tmp_path):
        """The addendum lands AFTER the label/description identity
        block (SPEC §9). Guard by asserting the label appears before
        the addendum in the emitted primer.
        """
        cfg = _cfg_with(
            tmp_path, primer_map={"memory": "MEM_TAIL_TOKEN"},
        )
        (cfg.home_root / "stores" / "memory.terse").write_text(
            "", encoding="utf-8",
        )
        cfg = TerseMcpConfig(
            **{**cfg.__dict__, "label": "MY_LABEL_ID"},
        )
        mcp = build_mcp(cfg)
        text = mcp.instructions or ""
        assert text.index("MY_LABEL_ID") < text.index("MEM_TAIL_TOKEN")


# ---------------------------------------------------------------------------
# 3. `terse-mcp primer` CLI verb
# ---------------------------------------------------------------------------

def _pargs(**overrides) -> Namespace:
    base = dict(
        home=None,
        namespace=None,
        text=None,
        list=False,
        remove=None,
    )
    base.update(overrides)
    return Namespace(**base)


class TestPrimerCommand:

    def test_bare_reports_no_addenda(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("TERSE_HOME", str(tmp_path / "root"))
        rc = cmd_primer(_pargs())
        assert rc == 0
        out = capsys.readouterr().out
        assert "no primer addenda" in out

    def test_add_creates_config_and_addendum(
        self, tmp_path, monkeypatch, capsys,
    ):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_primer(_pargs(
            namespace="memory",
            text="Some remember-this addendum.",
        ))
        assert rc == 0
        mapping = read_primer_map_from_toml(home / "config.toml")
        assert mapping == {"memory": "Some remember-this addendum."}

    def test_add_is_idempotent(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_primer(_pargs(namespace="memory", text="v1"))
        rc = cmd_primer(_pargs(namespace="memory", text="v1"))
        assert rc == 0
        mapping = read_primer_map_from_toml(home / "config.toml")
        assert mapping == {"memory": "v1"}

    def test_add_replaces_existing(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_primer(_pargs(namespace="memory", text="v1"))
        cmd_primer(_pargs(namespace="memory", text="v2"))
        mapping = read_primer_map_from_toml(home / "config.toml")
        assert mapping == {"memory": "v2"}

    def test_list_prints_preview(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_primer(_pargs(namespace="memory", text="short summary"))
        cmd_primer(_pargs(namespace="brain", text="brain summary"))
        capsys.readouterr()
        rc = cmd_primer(_pargs(list=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert "memory" in out
        assert "brain" in out
        assert "short summary" in out

    def test_remove(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_primer(_pargs(namespace="memory", text="hi"))
        cmd_primer(_pargs(namespace="brain", text="hey"))
        rc = cmd_primer(_pargs(remove="memory"))
        assert rc == 0
        mapping = read_primer_map_from_toml(home / "config.toml")
        assert "memory" not in mapping
        assert "brain" in mapping

    def test_remove_missing_is_noop(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_primer(_pargs(remove="never-was"))
        assert rc == 0

    def test_invalid_token_rejected(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_primer(_pargs(namespace="../evil", text="x"))
        assert rc == 1
        err = capsys.readouterr().err
        assert "invalid namespace" in err

    def test_invalid_remove_token_rejected(
        self, tmp_path, monkeypatch, capsys,
    ):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_primer(_pargs(remove="../evil"))
        assert rc == 1

    def test_empty_text_rejected(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_primer(_pargs(namespace="memory", text="   "))
        assert rc == 1
        err = capsys.readouterr().err
        assert "non-empty" in err

    def test_oversize_text_rejected(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        big = "x" * 1001
        rc = cmd_primer(_pargs(namespace="memory", text=big))
        assert rc == 1
        err = capsys.readouterr().err
        assert "1000" in err

    def test_bare_add_only_namespace_errors(
        self, tmp_path, monkeypatch, capsys,
    ):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_primer(_pargs(namespace="memory"))
        assert rc == 1

    def test_comments_outside_primer_preserved(
        self, tmp_path, monkeypatch,
    ):
        """The line-based splice must preserve every byte outside the
        ``[primer]`` section — every other section header and its body
        and every comment survives.
        """
        home = tmp_path / "root"
        home.mkdir()
        config = home / "config.toml"
        config.write_text(
            "# operator preamble comment\n"
            "[terse_mcp]\n"
            "# careful — raising this makes locks less patient\n"
            'label = "personal"\n'
            "timeout_seconds = 20\n"
            "\n"
            "[namespaces]\n"
            'memory = "stores/memory.terse"\n'
            "\n"
            "[primer]\n"
            'memory = "old text"\n'
            "\n"
            "[terse_mcp.advanced]\n"
            "# tail comment under a later section\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_primer(_pargs(namespace="brain", text="brain text"))
        after = config.read_text(encoding="utf-8")
        assert "# operator preamble comment" in after
        assert "# careful" in after
        assert "# tail comment under a later section" in after
        assert "[terse_mcp.advanced]" in after
        assert "[namespaces]" in after
        assert 'memory = "stores/memory.terse"' in after
        # Both addenda now live in the [primer] block.
        mapping = read_primer_map_from_toml(config)
        assert mapping == {"memory": "old text", "brain": "brain text"}

    def test_backup_created_on_write(self, tmp_path, monkeypatch):
        home = tmp_path / "root"
        home.mkdir()
        config = home / "config.toml"
        config.write_text(
            '[terse_mcp]\nlabel = "keep"\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_primer(_pargs(namespace="memory", text="hi"))
        backups = list(home.glob("config.toml.bak-*"))
        assert len(backups) == 1


# ---------------------------------------------------------------------------
# 4. TOML splice helpers (unit-level)
# ---------------------------------------------------------------------------

class TestPrimerTomlSplice:

    def test_read_missing_returns_empty(self, tmp_path):
        assert read_primer_map_from_toml(tmp_path / "no.toml") == {}

    def test_write_creates_from_template(self, tmp_path):
        path = tmp_path / "config.toml"
        write_primer_map_to_toml(path, {"memory": "hi"})
        text = path.read_text(encoding="utf-8")
        assert "[primer]" in text
        assert 'memory = "hi"' in text

    def test_empty_mapping_erases_section(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text(
            "[terse_mcp]\n"
            'label = "kept"\n'
            "\n"
            "[primer]\n"
            'memory = "hi"\n',
            encoding="utf-8",
        )
        write_primer_map_to_toml(path, {})
        text = path.read_text(encoding="utf-8")
        assert "[primer]" not in text
        assert 'label = "kept"' in text

    def test_multiline_body_round_trips(self, tmp_path):
        """A body with newlines is stored via ``\\n`` escapes in a
        basic string and re-reads as the same Python string.
        """
        path = tmp_path / "config.toml"
        body = "line 1\nline 2\nline 3"
        write_primer_map_to_toml(path, {"memory": body})
        mapping = read_primer_map_from_toml(path)
        assert mapping == {"memory": body}
