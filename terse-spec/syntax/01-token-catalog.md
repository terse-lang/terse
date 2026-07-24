# TERSE 0.3.0 — Token Catalog

---

## 1. Structural Tokens

These tokens define the physical shape of a TERSE document.

| Symbol | Token Name | Valid Context | Description |
|--------|-----------|---------------|-------------|
| `#` | `HASH` | Line-start | Container depth marker at line-start. `#` does not appear in query syntax; depth bounds live in the `[DEPTH n]` tail directive (see §6). |
| `(` | `LPAREN` | After name / after directive keyword | Opens an attribute list or directive argument. Trailing whitespace between the name and this `(` is silently trimmed off the name (iron-rule lenience corollary). |
| `)` | `RPAREN` | Inside attribute list / directive argument | Closes an attribute list or directive argument. |
| `;` | `SEMICOLON` | Inside `(…)` | Separates attributes within a parenthesized list. |
| `:` | `COLON` | Inside `(…)`, left side is identifier | Separates an identifier name from its typed value. |
| `.` | `DOT` | Inside path expressions (`@`-refs, `?`-queries, nav shortcuts) | Path segment separator. |
| `@` | `AT` | Object line / attribute value | Begins a reference path. |
| `?` | `QUESTION` | Line-start (query) / bare `?` line inside a declaration | Begins a query. Inside a query path, `?Name` (iterator form) is **reserved for future projection** and rejected at parse time (`TERSE022`). |
| `*` | `STAR` | Inside path expressions | Path-segment wildcard — matches any single container at the path slot it occupies. Mid-path or trailing. |
| `"` | `QUOTE` | Attribute-start position inside `(…)` (after `(`, `;`, or `: ` with optional whitespace) / line-start for display sugar | Opens or closes a string literal. **Restricted positioning:** an unescaped `"` is legal only at attribute-start (opening a string) or as the matching close of such a string. Mid-attribute `"` emits `TERSE030`. |
| `"""` | `TRIPLE_QUOTE` | Line-start (own line) | Opens or closes a multi-line text block. Only valid on containers. |
| `//` | `COMMENT` | Anywhere after content on a line | Begins a line comment; everything after is stripped by the parser. |
| `,` | — | Inside `(…)` | Plain attribute text. `(a: 1, b: 2)` is one identifier-attr `a` whose value text is `"1, b: 2"` (which fails typed-value parsing → falls back to a string). Round-trips byte-identical. The diagnostic `TERSE010` is unused — emitters MUST NOT produce it. |

---

## 2. Reserved Directive Keywords

All directives are **ALL CAPS**, case-sensitive, and defined in `TerseConstants.ReservedDirectives`.
They terminate placeholder identifier capture in projection templates.

### 2a. Read-Only Query Directives

Used in `? …` queries. They filter or augment results without modifying state.

| Keyword | Token Name | Context | Arguments | Description |
|---------|-----------|---------|-----------|-------------|
| `WHERE` | `DIR_WHERE` | Query tail segment | `expr` | Filters results by a boolean predicate over each match's attributes: `[WHERE expr]`. |
| `REFERENCES` | `DIR_REFERENCES` | Query tail segment | None | Includes states referenced via `@` in the result set. |
| `CONTAINERS` | `DIR_CONTAINERS` | Query tail segment | None | Returns only container nodes, excluding objects and text. |
| `WHEN` | `DIR_WHEN` | Query tail segment | `dateSpec` | Temporal filter — matches by date attributes: `[WHEN dateSpec]`. |
| `DEPTH` | `DIR_DEPTH` | Query tail segment | `n` | Bounds the matched subtree: `[DEPTH n]`. |
| `CONTAINS` | `DIR_CONTAINS` | Query tail segment | one quoted string | Raw-text substring filter over each node's own declaration line and TEXT; case-insensitive; conjunctive when repeated. Malformed argument fires `TERSE044`. |

### 2b. Mutation Directives

Used inside declarative commands (query-in-place). They modify state.

