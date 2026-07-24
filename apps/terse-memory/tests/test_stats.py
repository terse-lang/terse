"""``terse-memory stats`` smoke tests over a seeded store."""

from __future__ import annotations

from terse_memory.config import MemoryPaths
from terse_memory.init import ensure_memory
from terse_memory.stats import gather_stats, render_stats


def _seed(tmp_path):
    p = MemoryPaths(store=tmp_path / "memory.terse")
    ensure_memory(p)
    return p


def test_fresh_seed_counts_are_reasonable(tmp_path):
    paths = _seed(tmp_path)
    stats = gather_stats(paths)
    assert stats.store_bytes > 0
    # Seeded Do/Don't objects from the scaffold.
    assert stats.hot_buttons_do >= 1
    assert stats.hot_buttons_dont >= 4
    assert stats.profile_preferences == 0
    assert stats.profile_facts == 0
    assert stats.profile_people == 0
    assert stats.projects == 0
    assert stats.sessions_buckets == 0
    # Six seeded kinds per SPEC §3.
    for kind in (
        "Preference", "Fact", "Person", "Decision", "Pattern",
        "OpenQuestion",
    ):
        assert kind in stats.schema_kinds


def test_stats_counts_grow_with_writes(tmp_path):
    paths = _seed(tmp_path)
    with paths.store.open("a", encoding="utf-8") as f:
        f.write(
            "\n# Profile.Preferences\n"
            "## likes tabs(as_of: 2026-07-19)\n"
            "\n# Profile.Facts\n"
            "## has cat(as_of: 2026-07-19)\n"
            "## has dog(as_of: 2026-07-19)\n"
            "\n# Projects\n## acme\n"
            "\n# Sessions\n"
            "## 2026-07-19\n"
            "## 2026-07-20\n"
        )
    stats = gather_stats(paths)
    assert stats.profile_preferences == 1
    assert stats.profile_facts == 2
    assert stats.projects == 1
    assert stats.sessions_buckets == 2
    assert stats.sessions_first == "2026-07-19"
    assert stats.sessions_last == "2026-07-20"


def test_render_stats_shape(tmp_path):
    paths = _seed(tmp_path)
    text = render_stats(gather_stats(paths))
    assert "memory stats" in text
    assert "store size" in text
    assert "hot buttons" in text
    assert "schema kinds" in text


def test_stats_cli_smoke(tmp_path, capsys):
    from terse_memory.cli import main
    paths = _seed(tmp_path)
    rc = main(["stats", "--store", str(paths.store)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "memory stats" in out


def test_stats_missing_store_exits_two(tmp_path):
    from terse_memory.cli import main
    rc = main(["stats", "--store", str(tmp_path / "nope.terse")])
    assert rc == 2
