"""Tests for the ``terse_info`` tool.

``terse_info`` is the AI's "which store am I connected to?" introspection
tool. In 0.2.4 the response body became TERSE text (previously JSON) —
the introspection tool answering in its own language is a dogfood /
conformance statement. Every response must round-trip through
``terse_py.parse()`` / ``validate()`` cleanly (no error-severity
diagnostics); this file locks that contract.

It must:

- return TERSE text (not JSON) as one ``TextContent`` block,
- round-trip parse + validate with no errors (conformance),
- carry the documented root shape: ``# Terse Info`` with
  ``allow_namespace_create`` always set, ``label`` present only when
  configured, ``description`` present only when configured (as TEXT),
- carry a ``## Namespaces`` container with one child object per store,
  ``default`` first,
- model absent (probed-but-nonexistent) namespaces as the ``absent``
  flag — not a null-shaped identifier soup,
- expose no path-shaped strings anywhere,
- handle a missing default store without erroring,
- support ``namespace="x"`` filtering,
- reject invalid namespace tokens with a protocol-style error.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
import terse_py

import terse_mcp.mcp_server as srv
from terse_mcp.config import TerseMcpConfig


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TerseMcpConfig:
    state = tmp_path / "state.terse"
    state.write_text("# Container\n", encoding="utf-8")
    cfg = TerseMcpConfig(
        terse_invocation=[sys.executable, "-m", "terse_py.cli"],
        home_root=tmp_path,
        state_file=state,
        log_file=tmp_path / "mcp.log",
        timeout_seconds=5,
        label="Search Agent",
        description="Primary store for the search agent.",
    )
    monkeypatch.setattr(srv, "_config", cfg)
    return cfg


def _body(result) -> str:
    """Extract the single TextContent body from a CallToolResult."""
    return result.content[0].text


def _parse(text: str):
    """Parse TERSE body and assert no error-severity diagnostics.

    Warnings (e.g. TERSE020 for reserved-word display names like
    ``default``) are tolerated — the conformance guarantee is
    "well-formed TERSE that a parser can load", not "warning-free".
    """
    tree = terse_py.parse(text)
    diags = terse_py.validate(text)
    errors = [d for d in diags if d.severity == "error"]
    assert errors == [], f"terse_info produced parser errors: {errors}"
    return tree


def _root(text: str):
    """Parse + return the sole ``Terse Info`` root container.

    Bracket-access with the display name works whether ``normalize_name``
    turns spaces into underscores (current behavior) or strips them —
    the test doesn't have to hard-code the handle.
    """
    tree = _parse(text)
    return tree["Terse Info"]


def _namespaces_objects(text: str):
    """Return the list of Object children under ``## Namespaces``."""
    root = _root(text)
    return root.Namespaces.objects


# ---------------------------------------------------------------------------
# Response shape
# ---------------------------------------------------------------------------

class TestTerseInfoResponseShape:
    def test_returns_one_text_block(self, cfg):
        result = srv.terse_info()
        assert result.isError is False
        assert len(result.content) == 1
        assert result.content[0].type == "text"

    def test_body_is_terse_not_json(self, cfg):
        body = _body(srv.terse_info())
        stripped = body.lstrip()
        # A JSON object would start with '{'. TERSE starts with '#'.
        assert stripped.startswith("#"), (
            f"terse_info body must be TERSE, got: {body!r}"
        )
        assert not stripped.startswith("{"), (
            f"terse_info body must not be JSON, got: {body!r}"
        )

    def test_body_round_trips_through_parser(self, cfg):
        """The conformance guarantee: whatever terse_info emits must
        load cleanly via ``terse_py.parse()`` and ``validate()``.
        """
        body = _body(srv.terse_info())
        tree = terse_py.parse(body)
        errors = [d for d in terse_py.validate(body)
                  if d.severity == "error"]
        assert errors == []
        # And the root container really exists in the loaded tree.
        assert "Terse Info" in tree

    def test_body_serializes_stably(self, cfg):
        """Serializing the parsed body reproduces the same TERSE text
        (up to a trailing newline). Parses and re-emits must agree —
        otherwise the "dogfood" claim is only true at the sender.
        """
        body = _body(srv.terse_info())
        tree = terse_py.parse(body)
        reemitted = terse_py.dumps(tree)
        assert reemitted.strip() == body.strip()


# ---------------------------------------------------------------------------
# Root attributes (label / description / allow_namespace_create)
# ---------------------------------------------------------------------------

