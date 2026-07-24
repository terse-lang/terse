"""Semantic analysis for TERSE v2.1.

Implements:
- Name normalization (display name -> machine-safe identifier)
- Type coercion (value parsing priority)
- Reference resolution
- Container path expansion
- Uniqueness validation
"""

from __future__ import annotations

import keyword
import re
import unicodedata
from datetime import date, datetime

from .ast_nodes import (
    BoolValue,
    ContainerNode,
    DateTimeValue,
    DocumentNode,
    FloatValue,
    IdentifierAttrNode,
    IntValue,
    ObjectNode,
    ReferenceNode,
    StringValue,
    TextContentNode,
    TextForm,
    TypedValue,
)
from .errors import Diagnostic, SourceSpan, TerseSemanticError


# ---------------------------------------------------------------------------
# Name Normalization (Handleization)
# ---------------------------------------------------------------------------
#
# Implements spec/syntax/01-token-catalog.md §8.2. The handle for any display
# name is fully determined by this textual algorithm; AI-generated host-language
# code can compute it without runtime introspection.

def normalize_name(display_name: str) -> str:
    """Map a TERSE display name to a deterministic, host-safe handle.

    Spec §8.2 algorithm:
      1. NFKC normalize the input.
      2. Replace '@' with '_at_'.
      3. Replace ' ' with '_'.
      4. Replace '-' (hyphen-minus) with '_'. Hyphens are display sugar;
         the handle preserves the word-break they mark instead of eliding
         it. So `Stop-sign` → `Stop_sign`, `high-quality item` →
         `high_quality_item`.
      5. Strip every remaining character not in (XID_Continue ∪ '_').
         Apostrophes and other non-XID punctuation are dropped here —
         they remain in the display form but are absent from the handle.
         So `O'Brien` → `OBrien`.
      6. If empty after strip: return '' (caller decides whether to raise).
      7. If first char is a decimal digit (Unicode Nd): prepend '_'. This is
         the step that absorbs leading-digit display names — §8.1 permits
         them in source, and step 7 turns them into valid handles.

    Returns the handle, or '' if no characters survive step 5. Use
    ``check_identifier`` to obtain a TERSE021 diagnostic for the empty case.
    """
    if not display_name:
        return ""
    result = unicodedata.normalize("NFKC", display_name)
    result = result.replace("@", "_at_")
    result = result.replace(" ", "_")
    result = result.replace("-", "_")
    # Per-char filter: '_' is always allowed; otherwise the char must be
    # accepted as identifier-continue by the host (Python uses XID_Start /
    # XID_Continue per UAX #31, matching the spec). Apostrophes and other
    # non-XID punctuation fall through this filter and are dropped.
    result = "".join(c for c in result if c == "_" or ("_" + c).isidentifier())
    if not result:
        return ""
    if result[0].isdigit():
        result = "_" + result
    return result


# ---------------------------------------------------------------------------
# Cross-language reserved words (TERSE020 source-of-truth)
# ---------------------------------------------------------------------------
#
# Union of reserved-word lists from the three host languages an AI is most
# likely to generate code for from a TERSE handle. A handle that exactly
# matches any entry here triggers a TERSE020 warning — accepted, but flagged.

# TypeScript / ECMAScript reserved words and contextual keywords.
# Source: ECMA-262 §13.2.1 (reserved words) + §13.2.4 (contextual keywords),
# plus a handful of strict-mode reserved words.
_TS_RESERVED = frozenset({
    "break", "case", "catch", "class", "const", "continue", "debugger",
    "default", "delete", "do", "else", "enum", "export", "extends", "false",
    "finally", "for", "function", "if", "import", "in", "instanceof", "new",
    "null", "return", "super", "switch", "this", "throw", "true", "try",
    "typeof", "var", "void", "while", "with", "yield",
    "let", "static", "implements", "interface", "package", "private",
    "protected", "public", "await", "async",
})

