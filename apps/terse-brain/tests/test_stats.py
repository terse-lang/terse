"""Stats verb: counts, last-N log."""

from __future__ import annotations

from pathlib import Path

from terse_brain import BrainPaths, gather_stats, register_source
from terse_brain.store import apply_declaration


class TestStats:
    def test_empty_brain_counts_zero(self, initialized_paths: BrainPaths) -> None:
        stats = gather_stats(initialized_paths)
        assert stats.by_kind() == {
            "Raw": 0,
            "Entity": 0,
            "Concept": 0,
            "Claim": 0,
            "Synthesis": 0,
            "LogEntry": 0,
        }
        assert stats.recent_log == []
        assert stats.store_bytes > 0

    def test_populated_counts_match_ground_truth(
        self, initialized_paths: BrainPaths,
        sample_source: Path, second_source: Path,
    ) -> None:
        register_source(initialized_paths, sample_source)
        register_source(initialized_paths, second_source)
        apply_declaration(initialized_paths, """
# Wiki.Entities
## alpha(born: 2026-07-19) [MERGED]
## beta(born: 2026-07-19) [MERGED]
# Wiki.Concepts
## gamma(born: 2026-07-19) [MERGED]
""")
        stats = gather_stats(initialized_paths)
        counts = stats.by_kind()
        assert counts["Raw"] == 2
        assert counts["Entity"] == 2
        assert counts["Concept"] == 1
        assert counts["Claim"] == 0
        # Two registrations = two log entries; no more, no less.
        assert counts["LogEntry"] == 2

    def test_recent_log_bounded(
        self, initialized_paths: BrainPaths,
    ) -> None:
        # Seed 7 fake log entries then check the recent-5 tail.
        entries = []
        for i in range(7):
            entries.append(
                f"## 2026-07-{i+10:02d}T10-00-00-000000"
                f"(op: note; when: 2026-07-{i+10:02d}) [LAST]"
            )
        apply_declaration(
            initialized_paths,
            "# Log\n" + "\n".join(entries) + "\n",
        )
        stats = gather_stats(initialized_paths, recent_n=5)
        assert len(stats.recent_log) == 5
        # The tail should be the LAST 5 (highest-dated) entries.
        assert stats.recent_log[-1].startswith("2026-07-16")
        assert stats.recent_log[0].startswith("2026-07-12")
