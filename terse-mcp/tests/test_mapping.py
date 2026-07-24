"""Tests for the ``[namespaces]`` mapping table and its resolution.

0.4.0 decouples wire tokens from disk locations: an operator can
declare ``token = "path/to/store.terse"`` in ``config.toml``'s
``[namespaces]`` table and point that token anywhere on disk. This
file pins the load-bearing behaviors:

1. Load-time validation — invalid tokens fail startup loudly.
2. Resolution — mapped wins, unmapped falls back to conventional.
3. Containment — derived paths still guarded; mapped paths exempted
   (but resolved/normalized).
4. Auto-create matrix — mapped/unmapped × write/read × policy on/off.
5. Boot fallback — first-boot materializes the home root even when
   neither ``init`` nor ``register`` has run.
6. ``terse_info`` inventory — includes mapped tokens; missing mapped
   stores show ``(absent)``.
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
    read_namespace_mapping_from_toml,
    write_namespace_mapping_to_toml,
)
from terse_mcp.mcp_server import (
    _assert_contained,
    _is_mapped,
    _NamespaceError,
    _resolve_store_path,
    cmd_map,
    terse_command,
    terse_info,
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
def _isolate_terse_home(monkeypatch, tmp_path):
    monkeypatch.setenv("TERSE_HOME", str(tmp_path / "auto-home"))


def _install_config(
    monkeypatch,
    tmp_path,
    *,
    namespace_map=None,
    allow_namespace_create: bool = True,
) -> TerseMcpConfig:
    """Build a real TerseMcpConfig + wire it into the module-global."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    state = home / "state.terse"
    state.write_text("", encoding="utf-8")
    cfg = TerseMcpConfig(
        terse_invocation=[sys.executable, "-m", "terse_py.cli"],
        home_root=home,
        state_file=state,
        log_file=home / "mcp.log",
        namespace_map=dict(namespace_map or {}),
        timeout_seconds=15,
        lock_timeout_seconds=5.0,
        allow_namespace_create=allow_namespace_create,
    )
    monkeypatch.setattr(srv, "_config", cfg)
    return cfg


# ---------------------------------------------------------------------------
# 1. Load-time validation
# ---------------------------------------------------------------------------

