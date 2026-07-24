"""MCP-facing brain_diagram tool (artifact HTML)."""

from __future__ import annotations

from pathlib import Path

from terse_brain import init_brain, register_source
from terse_brain.mcp_server import brain_diagram, resolve_brain_store
from terse_brain.store import apply_declaration


def test_brain_diagram_writes_self_contained_html(
    tmp_path: Path, sample_source: Path,
) -> None:
    paths = init_brain(tmp_path / "brain.terse", tmp_path / "raw")
    register_source(paths, sample_source, title="notes")
    apply_declaration(
        paths,
        """
# Wiki.Entities
## Alpha(born: 2026-07-19; source: "@Raw.notes") [MERGED]
""",
    )

    out = tmp_path / "artifacts" / "graph.html"
    msg = brain_diagram(store=str(paths.store), out=str(out))
    assert msg.startswith("OK:"), msg
    assert "artifact-ready" in msg.lower() or "self-contained" in msg.lower()
    assert out.exists()
    html = out.read_text(encoding="utf-8")
    assert "/*__GRAPH_JSON__*/" not in html
    assert "ForceGraph" in html or "force-graph" in html
    assert '"kind"' in html
    assert out.with_suffix(".json").exists()
    assert "html:" in msg
    assert str(out) in msg or out.name in msg


def test_brain_diagram_missing_store(tmp_path: Path) -> None:
    missing = tmp_path / "nope.terse"
    msg = brain_diagram(store=str(missing))
    assert msg.startswith("ERROR:")
    assert "no brain store" in msg.lower() or "nope" in msg


def test_resolve_brain_store_explicit(tmp_path: Path) -> None:
    p = tmp_path / "custom.terse"
    assert resolve_brain_store(store=str(p)) == p.resolve(strict=False)