# C# reserved words ("keywords"). Source: ECMA-334 §6.4.4 (lexical grammar
# keywords). Excludes contextual keywords, which are not reserved.
_CSHARP_RESERVED = frozenset({
    "abstract", "as", "base", "bool", "break", "byte", "case", "catch",
    "char", "checked", "class", "const", "continue", "decimal", "default",
    "delegate", "do", "double", "else", "enum", "event", "explicit", "extern",
    "false", "finally", "fixed", "float", "for", "foreach", "goto", "if",
    "implicit", "in", "int", "interface", "internal", "is", "lock", "long",
    "namespace", "new", "null", "object", "operator", "out", "override",
    "params", "private", "protected", "public", "readonly", "ref", "return",
    "sbyte", "sealed", "short", "sizeof", "stackalloc", "static", "string",
    "struct", "switch", "this", "throw", "true", "try", "typeof", "uint",
    "ulong", "unchecked", "unsafe", "ushort", "using", "virtual", "void",
    "volatile", "while",
})

# Python reserved words. Source: ``keyword.kwlist`` from the Python stdlib,
# which tracks the language version this implementation runs against.
CROSS_LANGUAGE_RESERVED: frozenset[str] = frozenset(keyword.kwlist) | _TS_RESERVED | _CSHARP_RESERVED


def check_identifier(name: str, span: SourceSpan) -> list[Diagnostic]:
    """Validate a TERSE display name as an identifier.

    Returns:
        TERSE021 (error) if ``normalize_name`` produces an empty string.
        TERSE020 (warning) if the normalized handle is in
        ``CROSS_LANGUAGE_RESERVED``.
        Otherwise an empty list.
    """
    diagnostics: list[Diagnostic] = []
    handle = normalize_name(name)
    if not handle:
        diagnostics.append(Diagnostic(
            code="TERSE021",
            severity="error",
            message=(
                f"Identifier '{name}' is empty after handleization "
                f"(no XID_Continue characters survived normalization)"
            ),
            span=span,
        ))
        return diagnostics
    if handle in CROSS_LANGUAGE_RESERVED:
        diagnostics.append(Diagnostic(
            code="TERSE020",
            severity="warning",
            message=(
                f"Identifier handle '{handle}' is a reserved word in "
                f"Python, TypeScript, or C# — host-language code generation "
                f"may need to escape or alias it"
            ),
            span=span,
        ))
    return diagnostics


# ---------------------------------------------------------------------------
# Type Coercion
# ---------------------------------------------------------------------------

def parse_value(text: str) -> TypedValue:
    """Parse a raw value string into a TypedValue.

    Priority: bool -> int -> float -> datetime -> string
    """
    text = text.strip()

    # Bool (case-sensitive)
    if text == 'true':
        return BoolValue(value=True)
    if text == 'false':
        return BoolValue(value=False)

    # Int (optional +/- prefix + digits)
    if _INT_RE.match(text):
        return IntValue(value=int(text))

    # Float (digits.digits with optional sign)
    if _FLOAT_RE.match(text):
        return FloatValue(value=float(text))

    # DateTime — accepts MM/DD/YYYY (loose) and ISO 8601 forms (strict).
    # v2.6 D6: `YYYY-MM-DD`, `YYYY-MM-DDTHH:MM`, `YYYY-MM-DDTHH:MM:SS`.
    parsed = parse_date_literal(text)
    if parsed is not None:
        return DateTimeValue(value=parsed, raw=text)

    # String (quoted)
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        return StringValue(value=_unescape(text[1:-1]))

    # Fallback: treat as string (semantic validator may flag this)
    return StringValue(value=text)


_INT_RE = re.compile(r'^[+-]?\d+$')
_FLOAT_RE = re.compile(r'^[+-]?\d+\.\d+$')
_DATETIME_RE = re.compile(r'^(\d{2})/(\d{2})/(\d{4})$')

# v2.6 D6: ISO 8601 date and datetime literals. Strict zero-padded
# per resolution #5 — `2026-7-8` does NOT match; only `2026-07-08`.
# Datetime requires `HH:MM` minimum; seconds optional. No timezone
# suffix (a trailing Z/offset demotes to string per D6).
_ISO_DATE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})$')
_ISO_DATETIME_RE = re.compile(
    r'^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$'
)


def looks_like_date_literal(text: str) -> bool:
    """Return True if ``text`` matches any accepted date literal shape
    (MM/DD/YYYY, ISO date, or ISO datetime). Cheap pattern check only —
    does not validate calendar fields.
    """
    return bool(
        _DATETIME_RE.match(text)
        or _ISO_DATE_RE.match(text)
        or _ISO_DATETIME_RE.match(text)
    )