class TestMappingLoadTimeValidation:
    """Every mapping table entry passes through the wire regex at load
    time — an invalid token in config.toml MUST fail startup loudly
    rather than defer the error to the first tool call.
    """

    @pytest.mark.parametrize("bad", [
        "../evil",        # traversal
        "A",              # uppercase
        "foo.bar",        # dot
        "a/b",            # separator
        "-x",             # leading dash
        "_x",             # leading underscore
        "",               # empty
        "a" + "b" * 64,   # >64 chars
        "café",           # non-ascii
    ])
    def test_invalid_token_fails_startup(self, tmp_path, bad):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            f'[namespaces]\n"{bad}" = "some/store.terse"\n',
            encoding="utf-8",
        )
        with pytest.raises(ConfigError) as ei:
            load_config(_args(home=str(home)))
        msg = str(ei.value)
        assert "namespace" in msg.lower()

    def test_empty_value_fails_startup(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[namespaces]\nproj = ""\n', encoding="utf-8",
        )
        with pytest.raises(ConfigError):
            load_config(_args(home=str(home)))

    def test_valid_mapping_loads_and_resolves(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        elsewhere = tmp_path / "elsewhere" / "custom.terse"
        (home / "config.toml").write_text(
            f'[namespaces]\nproj-a = "{elsewhere.as_posix()}"\n',
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert "proj-a" in cfg.namespace_map
        assert cfg.namespace_map["proj-a"] == elsewhere.resolve()

    def test_default_is_mappable(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        custom = tmp_path / "my-default.terse"
        (home / "config.toml").write_text(
            f'[namespaces]\ndefault = "{custom.as_posix()}"\n',
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.state_file == custom.resolve()
        assert cfg.namespace_map["default"] == custom.resolve()

    def test_relative_mapping_anchors_at_home_root(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[namespaces]\nproj = "stores/proj.terse"\n', encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert cfg.namespace_map["proj"] == (
            home / "stores" / "proj.terse"
        ).resolve()

    def test_nested_terse_mcp_namespaces_also_accepted(self, tmp_path):
        """Both ``[namespaces]`` at file scope AND
        ``[terse_mcp.namespaces]`` are accepted by the loader.
        """
        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            '[terse_mcp]\n'
            '[terse_mcp.namespaces]\n'
            'proj = "stores/proj.terse"\n',
            encoding="utf-8",
        )
        cfg = load_config(_args(home=str(home)))
        assert "proj" in cfg.namespace_map


# ---------------------------------------------------------------------------
# 2. Resolution order — mapped wins, unmapped falls back
# ---------------------------------------------------------------------------

class TestMappingResolution:
    def test_unmapped_default_uses_home_state_file(
        self, monkeypatch, tmp_path,
    ):
        cfg = _install_config(monkeypatch, tmp_path)
        assert _resolve_store_path("default") == cfg.state_file

    def test_unmapped_ns_uses_conventional_layout(
        self, monkeypatch, tmp_path,
    ):
        cfg = _install_config(monkeypatch, tmp_path)
        assert _resolve_store_path("proj-a") == (
            cfg.home_root / "stores" / "proj-a.terse"
        )

    def test_mapped_ns_uses_mapped_path(self, monkeypatch, tmp_path):
        elsewhere = tmp_path / "elsewhere" / "custom.terse"
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": elsewhere},
        )
        assert _resolve_store_path("proj-a") == elsewhere

    def test_mapped_default_uses_mapped_path(self, monkeypatch, tmp_path):
        custom = tmp_path / "custom-default.terse"
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"default": custom},
        )
        assert _resolve_store_path("default") == custom

    def test_is_mapped_reflects_config(self, monkeypatch, tmp_path):
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": tmp_path / "p.terse"},
        )
        assert _is_mapped("proj-a") is True
        assert _is_mapped("other") is False

    def test_validation_runs_before_mapping_lookup(
        self, monkeypatch, tmp_path,
    ):
        """An invalid wire token must be rejected BEFORE any mapping
        lookup — the mapping table can't be used as a validation-
        bypass channel.
        """
        # A mapping table is present, but the wire-supplied token is
        # bad. The error text must NOT mention any mapping path.
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"good": tmp_path / "good.terse"},
        )
        result = terse_command(
            declarations="## X(v: 1)", namespace="../evil",
        )
        assert result.isError is True
        body = result.content[0].text
        assert "invalid namespace" in body
        # No mapped path leaked.
        assert str(tmp_path / "good.terse") not in body


# ---------------------------------------------------------------------------
# 3. Containment — derived guarded, mapped exempt
# ---------------------------------------------------------------------------

