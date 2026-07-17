"""Tests for the v2.5 Python API Phase C — the dogfood proof.

Enforces the SPEC_2_5_DELTA §D6.C acceptance criteria:

- ``_inplace.py``, ``cli.py``, and ``_query_eval.py`` route through the
  public API only. No direct access to ``_attributes``, ``_parent``,
  ``_roots``, or private ``_clone_*`` helpers in those files.
- The single canonical deep-copy is ``StateNode.clone`` (backed by
  ``state._deep_clone``). Duplicated ``_clone_*`` families are gone.
- ``StateTree.get_root`` / ``has_root`` exist as the soft-lookup
  entrance callers used to reach via ``tree._roots.get(...)``.
- ``.parent`` reads work as the public equivalent of
  ``getattr(node, "_parent", None)``.
- ``StateNode.clone(max_depth=n)`` produces a depth-capped copy,
  replacing the ``_clone_with_max_depth`` family.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import terse_py as terse
from terse_py.state import Container, Object, StateTree


REPO = Path(__file__).parent.parent / "terse_py"
FILES_UNDER_BAN = ("_inplace.py", "cli.py", "_query_eval.py")

# Patterns banned in the three files per D6/C. The set is intentionally
# narrow — the ban applies only to private-slot access on runtime state
# objects. Private helper prefixes inside state.py itself are fair game;
# this test lives on the *callers* of state.py.
BAN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\._attributes\b", "direct _attributes access — use .attrs / .attributes"),
    (r"getattr\([^,]+,\s*['\"]_parent['\"]", "getattr(..., '_parent') — use .parent"),
    (r"\._parent\b", "direct _parent access — use .parent"),
    (r"tree\._roots\b", "tree._roots access — use tree.get_root / tree.roots / tree.add_root"),
    (r"\b_clone_container\s*\(", "duplicated _clone_container — use node.clone()"),
    (r"\b_clone_object\s*\(", "duplicated _clone_object — use node.clone()"),
    (r"\b_clone_with_max_depth\s*\(", "duplicated _clone_with_max_depth — use node.clone(max_depth=…)"),
)


class TestPrivateAccessBan:
    """The v2.5 D6/C lint rule: three files must be public-API-only.

    Each pattern is checked line-by-line so we can point at the exact
    site if a regression appears.
    """

    @pytest.mark.parametrize("filename", FILES_UNDER_BAN)
    def test_no_banned_patterns(self, filename: str) -> None:
        path = REPO / filename
        assert path.exists(), f"file missing: {path}"
        text = path.read_text(encoding="utf-8")

        violations: list[str] = []
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue  # comments are documentation, not code
            for pat, why in BAN_PATTERNS:
                if re.search(pat, line):
                    violations.append(
                        f"{filename}:{lineno}: {why}\n    -> {line.rstrip()}"
                    )

        assert not violations, (
            "SPEC_2_5_DELTA §D6.C: private-API access reintroduced in "
            f"{filename}:\n" + "\n".join(violations)
        )


class TestSingleCloneEntrance:
    """Only ``state._deep_clone`` (and its ``StateNode.clone`` public
    surface) may exist as a deep-copy walker. The ``api.py`` file may
    keep thin ``_clone_node`` shims that delegate to ``.clone()``."""

    def test_api_clone_shims_delegate(self):
        text = (REPO / "api.py").read_text(encoding="utf-8")
        # Any surviving _clone_* in api.py must be single-line
        # ``return src.clone(...)``-style delegators. If the review
        # spots re-inlined logic (attributes/children walk), fail.
        forbidden = (
            "_copy_attributes_from",  # attribute copy at that layer means re-implementation
            "for child in src.children",  # descendant walk means re-implementation
        )
        for token in forbidden:
            assert token not in text, (
                f"api.py reintroduced clone-walk primitive {token!r}. "
                "Route through StateNode.clone instead."
            )

    def test_inplace_has_no_local_walkers(self):
        text = (REPO / "_inplace.py").read_text(encoding="utf-8")
        # _inplace.py must not carry its own attribute/child walk for
        # cloning purposes.
        assert "_copy_attributes_from" not in text
        assert "for child in src.children" not in text


class TestPublicRootLookup:
    """StateTree.get_root / has_root — the no-raise soft lookups."""

    def test_get_root_returns_container(self):
        tree = terse.parse("# A\n# B\n")
        assert tree.get_root("A") is not None
        assert isinstance(tree.get_root("A"), Container)

    def test_get_root_returns_none_on_miss(self):
        tree = terse.parse("# A\n")
        assert tree.get_root("Nobody") is None

    def test_has_root_true_false(self):
        tree = terse.parse("# A\n")
        assert tree.has_root("A") is True
        assert tree.has_root("Nobody") is False


class TestDepthCappedClone:
    """StateNode.clone(max_depth=n) supersedes _clone_with_max_depth."""

    def test_max_depth_zero_is_shallow(self):
        tree = terse.parse("# A\n## B(x: 1)\n### C\n")
        cloned = tree.A.clone(max_depth=0)
        # Same identity + attributes but no children carried over.
        assert cloned.display_name == "A"
        assert not cloned.has_child("B")

    def test_max_depth_one_carries_one_level(self):
        tree = terse.parse("# A\n## B(x: 1)\n### C\n")
        cloned = tree.A.clone(max_depth=1)
        assert cloned.has_child("B")
        # But grandchild C is not present.
        assert not cloned.B.has_child("C")

    def test_max_depth_none_is_full(self):
        tree = terse.parse("# A\n## B\n### C\n")
        cloned = tree.A.clone(max_depth=None)
        assert cloned.B.has_child("C")

    def test_object_clone_ignores_max_depth(self):
        # Objects have no children — cap is moot.
        tree = terse.parse("# A\nobj(x: 1)\n")
        cloned_obj = tree.A.obj.clone(max_depth=0)
        assert cloned_obj.x == 1


class TestParentIsPublic:
    """.parent read replaces every ``getattr(n, "_parent", None)``."""

    def test_container_parent(self):
        tree = terse.parse("# A\n## B\n### C\n")
        assert tree.A.B.C.parent is tree.A.B
        assert tree.A.B.parent is tree.A
        assert tree.A.parent is None

    def test_object_parent(self):
        tree = terse.parse("# A\nobj\n")
        assert tree.A.obj.parent is tree.A
