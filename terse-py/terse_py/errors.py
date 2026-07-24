"""Custom exception types and diagnostic codes for the TERSE v2.1 parser.

Diagnostic codes are kept in sync with `spec/syntax/01-token-catalog.md` §13.
Codes are referenced as string literals at emission sites; the constants below
serve as the authoritative registry and documentation.
"""

from __future__ import annotations

from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Diagnostic code registry (mirror of spec §13)
# ---------------------------------------------------------------------------
# Lex/parse codes
TERSE001 = "TERSE001"  # error: unbalanced parentheses
TERSE002 = "TERSE002"  # error: line breaks inside attribute strings
TERSE003 = "TERSE003"  # error: invalid content after closing ')'
TERSE004 = "TERSE004"  # error: extra nested parentheses
TERSE005 = "TERSE005"  # warning: deprecated '+' prefix on attribute
TERSE006 = "TERSE006"  # error: parentheses inside attribute values
TERSE007 = "TERSE007"  # error: mid-path depth marker ('#'/'##') in a
                       # query path. Trailing-only — see Phase 1.7. The
                       # original "'#' inside attribute values" meaning
                       # was retired in v2.1.6 (plain attribute values
                       # may contain '#' freely).
# TERSE008 retired in v2.1.6 — was "'.' inside attribute values".
# Plain attribute values may contain '.' freely now. The code is
# reserved (not reused) so old emitters/consumers fail loudly rather
# than silently rebinding to a new meaning.
TERSE009 = "TERSE009"  # error: empty attribute segment (';;')
TERSE010 = "TERSE010"  # warning: comma used as separator (use ';')
TERSE011 = "TERSE011"  # error: query with function-call syntax '(('
TERSE012 = "TERSE012"  # error: invalid query-in-place syntax
TERSE013 = "TERSE013"  # error: state without topic name
TERSE014 = "TERSE014"  # warning: duplicate identifier in a single attribute
                       # list (last-write-wins; e.g. ``foo(hp: 25; hp: 30)``).
                       # NOT used for duplicate objects: same-display
                       # duplicate objects are a silent MERGE per spec 05
                       # §2a Resolution; differing-display / same-handle is
                       # TERSE031. The "multiple objects on one line" phrasing
                       # in older doc drafts referred to a check that was
                       # never implemented and is not part of the language.
TERSE015 = "TERSE015"  # error: unexpanded query '?' in state

# Identifier diagnostics (added in Phase 1.5)
TERSE020 = "TERSE020"  # warning: normalized handle is a reserved word in
                       # Python / TypeScript / C#. Accepted, but flagged as a
                       # likely host-language code-generation hazard.
TERSE021 = "TERSE021"  # error: identifier is empty after handleization
                       # (all characters stripped per spec §8.2 step 5)

# v2.1 reserved-form diagnostics
TERSE022 = "TERSE022"  # error: reserved iterator path segment (?Name)
TERSE023 = "TERSE023"  # error: reserved future directive (FUZZY/LINQ/AUTONUMBER/MORE)

# Phase 1.7 query-evaluation diagnostics
TERSE024 = "TERSE024"  # error: malformed WHERE predicate
TERSE025 = "TERSE025"  # error: malformed WHEN date specification
TERSE_QUERY_ERR = "TERSE_QUERY_ERR"  # generic query-evaluation error

# Phase 3 (spec v2.1.4) escape-processing diagnostics
TERSE026 = "TERSE026"  # warning: unknown escape sequence in string / text block
TERSE027 = "TERSE027"  # error: unclosed triple-quote text block

# Phase 3.5 (spec v2.1.5) strict name-tokenization diagnostics
# Repurposed in v2.1.9 (validator-correction-brief): TERSE028 now fires
# only for the narrow forbidden-character set in identifier positions —
# '(', ')', '#', '"', ';', '.', '@', newline, and the two-char sequence
# ': ' (colon-space). Other punctuation in names ('$', '%', '!', '?', …)
# is accepted in display and silently stripped during handleization
# (§8.2 step 5).
TERSE028 = "TERSE028"  # error: forbidden character in identifier position
TERSE029 = "TERSE029"  # error: reference '@' in disallowed position
                       # (container name or attribute identifier)

# Phase 3.7 (spec v2.1.7) restricted quote positions
TERSE030 = "TERSE030"  # error: unescaped '"' outside a legal start-of-
                       # string or string-close position. Quotes may
                       # appear only at attribute-start (after '(', ';',
                       # or ': ') and as the matching close of a string
                       # opened in such a position.