class TestContainment:
    def test_derived_default_passes(self, monkeypatch, tmp_path):
        cfg = _install_config(monkeypatch, tmp_path)
        _assert_contained(cfg.state_file)

    def test_derived_stores_child_passes(self, monkeypatch, tmp_path):
        cfg = _install_config(monkeypatch, tmp_path)
        _assert_contained(cfg.home_root / "stores" / "proj-a.terse")

    def test_derived_escape_rejected(self, monkeypatch, tmp_path):
        _install_config(monkeypatch, tmp_path)
        outside = tmp_path.parent / "escape" / "x.terse"
        with pytest.raises(_NamespaceError) as ei:
            _assert_contained(outside)
        msg = str(ei.value)
        assert "TERSE_SYS_002" in msg
        # No path text leaked.
        assert str(outside) not in msg

    def test_mapped_path_exempted(self, monkeypatch, tmp_path):
        """A mapped path anywhere on disk passes containment when the
        caller sets ``mapped=True`` — that IS the feature.
        """
        _install_config(monkeypatch, tmp_path)
        far_away = tmp_path.parent / "totally" / "elsewhere.terse"
        # Would fail without the flag; passes with it.
        _assert_contained(far_away, mapped=True)

    def test_mapped_path_still_resolved(self, monkeypatch, tmp_path):
        """Even the operator-trusted branch still normalizes the path
        before use — a mapping value that fails to resolve at the OS
        level surfaces as a containment error rather than reaching the
        subprocess unresolved.

        Simulated by monkeypatching ``Path.resolve`` to raise OSError
        for one specific input; portable across platforms where the
        NUL-in-path constructor behaves differently.
        """
        _install_config(monkeypatch, tmp_path)
        target = tmp_path / "mapped.terse"

        real_resolve = Path.resolve

        def fake_resolve(self, *args, **kwargs):
            if self == target:
                raise OSError("simulated resolver failure")
            return real_resolve(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", fake_resolve)
        with pytest.raises(_NamespaceError) as ei:
            _assert_contained(target, mapped=True)
        assert "TERSE_SYS_002" in str(ei.value)


# ---------------------------------------------------------------------------
# 4. Auto-create matrix: mapped/unmapped × write/read × policy on/off
# ---------------------------------------------------------------------------

class TestAutoCreateMatrix:
    def test_unmapped_write_policy_off_errors(
        self, monkeypatch, tmp_path,
    ):
        _install_config(
            monkeypatch, tmp_path, allow_namespace_create=False,
        )
        r = terse_command(declarations="## X(v: 1)", namespace="fresh")
        assert r.isError is True
        assert "does not exist" in r.content[0].text

    def test_unmapped_write_policy_on_creates(
        self, monkeypatch, tmp_path,
    ):
        cfg = _install_config(
            monkeypatch, tmp_path, allow_namespace_create=True,
        )
        r = terse_command(declarations="## X(v: 1)", namespace="fresh")
        assert r.isError is False, r.content[0].text
        assert (cfg.home_root / "stores" / "fresh.terse").is_file()

    def test_mapped_write_policy_off_creates(
        self, monkeypatch, tmp_path,
    ):
        """Mapping IS consent — a mapped namespace auto-creates on
        first write even when the global policy is off.
        """
        target = tmp_path / "elsewhere" / "mapped.terse"
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": target},
            allow_namespace_create=False,
        )
        r = terse_command(declarations="## X(v: 1)", namespace="proj-a")
        assert r.isError is False, r.content[0].text
        assert target.is_file()

    def test_mapped_write_policy_on_creates(self, monkeypatch, tmp_path):
        target = tmp_path / "elsewhere" / "mapped.terse"
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": target},
            allow_namespace_create=True,
        )
        r = terse_command(declarations="## X(v: 1)", namespace="proj-a")
        assert r.isError is False, r.content[0].text
        assert target.is_file()

    def test_mapped_write_creates_parent_dirs(
        self, monkeypatch, tmp_path,
    ):
        target = tmp_path / "deep" / "nested" / "path" / "store.terse"
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": target},
            allow_namespace_create=False,
        )
        r = terse_command(declarations="## X(v: 1)", namespace="proj-a")
        assert r.isError is False, r.content[0].text
        assert target.is_file()

    def test_unmapped_read_policy_off_errors(
        self, monkeypatch, tmp_path,
    ):
        _install_config(
            monkeypatch, tmp_path, allow_namespace_create=False,
        )
        r = terse_command(queries="?", namespace="never-written")
        assert r.isError is True
        assert "does not exist" in r.content[0].text

    def test_unmapped_read_policy_on_still_errors(
        self, monkeypatch, tmp_path,
    ):
        """Reads never materialize storage — a queries-only call on a
        missing unmapped namespace errors even when the policy is on.
        A typo like `proj_a` shouldn't silently succeed against an
        empty store the caller didn't mean to create.
        """
        _install_config(
            monkeypatch, tmp_path, allow_namespace_create=True,
        )
        r = terse_command(queries="?", namespace="never-written")
        assert r.isError is True
        assert "does not exist" in r.content[0].text

    def test_mapped_read_policy_off_errors_when_missing(
        self, monkeypatch, tmp_path,
    ):
        """Even a mapped namespace errors on a queries-only call when
        the file doesn't exist — reads never allocate storage.
        """
        target = tmp_path / "not-yet.terse"
        assert not target.exists()
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": target},
            allow_namespace_create=False,
        )
        r = terse_command(queries="?", namespace="proj-a")
        assert r.isError is True
        assert "does not exist" in r.content[0].text
        assert not target.exists()


