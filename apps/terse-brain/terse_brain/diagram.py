"""Brain diagram — extract a typed graph from ``brain.terse`` and
render a self-contained interactive HTML showcase.

The visual is deliberately dual-mode:

* **Force** — Obsidian-style force-directed "brain" people already
  recognize (and post screenshots of).
* **Rings** — concentric layers that make TERSE's architecture legible:
  Raw → Entities/Concepts → Claims → Syntheses.

Edges come from:

* hierarchy (parent container → child)
* every ``@`` reference (attribute values, markers, TEXT bodies)
* status flags that imply relationships (``disputed``, ``superseded``)

Schema is documentation, not knowledge — it is never drawn.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import terse_py
from terse_py.semantic import normalize_name

from .config import BrainPaths
from .lint import WIKI_GROUP_TO_KIND, _REF_TEXT_RE, _collect_ref_paths, _node_path
from .store import read_tree

# Structural containers that are scaffolding, not knowledge nodes.
_WIKI_GROUP_NAMES = frozenset(WIKI_GROUP_TO_KIND.keys())
_ROOT_NAMES = frozenset({"Schema", "Raw", "Wiki", "Log"})

# Layer shells for the ring layout (higher = outer).
_LAYER_BY_KIND: dict[str, int] = {
    "LogEntry": 0,
    "Raw": 1,
    "Entity": 2,
    "Concept": 2,
    "Other": 2,
    "Claim": 3,
    "Synthesis": 4,
}

_STATUS_FLAGS = frozenset({"disputed", "superseded", "stale"})


@dataclass
class GraphNode:
    """One drawable knowledge node."""

    id: str
    label: str
    kind: str
    layer: int
    flags: list[str] = field(default_factory=list)
    attrs: dict[str, Any] = field(default_factory=dict)
    text: str = ""
    path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GraphLink:
    """One edge between nodes."""

    source: str
    target: str
    type: str  # parent | cites | ref | disputes | supersedes

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BrainGraph:
    """Nodes + links + metadata ready for the HTML renderer."""

    nodes: list[GraphNode]
    links: list[GraphLink]
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "nodes": [n.to_dict() for n in self.nodes],
            "links": [l.to_dict() for l in self.links],
        }


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def build_graph(paths: BrainPaths, *, include_log: bool = False) -> BrainGraph:
    """Walk the brain store and produce a :class:`BrainGraph`.

    ``include_log`` defaults False — log entries clutter the showcase
    view; operators can re-enable them for audit diagrams.
    """
    tree = read_tree(paths)
    return graph_from_tree(
        tree,
        source=str(paths.store),
        include_log=include_log,
    )


def graph_from_tree(
    tree: terse_py.StateTree,
    *,
    source: str = "",
    include_log: bool = False,
) -> BrainGraph:
    """Build a graph from an already-parsed tree (handy for tests)."""
    nodes: dict[str, GraphNode] = {}
    links: list[GraphLink] = []
    seen_links: set[tuple[str, str, str]] = set()

    def add_link(src: str, tgt: str, kind: str) -> None:
        if src == tgt:
            return
        key = (src, tgt, kind)
        if key in seen_links:
            return
        if src not in nodes or tgt not in nodes:
            return
        seen_links.add(key)
        links.append(GraphLink(source=src, target=tgt, type=kind))

    # --- nodes ---
    for node in tree.walk():
        path = _node_path(node)
        if path == "Schema" or path.startswith("Schema."):
            continue
        if path in _ROOT_NAMES:
            continue
        parts = path.split(".")
        if parts[0] == "Log" and not include_log:
            continue
        # Skip Wiki group scaffolding (Entities, Concepts, …).
        if len(parts) == 2 and parts[0] == "Wiki" and parts[1] in _WIKI_GROUP_NAMES:
            continue
        if path == "Log" or (len(parts) == 1 and parts[0] == "Log"):
            continue

        kind = _infer_kind(path, node)
        flags = sorted(
            f for f in (getattr(node, "flags", None) or []) if f in _STATUS_FLAGS
        )
        # also pick flags from attribute markers named as status
        for attr in node.attributes:
            name = attr.display_name.lstrip("@")
            if name in _STATUS_FLAGS and name not in flags:
                flags.append(name)

        text = ""
        if isinstance(node, terse_py.Container) and node.text:
            text = node.text.strip()
        elif hasattr(node, "text") and node.text:
            text = str(node.text).strip()

        nodes[path] = GraphNode(
            id=path,
            label=node.display_name,
            kind=kind,
            layer=_LAYER_BY_KIND.get(kind, 2),
            flags=flags,
            attrs=_serialize_attrs(node),
            text=text[:2000],
            path=path,
        )

    # Canonical index: normalized path → actual id (for @ref resolution).
    by_canon: dict[str, str] = {}
    for path in nodes:
        by_canon[_canon_path(path)] = path
        # Also index by leaf handle so @Raw.DR-001 resolves when path is Raw.DR-001
        leaf = path.split(".")[-1]
        by_canon.setdefault(_canon_path(leaf), path)
        # And short forms like Wiki.Entities.Vashti vs Entities.Vashti
        parts = path.split(".")
        if len(parts) >= 2:
            by_canon.setdefault(_canon_path(".".join(parts[-2:])), path)

    # leaf handle → node ids (for unique-leaf fallback when agents
    # write @Wiki.Concepts.X but the node lives under Entities, etc.)
    by_leaf: dict[str, list[str]] = {}
    for path in nodes:
        leaf_c = _canon_path(path.split(".")[-1])
        by_leaf.setdefault(leaf_c, []).append(path)

    def resolve(ref: str) -> str | None:
        ref = ref.lstrip("@").strip().rstrip(".")
        if not ref:
            return None
        # Strip trailing punctuation common in prose.
        ref = re.sub(r"[.,;:]+$", "", ref)
        c = _canon_path(ref)
        if c in by_canon:
            return by_canon[c]
        # Try with/without Wiki. / Raw. prefixes
        bare = not ref.lower().startswith(("raw.", "wiki.", "log."))
        for prefix in (
            "",
            "Wiki.",
            "Raw.",
            "Wiki.Entities.",
            "Wiki.Concepts.",
            "Wiki.Claims.",
            "Wiki.Synthesis.",
        ):
            trial = _canon_path(prefix + ref) if bare else c
            if trial in by_canon:
                return by_canon[trial]
            trial2 = _canon_path(prefix + ref.split(".")[-1])
            if trial2 in by_canon:
                return by_canon[trial2]
        # Unique leaf-name match across the whole graph.
        leaf_hits = by_leaf.get(_canon_path(ref.split(".")[-1]), [])
        if len(leaf_hits) == 1:
            return leaf_hits[0]
        return None

    # --- hierarchy edges ---
    for path, gnode in nodes.items():
        parent_path = ".".join(path.split(".")[:-1])
        if parent_path in nodes:
            add_link(parent_path, path, "parent")
        elif parent_path:
            # Parent is structural (e.g. Wiki.Entities) — no parent edge.
            pass

    # --- @ reference edges ---
    for ref, host in _collect_ref_paths(tree):
        if host not in nodes:
            # Host may be a structural container; skip.
            continue
        target_id = resolve(ref)
        if target_id is None:
            continue
        link_type = "cites" if target_id.startswith("Raw.") or ref.startswith("Raw.") else "ref"
        add_link(host, target_id, link_type)

    # --- status-implied edges from attrs ---
    for path, gnode in nodes.items():
        for key, val in gnode.attrs.items():
            if not isinstance(val, str):
                continue
            if key in ("source", "ref", "superseded", "replaces", "value"):
                if "@" in val or val.startswith("Raw.") or val.startswith("Wiki."):
                    # may be bare path or @path
                    m = _REF_TEXT_RE.search(val if val.startswith("@") else f"@{val}")
                    if m:
                        tid = resolve(m.group(1))
                        if tid:
                            if key == "superseded" or "supersed" in key:
                                add_link(path, tid, "supersedes")
                            elif key == "source" or tid.startswith("Raw."):
                                add_link(path, tid, "cites")
                            else:
                                add_link(path, tid, "ref")
        if "disputed" in gnode.flags:
            # Disputed is a flag on the node itself; edge type is decorative
            # via flag on node. Optionally link co-mentions later.
            pass

    kinds_count: dict[str, int] = {}
    for n in nodes.values():
        kinds_count[n.kind] = kinds_count.get(n.kind, 0) + 1

    meta = {
        "source": source,
        "node_count": len(nodes),
        "link_count": len(links),
        "kinds": kinds_count,
        "include_log": include_log,
        "title": "TERSE Brain",
    }
    return BrainGraph(nodes=list(nodes.values()), links=links, meta=meta)


def _canon_path(path: str) -> str:
    return ".".join(normalize_name(p) for p in path.split(".") if p)


def _infer_kind(path: str, node: terse_py.Container | terse_py.Object) -> str:
    parts = path.split(".")
    if parts[0] == "Raw":
        return "Raw"
    if parts[0] == "Log":
        return "LogEntry"
    if parts[0] == "Wiki" and len(parts) >= 2:
        group = parts[1]
        if group in WIKI_GROUP_TO_KIND:
            return WIKI_GROUP_TO_KIND[group]
    # Heuristics for free-form Wiki children (agent sometimes nests oddly).
    attrs = {a.display_name: a for a in node.attributes}
    if "confidence" in attrs or ("source" in attrs and "born" in attrs):
        return "Claim"
    if "question" in attrs:
        return "Synthesis"
    if "sha256" in attrs or "origin" in attrs:
        return "Raw"
    if "born" in attrs:
        return "Entity"
    return "Other"


def _serialize_attrs(node: terse_py.Container | terse_py.Object) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for attr in node.attributes:
        name = attr.display_name
        if name.startswith("@"):
            out[name] = True
            continue
        if attr.is_marker:
            out[name] = True
            continue
        val = getattr(attr, "value", None)
        if isinstance(val, (date, datetime)):
            out[name] = val.isoformat()
        elif isinstance(val, (bool, int, float, str)) or val is None:
            out[name] = val
        else:
            out[name] = str(val)
    return out


# ---------------------------------------------------------------------------
# HTML render
# ---------------------------------------------------------------------------


def render_html(graph: BrainGraph) -> str:
    """Return a self-contained HTML document for ``graph``."""
    template = _load_template()
    payload = json.dumps(graph.to_dict(), ensure_ascii=False, indent=None)
    # Guard against accidental </script> in text bodies.
    payload = payload.replace("</", "<\\/")
    return template.replace("/*__GRAPH_JSON__*/", payload)


def write_diagram(
    paths: BrainPaths,
    out: Path,
    *,
    include_log: bool = False,
    also_json: bool = True,
) -> Path:
    """Build graph from ``paths`` and write HTML (and optional JSON).

    Returns the path to the written HTML file.
    """
    graph = build_graph(paths, include_log=include_log)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    html = render_html(graph)
    out.write_text(html, encoding="utf-8")
    if also_json:
        json_path = out.with_suffix(".json")
        json_path.write_text(
            json.dumps(graph.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    return out


def _load_template() -> str:
    """Load the HTML shell from package data."""
    try:
        ref = resources.files("terse_brain").joinpath("data/brain_diagram.html")
        return ref.read_text(encoding="utf-8")
    except (FileNotFoundError, TypeError, OSError):
        # Fallback for editable installs / dev trees.
        here = Path(__file__).resolve().parent / "data" / "brain_diagram.html"
        return here.read_text(encoding="utf-8")
