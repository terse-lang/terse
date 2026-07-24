"""Scaffold conformance: the packaged ``data/scaffold.terse`` must
parse via ``terse_py``, expose exactly the seven SPEC §3 roots in the
right order, and carry the authored ``# Protocol`` TEXT.
"""

from __future__ import annotations

import terse_py

from terse_memory.seed import scaffold_text, seed_document


EXPECTED_ROOTS = [
    "Hot buttons",
    "Policy",
    "Protocol",
    "Schema",
    "Profile",
    "Projects",
    "Sessions",
]


def test_scaffold_parses():
    tree = terse_py.parse(scaffold_text())
    assert tree is not None


def test_seven_roots_in_order():
    tree = terse_py.parse(scaffold_text())
    names = [r.display_name for r in tree.roots]
    assert names == EXPECTED_ROOTS


def test_hot_buttons_is_first():
    """SPEC §3: `# Hot buttons` is the always-loaded first container.
    Ordering is state — this test guards against a well-meaning
    contributor sorting the seed alphabetically.
    """
    tree = terse_py.parse(scaffold_text())
    assert tree.roots[0].display_name == "Hot buttons"


def test_protocol_carries_text():
    tree = terse_py.parse(scaffold_text())
    protocol = tree.get_root("Protocol")
    assert protocol is not None
    assert protocol.text is not None
    body = protocol.text
    assert "TERSE durable memory" in body
    assert "RUN THIS FIRST" in body
    assert "CAPTURE" in body
    assert "FORGET" in body
    assert "fire-and-forget" in body


def test_policy_defaults_are_seeded():
    tree = terse_py.parse(scaffold_text())
    policy = tree.get_root("Policy")
    assert policy is not None
    # SPEC §3 defaults: capture: milestones, orient: session_start,
    # readback: quiet.
    assert policy.attrs.get("capture").value == "milestones"
    assert policy.attrs.get("readback").value == "quiet"
    # session_start / session-start both handle to session_start.
    orient = policy.attrs.get("orient").value
    assert orient in ("session_start", "session-start")


def test_schema_declares_the_six_seed_kinds():
    tree = terse_py.parse(scaffold_text())
    schema = tree.get_root("Schema")
    kinds = schema.get_child("Kinds")
    names = [c.display_name for c in kinds.children]
    for expected in (
        "Preference", "Fact", "Person", "Decision", "Pattern",
        "OpenQuestion",
    ):
        assert expected in names, (
            f"Schema missing kind {expected!r}: got {names}"
        )


def test_profile_has_three_seeded_containers():
    tree = terse_py.parse(scaffold_text())
    profile = tree.get_root("Profile")
    assert profile is not None
    child_names = [c.display_name for c in profile.children]
    for expected in ("Preferences", "Facts", "People"):
        assert expected in child_names


def test_hot_buttons_starts_with_defaults():
    """SPEC §3: seeded `## Don't` includes the four never-store
    defaults. Guard the shape (not exact spelling) so future edits
    don't silently drop them.
    """
    tree = terse_py.parse(scaffold_text())
    hot = tree.get_root("Hot buttons")
    donts = hot.get_child("Don't")
    assert donts is not None
    donts_text = "\n".join(o.display_name for o in donts.children)
    lower = donts_text.lower()
    for keyword in ("secret", "transcript", "code", "auto-capture"):
        assert keyword in lower, (
            f"Hot buttons Don't missing seeded rule for {keyword!r}"
        )


def test_seed_document_alias_matches_scaffold_text():
    assert seed_document() == scaffold_text()


def test_protocol_carries_version_attr():
    """SPEC §14 open questions closed: # Protocol must be versioned so
    future `terse-memory upgrade` can gate refresh on it.
    """
    tree = terse_py.parse(scaffold_text())
    proto = tree.get_root("Protocol")
    v = proto.attrs.get("v")
    assert v is not None, "# Protocol missing v: attr"
    # A version string; format follows Policy/Schema convention.
    assert isinstance(v.value, str) and v.value.count(".") >= 1


def test_protocol_examples_section_present():
    """Three worked-example declarations per Grok round item 1 -
    imitation targets the model can pattern-match against.
    """
    tree = terse_py.parse(scaffold_text())
    body = tree.get_root("Protocol").text or ""
    assert "EXAMPLES" in body
    # Each example uses the terse_command shape.
    assert body.count('terse_command(namespace: "memory"') >= 3
    # The three routing sites named by the task.
    assert "Profile.Preferences" in body
    assert "Projects.acme.Decisions" in body or "Projects.<slug>.Decisions" in body
    assert "Sessions." in body
    # The three attr shapes.
    assert "as_of" in body
    assert "status: accepted" in body
    assert "session:" in body


def test_protocol_do_not_capture_list():
    """Explicit negatives under milestones (Grok item 2)."""
    tree = terse_py.parse(scaffold_text())
    body = tree.get_root("Protocol").text or ""
    for phrase in (
        "speculative ideas",
        "intermediate debugging",
        "opinions mid-discussion",
        "routine reads",
        "discarded experiments",
        "merely quoting",
    ):
        assert phrase in body, (
            f"# Protocol milestones list missing negative: {phrase!r}"
        )


def test_protocol_multi_writer_discipline_line():
    """Grok item 3: minimal-diff writes for cross-host safety."""
    tree = terse_py.parse(scaffold_text())
    body = tree.get_root("Protocol").text or ""
    assert "Declare only what changed" in body
    assert "minimal diff" in body