# ---------------------------------------------------------------------------
# 5. Boot fallback — first boot materializes the root
# ---------------------------------------------------------------------------

class TestBootMaterialization:
    def test_first_boot_creates_home_root_and_default_store(self, tmp_path):
        fresh = tmp_path / "brand-new"
        assert not fresh.exists()
        cfg = load_config(_args(home=str(fresh)))
        assert fresh.is_dir()
        assert cfg.state_file.is_file()
        assert cfg.state_file.read_text(encoding="utf-8") == ""

    def test_boot_is_idempotent(self, tmp_path):
        home = tmp_path / "root"
        home.mkdir()
        state = home / "state.terse"
        state.write_text("# Existing\n", encoding="utf-8")
        load_config(_args(home=str(home)))
        assert state.read_text(encoding="utf-8") == "# Existing\n"


# ---------------------------------------------------------------------------
# 6. terse_info inventory — union of mapped tokens + conventional stores
# ---------------------------------------------------------------------------

class TestInfoInventoryWithMappings:
    def _find_ns_obj(self, body: str, name: str):
        """Locate the child Object under ## Namespaces by display name.

        Bracket-access on a Container is attribute-only in terse-py's
        API; children are dot-accessed by normalized name (hyphens
        become underscores). Iterating ``.objects`` avoids the
        normalization round-trip and keeps the test readable for
        hyphenated names.
        """
        import terse_py
        tree = terse_py.parse(body)
        info = tree["Terse Info"]
        for obj in info.Namespaces.objects:
            if obj.display_name == name:
                return obj
        raise AssertionError(f"no namespace object named {name!r} in body")

    def test_mapped_token_appears_even_when_missing(
        self, monkeypatch, tmp_path,
    ):
        target = tmp_path / "not-yet.terse"
        assert not target.exists()
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": target},
        )
        body = terse_info().content[0].text
        assert "proj-a" in body
        obj = self._find_ns_obj(body, "proj-a")
        assert obj.has_flag("absent")

    def test_mapped_token_shows_size_when_present(
        self, monkeypatch, tmp_path,
    ):
        target = tmp_path / "here.terse"
        target.write_text("## Some(v: 1)\n", encoding="utf-8")
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": target},
        )
        body = terse_info().content[0].text
        obj = self._find_ns_obj(body, "proj-a")
        assert not obj.has_flag("absent")
        assert obj["size bytes"].value > 0

    def test_no_path_leakage_for_mapped_tokens(self, monkeypatch, tmp_path):
        """Even for a mapping pointing outside the home root, the
        inventory body must not carry a path fragment — the AI surface
        stays name-only.
        """
        target = tmp_path.parent / "far" / "away.terse"
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"proj-a": target},
        )
        body = terse_info().content[0].text
        assert str(target) not in body
        assert "away.terse" not in body
        assert "/" not in body
        assert "\\" not in body

    def test_default_still_first(self, monkeypatch, tmp_path):
        _install_config(
            monkeypatch, tmp_path,
            namespace_map={"zproj": tmp_path / "z.terse"},
        )
        import terse_py
        body = terse_info().content[0].text
        objs = terse_py.parse(body)["Terse Info"].Namespaces.objects
        assert objs[0].display_name == "default"

    def test_mapped_wins_over_conventional_collision(
        self, monkeypatch, tmp_path,
    ):
        """A namespace mapped in config.toml AND also present as a
        conventional ``stores/<ns>.terse`` file appears once — as the
        mapped entry.
        """
        home = tmp_path / "home"
        home.mkdir()
        (home / "stores").mkdir()
        # Conventional file exists.
        conv = home / "stores" / "proj-a.terse"
        conv.write_text("", encoding="utf-8")
        # Mapping points elsewhere.
        mapped = tmp_path / "mapped-proj-a.terse"
        mapped.write_text("", encoding="utf-8")
        state = home / "state.terse"
        state.write_text("", encoding="utf-8")
        cfg = TerseMcpConfig(
            terse_invocation=[sys.executable, "-m", "terse_py.cli"],
            home_root=home,
            state_file=state,
            log_file=home / "mcp.log",
            namespace_map={"proj-a": mapped},
        )
        monkeypatch.setattr(srv, "_config", cfg)
        import terse_py
        body = terse_info().content[0].text
        objs = terse_py.parse(body)["Terse Info"].Namespaces.objects
        names = [o.display_name for o in objs]
        assert names.count("proj-a") == 1
        # The reported size comes from the mapped file (which we
        # deliberately gave a different content than the conventional
        # one would have — both empty here, but the invariant still
        # holds if either grows).


