"""``terse-brain stats`` — quick counts + tail of the log.

Purpose is to give an operator a one-line health check without reading
the whole store. Everything here reads the store once and traverses; no
disk I/O beyond the initial parse.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import terse_py

from .config import BrainPaths
from .lint import WIKI_GROUP_TO_KIND
from .store import read_tree, store_size


@dataclass
class Stats:
    """Snapshot of the store's shape.

    Kept dataclass-shaped so tests can assert individual fields without
    round-tripping through the CLI.
    """

    store_bytes: int = 0
    raw_count: int = 0
    entity_count: int = 0
    concept_count: int = 0
    claim_count: int = 0
    synthesis_count: int = 0
    log_count: int = 0
    recent_log: list[str] = field(default_factory=list)

    def by_kind(self) -> dict[str, int]:
        """Return a ``{kind: count}`` dict — handy for tests / render."""
        return {
            "Raw": self.raw_count,
            "Entity": self.entity_count,
            "Concept": self.concept_count,
            "Claim": self.claim_count,
            "Synthesis": self.synthesis_count,
            "LogEntry": self.log_count,
        }


def gather_stats(paths: BrainPaths, recent_n: int = 5) -> Stats:
    """Traverse the store once and return a :class:`Stats`.

    ``recent_n`` bounds the ``recent_log`` list to the last N entries;
    default 5 keeps CLI output short.
    """
    tree = read_tree(paths)
    stats = Stats(store_bytes=store_size(paths))

    raw = tree.get_root("Raw")
    stats.raw_count = len(raw.children) if raw is not None else 0

    wiki = tree.get_root("Wiki")
    if wiki is not None:
        counters = {
            "Entities": lambda n: setattr(stats, "entity_count", n),
            "Concepts": lambda n: setattr(stats, "concept_count", n),
            "Claims": lambda n: setattr(stats, "claim_count", n),
            "Synthesis": lambda n: setattr(stats, "synthesis_count", n),
        }
        for group_name, setter in counters.items():
            group = wiki.get_child(group_name)
            setter(len(group.children) if group is not None else 0)
    # WIKI_GROUP_TO_KIND stays imported so a future contributor can see
    # the mapping (and adding a kind here forces them to update stats).
    _ = WIKI_GROUP_TO_KIND

    log = tree.get_root("Log")
    if log is not None:
        entries = list(log.children)
        stats.log_count = len(entries)
        stats.recent_log = [e.display_name for e in entries[-recent_n:]]

    return stats


def render_stats(stats: Stats) -> str:
    """One-screen text rendering of the counts + recent log."""
    lines = [
        f"store bytes:    {stats.store_bytes}",
        f"raw sources:    {stats.raw_count}",
        f"entities:       {stats.entity_count}",
        f"concepts:       {stats.concept_count}",
        f"claims:         {stats.claim_count}",
        f"syntheses:      {stats.synthesis_count}",
        f"log entries:    {stats.log_count}",
    ]
    if stats.recent_log:
        lines.append("recent log:")
        for name in stats.recent_log:
            lines.append(f"  - {name}")
    return "\n".join(lines) + "\n"
