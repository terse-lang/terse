"""Deterministic lint checks over a brain store.

Six check families, one code each:

* ``BRAIN-A dangling-ref`` — delegate to ``terse_py.validate`` and
  surface every warning it emits about missing ``@`` targets. The
  parser is the source of truth for dangling; we just re-frame the
  finding.
* ``BRAIN-B orphan-node`` — a Wiki node that no attribute or object line
  anywhere in the tree references. Bookkeeping the agent forgot to
  update, or a stale idea that never got wired up. Suppressed for
  ``Wiki.Synthesis`` — a synthesis with no inbound refs is normal,
  because it exists to be *read*, not linked back.
* ``BRAIN-C raw-drift`` — a ``# Raw.<x>`` entry whose recorded
  ``sha256`` no longer matches the on-disk file, or whose origin path
  is missing entirely.
* ``BRAIN-D log-integrity`` — a ``# Log`` entry out of chronological
  order, or missing ``when``/``op``. TERSE order is state — a shuffled
  log is a broken invariant, not a stylistic choice.
* ``BRAIN-E schema-violation`` — a Wiki node whose kind is declared in
  ``# Schema.Kinds`` but which is missing one of the required
  attributes. The check is data-driven — new kinds show up as new lint
  rules automatically.
* ``BRAIN-F unsourced-claim`` — a ``Wiki.Claims`` child with no
  ``source:`` identifier, or whose ``source:`` value doesn't point at a
  ``# Raw`` node. Claims without provenance are the fastest way to
  poison a brain; this makes them impossible to hide.

Lint returns findings; it never fixes. The agent workflow (see the
``using-terse-brain`` skill) is: ingest the report, apply fix
declarations, re-run lint.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

import terse_py
from terse_py.semantic import normalize_name

from .config import BrainPaths
from .ingest import _HASH_CHUNK
from .store import read_text, read_tree


# ``@`` in a TERSE reference is followed by a path of segments separated
# by dots. Legal name characters exclude ``( ) ; " # @ . [ ]`` and the
# ``: `` bigram (spec §Naming) — the character class here matches
# everything except those terminators, dot excluded so the dot serves
# as the segment separator.
_REF_TEXT_RE = re.compile(r"@([^\s();\"#@\[\]]+(?:\.[^\s();\"#@\[\]]+)*)")


def _canonical_ref(ref: str) -> str:
    """Normalize a reference string to its handle form for equality.

    ``sample-notes`` and ``sample_notes`` and ``sample notes`` all point
    at the same node — the store's canonical handle maps both hyphen
    and space to underscore. Comparing normalized-per-segment is the
    only reliable equality.
    """
    return ".".join(normalize_name(p) for p in ref.split(".") if p)


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    """One lint finding.

    ``code`` is a short slug (``BRAIN-A``…``BRAIN-F``).
    ``path`` is the ``@Root.Sub.Node`` reference into the store — the
    exact string an agent would use in a fix declaration.
    ``message`` is a one-line summary.
    ``detail`` is optional extra context (recorded hash vs on-disk hash,
    predecessor timestamp, etc.).
    """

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
        """True iff no findings were recorded."""
        return not self.findings

    def by_code(self, code: str) -> list[Finding]:
        """All findings with the given ``BRAIN-*`` code."""
        return [f for f in self.findings if f.code == code]

    def extend(self, more: Iterable[Finding]) -> None:
        self.findings.extend(more)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def lint(paths: BrainPaths) -> LintReport:
    """Run every check family against the brain and return a report.

    Each family is independent — a failure in one doesn't hide findings
    from another. The store is parsed once and passed around; if the
    parser can't even build a tree, the caller gets a
    ``terse_py.TerseError`` (surfaced as CLI exit 2).
    """
    report = LintReport()
    text = read_text(paths)
    tree = terse_py.parse(text)

    report.extend(_check_dangling(tree))
    report.extend(_check_orphans(tree))
    report.extend(_check_raw_drift(tree))
    report.extend(_check_log_integrity(tree))
    report.extend(_check_schema_conformance(tree))
    report.extend(_check_unsourced_claims(tree))

    return report


# ---------------------------------------------------------------------------
# BRAIN-A dangling-ref
# ---------------------------------------------------------------------------
#
# Parse-time diagnostics don't fire TERSE043 by design (a declaration
# may reference state that arrives later). For a knowledge base *at
# rest* that principle inverts — every ``@`` we see should resolve — so
# we walk the tree ourselves and check each reference against the built
# state.

def _collect_ref_paths(tree: terse_py.StateTree) -> list[tuple[str, str]]:
    """Return (ref_target_string, host_path) for every @-reference.

    ``ref_target_string`` is the raw text after the leading ``@`` (e.g.
    ``Raw.notes`` or ``Wiki.Concepts.attention``). ``host_path`` is the
    dotted path of the node that carries the reference — used to
    populate the finding's ``path`` field so an agent can fix it in
    place.

    Attribute-position references, identifier-value references, and
    references embedded in container TEXT are all collected. A TERSE
    round-trip preserves prose bodies verbatim, so a plain regex on
    ``.text`` catches the ``"See @Wiki.Foo — ..."`` idiom that a
    Synthesis body uses to compound answers.

    The ``# Schema`` root is skipped entirely — it is *documentation
    about* references (``@<path>`` placeholders in ``shape:`` /
    ``meaning:``) and not a place that uses them.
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
        if isinstance(node, terse_py.Object) and node.display_name.startswith("@"):
            refs.append((_normalize_ref(node.display_name), host))
        # Container TEXT — commonly carries @-refs in a Synthesis body.
        if isinstance(node, terse_py.Container) and node.text:
            for m in _REF_TEXT_RE.finditer(node.text):
                refs.append((m.group(1), host))
    return refs