class TestTerseInfoRootAttrs:
    def test_label_present_when_configured(self, cfg):
        root = _root(_body(srv.terse_info()))
        assert root["label"].value == "Search Agent"

    def test_description_present_when_configured(self, cfg):
        root = _root(_body(srv.terse_info()))
        # Description travels as the container's TEXT body (prose slot).
        assert root.text == "Primary store for the search agent."

    def test_allow_namespace_create_always_present(self, cfg):
        root = _root(_body(srv.terse_info()))
        # allow_namespace_create is always emitted (it's a policy fact
        # the AI needs to plan around) — default is False per config.
        assert root["allow_namespace_create"].value is False

    def test_label_omitted_when_unset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        state = tmp_path / "state.terse"
        state.write_text("", encoding="utf-8")
        cfg = TerseMcpConfig(
            terse_invocation=[sys.executable, "-m", "terse_py.cli"],
            state_file=state,
            log_file=tmp_path / "mcp.log",
            timeout_seconds=5,
            label=None,
            description=None,
        )
        monkeypatch.setattr(srv, "_config", cfg)
        body = _body(srv.terse_info())
        root = _root(body)
        # TERSE has no null: unset label is omitted entirely, not
        # emitted as an empty string or a literal 'null'.
        assert "label" not in root
        assert "null" not in body

    def test_description_omitted_when_unset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        state = tmp_path / "state.terse"
        state.write_text("", encoding="utf-8")
        cfg = TerseMcpConfig(
            terse_invocation=[sys.executable, "-m", "terse_py.cli"],
            state_file=state,
            log_file=tmp_path / "mcp.log",
            timeout_seconds=5,
            label=None,
            description=None,
        )
        monkeypatch.setattr(srv, "_config", cfg)
        root = _root(_body(srv.terse_info()))
        assert root.text is None