| Keyword | Token Name | Context | Arguments | Description |
|---------|-----------|---------|-----------|-------------|
| `MOVED` | `DIR_MOVED` | After query path | None | Deletes the source node after copying to the target. |
| `NEW` | `DIR_NEW` | After query path | None | Replaces the target entirely (delete-before-copy) instead of merging. |
| `FILL` | `DIR_FILL` | After query path | None | Skips the entire declaration block when the target already has the named child; otherwise integrates normally. Mutually exclusive with `NEW`. |
| `AS` | `DIR_AS` | Query tail segment | `NewName` | Renames the matched node during copy: `[AS NewName]`. Single-node queries only. |
| `WAS` | `DIR_WAS` | Declaration tail | `OldName` | Identifies the standing node by its previous name so the declaration renames rather than creates: `[WAS OldName]`. Does not rewrite or resolve references. |
| `FIRST` / `LAST` | `DIR_FIRST` / `DIR_LAST` | Declaration or decl-command tail (bare); query tail (n-arg) | None (bare) or positive integer `n` | Bare form is a placement assertion — sibling order. `n`-arg form (`FIRST n` / `LAST n`) slices a query's match set in state order (see §7 of the language spec). `n < 1`, non-integer, `FIRST n` + `LAST n` together in one tail, or bare `[FIRST]` / `[LAST]` on a pure query all emit `TERSE_QUERY_ERR`. |
| `BEFORE` / `AFTER` | `DIR_BEFORE` / `DIR_AFTER` | Declaration or decl-command tail | sibling name | Placement assertion relative to a named sibling. |
| `REMOVED` | `DIR_REMOVED` | After container/object name | None | Marks the node for removal. |
| `APPEND` | `DIR_APPEND` | After container name | `"text"` (or block form) | Appends text to a container's TEXT attribute. Three legal shapes — single-line (`## Name [APPEND "text"]`), pre-block (`## Name [APPEND]` on the header, triple-quoted block follows), post-block (block first, `""" [APPEND]` on the close line). Join semantics: appended text joins the standing TEXT with a single-newline separator; block content appends verbatim after that separator. When no standing TEXT exists, the appended payload seeds it. Not counted as a duplicate TEXT payload — see `TERSE045`. |
| `MERGED` | `DIR_MERGED` | After query path | None | Forces modify-mode for query-line attribute modifications without requiring `+`/`-` prefixes on every attribute. |

### 2c. Logical / Literal Keywords

Used inside `WHERE` expressions and attribute values.

| Keyword | Token Name | Context | Description |
|---------|-----------|---------|-------------|
| `AND` | `KW_AND` | Inside `[WHERE …]` | Logical conjunction. |
| `OR` | `KW_OR` | Inside `[WHERE …]` | Logical disjunction. |
| `NOT` | `KW_NOT` | Inside `[WHERE …]` | Logical negation. |
| `HAS` | `KW_HAS` | Inside `[WHERE …]` | Attribute-name existence predicate: `Its HAS x`. RHS is always text. |
| `TRUE` | `KW_TRUE` | Attribute value / expression | Boolean literal `true`. |
| `FALSE` | `KW_FALSE` | Attribute value / expression | Boolean literal `false`. |
| `NULL` | `KW_NULL` | Expression | Null literal. |
| `TEXT` | `KW_TEXT` | Attribute identifier / path segment | Special identifier for container text content. |

### 2d. Reserved Directives (rejected inside `[...]` tail)

These directive keywords are **reserved for future use**. They emit
`TERSE023` when they appear as the first token of a segment inside
`[...]`. In name position they are ordinary text (the word "FUZZY"
in a container name is fine).

| Keyword | Token Name | Reason | Diagnostic |
|---------|-----------|--------|------------|
| `FUZZY` | `RES_DIR_FUZZY` | Reserved for fuzzy matching. | `TERSE023` |
| `LINQ` | `RES_DIR_LINQ` | Reserved for arbitrary LINQ expression evaluation. | `TERSE023` |
| `AUTONUMBER` | `RES_DIR_AUTONUMBER` | Reserved for auto-increment numbering during projection. | `TERSE023` |
| `MORE` | `RES_DIR_MORE` | Reserved for pagination signaling. | `TERSE023` |
| `ALL_OBJECTS` | `RES_DIR_ALL_OBJECTS` | Reserved for descendant-broadcast attribute application. | `TERSE023` |
| `ALL_CONTAINERS` | `RES_DIR_ALL_CONTAINERS` | Reserved for descendant-broadcast attribute application. | `TERSE023` |
| `SOURCE` | `RES_DIR_SOURCE` | Reserved for external-iteration declarations. | `TERSE023` |

---

## 3. Attribute Modifier Prefixes

These single-character prefixes appear at the start of an attribute within `(…)`.

| Symbol | Token Name | Context | Description |
|--------|-----------|---------|-------------|
| `-` | `ATTR_REMOVE` | Before attribute name inside `(…)` | Removes the named flag or identifier. |
| `+` | `ATTR_ADD` | Before attribute name inside `(…)` | **Deprecated** (`TERSE005`). Explicit add — attributes merge by default. |

---

## 4. Bracket Delimiters

`[` and `]` have three roles:

| Symbol | Token Name | Context | Description |
|--------|-----------|---------|-------------|
| `[` | `LBRACKET_ATTR` | Inside `(…)`, after `-` or `+` prefix | Opens a multi-word attribute name for mutation (e.g., `-[under review]`). |
| `]` | `RBRACKET_ATTR` | Inside `[…]` inside `(…)` | Closes a bracketed multi-word attribute name. |
| `[` | `LBRACKET_TAIL` | Absolute end of a container/object/query line, after name/attrs/reference | Opens the directive tail. |
| `]` | `RBRACKET_TAIL` | Matching close for the directive tail | Closes the directive tail. |
| `[` | `LBRACKET_QUOTED` | Inside `Its["…"]` in WHERE args | Expression-syntax subscript with a quoted attribute name. |
| `]` | `RBRACKET_QUOTED` | Matching close for the subscript | Closes the WHERE subscript. |

