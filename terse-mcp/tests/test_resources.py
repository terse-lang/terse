"""Tests for the two MCP resources registered at server boot:
``terse://spec/quickstart`` (the primer) and ``terse://spec/full`` (the
bundled TERSE language guide, ``TERSE.md``).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from terse_mcp.config import TerseMcpConfig
from terse_mcp.mcp_server import _spec_text, build_mcp

_MISSING = "(TERSE language guide not"


@pytest.fixture
def cfg(tmp_path: Path) -> TerseMcpConfig:
    state = tmp_path / "state.terse"
    state.write_text("", encoding="utf-8")
    return TerseMcpConfig(
        terse_invocation=[sys.executable, "-m", "terse_py.cli"],
        state_file=state,
        log_file=tmp_path / "mcp.log",
        timeout_seconds=5,
        label="Test Label",
        description="Test description",
    )


class TestSpecBundle:
    def test_spec_text_resolves_to_real_content(self):
        """When the guide has been synced into the package (via
        ``tools/sync-spec.py``), the resource handler returns the real
        document.
        """
        text = _spec_text()
        if text.startswith(_MISSING):
            pytest.skip("guide not bundled — run tools/sync-spec.py first")
        assert "TERSE" in text
        assert "atomic" in text.lower()
        assert len(text) > 1000

    def test_spec_text_has_canonical_first_heading(self):
        text = _spec_text()
        if text.startswith(_MISSING):
            pytest.skip("guide not bundled — run tools/sync-spec.py first")
        # First line of TERSE.md
        assert text.lstrip().startswith("# TERSE")
        # Culture marker — not the legacy layered narrative
        assert "terse-ific" in text.lower() or "Atomic attributes" in text


class TestBuildMcpRegistersResources:
    @pytest.mark.anyio
    async def test_quickstart_resource_returns_primer(self, cfg):
        """The ``terse://spec/quickstart`` resource must return the
        same primer text that's delivered via FastMCP instructions=.
        """
        mcp = build_mcp(cfg)
        resources = await mcp.list_resources()
        uris = {str(r.uri) for r in resources}
        assert "terse://spec/quickstart" in uris

        body = await mcp.read_resource("terse://spec/quickstart")
        text = "".join(getattr(c, "content", "") for c in body)
        assert "Test Label" in text
        assert "Test description" in text

    @pytest.mark.anyio
    async def test_full_spec_resource_returns_bundled_doc(self, cfg):
        mcp = build_mcp(cfg)
        resources = await mcp.list_resources()
        uris = {str(r.uri) for r in resources}
        assert "terse://spec/full" in uris

        body = await mcp.read_resource("terse://spec/full")
        text = "".join(getattr(c, "content", "") for c in body)
        if text.startswith(_MISSING):
            pytest.skip("guide not bundled — run tools/sync-spec.py first")
        assert "TERSE" in text
        assert "Inventory" in text  # terse-ific inventory example
        assert len(text) > 2000


@pytest.fixture
def anyio_backend():
    """Force asyncio for ``pytest.mark.anyio`` — avoids picking up
    trio if it happens to be installed.
    """
    return "asyncio"
