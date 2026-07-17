"""Namespace-parameter tests for terse_command / terse_info.

The governing principle from ``.codeboss/task-namespaces.md``:

    No disk / filename information may reach the AI surface.

These tests pin the load-bearing behaviors of the redesign:

1. Validation. The regex rejects everything that would break case
   parity, allow path traversal, or blow the filename budget — and it
   rejects BEFORE any path resolution, so the error text can never
   leak a resolved store path.
2. Isolation. Two namespaces are two independent stores. The
   ``default`` alias behaves exactly like an explicit ``"default"``.
3. Auto-create semantics. A ``terse_command`` with a ``declarations``
   channel on a missing namespace creates the store; a queries-only
   call on a missing namespace errors (typo containment, no
   materialization on read).
4. Path-scrub guards. Errors on the AI surface never carry paths, the
   tool schema exposes exactly ``declarations`` + ``queries`` +
   ``namespace``, and two namespaces can be written concurrently
   without interfering.
5. Containment defense-in-depth. Even if the validator regex is
   weakened by a future refactor, the post-resolution assertion
   rejects any store path outside the configured ``state_file`` /
   ``<workspace>/stores/`` region.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from pathlib import Path

import pytest

import terse_mcp.mcp_server as srv
from terse_mcp.config import TerseMcpConfig
from terse_mcp.mcp_server import (
    _NAMESPACE_RE,
    _assert_contained,
    _resolve_store_path,
    _validate_namespace,
    _NamespaceError,
    build_mcp,
    terse_command,
    terse_info,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_cfg(tmp_path, *, allow_namespace_create: bool) -> TerseMcpConfig:
    """Build a live TerseMcpConfig against a real home root on disk.

    Default state file is created empty so a queries-only call on
    default is a valid probe (no false ``namespace does not exist``
    hit). The policy flag is a required arg because it drives half the
    tests in this file — passing it explicitly at each call site makes
    the intent obvious.
    """
    state = tmp_path / "state.terse"
    state.write_text("", encoding="utf-8")
    log = tmp_path / "mcp.log"
    return TerseMcpConfig(
        terse_invocation=[sys.executable, "-m", "terse_py.cli"],
        home_root=tmp_path,
        state_file=state,
        log_file=log,
        timeout_seconds=15,
        lock_timeout_seconds=5.0,
        label="NS Test",
        description="Isolation harness",
        allow_namespace_create=allow_namespace_create,
    )


@pytest.fixture
def real_config(tmp_path, monkeypatch):
    """Config with ``allow_namespace_create=True``.

    The tests that need to actually WRITE to non-default namespaces run
    under this fixture — they are exercising isolation, auto-create,
    concurrency, and path-scrub after writes. The default-off policy
    tests use :func:`real_config_locked` below.
    """
    cfg = _make_cfg(tmp_path, allow_namespace_create=True)
    monkeypatch.setattr(srv, "_config", cfg)
    return cfg


@pytest.fixture
def real_config_locked(tmp_path, monkeypatch):
    """Config with ``allow_namespace_create=False`` — the shipping default.

    Use this to prove the wire-controlled create is rejected with a
    clear operator-creation hint, and that no store residue is left
    behind on the refused-write path.
    """
    cfg = _make_cfg(tmp_path, allow_namespace_create=False)
    monkeypatch.setattr(srv, "_config", cfg)
    return cfg


# ---------------------------------------------------------------------------
# 1. Validation
# ---------------------------------------------------------------------------

class TestNamespaceValidation:
    """The regex is the contract. If a token survives it, the caller
    can trust that path resolution won't emit anything weird; if a
    token fails it, the caller returns an AI-safe protocol error
    before ever touching the filesystem.
    """

    @pytest.mark.parametrize("token", [
        "default", "a", "proj-1", "agent_2", "z9", "0",
        # 64 chars — exactly at the limit.
        "a" + "b" * 63,
    ])
    def test_accepts_valid_tokens(self, token):
        assert _validate_namespace(token) == token
        assert _NAMESPACE_RE.match(token)

    @pytest.mark.parametrize("token", [
        # Empty — no default-by-empty.
        "",
        # Path traversal / separators.
        "../x", "a/b", "a\\b", "./x", "..", "a/../b",
        # Absolute paths / Windows drives.
        "/abs", "C:", "c:x",
        # Case — Windows would alias this on Linux it wouldn't.
        "A", "Foo", "MixedCase", "DEFAULT",
        # Dots — no ``..``, no extension games.
        "foo.bar", "a.b.c", ".hidden", ".", "x.terse",
        # Leading punctuation — argparse-flag confusion + reserved.
        "-x", "_x",
        # 65 chars — one past the limit.
        "a" + "b" * 64,
        # Whitespace of any kind.
        " foo", "foo ", "a b", "foo\n", "foo\t", "foo\r",
        # NUL byte.
        "foo\x00bar",
        # Fancy chars — including a Cyrillic lookalike for 'a'.
        "café", "foo!", "foo@bar", "cаfe",
    ])
    def test_rejects_invalid_tokens(self, token):
        with pytest.raises(_NamespaceError):
            _validate_namespace(token)

    @pytest.mark.parametrize("bad", [
        123,
        None,
        [],
        {},
        ["a"],
        {"ns": "foo"},
        b"foo",
        object(),
    ])
    def test_rejects_non_string_inputs(self, bad):
        """Non-string inputs must be rejected with an AI-safe message —
        never with a traceback, and never with the offending value
        stringified into the error text (a dict / bytes could carry
        anything).
        """
        with pytest.raises(_NamespaceError) as ei:
            _validate_namespace(bad)
        msg = str(ei.value)
        assert "not a string" in msg
        # The error message must NOT interpolate the raw value —
        # bytes/dict/list can carry unbounded content.
        assert repr(bad) not in msg

    def test_default_uppercase_variants_are_not_reserved_token(self):
        """Only exact lowercase ``default`` is the reserved default
        alias — an uppercase variant is rejected by the regex before
        it can be mistaken for the default namespace.
        """
        for token in ("Default", "DEFAULT", "DeFaUlT"):
            with pytest.raises(_NamespaceError):
                _validate_namespace(token)

    def test_error_message_names_rule(self):
        """The AI must be able to self-correct from a single error.
        The message therefore includes both the offending token AND
        the regex rule text.
        """
        with pytest.raises(_NamespaceError) as ei:
            _validate_namespace("Bad Name")
        msg = str(ei.value)
        assert "'Bad Name'" in msg
        # Rule text present (regex form).
        assert "^[a-z0-9]" in msg or "namespace must match" in msg

    def test_error_message_contains_no_path_fragment(self, real_config):
        """Rejection must happen BEFORE path resolution — so the error
        text cannot carry any resolved filesystem path.

        The AI's own offending token may echo verbatim (it types
        ``../evil``, it sees ``../evil`` back), but no server-side path
        derivation may appear: no workspace directory, no ``stores/``
        subdir mention, no ``.terse`` extension.
        """
        result = terse_command(declarations="# X\n", namespace="../evil")
        assert result.isError is True
        body = result.content[0].text
        workspace = str(real_config.state_file.parent)
        assert workspace not in body
        assert "stores" not in body
        assert ".terse" not in body


class TestAdversarialNamespaces:
    """Adversarial-input matrix from ``.codeboss/task-single-tool-collapse.md``.

    Every one of these tokens must be rejected by ``_validate_namespace``
    (i.e. it never reaches ``_resolve_store_path`` and never reaches a
    subprocess), and the returned error must never carry a resolved
    filesystem path.
    """

    ADVERSARIAL = [
        "../x", "..", "a/../b", "a\\b", "/abs", "C:", "c:x",
        ".", ".hidden", "x.terse",
        "Foo",           # Windows case-aliasing
        "-x",            # argv flag injection
        "_x",            # reserved leading underscore
        "",              # empty string
        "a" + "b" * 64,  # 65 chars — one past limit
        "foo\x00bar",    # NUL byte
        "foo\nbar",      # newline
        "foo\rbar",      # CR
        "foo\tbar",      # tab
        "a b",           # space
        "cаfe",          # Cyrillic 'а' lookalike
        "DEFAULT",       # only exact-lowercase 'default' is reserved
    ]

    @pytest.mark.parametrize("token", ADVERSARIAL)
    def test_adversarial_never_reaches_subprocess(
        self, real_config, monkeypatch, token,
    ):
        seen: list[list[str]] = []

        def spy_run(cmd, **kwargs):  # pragma: no cover - should not run
            seen.append(list(cmd))
            raise AssertionError(f"subprocess must not be spawned on {token!r}")

        monkeypatch.setattr("terse_mcp.mcp_server.subprocess.run", spy_run)

        result = terse_command(
            declarations="## X(v: 1)", namespace=token,
        )
        assert result.isError is True
        body = result.content[0].text
        assert "invalid namespace" in body
        # No subprocess was spawned.
        assert seen == []
        # No resolved path leaked. The token itself echoes verbatim so
        # the AI can self-correct, so path-fragment checks skip the
        # substring when it's part of the AI-supplied token.
        workspace = str(real_config.state_file.parent)
        assert workspace not in body
        if "stores" not in token:
            assert "stores" not in body
        if ".terse" not in token:
            assert ".terse" not in body

    @pytest.mark.parametrize("token", ADVERSARIAL)
    def test_adversarial_via_info_also_rejected(
        self, real_config, token,
    ):
        """``terse_info(namespace=...)`` shares the same validator and
        must reject the same adversarial tokens — the tool surface is
        symmetric.
        """
        result = terse_info(namespace=token)
        assert result.isError is True
        body = result.content[0].text
        assert "invalid namespace" in body

    @pytest.mark.parametrize("bad", [123, [], {"a": 1}, None])
    def test_non_string_namespace_error_safe(self, real_config, bad):
        """Non-string namespaces error via the "not a string" branch —
        no crash, no path leakage, and no interpolation of the raw
        value (which could be anything).
        """
        result = terse_command(declarations="# X\n", namespace=bad)
        assert result.isError is True
        body = result.content[0].text
        assert "not a string" in body
        # The raw value's repr must not appear in the error text.
        assert repr(bad) not in body


# ---------------------------------------------------------------------------
# 1b. Containment defense-in-depth
# ---------------------------------------------------------------------------

class TestContainmentGuard:
    """Even if the namespace regex were weakened by a future refactor,
    the post-resolution containment assertion must reject any store
    path that escapes the operator-configured ``state_file`` or the
    ``<workspace>/stores/`` region.
    """

    def test_valid_default_passes_containment(self, real_config):
        # No exception — default namespace IS the configured state_file.
        _assert_contained(real_config.state_file)

    def test_valid_namespaced_store_passes_containment(self, real_config):
        workspace = real_config.state_file.parent
        _assert_contained(workspace / "stores" / "proj-1.terse")

    def test_escape_via_parent_dir_rejected(self, real_config):
        workspace = real_config.state_file.parent
        # A crafted path that would escape the workspace via ``..``.
        # Simulates what would happen if the regex ever allowed ``..``.
        escapee = workspace / "stores" / ".." / ".." / "evil.terse"
        with pytest.raises(_NamespaceError) as ei:
            _assert_contained(escapee)
        msg = str(ei.value)
        # AI-safe: no path text.
        assert "TERSE_SYS_002" in msg
        assert str(escapee) not in msg
        assert str(workspace) not in msg

    def test_absolute_path_outside_workspace_rejected(
        self, real_config, tmp_path,
    ):
        outside = tmp_path.parent / "not-in-workspace" / "x.terse"
        with pytest.raises(_NamespaceError) as ei:
            _assert_contained(outside)
        assert "TERSE_SYS_002" in str(ei.value)
        assert str(outside) not in str(ei.value)

    def test_stores_sibling_but_not_child_rejected(self, real_config):
        """A path that shares the ``stores`` name-prefix but sits at a
        sibling location must be rejected — ``is_relative_to`` compares
        path components, not string prefixes.
        """
        workspace = real_config.state_file.parent
        # ``<workspace>/stores2/x.terse`` is NOT inside ``<workspace>/stores/``.
        sibling = workspace / "stores2" / "x.terse"
        with pytest.raises(_NamespaceError):
            _assert_contained(sibling)


# ---------------------------------------------------------------------------
# 2. Isolation + default alias
# ---------------------------------------------------------------------------

class TestNamespaceIsolation:
    def test_writes_to_a_invisible_to_b(self, real_config):
        r = terse_command(
            declarations="## OnlyInA(x: 1)", namespace="alpha",
        )
        assert r.isError is False, r.content[0].text

        # Query alpha — sees the write.
        r_alpha = terse_command(queries="? OnlyInA", namespace="alpha")
        assert r_alpha.isError is False
        assert "OnlyInA" in r_alpha.content[0].text

        # Beta is missing — proves total isolation via the queries error.
        r_beta = terse_command(queries="? OnlyInA", namespace="beta")
        assert r_beta.isError is True
        assert "beta" in r_beta.content[0].text
        assert "does not exist" in r_beta.content[0].text

    def test_writes_to_a_invisible_to_default(self, real_config):
        terse_command(declarations="## OnlyInA(x: 1)", namespace="alpha")
        # Default is empty (fixture wrote "").
        r_default = terse_command(queries="? OnlyInA")  # implicit default
        # Query returns empty result on missing path but does NOT error;
        # crucially, the alpha data is nowhere in the body.
        body = r_default.content[0].text
        assert "OnlyInA" not in body

    def test_default_alias_matches_explicit(self, real_config):
        # Write via omitted namespace (should equal "default").
        r = terse_command(declarations="## DefaultOne(v: 1)")
        assert r.isError is False, r.content[0].text
        # Read back via explicit "default".
        r2 = terse_command(queries="? DefaultOne", namespace="default")
        assert r2.isError is False
        assert "DefaultOne" in r2.content[0].text

    def test_resolve_default_uses_configured_state_file(self, real_config):
        """The default namespace maps to the operator-configured state
        file — this is the back-compat contract.
        """
        assert _resolve_store_path("default") == real_config.state_file

    def test_resolve_ns_uses_stores_subdir(self, real_config):
        """Any non-default namespace lands under ``stores/`` — the
        stores/ subdir prevents collisions with state.terse / mcp.log
        / .lock files in the workspace root.
        """
        workspace = real_config.state_file.parent
        assert _resolve_store_path("alpha") == workspace / "stores" / "alpha.terse"


# ---------------------------------------------------------------------------
# 3. Auto-create + queries-on-missing
# ---------------------------------------------------------------------------

class TestAutoCreate:
    def test_declarations_creates_missing_namespace(self, real_config):
        """The whole point of auto-create: an agent spins up its own
        store by just writing to it.
        """
        workspace = real_config.state_file.parent
        target = workspace / "stores" / "fresh.terse"
        assert not target.exists()

        r = terse_command(
            declarations="## Seed(now: true)", namespace="fresh",
        )
        assert r.isError is False, r.content[0].text
        assert target.exists()
        assert "Seed" in target.read_text(encoding="utf-8")

    def test_declarations_creates_stores_subdir_if_missing(self, real_config):
        workspace = real_config.state_file.parent
        stores = workspace / "stores"
        # Fixture leaves this un-created.
        assert not stores.exists()
        terse_command(declarations="## X(v: 1)", namespace="brandnew")
        assert stores.is_dir()

    def test_queries_on_missing_namespace_errors(self, real_config):
        r = terse_command(queries="?", namespace="never-written")
        assert r.isError is True
        body = r.content[0].text
        assert "never-written" in body
        assert "does not exist" in body

    def test_queries_on_missing_namespace_no_path_leak(self, real_config):
        r = terse_command(queries="?", namespace="never-written")
        assert r.isError is True
        body = r.content[0].text
        workspace = str(real_config.state_file.parent)
        # Neither the workspace nor the "stores/" fragment nor the
        # ".terse" extension appears in the error text.
        assert workspace not in body
        assert "stores" not in body
        assert ".terse" not in body

    def test_queries_only_never_auto_creates_even_when_allowed(
        self, real_config,
    ):
        """Even under ``allow_namespace_create=True``, a queries-only
        call against a missing namespace must NOT materialize the
        store. Reads should never allocate storage — auto-create fires
        only when the ``declarations`` channel is present.
        """
        workspace = real_config.state_file.parent
        target = workspace / "stores" / "read-only-probe.terse"
        assert not target.exists()

        r = terse_command(queries="?", namespace="read-only-probe")
        assert r.isError is True
        assert "does not exist" in r.content[0].text
        # And no store was created.
        assert not target.exists()


# ---------------------------------------------------------------------------
# 3b. Default-deny policy — the shipping default
# ---------------------------------------------------------------------------

class TestNamespaceCreationPolicyDefaultOff:
    """When ``allow_namespace_create=False`` (the shipping default), an
    MCP session may NOT allocate storage on the host by writing to a
    fresh namespace. The wire gets a hard protocol error that points
    at the operator-creation path — the AI's next move is to ask the
    operator, not to retry.
    """

    def test_declarations_to_missing_ns_is_hard_error(self, real_config_locked):
        r = terse_command(
            declarations="## Nope(v: 1)", namespace="fresh",
        )
        assert r.isError is True
        body = r.content[0].text
        assert "'fresh'" in body
        assert "must be created" in body
        assert "operator" in body

    def test_declarations_to_missing_ns_does_not_touch_disk(
        self, real_config_locked,
    ):
        """No file, no ``stores/`` sidecar — a refused write leaves
        zero residue behind. This is what makes the policy meaningful:
        an operator who audits their workspace after a session sees no
        surprise directories.
        """
        workspace = real_config_locked.state_file.parent
        stores = workspace / "stores"

        r = terse_command(declarations="## Nope(v: 1)", namespace="fresh")
        assert r.isError is True

        target = stores / "fresh.terse"
        assert not target.exists()
        # ``stores/`` itself must remain untouched too — the parent
        # mkdir is deliberately gated behind the policy check.
        assert not stores.exists()

    def test_default_namespace_still_writable(self, real_config_locked):
        """The zero-config install story: the ``default`` store is
        available even under the strictest policy — it was created at
        boot, not by the wire.
        """
        r = terse_command(declarations="## Ok(v: 1)")
        assert r.isError is False, r.content[0].text
        assert "Ok" in real_config_locked.state_file.read_text("utf-8")

    def test_queries_default_still_reads(self, real_config_locked):
        # An empty default is still a valid query target.
        r = terse_command(queries="?")
        assert r.isError is False

    def test_queries_missing_ns_message_names_operator_creation(
        self, real_config_locked,
    ):
        """Under the locked policy, the queries error hint must point
        at operator creation — not at ``create on first write``, which
        the AI can't do here.
        """
        r = terse_command(queries="?", namespace="never-written")
        assert r.isError is True
        body = r.content[0].text
        assert "must be created" in body
        assert "operator" in body
        assert "first write" not in body

    def test_error_messages_carry_no_path_fragments(
        self, real_config_locked,
    ):
        r = terse_command(declarations="## X(v: 1)", namespace="proj-a")
        assert r.isError is True
        body = r.content[0].text
        workspace = str(real_config_locked.state_file.parent)
        assert workspace not in body
        assert "stores" not in body
        assert ".terse" not in body


class TestQueryHintUnderAutoCreatePolicy:
    """When auto-create is enabled, the queries-on-missing hint aligns
    with the create-on-write path instead of the operator hand-off —
    the AI's correct recovery is different, and the hint reflects
    that.
    """

    def test_queries_missing_ns_message_mentions_first_write(
        self, real_config,
    ):
        r = terse_command(queries="?", namespace="never-written")
        assert r.isError is True
        body = r.content[0].text
        assert "first write" in body
        # Operator wording should NOT appear here (it would push the AI
        # toward the wrong recovery under this policy).
        assert "must be created" not in body


# ---------------------------------------------------------------------------
# 4. Path-scrub guards
# ---------------------------------------------------------------------------

class TestPathScrubGuards:
    def test_terse_info_body_contains_no_path_keys(self, real_config):
        """Response body is TERSE, not JSON. The 0.1.x-era
        ``workspace`` / ``state_file`` keys must not resurface as
        attribute names on the root either.
        """
        # Also seed a namespaced store so we get a non-trivial inventory.
        terse_command(declarations="# Seed(v: 1)", namespace="alpha")
        body = terse_info().content[0].text
        assert "workspace" not in body
        assert "state_file" not in body

    def test_terse_info_body_contains_no_path_separators(self, real_config):
        """TERSE body must be free of ``/`` and ``\\`` anywhere — the
        stores dir path (``<workspace>\\stores\\alpha.terse``) is the
        most likely leak vector after seeding a namespaced store."""
        terse_command(declarations="# Seed(v: 1)", namespace="alpha")
        body = terse_info().content[0].text
        assert "/" not in body, f"terse_info body carries '/': {body!r}"
        assert "\\" not in body, f"terse_info body carries '\\\\': {body!r}"

    def test_invalid_namespace_error_contains_no_path_fragments(self, real_config):
        result = terse_command(declarations="# X\n", namespace="../oops")
        assert result.isError is True
        body = result.content[0].text
        workspace = str(real_config.state_file.parent)
        assert workspace not in body
        assert ".terse" not in body
        assert "stores" not in body

    def test_containment_error_carries_no_path(self, real_config, monkeypatch):
        """If the containment assertion trips (e.g. because a future
        refactor of ``_resolve_store_path`` starts returning something
        outside the allowed region), the AI-facing error text must
        still carry no path fragment.
        """
        workspace = real_config.state_file.parent
        rogue = workspace.parent / "escape" / "x.terse"

        def bad_resolver(ns):
            return rogue

        monkeypatch.setattr(srv, "_resolve_store_path", bad_resolver)

        result = terse_command(declarations="## X(v: 1)", namespace="alpha")
        assert result.isError is True
        body = result.content[0].text
        assert "TERSE_SYS_002" in body
        # No path text anywhere.
        assert str(rogue) not in body
        assert "escape" not in body
        assert ".terse" not in body


# ---------------------------------------------------------------------------
# Tool schema guard — params are pinned per tool
# ---------------------------------------------------------------------------

class TestToolSchemaSurface:
    """The MCP wire props are pinned per-tool:

    * ``terse_command`` — exactly ``{declarations, queries, namespace}``.
      Both channels optional; namespace picks the store.
    * ``terse_info`` — at most ``{namespace}``.

    No path-typed parameter, no timeout-typed parameter, no
    policy-toggle parameter. A hard defense against every
    "path smuggling", "timeout override", and "policy bypass" vector
    at once.
    """

    def _tools(self, cfg):
        mcp = build_mcp(cfg)
        return asyncio.run(mcp.list_tools())

    def test_only_two_tools_registered(self, real_config):
        tools = self._tools(real_config)
        names = {t.name for t in tools}
        assert names == {"terse_command", "terse_info"}

    def test_command_params_are_exactly_declarations_queries_namespace(
        self, real_config,
    ):
        tools = self._tools(real_config)
        by_name = {t.name: t for t in tools}
        schema = by_name["terse_command"].inputSchema or {}
        props = set((schema.get("properties") or {}).keys())
        assert props == {"declarations", "queries", "namespace"}, (
            f"terse_command exposes unexpected props {props}"
        )

    def test_info_params_are_at_most_namespace(self, real_config):
        tools = self._tools(real_config)
        by_name = {t.name: t for t in tools}
        schema = by_name["terse_info"].inputSchema or {}
        props = set((schema.get("properties") or {}).keys())
        assert props <= {"namespace"}

    def test_no_tool_exposes_a_path_typed_parameter(self, real_config):
        """Reject any parameter name that reads like a filesystem
        vocabulary token. Timeouts already have their own guard
        (test_shellout.TestNoTimeoutOnMcpWire); this guard is the
        namespace-vocabulary counterpart.
        """
        tools = self._tools(real_config)
        forbidden = ("path", "file", "workspace", "state_file", "dir",
                     "folder", "location")
        for tool in tools:
            props = (tool.inputSchema or {}).get("properties") or {}
            for prop in props:
                low = prop.lower()
                assert not any(f in low for f in forbidden), (
                    f"tool {tool.name!r} exposes path-typed param {prop!r}"
                )

    def test_no_tool_exposes_policy_toggle_on_the_wire(self, real_config):
        """The ``allow_namespace_create`` policy is operator-only. If
        it ever became a tool parameter, an MCP session could bypass
        the operator's decision on resource allocation. This guard is
        the wire-side complement to the CLI/TOML-only merge in
        ``load_config``.
        """
        tools = self._tools(real_config)
        forbidden = ("allow_namespace_create", "allow", "policy",
                     "namespace_create", "create_namespace")
        for tool in tools:
            props = (tool.inputSchema or {}).get("properties") or {}
            for prop in props:
                low = prop.lower()
                assert not any(f in low for f in forbidden), (
                    f"tool {tool.name!r} exposes policy toggle {prop!r}"
                )


# ---------------------------------------------------------------------------
# Concurrency sanity — two namespaces write concurrently
# ---------------------------------------------------------------------------

class TestConcurrentNamespaceWrites:
    """Two namespaces live in two separate files with separate sidecar
    locks. A write to ``alpha`` must not block a concurrent write to
    ``beta`` for lock-contention reasons; both should land cleanly.

    This isn't a full stress test — just a smoke test that the sidecar
    lock is per-file, not per-workspace.
    """

    def test_two_namespaces_write_without_interference(self, real_config):
        errors: list[str] = []

        def _write(ns: str, payload: str) -> None:
            try:
                r = terse_command(declarations=payload, namespace=ns)
                if r.isError:
                    errors.append(f"{ns}: {r.content[0].text}")
            except Exception as e:  # pragma: no cover
                errors.append(f"{ns}: {e!r}")

        t_a = threading.Thread(
            target=_write, args=("alpha", "## OnlyInA(v: 1)"),
        )
        t_b = threading.Thread(
            target=_write, args=("beta", "## OnlyInB(v: 2)"),
        )
        t_a.start()
        t_b.start()
        t_a.join(timeout=30)
        t_b.join(timeout=30)

        assert not errors, errors
        # Both writes landed on their respective stores.
        workspace = real_config.state_file.parent
        alpha = (workspace / "stores" / "alpha.terse").read_text("utf-8")
        beta = (workspace / "stores" / "beta.terse").read_text("utf-8")
        assert "OnlyInA" in alpha
        assert "OnlyInA" not in beta
        assert "OnlyInB" in beta
        assert "OnlyInB" not in alpha