def _resolve_ref(tree: terse_py.StateTree, ref: str) -> bool:
    """True iff ``ref`` (a dotted path from root, no leading ``@``)
    resolves to a container, object, or identifier attribute.

    Segment lookup is normalized-handle-based; ``sample-notes`` matches
    a node whose display name is ``sample-notes`` (handle
    ``samplenotes``) or ``sample notes`` (handle ``sample_notes``, still
    canonicalized to ``samplenotes`` per spec §Naming).
    """
    parts = [p for p in ref.split(".") if p]
    if not parts:
        return False
    root = tree.get_root(parts[0])
    if root is None:
        return False
    current: terse_py.Container | terse_py.Object = root
    for segment in parts[1:]:
        child = None
        if isinstance(current, terse_py.Container):
            child = current.get_child(segment)
            if child is None:
                # Segment authored with the canonical handle form.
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


def _check_dangling(tree: terse_py.StateTree) -> list[Finding]:
    """Report every ``@`` reference whose target is absent."""
    out: list[Finding] = []
    for ref, host in _collect_ref_paths(tree):
        if _resolve_ref(tree, ref):
            continue
        out.append(Finding(
            code="BRAIN-A",
            kind="dangling-ref",
            path=f"@{host}",
            message=f"reference @{ref} does not resolve",
        ))
    return out


# ---------------------------------------------------------------------------
# BRAIN-B orphan-node
# ---------------------------------------------------------------------------

def _collect_references(tree: terse_py.StateTree) -> set[str]:
    """Gather every ``@Path.Sub`` reference seen anywhere in the tree.

    Returned strings are canonical-handle form (per-segment
    :func:`normalize_name`) so equality is trivial regardless of how the
    author spelled the target (``sample-notes`` vs ``sample notes`` vs
    ``sample_notes`` all map to ``samplenotes``).
    """
    return {_canonical_ref(ref) for ref, _ in _collect_ref_paths(tree)}


def _normalize_ref(ref: str) -> str:
    """Strip the leading ``@`` and any trailing whitespace from a ref."""
    return ref.lstrip("@").strip()


def _node_path(node: terse_py.Container | terse_py.Object) -> str:
    """Reconstruct the dotted path from the tree root to ``node``."""
    parts: list[str] = []
    current: terse_py.Container | terse_py.Object | None = node
    while current is not None:
        parts.append(current.display_name)
        current = current.parent
    return ".".join(reversed(parts))


WIKI_KINDS_FOR_ORPHAN = ("Concepts",)


def _check_orphans(tree: terse_py.StateTree) -> list[Finding]:
    """Report Wiki.Concepts children with no inbound ``@`` reference.

    Scope is deliberately narrow: only ``Concepts`` participate in the
    orphan check.

    * Entities are standalone (a person, place, tool). They exist
      whether or not anyone links to them.
    * Claims already carry a ``source: @Raw.*`` — their provenance IS
      their inbound path. BRAIN-F guards claims without a source.
    * Synthesis nodes exist to be READ, not linked to.

    Concepts are the connective tissue of the brain. A concept nobody
    links to is an idea nobody uses — the exact failure mode Karpathy
    flags as drift.
    """
    wiki = tree.get_root("Wiki")
    if wiki is None:
        return []

    refs = _collect_references(tree)
    # A reference to Wiki.Concepts.foo counts as inbound for
    # Wiki.Concepts.foo AND every ancestor container up the chain —
    # otherwise every leaf would seem orphaned unless linked directly.
    ref_prefixes: set[str] = set()
    for r in refs:
        parts = r.split(".")
        for i in range(1, len(parts) + 1):
            ref_prefixes.add(".".join(parts[:i]))

    out: list[Finding] = []
    for group_name in WIKI_KINDS_FOR_ORPHAN:
        group = wiki.get_child(group_name)
        if group is None:
            continue
        for child in group.children:
            path = _node_path(child)
            if _canonical_ref(path) in ref_prefixes:
                continue
            out.append(Finding(
                code="BRAIN-B",
                kind="orphan",
                path=f"@{path}",
                message=f"no inbound @-reference to {group_name}.{child.display_name}",
            ))
    return out


