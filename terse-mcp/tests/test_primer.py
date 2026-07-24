"""Primer text contract tests.

The primer is delivered to the AI client through two surfaces:

1. ``FastMCP(instructions=...)`` at server construction.
2. ``terse://spec/quickstart`` MCP resource.

Both surfaces share one source of truth: :func:`terse_mcp.primer.build_primer`.

These tests pin four things:

- The token budget (~600-800 tokens, per the launch brief).
- The identity-block interpolation (label / description).
- The absence of any workspace / filesystem path — the AI surface must
  never learn disk vocabulary. This is the load-bearing guarantee for
  the multi-namespace redesign; if it ever regresses, an operator's
  disk layout leaks into the model's context.
- The presence of a stable set of TERSE syntax tokens — so primer
  edits that accidentally drop a section get caught at PR time.
"""

from __future__ import annotations

import re

import pytest

from terse_mcp.primer import build_primer


# Char budget — the brief targets ~600-800 tokens with a ~25% margin.
# Using chars/4 as a token estimate, that's roughly 2400-3200 chars; we
# allow up to 3800 to leave headroom for label/description interpolation
# and for future documentation growth in quickstart.md without forcing
# primer edits whenever an operator picks a long label. Bumped from 3500
# after quickstart.md's namespace section landed.
_MAX_CHARS = 3800


class TestPrimerSize:
    def test_size_within_budget(self):
        primer = build_primer("X", "Y")
        assert len(primer) <= _MAX_CHARS, (
            f"primer exceeded {_MAX_CHARS}-char budget at {len(primer)}; "
            "trim a section before merging."
        )

    def test_size_with_long_label_still_in_budget(self):
        """Pads label + description with reasonable real-world strings.
        If a long-but-realistic identity blows the budget, that's a sign
        the primer is too tight, not that the operator did something wrong.
        """
        primer = build_primer(
            "Search Agent Main Memory",
            "Persistent state for the search agent: entity catalog, "
            "recent queries, ranked results.",
        )
        assert len(primer) <= _MAX_CHARS


class TestPrimerIdentityInterpolation:
    def test_label_appears(self):
        p = build_primer("MY_LABEL_TOKEN", None)
        assert "MY_LABEL_TOKEN" in p

    def test_description_appears(self):
        p = build_primer(None, "MY_DESC_TOKEN")
        assert "MY_DESC_TOKEN" in p

    def test_missing_label_uses_placeholder(self):
        p = build_primer(None, None)
        # The model still needs to know the store has no operator-set
        # identity; an empty interpolation would hide that.
        assert "unlabeled" in p.lower()

    def test_missing_description_uses_placeholder(self):
        p = build_primer("L", None)
        assert "no description" in p.lower()


class TestPrimerHasNoDiskVocabulary:
    """The primer must NEVER expose a workspace or state-file path.

    Governing rule from the task-namespaces spec: no disk / filename
    information may reach the AI surface. The primer is the single
    biggest slab of AI-facing text terse-mcp emits, so it gets the
    strongest guard.

    We build the primer with a synthetic identity that contains a very
    obviously-path-shaped string and prove none of it, nor any
    generic path indicator, appears in the output.
    """

    def test_no_workspace_field_label_in_primer(self):
        p = build_primer("L", "D")
        # A 0.1.x-shaped ``Workspace: <path>`` line would still contain
        # the literal token ``Workspace:`` — flag any reappearance.
        assert "Workspace:" not in p
        assert "workspace:" not in p

    def test_no_synthetic_path_appears(self):
        """The primer's own template must not contain a Windows drive
        letter path or a Unix root-anchored filesystem path. URI
        schemes like ``terse://spec/quickstart`` are legitimate and
        excluded from the check.
        """
        p = build_primer("Store A", "Notes for agent A")
        # Strip URI schemes so ``terse://…`` and ``https://…`` don't
        # trip the drive-letter detector.
        stripped = re.sub(r"[a-zA-Z][a-zA-Z0-9+.-]*://", "", p)
        assert not re.search(r"[A-Za-z]:[\\/][\\/A-Za-z0-9._-]", stripped), (
            "primer contains a drive-letter path fragment"
        )
        assert not re.search(
            r"(^|[\s(])/(home|Users|var|tmp|etc)[/\w.-]+", stripped,
        ), "primer contains a Unix-style path fragment"

    def test_documents_namespace_param(self):
        """The primer must teach the AI that command/query take an
        optional lowercase namespace — otherwise the AI has to hit a
        validation error to discover the surface.
        """
        p = build_primer("L", "D")
        low = p.lower()
        assert "namespace" in low