def parse_date_literal(text: str) -> date | datetime | None:
    """Parse a date literal in any accepted shape.

    Accepted (v2.6 D6):
      - ``MM/DD/YYYY`` → ``date`` (existing loose form)
      - ``YYYY-MM-DD`` → ``date`` (ISO, strict zero-pad)
      - ``YYYY-MM-DDTHH:MM`` → ``datetime`` (ISO, no TZ)
      - ``YYYY-MM-DDTHH:MM:SS`` → ``datetime`` (ISO with seconds)

    Returns ``None`` if the shape does not match or the calendar
    fields are invalid. This is the single choke-point for date lexing;
    parser, semantic converter, and WHEN parser all funnel through it.
    """
    m = _DATETIME_RE.match(text)
    if m:
        month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(year, month, day)
        except ValueError:
            return None
    m = _ISO_DATE_RE.match(text)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(year, month, day)
        except ValueError:
            return None
    m = _ISO_DATETIME_RE.match(text)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hour, minute = int(m.group(4)), int(m.group(5))
        second = int(m.group(6)) if m.group(6) else 0
        try:
            return datetime(year, month, day, hour, minute, second)
        except ValueError:
            return None
    return None


def format_date_iso(value: date | datetime) -> str:
    """Emit the ISO 8601 canonical form for a date/datetime value.

    Used when the renderer needs to emit a value for which the authored
    form is unavailable or has been mutated (v2.6 D6 resolution #6).
    Datetimes always include seconds for round-trip determinism.
    """
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    return value.strftime("%Y-%m-%d")


def _unescape(s: str) -> str:
    """Process escape sequences."""
    result: list[str] = []
    i = 0
    while i < len(s):
        if s[i] == '\\' and i + 1 < len(s):
            nxt = s[i + 1]
            if nxt == '"':
                result.append('"')
                i += 2
            elif nxt == '\\':
                result.append('\\')
                i += 2
            elif nxt == 'n':
                result.append('\n')
                i += 2
            else:
                result.append(s[i])
                i += 1
        else:
            result.append(s[i])
            i += 1
    return ''.join(result)


# ---------------------------------------------------------------------------
# Reference Resolution
# ---------------------------------------------------------------------------

def resolve_reference(ref: ReferenceNode, doc: DocumentNode) -> ContainerNode | ObjectNode | IdentifierAttrNode | None:
    """Resolve a reference path against the document tree.

    Phase 1: Try exact match from root.
    Phase 2: Try partial match (search for first segment as container name).
    """
    segments = ref.normalized_segments
    if not segments:
        return None

    # Phase 1: walk from root
    node = _walk_path(doc.children, segments)
    if node is not None:
        return node

    # Phase 2: search for first segment
    all_containers = _collect_all_containers(doc)
    for container in all_containers:
        if container.normalized_name == segments[0]:
            if len(segments) == 1:
                return container
            result = _walk_path_from_node(container, segments[1:])
            if result is not None:
                return result

    return None


def _walk_path(
    roots: list[ContainerNode],
    segments: list[str],
) -> ContainerNode | ObjectNode | IdentifierAttrNode | None:
    """Walk a path through container children."""
    if not segments:
        return None

    for container in roots:
        if container.normalized_name == segments[0] or container.display_name == segments[0]:
            if len(segments) == 1:
                return container
            return _walk_path_from_node(container, segments[1:])
    return None


def _walk_path_from_node(
    node: ContainerNode,
    segments: list[str],
) -> ContainerNode | ObjectNode | IdentifierAttrNode | None:
    """Walk remaining path segments from a container node."""
    if not segments:
        return node

    target = segments[0]
    remaining = segments[1:]

    for child in node.children:
        if isinstance(child, ContainerNode):
            if child.normalized_name == target or child.display_name == target:
                if not remaining:
                    return child
                return _walk_path_from_node(child, remaining)
        elif isinstance(child, ObjectNode):
            if child.normalized_name == target or child.display_name == target:
                if not remaining:
                    return child
                # Check for identifier attribute
                if len(remaining) == 1:
                    for attr in child.attributes:
                        if isinstance(attr, IdentifierAttrNode):
                            if attr.normalized_name == remaining[0] or attr.display_name == remaining[0]:
                                return attr
                return None

    # Check container attributes (for TEXT path)
    if target == "TEXT":
        for child in node.children:
            if isinstance(child, TextContentNode):
                return node  # Return the container that has the text
        return None

    return None