All other bracket uses are errors (see TERSE028 in §13; §11c-equivalent "legal positions of `[`" section in the main spec).

---

## 5. Object/Container Removal Prefix

| Symbol | Token Name | Context | Description |
|--------|-----------|---------|-------------|
| `-` | `NAME_REMOVE` | Line-start, before object/container name | Shorthand for `REMOVED`. Marks the node for deletion. |

---

## 6. Depth Markers (Query Context)

Depth bounds live in the directive tail as `[DEPTH n]`.

| Pattern | Token Name | Context | Description |
|---------|-----------|---------|-------------|
| `[DEPTH n]` | `DIR_DEPTH` | Directive tail on a query line | Bounds the matched subtree at n levels. |

**Position rule:**

- ✓ Legal:
  - `?` / `? *` — entire state, no depth bound.
  - `? [DEPTH 1]` / `? [DEPTH 2]` — root form (roots + 0 or 1 level).
  - `? Places.Resort [DEPTH 2]` — path form (base + 2 levels).
- ✗ Rejected: `? Places.Resort.##`, `? Places.##`, `? name.#.name2`.
  Any `#` / `##` / `###` token in a query path (mid-path or trailing)
  is TERSE037 with pointer text "depth bounds live in [DEPTH n]".
- For mid-path wildcards, use `*`.

**Counting rules:**
- Root form `? [DEPTH n]` counts total levels from root (1 = roots only).
- Path form `? path [DEPTH n]` counts levels under the base (1 = base + one level).

The bare query `?` and the equivalent `? *` return the entire state
with no depth bound.

---

## 7. Value Literals

Values appear on the right side of `:` in identifier attributes. Parsed in priority order.

| Type | Token Name | Format | Examples |
|------|-----------|--------|----------|
| Boolean | `VAL_BOOL` | `true` / `false` (case-sensitive keyword) | `active: true`, `verified: false` |
| Integer | `VAL_INT` | Optional `+`/`-` prefix + digits | `hp: 25`, `damage: +3`, `penalty: -5` |
| Float | `VAL_FLOAT` | Digits with decimal point | `accuracy: 0.94`, `ratio: 3.14` |
| DateTime | `VAL_DATETIME` | Loose `MM/DD/YYYY` or ISO 8601: `YYYY-MM-DD`, `YYYY-MM-DDTHH:MM`, `YYYY-MM-DDTHH:MM:SS`. ISO is **strict zero-pad** (`2026-07-08`, not `2026-7-8`); the `T` separator is literal; a trailing timezone suffix (`Z`, `±HH:MM`) demotes to string. | `completed: 03/15/2024`, `when: 2026-07-08`, `at: 2026-07-08T14:30:00` |
| String | `VAL_STRING` | `"…"` with `\`-escaping (quoted), OR any run of raw text after `: ` that fails to lex as one of the above types (`class: fighter` is the string `"fighter"`). | `name: "John"`, `class: fighter`, `location: New York, NY` |

**Parsing priority:** `bool` → `int` → `float` → `datetime` → `string`.
The string tier includes both the quoted form AND the unquoted
fall-through. To force a string reading of a value that would otherwise
lex as bool/int/float/date, quote it: `count: "5"`.

**Renderer note for dates.** The renderer preserves the authored form
until the value is mutated. On programmatic mutation or newly created
values, ISO 8601 is emitted: `YYYY-MM-DD` for a bare date,
`YYYY-MM-DDTHH:MM:SS` for a datetime.

---

## 8. Identifier Characters

Identifiers in TERSE are **display names** — semantically meaningful labels that may
appear in any natural language. The parser accepts a broad source character class
defined by Unicode UAX #31 (the standard rule set for programming-language
identifiers), and normalizes display names to a deterministic, host-language-safe
**handle** for use as a key, attribute, or generated code symbol.

> **Identifier positions only.** The §8 character class applies ONLY
> to identifier-position tokens: container names, sub-container names,
> object names, identifier-attr keys (the part LEFT of `: `), and the
> dotted segments inside a `@` reference path. **Flag-attribute text
> and quoted-string content are NOT subject to identifier rules** —
> bytes like `$`, `%`, `#`, `,`, `...?`, and emoji all flow through
> verbatim into a flag's display text or a string's body. Examples:
>
> - `flag(bad$attr)` — valid flag attribute, `$` is plain text.
> - `price($2,339.00)` — valid; `$` and `,` are plain text.
> - `note(They worked hard...?)` — valid; the trailing `?` is text.
> - `mid_hash(Joe is #1)` — valid; `#` mid-attribute-text is text.
>
> Identifier-position validation (TERSE021 / TERSE028) runs as a
> post-tokenization pass; failure drops the containing unit per
> §Iron-Rule below.
>
> TERSE028 fires only on a narrow structural forbidden set: `(`, `)`,
> `#`, `"`, `;`, `.`, `@`, `[`, `]`, newline, and the two-char
> sequence `: ` (colon-space). Other characters that would be
> stripped by §8.2 step 5 (e.g. `$`, `%`, `!`, `?`, `&`, `,`, `*`)
> are **silently** stripped during handleization — the strip-and-
> handleize algorithm in §8.2 is an internal process and emits no
> diagnostic for those characters in identifier positions. Authors
> may use such punctuation freely in display names. See §13 TERSE028
> for the full forbidden set.

