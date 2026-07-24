"""MCP server for TERSE Brain product tools.

Shares the host with the generic ``terse-mcp`` server (many namespaces).
This process only adds **brain-specific** tools that are not TERSE
language primitives — primarily the interactive knowledge graph.

Tools
-----
* ``brain_diagram`` — parse ``brain.terse``, emit a **self-contained HTML
  artifact** (JSON graph embedded inline; open in any browser). Optional
  sidecar ``.json``. Does **not** need a web server after generation.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .config import resolve_paths
from .diagram import build_graph, write_diagram
from .wire import DEFAULT_NAMESPACE

_NAMESPACE_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")

INSTRUCTIONS = """\
TERSE Brain MCP — product tools for a Karpathy-style knowledge base on TERSE.

This server complements `terse-mcp` (use that for terse_command / terse_info
on namespace="brain"). Use **brain_diagram** here to export a visual graph.

brain_diagram writes an **artifact-ready, self-contained HTML file**:
- Single .html file (inline graph JSON + UI)
- Open in a browser (one CDN load for the force-graph library)
- No app server required after generation
- Force + Rings layouts, kind filters, click-to-inspect
- Optional companion .json with the same graph payload

Resolve the store via `store` path, or `namespace` (default "brain") which
looks up the operator mapping from `terse-mcp map`. Run `terse-brain wire`
if the namespace is not mapped yet.
"""


def _resolve_store_from_namespace(namespace: str) -> Path | None:
    """Best-effort: ask ``terse-mcp map --list`` for ``namespace`` → path."""
    if not _NAMESPACE_RE.match(namespace):
        return None
    mcp = shutil.which("terse-mcp")
    if mcp is None:
        return None
    proc = subprocess.run(
        [mcp, "map", "--list"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return None
    for line in (proc.stdout or "").splitlines():
        if "=" not in line:
            continue
        left, _, right = line.partition("=")
        token = left.strip().split()[-1] if left.strip() else ""
        if token != namespace:
            continue
        raw = right.strip()
        if not raw:
            return None
        p = Path(raw).expanduser()
        if not p.is_absolute():
            # Relative mappings are resolved against TERSE home by mcp;
            # try as-is first, then leave to caller.
            p = p.resolve(strict=False)
        return p
    return None


def resolve_brain_store(
    store: str | None = None,
    namespace: str = DEFAULT_NAMESPACE,
) -> Path:
    """Resolve which ``brain.terse`` file to diagram.

    Order: explicit ``store`` → mapped ``namespace`` → cwd ``brain.terse``.
    """
    if store:
        return Path(store).expanduser().resolve(strict=False)
    mapped = _resolve_store_from_namespace(namespace)
    if mapped is not None:
        return mapped.resolve(strict=False)
    return resolve_paths(None).store


def brain_diagram(
    store: str | None = None,
    out: str | None = None,
    namespace: str = DEFAULT_NAMESPACE,
    include_log: bool = False,
    no_json: bool = False,
) -> str:
    """Generate a self-contained HTML knowledge-graph artifact from a brain store.

    **Artifact contract**
    - Writes one **self-contained HTML file** ready to share or open offline
      (aside from a single CDN script tag for the graph library).
    - Embeds the full graph JSON **inside** the HTML (no separate runtime
      fetch of the store). Re-run this tool after the brain changes.
    - By default also writes a companion ``.json`` (same payload) next to
      the HTML for debugging; set ``no_json=True`` to skip it.
    - Does **not** start a web server. Path returned is the file to open
      or attach as a deliverable.

    Parameters
    ----------
    store
        Path to ``brain.terse``. If omitted, uses the MCP mapping for
        ``namespace`` (via ``terse-mcp map``), else ``./brain.terse``.
    out
        Output HTML path. Default: ``<store-dir>/brain-diagram.html``.
    namespace
        Used only when ``store`` is omitted (default ``brain``).
    include_log
        Include ``# Log`` nodes (noisy; off by default).
    no_json
        Skip writing the sidecar ``.json`` file.
    """
    try:
        store_path = resolve_brain_store(store=store, namespace=namespace)
    except Exception as e:
        return f"ERROR: could not resolve store path: {type(e).__name__}: {e}"

    if not store_path.exists():
        return (
            f"ERROR: no brain store at {store_path}. "
            f"Run `terse-brain init` and `terse-brain wire` "
            f"(namespace={namespace!r}), or pass store= explicitly."
        )

    paths = resolve_paths(store_path, None)
    out_path = (
        Path(out).expanduser().resolve(strict=False)
        if out
        else store_path.with_name("brain-diagram.html")
    )

    try:
        graph = build_graph(paths, include_log=include_log)
        written = write_diagram(
            paths,
            out_path,
            include_log=include_log,
            also_json=not no_json,
        )
    except Exception as e:
        return f"ERROR: diagram generation failed: {type(e).__name__}: {e}"

    meta = graph.meta
    lines = [
        "OK: wrote artifact-ready self-contained HTML knowledge graph.",
        f"  html:       {written}",
        f"  store:      {store_path}",
        f"  nodes:      {meta.get('node_count', len(graph.nodes))}",
        f"  edges:      {meta.get('link_count', len(graph.links))}",
        f"  kinds:      {meta.get('kinds', {})}",
        "",
        "Artifact notes:",
        "  • Single HTML file — graph data is embedded (no live TERSE read).",
        "  • Open in a browser; needs network once for the force-graph CDN.",
        "  • No local web server required after generation.",
        "  • UI: Force (Obsidian-style) and Rings (Raw→Wiki layers) modes.",
    ]
    if not no_json:
        lines.insert(2, f"  json:       {written.with_suffix('.json')}")
    return "\n".join(lines)


def build_mcp():
    """Construct the FastMCP app (importable for tests)."""
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as e:
        raise SystemExit(
            "terse-brain MCP requires the `mcp` package. "
            "Install with: pip install mcp\n"
            f"Import error: {e}"
        ) from e

    mcp = FastMCP(name="terse-brain", instructions=INSTRUCTIONS)
    mcp.add_tool(
        brain_diagram,
        name="brain_diagram",
        description=(
            "Export the TERSE brain knowledge graph as an "
            "**artifact-ready, self-contained HTML file**. "
            "Reads brain.terse, builds nodes/edges (kinds, @refs, "
            "hierarchy), embeds the full graph JSON inside one .html "
            "with Force + Rings layouts, filters, and click-to-inspect. "
            "Optional companion .json. "
            "Open the returned path in a browser — no app server after "
            "generation (CDN used once for the graph library). "
            "Pass store= path to brain.terse, or omit to use the mapped "
            "namespace (default 'brain' via terse-mcp map). "
            "out= overrides the HTML path (default: beside the store). "
            "include_log=true adds # Log nodes. no_json=true skips the "
            "sidecar JSON. Re-run after the brain changes to refresh."
        ),
    )
    return mcp


def main(argv: list[str] | None = None) -> None:
    """stdio MCP server entry point (``terse-brain-mcp``)."""
    parser = argparse.ArgumentParser(
        prog="terse-brain-mcp",
        description="MCP server for TERSE Brain product tools (diagram, …).",
    )
    # Future subcommands could go here; default = run MCP stdio.
    parser.parse_args(argv)

    mcp = build_mcp()
    mcp.run()


if __name__ == "__main__":  # pragma: no cover
    main()
