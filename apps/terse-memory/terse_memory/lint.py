"""Deterministic lint checks over a memory store.

Four check families (v0.1):

* ``MEM-A dangling-ref`` — every ``@`` reference must resolve to a
  container, object, or attribute anywhere in the store.
* ``MEM-B schema-violation`` — kinds declared under ``# Schema.Kinds``
  carry a ``required:`` attribute list; any object routed under that
  kind (via container-name convention: ``Preferences → Preference``,
  ``Facts → Fact``, ``People → Person``, ``Decisions → Decision``,
  ``Patterns → Pattern``) missing a required attribute is flagged.
* ``MEM-F secret-leak`` — deterministic patterns for the most common
  credential shapes (AWS access keys, GitHub PATs, Slack tokens, XAI/
  OpenAI/Anthropic API keys, PEM private-key headers). Best-effort
  backstop behind the Hot-buttons rule.
* ``MEM-G hot-buttons-bloat`` — the always-loaded ``# Hot buttons``
  tier must stay one screen. Warn past 20 objects total across
  ``## Do`` and ``## Don't``.

Deferred to v0.2 (per SPEC §14): MEM-C stale, MEM-D consolidation-due,
MEM-E duplicate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

import terse_py
from terse_py.semantic import normalize_name

from .config import MemoryPaths


# ``@`` reference regex (mirrors terse-brain lint.py).
_REF_TEXT_RE = re.compile(r"@([^\s();\"#@\[\]]+(?:\.[^\s();\"#@\[\]]+)*)")


# Container-name → kind-name convention. Objects inside `Preferences`
# are Preferences; inside `Facts` are Facts; and so on. The Schema
# declares required attrs per Kind; this table wires the two together.
_CONTAINER_TO_KIND = {
    "Preferences": "Preference",
    "Facts": "Fact",
    "People": "Person",
    "Decisions": "Decision",
    "Patterns": "Pattern",
    "OpenQuestions": "OpenQuestion",
    "Open": "OpenQuestion",
}


# Best-effort deterministic secret patterns. Not exhaustive; the Hot
# Buttons rule is the primary defense — this is the backstop.
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws-access-key",
     re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws-secret-key",
     re.compile(r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])")),
    ("github-token",
     re.compile(r"\bghp_[A-Za-z0-9]{36,}\b")),
    ("github-oauth",
     re.compile(r"\bgho_[A-Za-z0-9]{36,}\b")),
    ("slack-token",
     re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("anthropic-key",
     re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{20,}\b")),
    ("openai-key",
     re.compile(r"\bsk-[A-Za-z0-9]{40,}\b")),
    ("xai-key",
     re.compile(r"\bxai-[A-Za-z0-9]{20,}\b")),
    ("pem-private-key",
     re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----")),
    ("google-api-key",
     re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
)

# The aws-secret-key pattern is intentionally last-resort — a plain
# 40-char base64 string is common in real state (hashes, IDs, etc.),
# so we only run it if the string is otherwise "AWS-shaped": preceded
# by "aws" or "secret" within 40 chars. Encoded here rather than in the
# pattern list to keep the pattern table diffable.
_AWS_SECRET_CONTEXT_RE = re.compile(
    r"aws|secret|s3|iam", re.IGNORECASE,
)


HOT_BUTTONS_MAX = 20


@dataclass(frozen=True)
class Finding:
    """One lint finding."""

    code: str
    kind: str
    path: str
    message: str
    detail: str = ""


@dataclass
class LintReport:
    """Bundle of findings + convenience predicates."""

    findings: list[Finding] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.findings

    def by_code(self, code: str) -> list[Finding]:
        return [f for f in self.findings if f.code == code]

    def extend(self, more: Iterable[Finding]) -> None:
        self.findings.extend(more)


def lint(paths: MemoryPaths) -> LintReport:
    """Run every check family against the memory and return a report."""
    report = LintReport()
    text = paths.store.read_text(encoding="utf-8")
    tree = terse_py.parse(text)

    report.extend(_check_dangling(tree))
    report.extend(_check_schema_conformance(tree))
    report.extend(_check_secret_leak(tree, text))
    report.extend(_check_hot_buttons_bloat(tree))
    return report


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _node_path(node) -> str:
    parts: list[str] = []
    current = node
    while current is not None:
        parts.append(current.display_name)
        current = current.parent
    return ".".join(reversed(parts))


def _canonical_ref(ref: str) -> str:
    return ".".join(normalize_name(p) for p in ref.split(".") if p)


def _normalize_ref(ref: str) -> str:
    return ref.lstrip("@").strip()


def _collect_ref_paths(tree: terse_py.StateTree) -> list[tuple[str, str]]:
    """Return ``(ref_target, host_path)`` for every @-reference.

    ``# Schema`` is skipped: it is documentation *about* references
    (``@<path>`` in ``shape:`` / ``meaning:``), not a place that uses
    them.
    """
    refs: list[tuple[str, str]] = []
    for node in tree.walk():
        host = _node_path(node)
        if host == "Schema" or host.startswith("Schema."):
            continue
        for attr in node.attributes:
            if attr.is_marker and attr.display_name.startswith("@"):
                refs.append((_normalize_ref(attr.display_name), host))
            elif attr.is_variable and isinstance(attr.value, str):
                for m in _REF_TEXT_RE.finditer(attr.value):
                    refs.append((m.group(1), host))
        if (
            isinstance(node, terse_py.Object)
            and node.display_name.startswith("@")
        ):
            refs.append((_normalize_ref(node.display_name), host))
        if isinstance(node, terse_py.Container) and node.text:
            for m in _REF_TEXT_RE.finditer(node.text):
                refs.append((m.group(1), host))
    return refs


def _resolve_ref(tree: terse_py.StateTree, ref: str) -> bool:
    parts = [p for p in ref.split(".") if p]
    if not parts:
        return False
    root = tree.get_root(parts[0])
    if root is None:
        return False
    current = root
    for segment in parts[1:]:
        child = None
        if isinstance(current, terse_py.Container):
            child = current.get_child(segment)
            if child is None:
                target = normalize_name(segment)
                for candidate in current.children:
                    if candidate.normalized_name == target:
                        child = candidate
                        break
        if child is None:
            attr = current.attrs.get(segment)
            return attr is not None
        current = child
    return True


# ---------------------------------------------------------------------------
# MEM-A dangling-ref
# ---------------------------------------------------------------------------

def _check_dangling(tree: terse_py.StateTree) -> list[Finding]:
    out: list[Finding] = []
    for ref, host in _collect_ref_paths(tree):
        if _resolve_ref(tree, ref):
            continue
        out.append(Finding(
            code="MEM-A",
            kind="dangling-ref",
            path=f"@{host}",
            message=f"reference @{ref} does not resolve",
        ))
    return out


# ---------------------------------------------------------------------------
# MEM-B schema-violation
# ---------------------------------------------------------------------------

def _schema_required(tree: terse_py.StateTree, kind: str) -> list[str] | None:
    schema = tree.get_root("Schema")
    if schema is None:
        return None
    kinds = schema.get_child("Kinds")
    if kinds is None:
        return None
    kind_node = kinds.get_child(kind)
    if kind_node is None:
        return None
    attr = kind_node.attrs.get("required")
    if attr is None or not isinstance(attr.value, str):
        return None
    return [
        piece.strip().replace(" ", "_").replace("-", "_")
        for piece in attr.value.split(",")
        if piece.strip()
    ]


def _walk_kind_bearing_containers(tree: terse_py.StateTree):
    """Yield ``(container, kind)`` for every container whose name
    signals a kind (``Facts`` → ``Fact``, etc.), anywhere in the store.

    A ``## Facts`` sub-container under ``# Profile`` OR under
    ``# Projects.some-slug`` both host Fact objects; walking the tree
    catches every such site without hard-coding routes.
    """
    for node in tree.walk():
        if not isinstance(node, terse_py.Container):
            continue
        name = node.display_name
        kind = _CONTAINER_TO_KIND.get(name)
        if kind is not None:
            yield node, kind


def _check_schema_conformance(tree: terse_py.StateTree) -> list[Finding]:
    out: list[Finding] = []
    for container, kind in _walk_kind_bearing_containers(tree):
        required = _schema_required(tree, kind)
        if not required:
            continue
        for child in container.children:
            attr_handles = {a.normalized_name for a in child.attributes}
            missing = [r for r in required if r not in attr_handles]
            if missing:
                path = _node_path(child)
                out.append(Finding(
                    code="MEM-B",
                    kind="schema-violation",
                    path=f"@{path}",
                    message=(
                        f"{kind} {child.display_name!r} missing required "
                        f"attribute(s): {', '.join(missing)}"
                    ),
                ))
    return out


# ---------------------------------------------------------------------------
# MEM-F secret-leak
# ---------------------------------------------------------------------------

def _check_secret_leak(
    tree: terse_py.StateTree, text: str,
) -> list[Finding]:
    """Scan the raw store text with each deterministic pattern.

    Scanning the raw text (rather than walking the tree) catches
    tokens buried in TEXT bodies, attribute values, and anywhere else
    a secret could land. The tradeoff is that findings can only point
    at a line offset, not a semantic path — good enough for a
    backstop.
    """
    out: list[Finding] = []
    lines = text.splitlines()
    for name, pattern in _SECRET_PATTERNS:
        for m in pattern.finditer(text):
            # aws-secret-key gate: only flag if AWS/secret context is
            # nearby (within 60 chars either side). Base64-shaped
            # strings show up in real state.
            if name == "aws-secret-key":
                start, end = m.start(), m.end()
                window = text[max(0, start - 60):min(len(text), end + 60)]
                if not _AWS_SECRET_CONTEXT_RE.search(window):
                    continue
            offset = m.start()
            lineno = text.count("\n", 0, offset) + 1
            preview = m.group(0)
            # Truncate the preview so the message itself isn't the
            # leak.
            preview_show = preview[:8] + "..." + preview[-4:] if len(preview) > 16 else preview
            out.append(Finding(
                code="MEM-F",
                kind="secret-leak",
                path=f"line:{lineno}",
                message=(
                    f"possible {name} in store (line {lineno})"
                ),
                detail=preview_show,
            ))
    return out


# ---------------------------------------------------------------------------
# MEM-G hot-buttons-bloat
# ---------------------------------------------------------------------------

def _check_hot_buttons_bloat(
    tree: terse_py.StateTree,
) -> list[Finding]:
    hot = tree.get_root("Hot buttons")
    if hot is None:
        return []
    total = 0
    for sub in hot.children:
        if isinstance(sub, terse_py.Container):
            total += sum(
                1 for c in sub.children if isinstance(c, terse_py.Object)
            )
    if total <= HOT_BUTTONS_MAX:
        return []
    return [Finding(
        code="MEM-G",
        kind="hot-buttons-bloat",
        path="@Hot buttons",
        message=(
            f"Hot buttons has {total} objects; the always-loaded tier "
            f"must stay one screen (soft cap: {HOT_BUTTONS_MAX}). "
            "Trim, consolidate, or promote to # Policy."
        ),
    )]