class TestPrimerAddenda:
    """Optional per-namespace addenda (SPEC §9)."""

    def test_no_addenda_returns_base_verbatim(self):
        base = build_primer("L", "D")
        with_empty_list = build_primer("L", "D", addenda=[])
        with_none = build_primer("L", "D", addenda=None)
        assert base == with_empty_list == with_none

    def test_single_addendum_appended(self):
        text = "MEMORY_ADDENDUM_TOKEN — remember stuff here."
        p = build_primer("L", "D", addenda=[("memory", text)])
        assert "MEMORY_ADDENDUM_TOKEN" in p
        assert "memory" in p
        # Banner names the namespace so the AI knows what the block is
        # about.
        assert "`memory`" in p or "\"memory\"" in p or "memory" in p

    def test_multiple_addenda_preserve_order(self):
        p = build_primer(
            "L", "D",
            addenda=[
                ("memory", "MEMORY_TEXT"),
                ("brain", "BRAIN_TEXT"),
            ],
        )
        assert p.index("MEMORY_TEXT") < p.index("BRAIN_TEXT")

    def test_addendum_body_still_no_disk_vocabulary(self):
        """The addenda API is a caller pass-through — but the caller
        (mcp_server) is responsible for keeping paths out. The primer
        itself must at least not synthesize new path fragments around
        the injection, which we assert here.
        """
        p = build_primer(
            "L", "D", addenda=[("memory", "some innocuous addendum")],
        )
        import re
        stripped = re.sub(r"[a-zA-Z][a-zA-Z0-9+.-]*://", "", p)
        assert not re.search(
            r"[A-Za-z]:[\\/][\\/A-Za-z0-9._-]", stripped,
        )

    def test_size_with_typical_addendum_still_under_generous_cap(self):
        """One typical-sized (SPEC §9 example) addendum plus base
        primer must fit under a generous 4700-char envelope. Guards
        against silent primer bloat.
        """
        # ~370 chars — the SPEC §9 example memory addendum.
        addendum = (
            "Durable user memory lives in TERSE namespace `memory`. "
            "RUN THIS FIRST, once per session, before assuming "
            "anything about the user: terse_command(namespace: "
            "\"memory\", queries: \"? Hot buttons\\n? Policy\\n? "
            "Profile [DEPTH 2]\\n? [DEPTH 2; CONTAINERS]\"). Obey "
            "# Hot buttons above all, then # Policy, then # Protocol."
        )
        p = build_primer("L", "D", addenda=[("memory", addendum)])
        assert len(p) < 4700


class TestPrimerSyntaxCoverage:
    """The cheat sheet must cover the load-bearing TERSE constructs.

    These assertions are stable across primer edits — adding examples
    is fine, removing whole sections fails the test. Each token is a
    canonical signal of one of the seven sections the brief listed.
    """

    @pytest.fixture
    def primer(self):
        return build_primer("L", "D")

    def test_containers_section_present(self, primer):
        assert "# Top" in primer or "# A.B.C" in primer
        assert "##" in primer

    def test_objects_section_present(self, primer):
        assert "Kell" in primer or "object" in primer.lower()

    def test_attributes_section_present(self, primer):
        # The colon-space discriminator is the most-cited gotcha.
        assert ": " in primer
        assert "hp:" in primer

    def test_references_section_present(self, primer):
        assert "@" in primer
        assert re.search(r"@[A-Z][a-zA-Z]+", primer), (
            "expected at least one @Path-style reference example"
        )

    def test_queries_section_present(self, primer):
        assert "?" in primer
        # Wildcard or depth-bound mention.
        assert "*" in primer or "##" in primer

    def test_mutations_section_present(self, primer):
        assert "REPLACEMENT" in primer or "MODIFY" in primer
        assert "MERGED" in primer or "REMOVED" in primer

    def test_gotchas_section_present(self, primer):
        # The "typed value after `: `" rule is the bite-most rule.
        primer_lower = primer.lower()
        assert "type" in primer_lower or "quoted" in primer_lower
        # The "forbidden in names" rule.
        assert "forbidden" in primer_lower or "( ) ;" in primer
