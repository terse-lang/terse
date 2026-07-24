"""``terse-memory stats`` — counts per scope, sessions age span, size.

Reads the store once, walks it, and returns a snapshot the CLI
renders. No external I/O beyond the initial parse.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

import terse_py

from .config import MemoryPaths


# Day-bucket display names look like ``2026-07-19`` — an ISO date.
_DAY_BUCKET_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class Stats:
    """Snapshot of the memory store's shape."""

    store_bytes: int = 0
    profile_preferences: int = 0
    profile_facts: int = 0
    profile_people: int = 0
    projects: int = 0
    sessions_buckets: int = 0
    sessions_first: str | None = None
    sessions_last: str | None = None
    hot_buttons_do: int = 0
    hot_buttons_dont: int = 0
    schema_kinds: list[str] = field(default_factory=list)


def _count_objects(container) -> int:
    """Count Object children only (bare-name lines).

    Used for Hot buttons where the shape is one bare sentence per
    line and containerized entries would be a mis-write worth
    ignoring.
    """
    if container is None:
        return 0
    return sum(
        1 for c in container.children if isinstance(c, terse_py.Object)
    )


def _count_entries(container) -> int:
    """Count every direct child regardless of type.

    Under Profile.Preferences / .Facts / .People, entries land as
    ``## foo(attrs)`` (Containers) OR as bare-name lines (Objects).
    Both are legitimate entries — mirror terse-brain's convention of
    counting the full child list.
    """
    if container is None:
        return 0
    return len(list(container.children))


def gather_stats(paths: MemoryPaths) -> Stats:
    """Traverse the store once and return a :class:`Stats`."""
    text = paths.store.read_text(encoding="utf-8")
    tree = terse_py.parse(text)
    stats = Stats(store_bytes=len(text.encode("utf-8")))

    profile = tree.get_root("Profile")
    if profile is not None:
        stats.profile_preferences = _count_entries(
            profile.get_child("Preferences"),
        )
        stats.profile_facts = _count_entries(profile.get_child("Facts"))
        stats.profile_people = _count_entries(profile.get_child("People"))

    projects = tree.get_root("Projects")
    if projects is not None:
        stats.projects = sum(
            1 for c in projects.children
            if isinstance(c, terse_py.Container)
        )

    sessions = tree.get_root("Sessions")
    if sessions is not None:
        buckets = [
            c for c in sessions.children
            if isinstance(c, terse_py.Container)
            and _DAY_BUCKET_RE.match(c.display_name)
        ]
        stats.sessions_buckets = len(buckets)
        if buckets:
            names = sorted(b.display_name for b in buckets)
            stats.sessions_first = names[0]
            stats.sessions_last = names[-1]

    hot = tree.get_root("Hot buttons")
    if hot is not None:
        do_c = hot.get_child("Do")
        dont_c = hot.get_child("Don't")
        stats.hot_buttons_do = _count_objects(do_c)
        stats.hot_buttons_dont = _count_objects(dont_c)

    schema = tree.get_root("Schema")
    if schema is not None:
        kinds = schema.get_child("Kinds")
        if kinds is not None:
            stats.schema_kinds = [c.display_name for c in kinds.children]

    return stats


def render_stats(stats: Stats) -> str:
    """Format a :class:`Stats` as a one-screen operator report."""
    lines: list[str] = []
    lines.append("memory stats")
    lines.append(f"  store size:              {stats.store_bytes} bytes")
    lines.append(
        f"  hot buttons:             {stats.hot_buttons_do} do / "
        f"{stats.hot_buttons_dont} don't"
    )
    lines.append(
        f"  profile.preferences:     {stats.profile_preferences}"
    )
    lines.append(f"  profile.facts:           {stats.profile_facts}")
    lines.append(f"  profile.people:          {stats.profile_people}")
    lines.append(f"  projects:                {stats.projects}")
    span = ""
    if stats.sessions_first:
        span = f"  ({stats.sessions_first} → {stats.sessions_last})"
    lines.append(
        f"  sessions day-buckets:    {stats.sessions_buckets}{span}"
    )
    if stats.schema_kinds:
        lines.append(
            f"  schema kinds:            {', '.join(stats.schema_kinds)}"
        )
    return "\n".join(lines) + "\n"