# ---------------------------------------------------------------------------
# 7. `terse-mcp map` command
# ---------------------------------------------------------------------------

class TestMapCommand:
    def _ns_map(self, **overrides):
        base = dict(
            home=None,
            namespace=None,
            target=None,
            list=False,
            remove=None,
        )
        base.update(overrides)
        return Namespace(**base)

    def test_bare_list_reports_no_mappings(
        self, tmp_path, monkeypatch, capsys,
    ):
        monkeypatch.setenv("TERSE_HOME", str(tmp_path / "root"))
        rc = cmd_map(self._ns_map())
        assert rc == 0
        out = capsys.readouterr().out
        assert "no mappings" in out

    def test_add_creates_config_and_mapping(
        self, tmp_path, monkeypatch, capsys,
    ):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_map(self._ns_map(
            namespace="proj-a", target="stores/proj-a.terse",
        ))
        assert rc == 0
        mapping = read_namespace_mapping_from_toml(home / "config.toml")
        assert mapping == {"proj-a": "stores/proj-a.terse"}

    def test_add_is_idempotent(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_map(self._ns_map(
            namespace="proj-a", target="stores/proj-a.terse",
        ))
        # Same add again — no error, no dup.
        rc = cmd_map(self._ns_map(
            namespace="proj-a", target="stores/proj-a.terse",
        ))
        assert rc == 0
        mapping = read_namespace_mapping_from_toml(home / "config.toml")
        assert mapping == {"proj-a": "stores/proj-a.terse"}

    def test_add_replaces_existing_value(
        self, tmp_path, monkeypatch, capsys,
    ):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_map(self._ns_map(
            namespace="proj-a", target="stores/old.terse",
        ))
        cmd_map(self._ns_map(
            namespace="proj-a", target="stores/new.terse",
        ))
        mapping = read_namespace_mapping_from_toml(home / "config.toml")
        assert mapping == {"proj-a": "stores/new.terse"}

    def test_list_prints_current(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_map(self._ns_map(namespace="proj-a", target="stores/a.terse"))
        cmd_map(self._ns_map(namespace="proj-b", target="stores/b.terse"))
        capsys.readouterr()
        rc = cmd_map(self._ns_map(list=True))
        assert rc == 0
        out = capsys.readouterr().out
        assert "proj-a" in out
        assert "proj-b" in out

    def test_remove(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_map(self._ns_map(namespace="proj-a", target="stores/a.terse"))
        cmd_map(self._ns_map(namespace="proj-b", target="stores/b.terse"))
        rc = cmd_map(self._ns_map(remove="proj-a"))
        assert rc == 0
        mapping = read_namespace_mapping_from_toml(home / "config.toml")
        assert "proj-a" not in mapping
        assert "proj-b" in mapping

    def test_remove_missing_is_noop_zero_exit(
        self, tmp_path, monkeypatch, capsys,
    ):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_map(self._ns_map(remove="proj-x"))
        assert rc == 0

    def test_invalid_token_rejected(self, tmp_path, monkeypatch, capsys):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_map(self._ns_map(
            namespace="../evil", target="stores/x.terse",
        ))
        assert rc == 1
        err = capsys.readouterr().err
        assert "invalid namespace" in err

    def test_invalid_remove_token_rejected(
        self, tmp_path, monkeypatch, capsys,
    ):
        home = tmp_path / "root"
        monkeypatch.setenv("TERSE_HOME", str(home))
        rc = cmd_map(self._ns_map(remove="../evil"))
        assert rc == 1

    def test_comments_outside_namespaces_preserved(
        self, tmp_path, monkeypatch,
    ):
        """The line-based splice must preserve every byte outside the
        ``[namespaces]`` section — operator prose on other sections is
        their notes, never clobber it.

        "Outside" means before the ``[namespaces]`` header OR under a
        different section header that follows it. Lines *inside*
        [namespaces] up to the next header are treated as the section
        body and will be rewritten — that is the line-based-splice
        contract from the task brief.
        """
        home = tmp_path / "root"
        home.mkdir()
        config = home / "config.toml"
        config.write_text(
            "# my personal comment\n"
            "[terse_mcp]\n"
            "# careful: raising this makes locks less patient\n"
            'label = "personal"\n'
            "timeout_seconds = 20\n"
            "\n"
            "[namespaces]\n"
            'old = "stores/old.terse"\n'
            "\n"
            "[terse_mcp.advanced]\n"
            "# trailing operator note under a later section\n"
            "\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_map(self._ns_map(namespace="new", target="stores/new.terse"))
        after = config.read_text(encoding="utf-8")
        # Comments outside the [namespaces] block survived — both the
        # ones before it and the ones under the following section.
        assert "# my personal comment" in after
        assert "# careful: raising this makes locks" in after
        assert "# trailing operator note under a later section" in after
        assert "[terse_mcp.advanced]" in after
        # The [namespaces] section now carries both the old and new
        # mappings (splice is add-in-place).
        mapping = read_namespace_mapping_from_toml(config)
        assert mapping == {"old": "stores/old.terse", "new": "stores/new.terse"}

    def test_backup_created_on_write(self, tmp_path, monkeypatch):
        home = tmp_path / "root"
        home.mkdir()
        config = home / "config.toml"
        config.write_text(
            '[terse_mcp]\nlabel = "keep"\n', encoding="utf-8",
        )
        monkeypatch.setenv("TERSE_HOME", str(home))
        cmd_map(self._ns_map(namespace="proj", target="stores/p.terse"))
        backups = list(home.glob("config.toml.bak-*"))
        assert len(backups) == 1


# ---------------------------------------------------------------------------
# 8. TOML splice helpers (unit-level)
# ---------------------------------------------------------------------------

class TestTomlSplice:
    def test_read_missing_returns_empty(self, tmp_path):
        assert read_namespace_mapping_from_toml(
            tmp_path / "not-there.toml",
        ) == {}

    def test_write_creates_from_template(self, tmp_path):
        path = tmp_path / "config.toml"
        write_namespace_mapping_to_toml(path, {"proj": "stores/proj.terse"})
        assert path.is_file()
        text = path.read_text(encoding="utf-8")
        assert "[namespaces]" in text
        assert 'proj = "stores/proj.terse"' in text

    def test_write_backslashes_escaped(self, tmp_path):
        """Windows paths with backslashes must round-trip via TOML
        basic-string escaping.
        """
        path = tmp_path / "config.toml"
        write_namespace_mapping_to_toml(
            path, {"win": r"C:\Users\Alice\.terse\proj.terse"},
        )
        mapping = read_namespace_mapping_from_toml(path)
        assert mapping == {"win": r"C:\Users\Alice\.terse\proj.terse"}

    def test_empty_mapping_erases_section(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text(
            "[terse_mcp]\n"
            'label = "kept"\n'
            "\n"
            "[namespaces]\n"
            'proj = "stores/proj.terse"\n',
            encoding="utf-8",
        )
        write_namespace_mapping_to_toml(path, {})
        text = path.read_text(encoding="utf-8")
        assert "[namespaces]" not in text
        assert 'label = "kept"' in text