# ---------------------------------------------------------------------------
# BRAIN-C raw-drift
# ---------------------------------------------------------------------------

def _sha256_of(path: Path) -> str:
    """Hex sha256 of ``path`` bytes (streamed).

    Duplicates :func:`terse_brain.ingest.compute_sha256` to avoid an
    import cycle between ``ingest`` and ``lint``.
    """
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(_HASH_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_raw_drift(tree: terse_py.StateTree) -> list[Finding]:
    """Report Raw entries whose file is missing or whose hash changed."""
    raw = tree.get_root("Raw")
    if raw is None:
        return []
    out: list[Finding] = []
    for entry in raw.children:
        path = _node_path(entry)
        origin_attr = entry.attrs.get("origin")
        sha_attr = entry.attrs.get("sha256")
        if origin_attr is None or not isinstance(origin_attr.value, str):
            out.append(Finding(
                code="BRAIN-C",
                kind="raw-drift",
                path=f"@{path}",
                message=f"Raw entry {entry.display_name!r} missing origin",
            ))
            continue
        origin_path = Path(origin_attr.value)
        if not origin_path.exists():
            out.append(Finding(
                code="BRAIN-C",
                kind="raw-drift",
                path=f"@{path}",
                message=f"origin file missing: {origin_path.name}",
                detail=str(origin_path),
            ))
            continue
        if sha_attr is None or not isinstance(sha_attr.value, str):
            out.append(Finding(
                code="BRAIN-C",
                kind="raw-drift",
                path=f"@{path}",
                message=f"Raw entry {entry.display_name!r} missing sha256",
            ))
            continue
        try:
            fresh = _sha256_of(origin_path)
        except OSError as e:
            out.append(Finding(
                code="BRAIN-C",
                kind="raw-drift",
                path=f"@{path}",
                message=f"origin unreadable: {e.strerror or e}",
            ))
            continue
        if fresh != sha_attr.value:
            out.append(Finding(
                code="BRAIN-C",
                kind="raw-drift",
                path=f"@{path}",
                message=f"hash changed for {entry.display_name!r}",
                detail=f"recorded {sha_attr.value[:16]}… on-disk {fresh[:16]}…",
            ))
    return out


# ---------------------------------------------------------------------------
# BRAIN-D log-integrity
# ---------------------------------------------------------------------------

def _log_timestamp(node: terse_py.Container | terse_py.Object) -> str | None:
    """Extract the sortable timestamp from a log entry.

    The display name is our append-only ISO string
    (``YYYY-MM-DDTHH-MM-SS-ffffff``). If the name doesn't parse we
    fall back to the ``when:`` attribute — which pins the date at
    least.
    """
    name = node.display_name
    try:
        # Recover the ISO timestamp: reverse the ``:`` → ``-`` mapping.
        parts = name.split("T", 1)
        if len(parts) == 2 and len(parts[1]) >= 8:
            tail = parts[1]
            hh_mm_ss = tail[:8].replace("-", ":")
            rest = tail[8:]  # may be empty or ``-ffffff``
            if rest.startswith("-"):
                rest = "." + rest[1:]
            recovered = f"{parts[0]}T{hh_mm_ss}{rest}"
            datetime.fromisoformat(recovered)
            return recovered
    except ValueError:
        pass
    when = node.attrs.get("when")
    if when is not None and isinstance(when.value, (date, datetime)):
        return when.value.isoformat()
    return None


def _check_log_integrity(tree: terse_py.StateTree) -> list[Finding]:
    """Report Log entries out of order or missing required attributes."""
    log = tree.get_root("Log")
    if log is None:
        return []
    out: list[Finding] = []
    previous: str | None = None
    previous_name: str | None = None
    for entry in log.children:
        path = _node_path(entry)
        op_attr = entry.attrs.get("op")
        when_attr = entry.attrs.get("when")
        if op_attr is None:
            out.append(Finding(
                code="BRAIN-D",
                kind="log-integrity",
                path=f"@{path}",
                message=f"log entry {entry.display_name!r} missing op",
            ))
        if when_attr is None:
            out.append(Finding(
                code="BRAIN-D",
                kind="log-integrity",
                path=f"@{path}",
                message=f"log entry {entry.display_name!r} missing when",
            ))
        ts = _log_timestamp(entry)
        if ts is None:
            out.append(Finding(
                code="BRAIN-D",
                kind="log-integrity",
                path=f"@{path}",
                message=f"log entry {entry.display_name!r} has no sortable timestamp",
            ))
        elif previous is not None and ts < previous:
            out.append(Finding(
                code="BRAIN-D",
                kind="log-integrity",
                path=f"@{path}",
                message=(
                    f"log entry {entry.display_name!r} predates "
                    f"predecessor {previous_name!r}"
                ),
                detail=f"this: {ts}  previous: {previous}",
            ))
        if ts is not None:
            previous = ts
            previous_name = entry.display_name
    return out


# ---------------------------------------------------------------------------
# BRAIN-E schema-violation
# ---------------------------------------------------------------------------

# Container name → matching Schema Kind. The lint check is data-driven
# for the *required* attribute list (pulled from the Schema container)
# but the group→kind wiring itself is a small fixed table.
WIKI_GROUP_TO_KIND = {
    "Entities": "Entity",
    "Concepts": "Concept",
    "Claims": "Claim",
    "Synthesis": "Synthesis",
}


def _schema_required(tree: terse_py.StateTree, kind: str) -> list[str] | None:
    """Return the list of required attribute handles for a Schema Kind.

    Reads ``# Schema.Kinds.<Kind>.required``; the value is a comma-
    separated string per the seed convention. Returns None when the
    kind or its `required` attribute is missing (nothing to enforce).
    """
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
        piece.strip().replace(" ", "_")
        for piece in attr.value.split(",")
        if piece.strip()
    ]