### 8.1 Identifier Source Characters (UAX #31)

Identifiers in source position follow [Unicode Standard Annex #31](https://www.unicode.org/reports/tr31/):

| Position | Allowed | Notes |
|----------|---------|-------|
| First character | `XID_Continue` ∪ `_` | Letters of any script, marks, digits, and underscore. Source position is permissive; a leading digit in the handle is fixed by §8.2 step 7 (underscore prepend) so the result is always a valid host-language identifier. |
| Subsequent characters | `XID_Continue` ∪ `_` | Letters, marks, digits, connector punctuation. |
| Display-only sugar | space, hyphen, apostrophe, `@` | Permitted inside display names; rewritten or stripped during handleization (see §8.2). |

**Unicode version:** Implementations target **Unicode 15.0 or later**. Newer
Unicode versions only add characters to `XID_Start` / `XID_Continue`; existing
identifiers remain stable.

Any character outside the above classes that is not handled by the
handleization sugar in §8.2 is **stripped** by the normalizer. If the result is
empty, the identifier is rejected with diagnostic `TERSE021` (see §13).

### 8.2 Normalization (Handleization)

Every display name maps to a deterministic **handle**: a stable, host-language-
safe identifier suitable for use as a dictionary key, attribute name, or code
symbol generated by an AI coding assistant. The algorithm is:

1. **NFKC normalize** the input (`unicodedata.normalize("NFKC", s)`).
   Composes combining marks, folds compatibility variants, ensures binary equality
   regardless of how a name was typed.
2. Replace `@` with `_at_` (so `foo@bar` → `foo_at_bar`).
3. Replace space with `_`.
4. Replace `-` (hyphen-minus) with `_`.
5. **Strip** every remaining character that is neither `_` nor in `XID_Continue`.
   (The reference Python implementation tests `("_" + c).isidentifier()`.)
6. If the result is empty, the identifier is invalid → emit diagnostic
   `TERSE021` (error: "identifier empty after normalization").
7. If the first character is a decimal digit (Unicode category `Nd`),
   prepend `_`. This is the only step that handles leading-digit display
   names — `## 2024 Trial Results` is accepted in source, and its handle
   is `_2024_Trial_Results`. Round-tripping preserves the leading digit
   in the display name; only the handle is decorated.
8. The output is the **handle** — deterministic, stable, and identical across
   conforming implementations.

#### AI-predictability contract

The handle for any display name is fully determined by this algorithm. An AI
generating host-language code that needs to refer to a TERSE entity by handle
**must be able to compute the handle from the display name without runtime
introspection** — no need to call back into the engine to ask "what's the
identifier for this?". This is why the algorithm is purely textual,
implementation-agnostic, and pinned to a specific Unicode version.

#### Reserved-word warnings (`TERSE020`)

A normalized handle that exactly matches a reserved word in a major host
language (Python, TypeScript, C#) emits diagnostic `TERSE020` (warning). The
identifier is still accepted — TERSE has no opinion on what host language
consumes the handle — but the warning surfaces a likely round-tripping hazard
when generating code. The reserved-word list is fixed and documented in the
implementation; see `terse_py.semantic.CROSS_LANGUAGE_RESERVED`.

---

## 9. Escape Sequences

Two distinct, non-overlapping escape tables — one for regular quoted
strings, one for triple-quoted text blocks. The tables share no
sequences in common.

### 9a. Regular Quoted Strings (`"…"`)

| Sequence | Token Name | Produces |
|----------|-----------|----------|
| `\"` | `ESC_QUOTE` | Literal `"` |
| `\\` | `ESC_BACKSLASH` | Literal `\` |
| `\n` | `ESC_NEWLINE` | Newline character |

A single quoted string lives on one source line, so `\n` is the only
way to encode an embedded newline. Unknown escape sequences emit
`TERSE026` (warning).

### 9b. Triple-Quoted Text Blocks (`"""…"""`)

A triple-quoted block has a **single** escape sequence:

| Sequence | Token Name | Produces |
|----------|-----------|----------|
| `\"""` (one backslash + three quotes) | `ESC_TRIPLE_QUOTE` | Literal `"""` |

Every other byte inside a block is **literal** — including stray `\`,
lone `"`, the two-char sequence `\n`, and the two-char sequence `\\`.
Newlines inside a block come from real line breaks in the source;
there is no escape that produces one. This is the entire rule.

Why so narrow: a block already spans multiple source lines, so the
only sequence that creates a parsing ambiguity is a content line that
would coincide with the closing delimiter. The single escape resolves
that one case; everything else can survive verbatim, sparing both
authors and the renderer from doubling backslashes and quotes that
carry no structural meaning inside the block.

Examples:

- Source line `before \""" after` → content `before """ after`.
- Source line `path: C:\Users\Name` → content `path: C:\Users\Name`
  (backslashes literal).
- Source line `she said "hi"` → content `she said "hi"` (lone quotes
  literal — only an own-line `"""` is the close marker).
- Source line `escaped backslash-n: \n literal` → content
  `escaped backslash-n: \n literal` (the two chars `\` `n` survive,
  no newline introduced).
- Source line `\\"""` (two backslashes + three quotes) → content
  `\"""` (first `\` is literal because the four chars after it are
  `\"""` not `"""`; second `\` plus the three quotes is the escape).

An unclosed triple-quote block emits `TERSE027` (error). `TERSE026`
does **not** fire inside a block — there are no "unknown escapes"
under the narrowed table, only literal bytes.

---

## 10. Placeholder Delimiters

Characters that terminate identifier/name capture in the parser. The
`?Name` iterator binding form inside a query path is **reserved for
future use** — see §13. The characters themselves remain valid
terminators in their other roles (attribute list, separator, query, etc.).

| Character | Description |
|-----------|-------------|
| `(` | Attribute list start |
| `)` | Attribute list end |
| `;` | Attribute separator |
| `,` | Plain attribute text — not a separator. |
| `"` | String start |
| `\r` | Carriage return |
| `\n` | Newline |
| `?` | Query line-start. The `?Name` iterator form inside a query path is **reserved** (`TERSE022`). |
| `*` | Path-segment wildcard. |
| `@` | Reference start |

---

## 11. Empty Parentheses (Special Form)

| Pattern | Token Name | Context | Description |
|---------|-----------|---------|-------------|
| `()` | `ATTR_CLEAR` | After container/object name | Removes **all** attributes from the node. |

---

## 11a. Attribute Text

The body of an attribute slot inside `(…)` is **permissive text**: any
sequence of bytes that does not include a structural delimiter for the
slot. The structural delimiters of an attribute slot are:

- `;` — slot terminator
- `)` — list terminator (when paren depth would go to 0)
- `(` — opens a sub-paren run; nested parens are bytes (paren depth goes
  up), they do NOT start a new attribute list inside the slot
- `"` — at attribute-start (just after `(`, `;`, or `: ` with optional
  whitespace) opens a quoted-string raw value; mid-slot it is `TERSE030`
- `: ` (colon followed by a space) — discriminator between identifier-
  attr key (text on the LEFT) and typed value (text on the RIGHT). A
  bare `:` with no following space is plain attribute text.

Everything else is a literal attribute byte that survives byte-for-byte
into the attribute's display name (for a flag) or its value text (for
an identifier-attr's value position). This includes `$`, `%`, `&`, `=`,
`#`, `?`, `*`, `,`, `+`, `-`, all letters/digits, and emoji. Display-
name **whitespace** runs collapse to a single space (the only iron-rule
normalization permitted on display strings); non-whitespace bytes
preserved verbatim.

Examples:

- `flag(bad$attr)` — one flag, display name `"bad$attr"`.
- `price($2,339.00)` — one flag, display name `"$2,339.00"`.
- `note(They worked hard...?)` — one flag, display name preserved.
- `mid_hash(Joe is #1)` — one flag, `#` mid-text is plain.

---

## 11b. Multi-Line Attribute Lists Are Not Supported

An attribute list MUST open and close on a single line.

- An unclosed `(` at end of line is a **hard `TERSE001` error**; the
  entire line drops per the lenient escalation policy. The lexer does
  not scan subsequent lines looking for the closing `)` — it must
  appear on the line that opened the attribute list.

If you need a long attribute list, write it on one (long) line. If you
need multi-line content, use a triple-quoted text block (`"""…"""`).

---

## 11c. References (Three Legal Positions)

A reference (`@Path.Segments`) is legal in three positions only:

1. **Bare-reference object line.** A line whose first non-whitespace
   character is `@` is a bare-reference object: optional leading
   whitespace is stripped on storage; no pre-text is allowed before the
   `@`. Example:
   ```
   # Things
   @Things.Sword
   ```

2. **Flag-attribute value.** Inside `(…)` an attribute slot may consist
   of `[<attr_text> <ws>?]@<path>`. The attribute is a flag whose
   display name carries the `@<path>` byte sequence verbatim. Round-
   trip preserves the bytes byte-identical.
   ```
   door(east to @Resort.Yard)
   notes(@Documents.Reference)         # bare reference, no pre-text
   ```

3. **Identifier-attr value.** An identifier-attr's typed value position
   may carry `[<attr_text> <ws>?]@<path>`. The whole thing becomes the
   value's display text; round-trip preserves the bytes.
   ```
   room(exit: door to @Resort.Hall)
   user(email: "user@example.com")     # @ is literal inside quotes
   ```

References are **NOT** legal as container-name segments (`# @Foo` →
`TERSE029`) or as identifier-attr keys (the LEFT of `: `, e.g.
`(@bar: 5)` → `TERSE029`).

---

## 11d. Iron Rule and Lenient Escalation

> **Iron rule.** In any state storage or round-trip path, the **only**
> modification permitted to display strings is whitespace
> normalization (collapse runs of whitespace into a single space inside
> display NAMES; drop newlines/indentation if they survive parsing;
> normalize line endings; strip leading whitespace from BOL-`@`
> reference-object lines on storage). Quoted strings preserved verbatim
> including their internal whitespace. Every non-whitespace character
> of the original source survives, byte-for-byte, into the round-tripped
> output — except when the entire containing unit is dropped per the
> lenient escalation policy below.

> **Sub-token character swallowing is forbidden.** A bad `@` or `$`
> byte is NEVER eaten and parsing continued. The unit of recovery is
> attribute / object / container, never characters within them.

**Lenient escalation policy.** Drop at the largest unit the parser can
identify cleanly using only its well-defined token boundaries (`;`,
balanced `(...)`, line endings). No skipping arbitrary text to "find"
the boundary; if the boundary cannot be seen, escalate.

| Error location | Action | Diagnostic |
|---|---|---|
| Inside a single attribute, attribute boundaries still detectable (next `;` or the closing `)`) | Drop just that attribute as a unit; keep the rest of the list and the line | Standard error |
| Boundary detection breaks within an object's attribute list (unbalanced parens, missing `)`, EOL with paren depth > 0) | Drop the entire object/container line; emit `TERSE001` | Standard error |
| In an object's non-attr syntax (name, line shape) | Drop the entire object line + any state under it | Standard error |
| In a container's non-attr syntax (the `# Foo` header itself, or the `## Foo` sub-container header) | Drop the container **and its entire subtree** until the next valid container header at depth ≤ the bad one's | Distinct severity ("you messed up bad") |
| In a container's attribute list (`# Foo(bad-attr)`) | Container header itself is OK / declared; apply the attribute rule above to the bad attr | Standard error |

**Container-cascade scope.** When a container header fails, that
container's subtree drops. Sibling containers (later containers at the
same or shallower depth) re-anchor a fresh good tree. The parser
maintains a depth-stack; on a container header failure it pops the
stack to (bad's depth - 1) and skips state lines until the next valid
header at depth ≤ bad's.

**Whitespace lenience corollary.** As an extension of the "normalize
whitespace in names" sanction, two whitespace runs adjacent to
structural punctuators are silently tolerated (no diagnostic):

1. Trailing whitespace between the name and a following `(attrs)` is
   trimmed off the name — `# Places (all cool)`, `# Places\t(all cool)`,
   and `# Places   (all cool)` all parse as name `Places` + flag attr
   `all cool`. Applies uniformly on container headers, object lines,
   and query / declarative-command lines. Internal name whitespace is
   preserved (`## 4412 outage (open)` → name `4412 outage`).
2. Whitespace between the closing `)` of an attribute list and a
   following directive tail `[…]` is optional — `# Places(all cool)[MOVED]`
   parses the same as `# Places(all cool) [MOVED]`.

Emission is always canonical: `Name(attrs)` (no space) and, when a
tail survives serialization, `) [TAIL]` (single space).

The bare-name `Places[MOVED]` form (no attr list, no space before
`[`) is NOT covered by rule (2): a directive tail directly adjacent
to a bare name is ambiguous with any future name-with-brackets
extension. Producers must insert the space in that case.

---

## 12. Line Classification Summary

The parser (`LineStateFactory`) classifies each line by its first non-whitespace content:

| Line Starts With | Line Type | Parser State |
|------------------|-----------|--------------|
| `#` (one or more) | Container | `ContainerLineState` |
| `"` | Single-line text (display sugar) | `TextLineState` |
| `"""` | Multi-line text block open/close | `TextLineState` |
| `?` | Query | Handled by query pipeline |
| Anything else | Object | `ObjectLineState` |

---

## 13. Diagnostic Codes

Parse-time diagnostics emitted when invalid or deprecated constructs are encountered.

| Code | Severity | Trigger |
|------|----------|---------|
| `TERSE001` | Error | Unbalanced parentheses |
| `TERSE002` | Error | Line breaks inside attribute strings |
| `TERSE003` | Error | Invalid content after closing `)` |
| `TERSE004` | Error | Extra nested parentheses |
| `TERSE005` | Warning | Deprecated `+` prefix on attribute |
| `TERSE006` | Error | Parentheses inside attribute values |
| `TERSE007` | — | Reserved; unused. |
| `TERSE008` | — | Reserved; unused. |
| `TERSE009` | Error | Empty attribute segment (`;;`) |
| `TERSE010` | — | Reserved; unused. Comma is plain attribute text; no diagnostic fires. |
| `TERSE011` | Error | Query with function-call syntax `((` |
| `TERSE012` | Error | Invalid query-in-place syntax |
| `TERSE013` | Error | **State without topic name.** Fires when a container-header line carries a depth marker (`#`, `##`, `###`, …) but no name after it — `#`, `# `, indented `" #"`, or any variant with only whitespace/comment after the marker. Fires regardless of leading whitespace: a bare depth marker between two object lines (`foo` / ` #` / `bar`) is rejected loudly rather than silently swallowed. The offending line is dropped; surrounding state parses normally. |
| `TERSE014` | Warning | Duplicate identifier in a single attribute list (last value wins). |
| `TERSE015` | Error | Unexpanded query `?` in state |
| `TERSE016` | — | Reserved; unused. |
| `TERSE017` | — | Reserved; unused. |
| `TERSE018` | — | Reserved; unused. |
| `TERSE019` | — | Reserved; unused. |
| `TERSE020` | Warning | Normalized identifier collides with a reserved word in Python, TypeScript, or C#. Identifier is still accepted; warning surfaces a likely host-language code-generation hazard. |
| `TERSE021` | Error | Identifier is empty after handleization (all characters stripped by §8.2 step 5). |
| `TERSE022` | Error | **Reserved iterator path segment.** Triggered by a `?Name` iterator form inside a query path. Reserved for the projection feature. Use `*` for path-segment wildcards. |
| `TERSE023` | Error | **Reserved future directive.** Fires when a reserved directive keyword (`FUZZY`, `LINQ`, `AUTONUMBER`, `MORE`, `ALL_OBJECTS`, `ALL_CONTAINERS`, `SOURCE`) appears as the first token of a segment inside a `[...]` directive tail. In name position these keywords are ordinary text — `# State Example TEST(attribute)` is a valid container name. |
| `TERSE024` | Error | **Malformed `WHERE` predicate.** Triggered when a `WHERE` argument cannot be parsed as a comparison or logical expression (unbalanced parens, unrecognized operator, missing operand, etc.). Emitted at query-evaluation time. |
| `TERSE025` | Error | **Malformed `WHEN` date specification.** Triggered when a `WHEN` argument is not one of the accepted forms — bare year (`2023`), month-and-year (`May 2023`), `MM/DD/YYYY`, or ISO 8601 date/datetime (`YYYY-MM-DD`, `YYYY-MM-DDTHH:MM`, `YYYY-MM-DDTHH:MM:SS`). Datetime forms collapse to date-only matching — time-of-day is ignored for `WHEN`, which is date-set semantics. Emitted at query-evaluation time. |
| `TERSE026` | Warning | **Unknown escape sequence inside a regular quoted string.** Triggered by a backslash followed by a character outside §9a (`\\`, `\"`, `\n`) inside a `"…"` literal. The source backslash is passed through unchanged so the writer's intent is preserved. **Does NOT fire inside triple-quote text blocks** — a block has only the single `\"""` escape and every other byte is literal, so no "unknown escape" condition exists there. |
| `TERSE027` | Error | **Unclosed triple-quote text block.** Triggered when an opening `"""` has no matching close before end of file. Without this guard, accumulated content silently disappears or parses as adjacent state lines. |
| `TERSE028` | Error | **Forbidden character in identifier position.** Fires when an identifier capture (container name, object name, identifier-attr key, or reference path segment) contains any of `(`, `)`, `#`, `"`, `;`, `.`, `@`, `[`, `]`, newline, or the two-character sequence `: ` (colon-space). Attribute-list bracket use (`-[under review]`), `Its["…"]` inside WHERE args, and the tail `[...]` itself remain legal — the forbid is position-based. The captured bytes are reported verbatim in the diagnostic message; the entire containing unit is dropped per the iron-rule escalation policy. **All other characters that would be stripped by §8.2 step 5 (e.g. `$`, `%`, `!`, `?`, `&`, `,`, `*`) pass silently — they survive in the display and disappear in the handle, with no diagnostic.** |
| `TERSE029` | Error | **Reference `@` in disallowed position.** Fires ONLY when `@` appears as a container-name segment (`# @Foo`) OR as the LEFT side of `: ` in an identifier-attr (`(@bar: 5)`). NEVER fires when `@` opens a reference value — references are legal in three positions: bare-reference object line, flag-attribute value, and identifier-attr value. |
| `TERSE030` | Error | **Unescaped `"` outside a legal start-of-string or string-close position.** Triggered when a `"` appears mid-attribute, mid-value, or after a closing `"` followed by non-separator text. The two legal positions are attribute-start (after `(`, `;`, or `: ` with optional whitespace) and the matching close of a string opened in such a position. Inside a quoted string, `\"` is the escape for a literal `"`. |
| `TERSE031` | Error | **Handle collision.** Two siblings with different display names normalize to the same handle. Same-display re-declarations merge; different-display collisions are rejected so authoring mistakes don't silently merge into an existing node. |
| `TERSE032` | Error | **Placement anchor unknown or not a sibling.** Fires when a `[BEFORE name]` / `[AFTER name]` directive names an anchor that does not resolve to a sibling of the directed line under the same parent. Non-fatal: the bad placement is skipped, the line is placed by default insertion rules, other placements in the batch continue. |
| `TERSE033` | Error | **Placement cycle in declaration.** Fires when a batch of placements contains a cycle — e.g. `A [AFTER B]` together with `B [AFTER A]`. Non-fatal: the cycling placements are skipped; other placements in the batch continue. |
| `TERSE034` | Error | **Multiple placement directives on one line.** Fires when a tail contains more than one of `FIRST` / `LAST` / `BEFORE` / `AFTER` on the same line (e.g. `[FIRST; AFTER x]`). At most one placement directive is permitted per tail. |
| `TERSE035` | Error | **Placement combined with removal.** Fires when a placement directive shares a tail with `REMOVED` — the two intents contradict. Use one or the other. |
| `TERSE036` | Error | **Parenthesized directive-argument form is invalid — directives use the `[...]` tail.** Fires on `WAS(x)`, `AS(x)`, `WHERE(x)`, `WHEN(x)`, bare-trailing `APPEND "x"`, or a bare CAPS directive keyword after a query path outside the `[...]` tail. Use the tail: `[WAS x]`, `[AS x]`, `[WHERE x]`, `[APPEND "x"]`, etc. |
| `TERSE037` | Error | **`.#` / `.##` depth markers in a query path are invalid — use `[DEPTH n]`.** Fires when a query path contains `#` / `##` / `###` at any position. Pointer text: "depth bounds live in [DEPTH n]". |
| `TERSE038` | Error | **DEPTH combined with MOVED.** Fires when a query tail contains both `DEPTH n` and `MOVED`. A depth-capped MOVED would silently discard descendants below the cap; the combination is rejected instead. |
| `TERSE039` | Error | **Empty directive tail `[]`.** Fires when a `[...]` tail contains no directive segments. A trailing `[]` on a line is a hard error, not silently ignored, so a display name that happens to end in bracketed text fails safely instead of being reinterpreted as an empty tail. |
| `TERSE040` | Error | **Unknown directive keyword in tail.** Fires when the first token of a segment inside a `[...]` tail is not a recognized directive keyword. Same safety reasoning as TERSE039. |
| `TERSE041` | Warning | **Declaration name ends in a directive-call-like pattern (`... WAS(`); likely unintended.** Fires when a declaration name's final token equals a directive keyword (`WAS`, `AS`, `WHERE`, `WHEN`, `APPEND`, `REMOVED`, `MOVED`, `NEW`, `FILL`, `MERGED`) and is immediately followed by `(`. Non-blocking: the declaration is accepted as-is. |
| `TERSE042` | Error (non-fatal) | **Mixed prefixed (`+`/`-`) and unprefixed attributes in one list.** The attribute list applies NO change; existing attributes on the target are untouched. Processing continues: the line's structural effects survive (the node is still created/navigated if new, its children and subsequent lines still apply). Pointer text: "mixed +/- and bare attributes — prefix all (MODIFY), prefix none (REPLACEMENT), or add [MERGED]". Suppressed when the same line's tail carries `[MERGED]`. |
| `TERSE043` | Warning | **Dangling reference resolved.** Fires when a `[REFERENCES]` directive or `@`-path follow names a target that is absent from the state (the referent was removed, renamed, or never existed). The reference contributes no state to the result; the query proceeds and other results are unaffected. Parse/apply time never emits TERSE043 — a declaration may legitimately reference state that arrives later in the same session. |
| `TERSE044` | Error | **Malformed `CONTAINS` argument.** Fires when the `CONTAINS` tail directive is missing its argument, uses an unquoted argument, or supplies multiple strings in a single segment. `CONTAINS` requires exactly one quoted string per segment; use `[CONTAINS "a"; CONTAINS "b"]` for conjunctive substring matching. Fatal at the containing unit like other tail malformations. |
| `TERSE045` | Warning | **Duplicate TEXT payload on container — last declaration wins.** Fires when a container carries two or more non-append TEXT payloads (a quoted single-line payload followed by a triple-quoted block, two blocks, or the same container re-declared with a fresh payload). Only the last payload survives; the earlier ones would otherwise disappear with zero diagnostics. Non-blocking (mirrors `TERSE014` duplicate-identifier semantics). Pointer text: "add `[APPEND]` to the later payload to keep both." An `[APPEND]` tail on the second payload — pre-block (`## Name [APPEND]` on the header), post-block (`""" [APPEND]` on the close), or single-line (`[APPEND "text"]`) — is the fix; appended payloads are not counted as duplicates. |
| `TERSE_QUERY_ERR` | Error | **Generic query-evaluation error.** Catch-all for invalid directive combinations (e.g. REFERENCES + CONTAINERS) and other runtime query failures that do not fit a more specific code. Emitted at query-evaluation time. Also raised for query-position APPEND (`? path APPEND ...`) — APPEND is a container-level directive only. |
| `TERSE_SYS_001` | Error | Implementation-emitted system-level error (I/O failure, lock timeout, missing file, etc.). Intentionally non-descriptive in the diagnostic envelope; full detail goes to the implementation's host log. The AI's response policy is to notify the user. **Not part of the language grammar** — this code is reserved for runtime conditions emitted by conforming tools, never produced by parsing or validating TERSE source. |