# Round-2 (post-v2.1.9) handle-collision diagnostic
TERSE031 = "TERSE031"  # error: two siblings (containers or objects)
                       # share the same normalized handle but have
                       # different display names. The first wrote
                       # `Stop sign`; a later sibling wrote `Stop-sign`,
                       # both mapping to `Stop_sign`. Same-display
                       # re-declarations still merge — only differing
                       # displays-into-one-handle are rejected.

# v2.5 directive-tail diagnostics (D5 of SPEC_2_5_DELTA.md)
TERSE032 = "TERSE032"  # error: placement anchor unknown or not a sibling
TERSE033 = "TERSE033"  # error: placement cycle in declaration
TERSE034 = "TERSE034"  # error: multiple placement directives on one line
TERSE035 = "TERSE035"  # error: placement combined with removal
TERSE036 = "TERSE036"  # error: legacy paren-arg directive form
                       # (`WAS(x)`, `AS(x)`, `WHERE(x)`, `WHEN(x)`,
                       # bare `APPEND "x"`, bare tail directives on
                       # declaration lines). v2.5 requires the `[...]`
                       # tail form: `[WAS x]`, `[AS x]`, `[APPEND "x"]`.
TERSE037 = "TERSE037"  # error: legacy trailing depth marker `.#`/`.##`
                       # in query path (absorbs/retires TERSE007 in 2.5)
TERSE038 = "TERSE038"  # error: DEPTH combined with MOVED
TERSE039 = "TERSE039"  # error: empty directive tail `[]`
TERSE040 = "TERSE040"  # error: unknown directive keyword in tail
TERSE041 = "TERSE041"  # warning: declaration name ends in legacy
                       # directive-call pattern (migration aid)

# v2.6 diagnostics (D10 of SPEC_2_6_DELTA.md)
TERSE042 = "TERSE042"  # error (non-fatal): mixed +/- prefixed and
                       # unprefixed attributes in one attribute list.
                       # The attribute list applies no change; existing
                       # attributes are untouched; the declared list is
                       # discarded. Processing continues (structural
                       # effects of the line survive: the node is still
                       # created/navigated if new, children and
                       # subsequent lines still apply). Retires the
                       # v2.5 "mixed = REPLACEMENT" rule. Pointer text:
                       # "mixed +/- and bare attributes — prefix all
                       # (MODIFY), prefix none (REPLACEMENT), or add
                       # [MERGED]".
TERSE043 = "TERSE043"  # warning: dangling reference resolved. A
                       # `[REFERENCES]` directive or `@`-path follow
                       # named a target that is absent from the state
                       # (the referent was removed, renamed, or never
                       # existed). The reference contributes no state
                       # to the result; the query proceeds and other
                       # results are unaffected. Parse/apply time
                       # never emits TERSE043 — a declaration may
                       # legitimately reference state that arrives
                       # later in the same session.
TERSE044 = "TERSE044"  # error (fatal at containing unit):
                       # malformed CONTAINS argument. The `CONTAINS`
                       # tail directive requires exactly one quoted
                       # string argument; a missing argument, an
                       # unquoted argument, or multiple strings in one
                       # segment fires TERSE044.
TERSE045 = "TERSE045"  # warning: duplicate TEXT payload on container.
                       # Two or more non-append TEXT declarations under
                       # a single container (a quoted single-line
                       # payload plus a triple-quoted block, two
                       # blocks, or the same container re-declared with
                       # a fresh payload) resolve last-wins. The
                       # warning names the loss so authors can add an
                       # ``[APPEND]`` tail on the later payload to
                       # keep both. Non-blocking; mirrors TERSE014
                       # duplicate-identifier semantics.


@dataclass(frozen=True)
class SourceSpan:
    """Source location for diagnostics."""

    line: int  # 1-based
    col: int  # 1-based
    length: int = 0


@dataclass
class Diagnostic:
    """A warning or error attached to an AST node or raised during parsing."""

    code: str  # e.g. "TERSE005"
    severity: str  # "error" | "warning"
    message: str
    span: SourceSpan


class TerseError(Exception):
    """Base exception for all TERSE errors."""

    def __init__(self, message: str, span: SourceSpan | None = None, code: str = "") -> None:
        self.span = span
        self.code = code
        super().__init__(message)


class TerseLexError(TerseError):
    """Raised during tokenization."""


class TerseParseError(TerseError):
    """Raised during parsing."""


class TerseSemanticError(TerseError):
    """Raised during semantic analysis."""


class TerseReferenceError(TerseError):
    """Raised when a reference cannot be resolved."""