def _check_schema_conformance(tree: terse_py.StateTree) -> list[Finding]:
    """Report Wiki nodes missing a required attribute for their kind."""
    wiki = tree.get_root("Wiki")
    if wiki is None:
        return []
    out: list[Finding] = []
    for group_name, kind in WIKI_GROUP_TO_KIND.items():
        group = wiki.get_child(group_name)
        if group is None:
            continue
        required = _schema_required(tree, kind)
        if not required:
            continue
        for child in group.children:
            attr_handles = {a.normalized_name for a in child.attributes}
            missing = [r for r in required if r not in attr_handles]
            if missing:
                path = _node_path(child)
                out.append(Finding(
                    code="BRAIN-E",
                    kind="schema-violation",
                    path=f"@{path}",
                    message=(
                        f"{kind} {child.display_name!r} missing required "
                        f"attribute(s): {', '.join(missing)}"
                    ),
                ))
    return out


# ---------------------------------------------------------------------------
# BRAIN-F unsourced-claim
# ---------------------------------------------------------------------------

def _check_unsourced_claims(tree: terse_py.StateTree) -> list[Finding]:
    """Report Wiki.Claims children lacking a valid source reference."""
    wiki = tree.get_root("Wiki")
    if wiki is None:
        return []
    claims = wiki.get_child("Claims")
    if claims is None:
        return []
    raw = tree.get_root("Raw")
    raw_handles = {c.normalized_name for c in raw.children} if raw else set()
    out: list[Finding] = []
    for claim in claims.children:
        path = _node_path(claim)
        source_attr = claim.attrs.get("source")
        if source_attr is None:
            out.append(Finding(
                code="BRAIN-F",
                kind="unsourced-claim",
                path=f"@{path}",
                message=f"claim {claim.display_name!r} has no source",
            ))
            continue
        source = source_attr.value if isinstance(source_attr.value, str) else ""
        if not source.startswith("@Raw."):
            out.append(Finding(
                code="BRAIN-F",
                kind="unsourced-claim",
                path=f"@{path}",
                message=(
                    f"claim {claim.display_name!r} source is not a "
                    f"@Raw reference"
                ),
                detail=source,
            ))
            continue
        target = source[len("@Raw."):]
        target_handle = normalize_name(target)
        if target_handle not in raw_handles:
            out.append(Finding(
                code="BRAIN-F",
                kind="unsourced-claim",
                path=f"@{path}",
                message=(
                    f"claim {claim.display_name!r} source points at unknown "
                    f"Raw entry"
                ),
                detail=source,
            ))
    return out
