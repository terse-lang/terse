"""``using-terse-memory`` skill file — packaged copy is authoritative;
the ``plugin/`` copy must stay identical byte-for-byte so a host
consuming the plugin bundle gets the same doctrine as one consuming
the Python package.
"""

from __future__ import annotations

from pathlib import Path


APP_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_SKILL = (
    APP_ROOT / "terse_memory" / "skills" / "using-terse-memory" / "SKILL.md"
)
PLUGIN_SKILL = (
    APP_ROOT / "plugin" / "skills" / "using-terse-memory" / "SKILL.md"
)


def test_both_skill_copies_exist():
    assert PACKAGE_SKILL.is_file(), PACKAGE_SKILL
    assert PLUGIN_SKILL.is_file(), PLUGIN_SKILL


def test_skill_copies_are_byte_identical():
    """Guard against skew across the package + plugin copies."""
    a = PACKAGE_SKILL.read_bytes()
    b = PLUGIN_SKILL.read_bytes()
    assert a == b, (
        "SKILL.md drift between "
        f"{PACKAGE_SKILL} and {PLUGIN_SKILL}. "
        "Re-sync (cp package -> plugin) after editing."
    )


def test_frontmatter_carries_orientation_trigger():
    """Grok round item 4: skill must also trigger at the start of
    substantive multi-turn work, not only on remember/forget/recall
    keywords.
    """
    text = PACKAGE_SKILL.read_text(encoding="utf-8")
    # Front-matter block sits between the first two `---` fences.
    parts = text.split("---", 2)
    assert len(parts) >= 3
    frontmatter = parts[1]
    low = frontmatter.lower()
    # Orientation trigger language.
    assert "orient" in low or "orientation" in low
    assert "multi-turn" in low or "substantive" in low
    # Existing keyword triggers still present.
    for keyword in ("remember", "forget", "recall"):
        assert keyword in low, (
            f"skill frontmatter lost trigger keyword: {keyword!r}"
        )