class TestTerseInfoPolicyField:
    """``allow_namespace_create`` lets the AI plan around the active
    policy without needing to hit a validation error first. It is
    always present as a bool identifier on the root — never omitted.
    """

    def _cfg_with_policy(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, allow: bool,
    ) -> TerseMcpConfig:
        state = tmp_path / "state.terse"
        state.write_text("", encoding="utf-8")
        cfg = TerseMcpConfig(
            terse_invocation=[sys.executable, "-m", "terse_py.cli"],
            state_file=state,
            log_file=tmp_path / "mcp.log",
            timeout_seconds=5,
            allow_namespace_create=allow,
        )
        monkeypatch.setattr(srv, "_config", cfg)
        return cfg

    def test_default_off_reflected_in_info(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        self._cfg_with_policy(tmp_path, monkeypatch, allow=False)
        root = _root(_body(srv.terse_info()))
        assert root["allow_namespace_create"].value is False

    def test_enabled_reflected_in_info(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        self._cfg_with_policy(tmp_path, monkeypatch, allow=True)
        root = _root(_body(srv.terse_info()))
        assert root["allow_namespace_create"].value is True


# ---------------------------------------------------------------------------
# Namespaces inventory
# ---------------------------------------------------------------------------

class TestTerseInfoNamespacesInventory:
    def test_default_always_listed_first(self, cfg):
        names = [o.display_name for o in _namespaces_objects(_body(srv.terse_info()))]
        assert names[0] == "default"

    def test_default_reports_state_file_size(self, cfg):
        body = _body(srv.terse_info())
        default_obj = _namespaces_objects(body)[0]
        assert default_obj.display_name == "default"
        # Fixture wrote "# Container\n".
        assert default_obj["size bytes"].value == cfg.state_file.stat().st_size
        assert default_obj["size bytes"].value > 0
        # ``modified`` is a naive UTC datetime — parses back to a real
        # datetime value via terse-py's date lexer.
        import datetime as _dt
        assert isinstance(default_obj["modified"].value, _dt.datetime)

    def test_present_entries_are_pure_identity(self, cfg, tmp_path):
        """Every present entry has exactly {size bytes, modified} — no
        path, no filename, no store type.
        """
        stores = tmp_path / "stores"
        stores.mkdir()
        (stores / "alpha.terse").write_text("# A\n", encoding="utf-8")
        for obj in _namespaces_objects(_body(srv.terse_info())):
            handles = {a.normalized_name for a in obj.attributes if a.is_variable}
            flags = {a.display_name for a in obj.attributes if a.is_marker}
            # Either present (size_bytes + modified) OR absent (flag).
            if flags == {"absent"}:
                assert handles == set()
            else:
                assert handles == {"size_bytes", "modified"}
                assert flags == set()

    def test_lists_stores_dir_children(self, cfg, tmp_path):
        stores = tmp_path / "stores"
        stores.mkdir()
        (stores / "alpha.terse").write_text("# A\n", encoding="utf-8")
        (stores / "beta.terse").write_text("", encoding="utf-8")
        names = [o.display_name for o in _namespaces_objects(_body(srv.terse_info()))]
        assert names == ["default", "alpha", "beta"]

    def test_skips_non_terse_files_in_stores(self, cfg, tmp_path):
        stores = tmp_path / "stores"
        stores.mkdir()
        (stores / "alpha.terse").write_text("", encoding="utf-8")
        (stores / "notes.txt").write_text("scratch", encoding="utf-8")
        names = [o.display_name for o in _namespaces_objects(_body(srv.terse_info()))]
        assert names == ["default", "alpha"]

    def test_skips_invalid_names_in_stores(self, cfg, tmp_path):
        """A file with a name that wouldn't survive namespace validation
        must not be surfaced — the AI could never legally spell it back.
        """
        stores = tmp_path / "stores"
        stores.mkdir()
        (stores / "Uppercase.terse").write_text("", encoding="utf-8")
        (stores / "good.terse").write_text("", encoding="utf-8")
        names = [o.display_name for o in _namespaces_objects(_body(srv.terse_info()))]
        assert "Uppercase" not in names
        assert "good" in names


# ---------------------------------------------------------------------------
# Namespace filter
# ---------------------------------------------------------------------------

class TestTerseInfoNamespaceFilter:
    def test_filter_narrows_to_one_entry(self, cfg, tmp_path):
        stores = tmp_path / "stores"
        stores.mkdir()
        (stores / "alpha.terse").write_text("# A\n", encoding="utf-8")
        (stores / "beta.terse").write_text("", encoding="utf-8")
        objs = _namespaces_objects(_body(srv.terse_info(namespace="alpha")))
        assert len(objs) == 1
        assert objs[0].display_name == "alpha"

    def test_filter_default_returns_default_only(self, cfg):
        objs = _namespaces_objects(_body(srv.terse_info(namespace="default")))
        assert len(objs) == 1
        assert objs[0].display_name == "default"

    def test_filter_nonexistent_returns_absent_entry(self, cfg):
        """An agent probing "does 'proj-x' exist?" gets ``proj-x(absent)``
        — not an error, not a size-0 identifier — so introspection stays
        cheap AND unambiguous (there is no null shape to confuse with a
        present-but-empty file).
        """
        objs = _namespaces_objects(_body(srv.terse_info(namespace="proj-x")))
        assert len(objs) == 1
        obj = objs[0]
        assert obj.display_name == "proj-x"
        assert obj.has_flag("absent")
        # No size/modified when the file doesn't exist.
        var_handles = {a.normalized_name for a in obj.attributes
                       if a.is_variable}
        assert var_handles == set()

    def test_filter_rejects_invalid_namespace(self, cfg):
        result = srv.terse_info(namespace="../evil")
        assert result.isError is True
        body = _body(result)
        assert "namespace" in body.lower()
        # The offending token appears verbatim so the AI can self-correct.
        assert "../evil" in body


# ---------------------------------------------------------------------------
# Missing default state file
# ---------------------------------------------------------------------------

class TestTerseInfoMissingStateFile:
    def test_missing_default_reports_absent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        missing_state = tmp_path / "missing.terse"
        # NOT created on disk.
        cfg = TerseMcpConfig(
            terse_invocation=[sys.executable, "-m", "terse_py.cli"],
            home_root=tmp_path,
            state_file=missing_state,
            log_file=tmp_path / "mcp.log",
            timeout_seconds=5,
        )
        monkeypatch.setattr(srv, "_config", cfg)

        result = srv.terse_info()
        assert result.isError is False
        objs = _namespaces_objects(_body(result))
        default = next(o for o in objs if o.display_name == "default")
        # Absent flag on missing default: same modeling as a probed
        # nonexistent namespace — file-not-there is one concept.
        assert default.has_flag("absent")


# ---------------------------------------------------------------------------
# Disk-vocabulary leak guard
# ---------------------------------------------------------------------------

class TestTerseInfoNoPaths:
    """The response must never expose disk-shaped strings — no drive
    letters, no path separators, no ``.terse`` filenames. This mirrors
    the 0.2.0 governing rule that survived the JSON→TERSE port."""

    def test_no_workspace_path_leak(self, cfg, tmp_path):
        # tmp_path is a concrete filesystem path we know is under the
        # workspace root; if any component of it appears in the body,
        # the leak guard has failed.
        body = _body(srv.terse_info())
        assert str(tmp_path) not in body
        # Windows drive letter check — belt-and-suspenders across the
        # two path shapes ``str(tmp_path)`` could serialize into.
        assert not re.search(r"[A-Za-z]:[\\/]", body), (
            f"drive-letter-shaped path leaked into terse_info body: {body!r}"
        )

    def test_no_terse_filename_leak(self, cfg, tmp_path):
        stores = tmp_path / "stores"
        stores.mkdir()
        (stores / "alpha.terse").write_text("", encoding="utf-8")
        body = _body(srv.terse_info())
        # Bare names appear (``default``, ``alpha``) — filename form
        # (``alpha.terse``, ``state.terse``) must not.
        assert "alpha.terse" not in body
        assert "state.terse" not in body
