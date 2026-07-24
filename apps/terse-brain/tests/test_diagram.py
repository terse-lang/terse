"""Brain diagram: graph extraction + HTML render."""

from __future__ import annotations

from pathlib import Path

from terse_brain import BrainPaths, register_source
from terse_brain.diagram import build_graph, graph_from_tree, render_html, write_diagram
from terse_brain.store import apply_declaration, read_tree


def _seed_linked_brain(paths: BrainPaths, sample_source: Path) -> None:
    register_source(paths, sample_source, title="notes")
    apply_declaration(
        paths,
        """
# Wiki.Entities
## Alpha(born: 2026-07-19; source: "@Raw.notes") [MERGED]
"Entity that cites a raw source."
# Wiki.Concepts
## Attention(born: 2026-07-19) [MERGED]
"See also @Wiki.Entities.Alpha."
# Wiki.Claims
## Alpha is real(source: "@Raw.notes"; confidence: 0.9; born: 2026-07-19) [MERGED]
# Wiki.Synthesis
## What is Alpha(born: 2026-07-19; question: "what is alpha") [MERGED]
"Answer compounds @Wiki.Claims.Alpha is real and @Wiki.Entities.Alpha."
""",
    )


class TestDiagramGraph:
    def test_kinds_and_cites_edges(
        self, initialized_paths: BrainPaths, sample_source: Path
    ) -> None:
        _seed_linked_brain(initialized_paths, sample_source)
        g = build_graph(initialized_paths)

        kinds = {n.kind for n in g.nodes}
        assert "Raw" in kinds
        assert "Entity" in kinds
        assert "Concept" in kinds
        assert "Claim" in kinds
        assert "Synthesis" in kinds
        # Schema never drawn
        assert all(not n.id.startswith("Schema") for n in g.nodes)

        cites = [l for l in g.links if l.type == "cites"]
        assert cites, "expected at least one cites edge to Raw"
        assert any(l.target.startswith("Raw.") for l in cites)

        refs = [l for l in g.links if l.type == "ref"]
        assert refs, "expected wiki-to-wiki ref edges from body/attrs"

    def test_log_excluded_by_default(
        self, initialized_paths: BrainPaths, sample_source: Path
    ) -> None:
        _seed_linked_brain(initialized_paths, sample_source)
        g = build_graph(initialized_paths, include_log=False)
        assert all(n.kind != "LogEntry" for n in g.nodes)

        g2 = build_graph(initialized_paths, include_log=True)
        # register_source writes a log entry
        assert any(n.kind == "LogEntry" for n in g2.nodes)

    def test_schema_skipped_even_when_walked(
        self, initialized_paths: BrainPaths
    ) -> None:
        tree = read_tree(initialized_paths)
        g = graph_from_tree(tree, source=str(initialized_paths.store))
        assert all(not n.path.startswith("Schema") for n in g.nodes)


class TestDiagramRender:
    def test_html_embeds_graph_and_modes(
        self, initialized_paths: BrainPaths, sample_source: Path, tmp_path: Path
    ) -> None:
        _seed_linked_brain(initialized_paths, sample_source)
        out = tmp_path / "brain-diagram.html"
        written = write_diagram(initialized_paths, out, also_json=True)
        assert written == out
        html = out.read_text(encoding="utf-8")
        assert "ForceGraph" in html or "force-graph" in html
        assert "mode-rings" in html
        assert "TERSE" in html
        # Graph payload injected (not the placeholder)
        assert "/*__GRAPH_JSON__*/" not in html
        assert '"kind": "Entity"' in html or '"kind":"Entity"' in html
        assert out.with_suffix(".json").exists()

    def test_render_html_escapes_script_close(
        self, initialized_paths: BrainPaths
    ) -> None:
        apply_declaration(
            initialized_paths,
            """
# Wiki.Entities
## Evil(born: 2026-07-19) [MERGED]
"Contains </script> in body."
""",
        )
        g = build_graph(initialized_paths)
        html = render_html(g)
        # Must not close the script tag early
        assert "</script>" not in html.split("const GRAPH = ")[1].split(";\n\nconst COLORS")[0]
        assert "<\\/" in html or "\\u003c" in html or html.count("</script>") == 1