def _collect_all_containers(doc: DocumentNode) -> list[ContainerNode]:
    """Collect all containers in the document recursively."""
    result: list[ContainerNode] = []

    def visit(containers: list[ContainerNode]) -> None:
        for c in containers:
            result.append(c)
            child_containers = [ch for ch in c.children if isinstance(ch, ContainerNode)]
            visit(child_containers)

    visit(doc.children)
    return result


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_document(doc: DocumentNode) -> list[Diagnostic]:
    """Run semantic validation on a parsed document."""
    diagnostics: list[Diagnostic] = []

    def _check_sibling_handle_collision(
        norm: str,
        display: str,
        span: SourceSpan,
        seen: dict[str, str],
    ) -> None:
        """Diagnose TERSE031: two siblings whose displays normalize to
        the same handle. Same-display re-declarations are intentional
        merges and pass silently."""
        if norm in seen and seen[norm] != display:
            diagnostics.append(Diagnostic(
                code="TERSE031",
                severity="error",
                message=(
                    f"Cannot add '{display}': mapped identifier '{norm}' "
                    f"already exists in this scope (existing display: "
                    f"'{seen[norm]}')."
                ),
                span=span,
            ))
        else:
            seen.setdefault(norm, display)

    def validate_container(container: ContainerNode) -> None:
        diagnostics.extend(check_identifier(container.display_name, container.span))

        # v2.5 TERSE045: duplicate TEXT payload on this container.
        # Two or more non-append ``TextContentNode`` children resolve
        # last-wins in ``Container.from_ast``; without this warning the
        # earlier declaration disappeared silently. Append payloads
        # (``is_append=True``) intentionally join to the standing TEXT
        # and are not counted here — that IS the fix authors want.
        text_seen = False
        for child in container.children:
            if isinstance(child, TextContentNode) and not child.is_append:
                if text_seen:
                    diagnostics.append(Diagnostic(
                        code="TERSE045",
                        severity="warning",
                        message=(
                            "duplicate TEXT payload on container "
                            f"'{container.display_name}' (TERSE045): "
                            "an earlier TEXT declaration is silently "
                            "overwritten by this one (last declaration "
                            "wins). To keep both, add an ``[APPEND]`` "
                            "tail on this payload."
                        ),
                        span=child.span,
                    ))
                text_seen = True

        # Check object name uniqueness AND container-handle collision
        # in one pass over the children. Containers and objects share a
        # name namespace (`get_child` looks both up), so siblings of
        # any kind contribute to the seen set.
        seen_objects: dict[str, ObjectNode] = {}
        seen_handles: dict[str, str] = {}
        for child in container.children:
            if isinstance(child, ObjectNode):
                diagnostics.extend(check_identifier(child.display_name, child.span))
                norm = child.normalized_name
                # Same-display duplicate objects are an intentional MERGE
                # (spec 05 §2a Resolution), mirroring containers -- the
                # tree already merges correctly; we stay silent here.
                # Differing-display / same-handle is reported as TERSE031
                # by _check_sibling_handle_collision below.
                if norm not in seen_objects:
                    seen_objects[norm] = child
                _check_sibling_handle_collision(
                    norm, child.display_name, child.span, seen_handles,
                )
                for attr in child.attributes:
                    if isinstance(attr, IdentifierAttrNode):
                        diagnostics.extend(check_identifier(attr.display_name, attr.span))
            elif isinstance(child, ContainerNode):
                _check_sibling_handle_collision(
                    child.normalized_name,
                    child.display_name,
                    child.span,
                    seen_handles,
                )
                validate_container(child)

        # Check identifier attribute uniqueness (last-write-wins, but warn)
        seen_ids: dict[str, int] = {}
        for attr in container.attributes:
            if isinstance(attr, IdentifierAttrNode):
                diagnostics.extend(check_identifier(attr.display_name, attr.span))
                if attr.normalized_name in seen_ids:
                    diagnostics.append(Diagnostic(
                        code="TERSE014",
                        severity="warning",
                        message=f"Duplicate identifier '{attr.display_name}' in attribute list",
                        span=attr.span,
                    ))
                seen_ids[attr.normalized_name] = 1

    # Root-level handle-collision sweep: two top-level containers whose
    # displays normalize to the same handle is the same TERSE031 case.
    seen_root_handles: dict[str, str] = {}
    for container in doc.children:
        _check_sibling_handle_collision(
            container.normalized_name,
            container.display_name,
            container.span,
            seen_root_handles,
        )
        validate_container(container)

    return diagnostics
