# TERSE 0.3.0 State Language Specification

> **Reading note.** For operators and agents, use **[TERSE.md](TERSE.md)** —
> a written-form guide with terse-ific examples. This document is the
> normative reference; `syntax/` carries the implementer contract.

## Core Philosophy

TERSE represents hierarchical state with clear separation between structure
(containers), entities (objects), and properties (attributes). State is
human-readable, token-efficient, and designed for AI systems to easily
read and write.

**Design Priority: AI & Human-First, Machine-Second**

TERSE prioritizes cognitive clarity and natural language. Machine
accessibility is provided through normalization rules where needed, not by
constraining human expression.

---

## Directive Tail `[...]`

Every container, object, or query line may end with **one** bracketed
directive tail, sitting at the absolute end of the line (after name,
after `(attrs)`, after any `@reference`). One tail per line.

### Grammar

```ebnf
DirectiveTail = "[" DirectiveSeg { ";" DirectiveSeg } "]" ;
DirectiveSeg  = CAPS_KEYWORD [ WS1 ArgText ] ;
ArgText       = (* verbatim bytes up to the next TOP-LEVEL ";" or "]".
                   Scan is quote-aware (";"/"]" inside "…" are bytes)
                   and bracket-nesting-aware (balanced "[…]" pairs
                   inside ArgText — e.g. Its["max hp"] — are
                   consumed as bytes.) *) ;
```

- Only the **first** token of a segment is a keyword; everything after
  the first whitespace is argument text. `[BEFORE MOVED Archive]`
  anchors before a sibling *named* "MOVED Archive".
- Keywords are ALL CAPS and case-sensitive.
- Empty `[]` is TERSE039. Unknown first token of a segment is TERSE040
  ("unknown directive"). Both are loud by design: a display name
  ending in bracketed text fails safely.
- Parenthesized directive-argument forms (`WAS(Old)`, `AS(New)`,
  `WHERE(cond)`, `WHEN(spec)`, bare `APPEND "text"`) are not valid;
  they emit TERSE036. Directives use the `[...]` tail:
  `[WAS Old]`, `[AS New]`, `[WHERE cond]`, `[WHEN spec]`,
  `[APPEND "text"]`.
- **WHERE** internal parentheses stay: `[WHERE (Its.a OR Its.b) AND Its.c]`
  — expression grouping, not argument delimiting.

### Directive Inventory

| Directive | Args | Legal on |
|---|---|---|
| `WAS name` | old name | container/object declaration |
| `REMOVED` | — | container/object declaration; decl-command query (standalone — no companion directives; `-name` prefix shorthand retained on declarations) |
| `APPEND "text"` | quoted string | container declaration |
| `FIRST` / `LAST` (bare) | — | container/object declaration; decl-command query (placement) |
| `FIRST n` / `LAST n` | positive integer | pure query; decl-command query (match-set slice) |
| `BEFORE name` / `AFTER name` | sibling name | container/object declaration; decl-command query |
| `MOVED`, `NEW`, `FILL`, `AS name` | see §Declarative Commands | decl-command query (`? path [...]`) |
| `MERGED` | — | container/object declaration; decl-command query |
| `WHERE expr`, `WHEN spec`, `REFERENCES`, `CONTAINERS`, `DEPTH n`, `CONTAINS "text"` | see §Queries | query tail |

Compatibility: placement composes with MOVED/AS/attribute mutations;
placement + REMOVED is TERSE035; at most one placement directive per
tail (TERSE034); DEPTH + MOVED is rejected (TERSE038). Slicing
(`FIRST n` / `LAST n`) composes with MOVED/NEW/FILL/AS and with
WHERE/WHEN/CONTAINS/DEPTH; at most one slice directive per tail
(`FIRST n` + `LAST n` together is TERSE_QUERY_ERR). Bare placement
`[FIRST]` / `[LAST]` in pure-query position (no landing container) is
TERSE_QUERY_ERR — placement requires a declarative position.

### Directive Keywords in Name Position

Directive keywords are ordinary text in name position. `# State
Example TEST(attribute)` is a container named "State Example TEST"
with attribute `attribute`. Reserved future directives `FUZZY`,
`LINQ`, `AUTONUMBER`, `MORE`, `ALL_OBJECTS`, `ALL_CONTAINERS`,
`SOURCE` are rejected **only as tail keywords** (TERSE023).

TERSE041 (warning): when a declaration name's final token matches a
directive keyword (`WAS`, `AS`, `WHERE`, `WHEN`, `APPEND`, `REMOVED`,
`MOVED`, `NEW`, `FILL`, `MERGED`) and is immediately followed by `(`,
the parser emits TERSE041 — "declaration name ends in a
directive-call-like pattern (`... WAS(`); likely unintended". The
declaration is still accepted. Trailing bare `REMOVED` / `APPEND`
tokens after a `)` hit TERSE003 (invalid content after `)`); the
TERSE003 message mentions the tail.

### Legal Positions of `[` and `]`

Bracket characters `[` and `]` are legal in exactly three positions
(mirroring §11c for `@`):

1. **Attribute-list bracketed names** inside `(…)` — the multi-word
   mutation form `-[under review]`, `[multi word]`.
2. **`Its["…"]` in WHERE arguments** — expression-grouping syntax.
3. **The directive tail** — `[FIRST]`, `[WAS Old]`, `[DEPTH 2]`, etc.

All other bracket uses are errors: `[` and `]` join the TERSE028
forbidden set for identifier positions (container names, object
names, identifier-attr keys, reference path segments). Inside `(…)`
flag text and quoted strings they remain permissive bytes per §11a
(the character class of an attribute slot does not change).

---

## Ordering

> Companion sections: §Directive Tail (grammar for the tail carrying
> placement directives), §Semantic Rules — Mutation Semantics
> (attribute-level ordering).

### Order Is State

TERSE is ordered by definition. Sibling order is kind-scoped: each
parent maintains two independent ordered runs — an **object-run** and
a **sub-container-run**. Order within each run is state; order across
kinds is fixed by the grammar (objects always emit before sub-
containers under the same parent). This is the "dual vertical ordering
axis": objects ordered among objects, sub-containers ordered among
sub-containers.

- Parse → serialize preserves authored order within each kind-run
  exactly. Implementations MUST NOT sort or canonicalize order
  within a kind-run.
- Query results emit matches in state order within their kind-run.
- No operation moves an item that was not explicitly directed to move.
- The canonical container body layout is: header (+ attrs) → TEXT →
  objects (ordered run) → sub-containers (ordered run). Legacy inputs
  containing bare parent-header reopens still parse (bare mention
  merges; the sub-container's objects join the parent's object-run in
  encounter order) and emit in the canonical layout.

The flat-file grammar cannot express object-after-container without a
bare-reopen serialization hack: a human or AI inserting a container
header above an object line reparents that object BY GRAMMAR. The
state model agrees with the grammar rather than fighting it.

### The Placement Channel

Every container or object line carries two independent channels:

| Channel        | Syntax  | Carries       | Default   |
|----------------|---------|---------------|-----------|
| Attributes     | `(...)` | what it is    | unchanged |
| Directive tail | `[...]` | what to do    | nothing   |

Placement directives occupy the directive tail (see §Directive Tail).
A bare mention (`compile`) touches neither channel: attributes
intact, position intact.

### Declaration and Target

Every TERSE text is a **declaration** applied to a **target** state.

- **Empty target.** Reading a state file is applying a declaration
  to an empty target: nothing stands, so written order IS the order.
  The file is the state.
- **Live target.** Through the command channel, the target is
  standing state: bare line order is *descriptive*, never
  *prescriptive*. Changing standing order requires a signal.

One law covers both cases: **silence defers to what stands.** A bare
mention preserves standing attributes; bare order preserves standing
order; on an empty target nothing stands, so the declaration is the
state — order included. A bulk attribute patch that lists existing
items in arbitrary order therefore never scrambles state.

### Placement Directives

Assertions of target position. Anchors name a **sibling** — same
parent — by its name alone; names are unique per parent, so no path
is needed.

```terse
# Support.Triage
outage 4412 [FIRST]
password reset 4406 [LAST]
billing dispute 4409(escalated) [AFTER outage 4412]
## Returns Desk [BEFORE Circulation]
```

Rules:

- `[FIRST]`, `[LAST]`, `[BEFORE name]`, `[AFTER name]`. No other
  placement forms.
- Placement is **kind-scoped**. `[FIRST]` / `[LAST]` mean first /
  last within the item's own kind-run (object among objects,
  container among containers). `[BEFORE name]` / `[AFTER name]`
  anchors MUST name a **same-kind sibling** — objects anchor to
  objects; containers to containers. A cross-kind anchor is
  TERSE032, same as an unknown-name anchor.
- Directives are **assertions**, not move commands. They are
  idempotent: reapplying a declaration yields the same state. Delta
  operations ("up one") do not exist — they are non-idempotent and
  retry-unsafe.
- The anchor MUST resolve to a same-kind sibling of the directed
  line. Unknown / non-sibling / cross-kind anchor → TERSE032.
- At most one placement directive per line (TERSE034). Placement
  composes with other tail directives (`[AFTER fetch; MOVED]`) and
  with attribute mutations on the same line. Placement combined
  with removal is TERSE035.
- Applies identically to object lines and container lines *within
  their respective kind-runs*.

### The Run Rule

Lines sharing an identical placement target form a **run**, kept in
declaration order:

```terse
# Runs.build_2114.Steps
lint [FIRST]
typecheck [FIRST]
// result: lint, typecheck, <rest unchanged>
```

All `[FIRST]` lines land as one block at the top, in the order
written; several `[AFTER x]` lines land as one contiguous block after
`x`. This is the only context where declaration order is meaningful
— the shared signal promotes it.

#### Exhaustive Reorder

Tagging every sibling `[FIRST]` makes the run the complete order:

```terse
## Holds
card 88231 [FIRST]
card 90417 [FIRST]
card 77502 [FIRST]
```

The listing now reads exactly in the order written. Untagged siblings
keep their relative order below the run. Reordering never removes;
removal has its own syntax.

Root-level containers reorder the same way — declaration lines at
depth one are siblings under root:

```terse
# Agents [FIRST]
# Runs [FIRST]
# Artifacts [FIRST]
```

Contents of each container are untouched.

### Insertion Defaults (new items)

A new item carrying no placement directive is inserted into its own
kind-run:

1. If the declaration line directly above it is a **same-kind
   sibling**, insert immediately after that sibling ("anchor above")
   within the kind-run.
2. Otherwise, append to the end of the item's own kind-run
   (objects → end of object-run; containers → end of container-run).

**Corollary (file-as-command, WYSIWYG total).** New items chain after
the line above them within their kind-run, and objects always precede
sub-containers under a given parent — so a complete state file is
itself a valid declaration: applied to an empty target it reproduces
itself exactly, order included, with no directives; applied to an
identical target it is a no-op.

### TEXT Position (normative)

At most one TEXT payload per container. The payload EMITS immediately
after the container's header line, before any objects.

Input stays lenient: a text line (single-line sugar or triple-quoted
block) anywhere in the container's direct body binds to that
container (grammar rule: text binds to the innermost open container).
Duplicate TEXT payloads are last-wins with TERSE045 (warning).

Emitted source MUST NOT contain repeated bare parent headers to
encode ordering. Legacy inputs with bare parent-header reopens still
parse (the bare mention merges; the sub-container's objects join the
parent's object-run in encounter order) and emit in the canonical
layout. Query-result ancestor-context headers are a different
mechanism — they annotate ancestry, not order.

### Resolution Algorithm (per declaration)

1. Apply removals.
2. Collect all placement directives; partition them by the subject's
   kind (objects → object-run resolution; containers → container-run
   resolution).
3. Resolve each kind-run as one batch: unknown / cross-kind / non-
   sibling anchors → TERSE032; cycles (`A [AFTER B]`, `B [AFTER A]`)
   → TERSE033; same-target runs keep declaration order.
4. Existing items without directives do not move.
5. New items insert per Insertion Defaults (within their own kind-run).
6. Unmentioned items never move.

### Attribute Ordering

Attribute order within a `(…)` list is state and preserves through
parse → serialize. Variables (identifier attributes) AND markers
(named flags) upsert **in place**; raws (anonymous slots) always
append and cannot be targeted in-language. New attributes append at
the back; REPLACEMENT mode (redeclaring the list) is the attribute
reorder mechanism. **There are no attribute-level placement
directives** — the tail is for line-level directives only.

### Worked Examples

**1. Bulk patch, scrambled order → no reorder** (the trap case).

State:

```terse
# Orchestrator.Runs.build_2114
fetch(status: done; elapsed: 41)
compile(status: running)
test(status: queued)
publish(status: queued)
```

Declaration:

```terse
# Orchestrator.Runs.build_2114
publish(status: queued; gated)
compile(status: done; elapsed: 187)
```

Attributes updated; order remains fetch, compile, test, publish.

**2. Surgical move.**

Declaration against the state above:

```terse
# Orchestrator.Runs.build_2114
test [FIRST]
```

→ test, fetch, compile, publish.

**3. Block insertion (run rule, new items).**

State:

```terse
# Orchestrator.Runs.build_2115.Steps
fetch(status: done)
compile(status: queued)
publish(status: queued)
```

Declaration:

```terse
# Orchestrator.Runs.build_2115.Steps
lint(status: queued) [AFTER fetch]
typecheck(status: queued) [AFTER fetch]
```

→ fetch, lint, typecheck, compile, publish.

---

## Iron Rule and Lenient Escalation

**Iron rule.** In any state storage or round-trip path, the **only**
modification permitted to display strings is whitespace normalization:

- collapse runs of whitespace inside display NAMES into a single space,
- drop newlines and indentation that survive parsing,
- normalize line endings,
- strip leading whitespace from BOL-`@` reference-object lines on
  storage.

Quoted-string bodies preserve internal whitespace verbatim. Every
non-whitespace character of the original source survives, byte-for-byte,
into the round-tripped output — except when the entire containing unit
is dropped per the lenient escalation policy below. The normative
identifier (e.g. `New_York` from `New York`) is derived on demand and
NEVER overwrites the display name.

**Sub-token character swallowing is forbidden.** A bad `@`, `$`, `%`,
or other byte is NEVER eaten and parsing continued. The unit of
recovery is *attribute / object / container*, never characters within
them.

**Lenient escalation policy.** Drop at the largest unit the parser can
identify cleanly using only its well-defined token boundaries (`;`,
balanced `(...)`, line endings). No skipping arbitrary text to "find"
the boundary; if the boundary cannot be seen, escalate.

| Error location | Action | Diagnostic |
|---|---|---|
| Inside a single attribute, attribute boundaries still detectable (next `;` or the closing `)`) | Drop just that attribute as a unit; keep the rest of the list and the line | Standard error |
| Boundary detection breaks within an attribute list (unbalanced parens, missing `)`, EOL with paren depth > 0) | Drop the entire object/container line; emit `TERSE001` | Standard error |
| In an object's non-attr syntax (name, line shape) | Drop the entire object line + any state under it | Standard error |
| In a container's non-attr syntax (the `# Foo` header itself, or the `## Foo` sub-container header) | Drop the container **and its entire subtree** until the next valid container header at depth ≤ the bad one's | Distinct severity ("you messed up bad") |
| In a container's attribute list (`# Foo(bad-attr)`) | Container header itself is OK; apply the attribute rule above | Standard error |

**Container-cascade scope.** When a container header fails, that
container's subtree drops. Sibling containers (later containers at the
same or shallower depth) re-anchor a fresh good tree. The parser
maintains a depth-stack; on a container header failure it pops the
stack to (bad's depth - 1) and skips state lines until the next valid
header at depth ≤ bad's.

**Diagnostic-message contract.** When a TERSE028 fires, the diagnostic
MUST quote the original byte sequence verbatim — the user has to see
what they wrote. The lexer NEVER mutates the source bytes.

**Whitespace lenience around attrs and directive tail.** As an
extension of the iron rule's whitespace-normalization sanction,
implementations MUST silently accept two forms of superfluous whitespace
adjacent to structural punctuators (no diagnostic; the name is not
mutated apart from the trim):

1. Trailing whitespace between a name and a following `(attrs)` block.
   `# Places (all cool)`, `# Places\t(all cool)`, and
   `# Places   (all cool)` all parse as a container named `Places`
   with a flag attribute `all cool`. Applies uniformly on container
   headers, object lines, and query / declarative-command lines.
   Internal name whitespace is preserved (`## 4412 outage (open)`
   yields the name `4412 outage`).
2. Missing whitespace between the closing `)` of an attribute list
   and a following directive tail `[...]`. `# Places(all cool)[MOVED]`
   parses identically to the canonical `# Places(all cool) [MOVED]`.

Emission is always canonical: `Name(attrs)` (no space) for the header
punctuation, and `) [TAIL]` (single space) between attrs and the tail.

The bare-name / no-attr-list form (`Places[MOVED]`) is NOT covered by
rule (2): a directive tail directly adjacent to a bare name is
ambiguous with any future name-with-brackets extension. Producers must
insert the space in that case (`Places [MOVED]`).

---

## Basic Structure

### Hierarchy with # Markers

Containers define hierarchy and are marked with `#` symbols:
```terse
# Top Level Container
## Second Level Container
### Third Level Container
#### Fourth Level Container
```

The number of `#` symbols determines depth. Containers can contain other containers and objects.

### Objects

Objects exist under containers and have no `#` marker:
```terse
# Characters
## Kell
health
equipment
current thought
```

Objects can have attributes in parentheses:
```terse
# Characters
## Kell
health(hp: 25; max hp: 80; wounded)
equipment(sword: +3; shield: +1)
```

---

## Naming

**Names can contain spaces** (1-4 words recommended, telegraphic style):
```terse
# Complex Study 2
## Test Subject 23
status effects
current location
```

### Naming containers, objects, and identifier attributes

Names can be any natural-language string in any script. They'll be turned
into code-handles for programmatic access (WHERE, WHEN, host-language
attribute access), so it pays to be aware of the conversion — but don't
sacrifice expressiveness. Save heavy punctuation for attribute *values*,
where it's freely allowed.

**Don't use these characters in names** — they're TERSE syntax and will
cause the line to be rejected with TERSE028:

    (  )  ;  "  #  @  .  [  ]

…and the two-character sequence `: ` (colon followed by space).

**Use freely:** letters of any script, digits, spaces, hyphens,
apostrophes, underscores, and most punctuation (`!`, `?`, `$`, `%`, `&`,
`*`, `,`, etc.). The internal handle is derived as follows:

- Spaces become underscores: `dragon name` → handle `dragon_name`
- Hyphens become underscores: `Stop-sign` → handle `Stop_sign`;
  `high-quality item` → handle `high_quality_item`
- Apostrophes and other non-identifier punctuation are dropped:
  `O'Brien's farm` → handle `OBriens_farm`
- Names starting with a digit get an underscore prefix: `42 ways` →
  handle `_42_ways`

The display always shows what you wrote. The handle is what programs see.
You never have to type or maintain the handle — it's recomputed every
time it's needed.

**Best practice:** keep names plain text where you can; put punctuation,
decimals, complex strings, and quoted content in attributes (which are
permissive). But don't shy away from expressive names like `Sunny Day
Cafe`, `Joe the Wonder Dog`, or `42 thieves` — those work great. Just
avoid the syntax characters listed above.

**Examples:**

```terse
# Valid Names
New York
O'Brien
high-quality widget
Jean-Paul's notes
Trial 2024 Results
step_00_first
Bad$Name              ✓ display preserves '$'; handle is BadName
Profit?               ✓ display preserves '?'; handle is Profit
$2 339                ✓ display preserves '$' and the space; handle is _2_339
Joe is &1             ✓ display preserves '&'; handle is Joe_is_1

# Invalid Names (rejected with TERSE028)
Joe is #1             ❌ '#' is forbidden — it's the depth marker
Foo.Bar               ❌ '.' is forbidden — it's the path-shortcut separator
user@domain           ❌ '@' is forbidden — it introduces references
Foo: Bar              ❌ ': ' is forbidden — it's the attribute discriminator
```

### Naming Recommendations

**Keep names concise and telegraphic:**
- ✓ Good: `participant id`, `age group`, `status effects`
- ✗ Avoid: `unique identifier for the participant`, `demographic age grouping category`

**Start with letters, not digits:**
- ✓ Recommended: `Trial 2024`, `step_00_first`
- ⚠ Works but less clean: `2024 Trial`, `00_first`

Names starting with digits will be normalized with underscore prefix (see Machine Normalization below).

### Uniqueness and Intrinsic Nature

**CRITICAL: Object names must be unique under each container.**

A strong practice is making intrinsic properties part of the object name:

```terse
# Good //Unique, descriptive names
small granite rock
large granite rock
brass RGB lamp (blue light)

# Problematic //Higher collision risk
rock(granite; small)      // 'granite' and 'small' are intrinsic to this rock
lamp(brass; RGB; blue)    // Is the lamp blue or is the light blue?
```

This reduces collision chances while properly describing objects, often removing the need for additional attributes.

**For many objects of a "type," use identifiers as names:**
```terse
# Employees
293849(name: John Doe; department: Engineering)
9039483(name: Sarah Conway; department: Sales)
```

### Names Should Read Naturally

Names should read unambiguously as if in a sentence:
```terse
Red 1967 Stratocaster Guitar(missing E string)
Blue 1967 Stratocaster Bass(dirty; needs tuning)
Don't enter
O'Brien's team
```

---

## Machine Normalization

For programmatic access (host-language property access, predicate queries, etc.), names are normalized to valid identifiers.

### Normalization Rules

**Applied to containers, objects, and identifiers** (left of `:` in attributes):

1. **Spaces** → underscore (`_`)
2. **Hyphens** → underscore (`_`)
3. **Apostrophes** → dropped
4. **Other non-identifier punctuation** → dropped
5. **Starts with digit or other non-letter** → prefix with underscore (`_`)

### Normalization Examples

```
Display Name              →  Machine Identifier
─────────────────────────────────────────────────
"New York"                →  New_York
"O'Brien"                 →  OBrien
"high-quality item"       →  high_quality_item
"Don't enter"             →  Dont_enter
"Jean-Paul's notes"       →  Jean_Pauls_notes
"Stop-sign"               →  Stop_sign
"Trial 2024 Results"      →  Trial_2024_Results
"2024 Trial Results"      →  _2024_Trial_Results
"00_first"                →  _00_first
```

### Language Compatibility

Normalized identifiers follow the pattern `[A-Za-z_][A-Za-z0-9_]*` and are valid in:
- Python
- JavaScript
- C#
- Most modern programming languages

---

## Attributes

Attributes are atomic properties/qualifiers in parentheses.

**KEY CONCEPT:** Attributes are generally mutable and removable. If a property is intrinsic and permanent, it should be part of the object name instead.

### Semicolons Separate Attributes

**Always use semicolons (`;`) to separate attributes:**
```terse
object(attr1; attr2; attr3)
thing(name: value; flag; another: value)
```

Semicolons work cleanly with spaces, colons, and other characters in values.

### Simple Flags

Single-word descriptors without values:
```terse
status(wounded; poisoned; exhausted)
Sword of Pain(enchanted; cursed; magical)
```

### Named Values (Machine-Accessible)

**CRITICAL:** Identifiers can only appear as an attribute (within the parentheses after the object or container) 

**Use colon (`:`) to create machine-accessible identifiers:**

```terse
# Machine-readable
health(hp: 25; max hp: 80)
stats(level: 5; class: fighter; experience: 2500)
location(city: New York, NY; district: Manhattan)
```

**The colon is the signal:** Identifiers with colons are accessible in `[WHERE …]` and other programmatic queries.

**Identifiers can contain spaces:**
```terse
person(participant id: P847; age group: 25 to 34; birth year: 1998)
```

### Identifier Value Types

Values after the colon (`:`) in identifier attributes are typed. The
lexer tries each type in priority order; if none match, the value is
a **string** equal to the raw text with surrounding whitespace trimmed.

**Supported Types:**

| Type | Format | Examples |
|------|--------|----------|
| `bool` | `true` / `false` | `active: true`, `verified: false` |
| `int` | Whole number (optional +/- prefix) | `hp: 25`, `damage: +3`, `penalty: -5` |
| `float` | Decimal number | `accuracy: 0.94`, `ratio: 3.14` |
| `datetime` | `MM/DD/YYYY`, `YYYY-MM-DD`, or `YYYY-MM-DDTHH:MM[:SS]` | `completed: 03/15/2024`, `when: 2026-07-08`, `at: 2026-07-08T14:30` |
| `string` | Quoted text OR unquoted fall-through | `name: "John"`, `class: fighter`, `location: New York, NY` |

**Parsing Priority:** bool → int → float → datetime → string

**Sign Prefix Handling:**
- `+` or `-` followed by digits is parsed as an integer
- `damage: +3` → integer value 3
- `modifier: -5` → integer value -5

**Unquoted strings.** After `: `, a value that fails to lex as bool /
int / float / date is a **string** equal to the trimmed raw text.

```terse
stats(level: 5; class: fighter)        // fighter is the string "fighter"
location(city: New York, NY)           // string "New York, NY"
label(color: red flag)                 // string "red flag"
```

- Typed-lexing priority is unchanged: `count: 5` is int, `on: true` is
  bool, `when: 2026-07-08` is date. To force the string reading, quote
  it: `count: "5"`.
- Character restrictions unchanged: an unquoted value still cannot
  contain `;`, `)`, a quote opening mid-run, or the `: ` sequence.
- Equality: `class: fighter` ≡ `class: "fighter"` — same value, same
  type. Renderer MAY emit either form; it MUST emit the quoted form
  whenever the unquoted spelling would lex differently (leading /
  trailing space, looks like another type, contains restricted
  characters).

**Remember:** Flags (no colon) can be any descriptive text. Both flags
and unquoted-string values accept a broad character class; the
identifier KEY (left of `: `) is subject to the identifier rules
(§Naming).

**One raw string per object (doctrine note, non-normative).** A
single raw quoted string is self-evidently typed by context (a
headstone's string is its inscription). At two or more, promote: give
each a key (`inscription: "..."; epitaph: "..."`) or move description
into the name. No diagnostic — this is style guidance.

### Raw Values (Human-Readable Only)

**Values without identifiers are human-readable but are not easily machine-accessible:**

```terse
# No machine access to individual values
Confidence(0.95; "everything nailed down"; verified)
Trial(28; "control"; 0.94)
```

Humans understand from context. The system can parse them, but they don't have named properties for predicate queries.

### Mixed Attributes

Combine flags, named values, and raw values freely:

```terse
# Mixed style
sword(damage: +3; enchanted; two handed; cursed)
status(hp: 40; wounded; poisoned; active)
Confidence(0.95; "high quality"; verified: true; rating: excellent)
```

**Rule of thumb:**
- **Need it in a `[WHERE …]` query?** → Use `identifier: value`
- **Just describing for humans?** → Raw value is fine

### Values in Attributes

**Plain attribute values** (flags and raw values) are loose: they may contain almost any character — `#`, `.`, `:`, `%`, `$`, `*`, etc. — without quoting. The structural delimiters that still terminate them are:
- Semicolon `;` — attribute separator
- Unescaped parentheses `(` / `)` — structural delimiters
- Unescaped quote `"` — string delimiter (see *Where `"` may appear* below)
- The two-character sequence `: ` (colon followed by a space) — identifier-value pair discriminator (see below)

Unquoted values can contain most characters except `;`, `()`, `"`, and the `: ` (colon-space) sequence.

**The `: ` (colon-space) discriminator.** Inside an attribute, the first occurrence of a colon followed by a space (`: `) outside any quoted string marks the boundary between an identifier-variable name and its typed value. Everything before that `: ` is the identifier name (must conform to the identifier character rules above); everything after the space is the value (must conform to *Identifier Value Types*). If no `: ` pattern is present, the entire attribute is a flag or raw value with no character restrictions beyond the structural delimiters listed above. A bare `:` not followed by a space is a literal character — so `at 12:00`, `version 1.2.3`, `ratio 3:1`, and `id #1234` are all valid flag attributes.

**Where `"` may appear.** The double-quote character `"` is restricted to two positions: at the start of a quoted-string attribute (immediately after `(`, after `;` with optional whitespace, or after `: ` for an identifier value), and as the matching close of such a string. Anywhere else, `"` is a parse error (`TERSE030`). Inside a quoted string, `\"` remains the escape for a literal quote. After a closing `"`, the next non-whitespace character must be `;`, `)`, or end of line.

```terse
# Valid unquoted values
coordinates(40.7128, -74.0060) //note this is ONE attribute
price($24.99)
ratio(3:1)         // flag — bare ':' (no following space) is a literal char
ratio(3 to 1)      // also valid; both forms read fine
percentage(95.5%)
schedule(at 12:00) // flag with a literal colon
version(1.2.3)     // flag with literal dots
id(#1234)          // flag with literal '#'
```

**Quoted strings** for values containing spaces or special characters:
```terse
message(text: "She said \"hello\" to me")
path(location: "C:\\Users\\Name\\file.txt")
```

**String escaping:** Use C#/JavaScript style with backslash (`\`):
- `\"` for quote
- `\\` for backslash
- `\n` for newline (if needed)

#### DON'T — plain attribute character rules

| You wrote | Diagnostic | Why / Fix |
|-----------|-----------|-----------|
| `(it's a "string")` | `TERSE030` | The opening `"` is mid-attribute (after unquoted text), not at attribute-start. To embed a literal `"` inside text use `\"` inside a properly opened quoted string: `("it's a \"string\"")`. |
| `(name "John")` | `TERSE030` | Same rule — `"` after an unquoted run is rejected. Use `(name: "John")` or `("John")` as a raw-value attribute. |
| `(text: "hi" oops)` | `TERSE030` | After a closing `"`, the next non-whitespace must be `;`, `)`, or EOL. Trailing unquoted text is rejected. |
| `(a; b; c with ; inside)` | parse error / wrong shape | An unquoted `;` inside a value terminates the attribute. Quote the value: `(a; b; "c with ; inside")`. |
| `(label: red flag)` | OK | Unquoted string. `red flag` fails to lex as bool/int/float/date, so it is the string `"red flag"`. Quote it — `(label: "red flag")` — to force whitespace preservation or if you want the round-tripped emission to keep quotes. |
| `(label: red)` | OK | Unquoted string `"red"`. Equivalent to `(label: "red")`. |
| `(version 1.2.3)` | OK | A bare `:` without a following space is a literal char. `version 1.2.3` is a single flag attribute, no identifier-value split. |
| `(at 12:00)` | OK | Same — `12:00` has `:` not followed by space, so the whole thing is one flag. Compare `(start: 12:00)` which would be an identifier with value `12:00` — and `12:00` is not a typed value, so it becomes the string `"12:00"`. |

#### DON'T — quote positions

Unescaped `"` is legal at exactly two positions: opening a string at attribute-start (immediately after `(`, after `;` with optional whitespace, or after `: `), and as the matching close. After the close, the next non-whitespace character must be `;`, `)`, or EOL.

| You wrote | Verdict |
|-----------|---------|
| `Good("this is a string"; str: "so am I")` | ✓ Two opens at attribute-start, two valid closes. |
| `("opens here" then trailing words)` | ✗ `TERSE030` — text after the closing `"`. |
| `(it's a "string")` | ✗ `TERSE030` — `"` is mid-attribute, not at start. |
| `(broken "quote)` | ✗ `TERSE002` (unclosed string). Different code from `TERSE030` because the issue is the missing close, not the position. |

---

## TEXT Attribute

**IMPORTANT:** Only containers can have the TEXT attribute and multi-line text content.

Objects can contain string attributes, but not multi-line TEXT.

### Container Text

Text content uses the `TEXT` attribute:
```terse
# Places
## Resort(TEXT: "A beautiful mountain resort with stunning views")

# Documents
## Summary(TEXT: "This document summarizes the key findings")
```

### Display Sugar for Single-Line Text

For convenience, bare quoted text on a single line is shorthand for `TEXT:`:
```terse
# Places
## Resort
"A beautiful mountain resort with stunning views"
```

This is equivalent to `TEXT: "A beautiful mountain resort..."` when used as a single line.

### Multi-Line Container Text

Multi-line text MUST use triple quotes:

```terse
# Document
"""
This is a longer text
that spans multiple lines
and contains detailed information
about the subject matter.
"""
```

**Escapes inside `"""…"""`.** A triple-quoted block has exactly one
escape sequence — the four characters `\"""` (one backslash followed
by three double-quotes) collapse to the literal three-character
sequence `"""`. Every other byte inside the block is literal,
including stray `\`, lone `"`, the two-char sequence `\n`, and the
two-char sequence `\\`. Newlines come from real source line breaks;
there is no escape that produces one. The close-marker scan compares
against the unescaped source line, so a content line of `\"""` (which
lexes to `"""`) never closes the block. An unclosed block emits
`TERSE027` (error). `TERSE026` does not fire inside a block — there
are no "unknown escapes" under the narrowed table, only literal bytes.

#### DON'T — triple-quote text

| You wrote | Verdict |
|-----------|---------|
| Bare `"""` on its own line inside the content | ✗ Closes the block early. Write that line as `\"""` instead. |
| `\\"""` (two backslashes, three quotes) | Read as one literal `\` followed by the four-char `\"""` escape (→ `"""`). If you wanted a literal `\"""` line, that is exactly the right way to write it. |
| Open `"""` with no matching close before EOF | ✗ `TERSE027` (unclosed block). The close marker is `"""` on its own line, ignoring leading and trailing whitespace. |
| Triple-quote block under an Object | ✗ Only Containers may host text content. Move the block to a container or use a quoted-string attribute on the object instead. |
| Treating `\n` inside a block as an escape | ✗ It is two literal characters (`\` and `n`). To get a newline, break the source line. The `\n` escape exists only in regular `"…"` strings (§9a). |
| Treating `\"` inside a block as an escape | ✗ It is two literal characters. Lone `"` is already legal anywhere except as an own-line close marker; no escape is needed for it. |

### Referencing Container Text

Text is referenced like any attribute using the `.TEXT` path:
```terse
link@Places.Resort.TEXT
description@Document.Summary.TEXT
```

---

## References

References use `@` notation with dot (`.`) path separators to point at
a container, object, or identifier-attribute elsewhere in the state.

**Three legal positions:**

1. **Bare-reference object line** — a line whose first non-whitespace
   character is `@`. Optional leading whitespace is stripped on
   storage; no pre-text is allowed before the `@` on this form.
   ```terse
   # Things
   ## Sword
   # Heroes
   ## Hero
   @Things.Sword             // bare-reference object line
      @Things.Sword          // legal; leading ws stripped on storage
   ```

2. **Flag-attribute value** — inside `(…)` an attribute slot may carry
   `[<attr_text> <ws>?]@<path>`. The bytes survive verbatim into the
   flag's display text; round-trip is byte-identical.
   ```terse
   door(east to @Resort.Yard)
   notes(@Documents.Reference)        // bare reference (no pre-text)
   ```

3. **Identifier-attr value** — an identifier-attr's typed-value
   position may carry `[<attr_text> <ws>?]@<path>`. The whole sequence
   becomes the value's display text.
   ```terse
   room(exit: door to @Resort.Hall)
   ```

**NOT legal** (each emits `TERSE029` and drops the unit):

- Container-name segments: `# @Foo`, `## @Foo` — drop container subtree.
- Identifier-attr KEYS (the LEFT of `: `): `(@bar: 5)` — drop slot.

**Email attributes must be quoted** so the `@` is literal text inside
a quoted string, not a structural reference:
```terse
user(email: "joe@example.com")        // @ inside quotes is literal
user(email: joe@example.com)          // unquoted: '@example.com' is
                                      //  a reference; round-trip
                                      //  preserves the @ byte but the
                                      //  parser splits the value.
```

### Reference Syntax

```terse
@Container.SubContainer
@Container.SubContainer.Object
@Container.SubContainer.Object.IdentifierAttribute
```

References can be prefaced with information:

```terse
# Characters
## Kell
current location @Places.Resort
remembering @Characters.Anya
equipped weapon @Items.legendary sword

//And as objects, they can have attributes:

# Relationships
## Kell knows Anya
connection @Characters.Kell
connection @Characters.Anya
```
**CRITICAL RULES:** 
- A reference cannot have additional non-referencing text at the end
- Only ONE reference allowed as the attribute or object

### Reference Integrity — Dangling References

References are pointers, not constraints. The runtime does not
maintain referential integrity between declarations and reference
targets:

- **REMOVED**: references to a removed state are NOT rewritten and do
  NOT block removal. They dangle.
- **WAS (rename)**: references are path-text; a rename does NOT
  rewrite references elsewhere in the state. References written
  against the old name dangle.
- **Resolution of a dangling reference** — via `[REFERENCES]`,
  `@`-path resolution in queries, or any follow operation — yields
  **no state** for that reference plus diagnostic **TERSE043**
  (warning, non-fatal): "dangling reference @path — target absent".
  The query proceeds; other results are unaffected.
- Parse/apply time never errors on danglers: a declaration may
  legitimately reference state that arrives later in the same
  session.

### References with Spaced Names

For clarity, container and object names (and identifier attributes) can optionally be referenced by their machine-friendly name without the space.
(Container and object names (and identifier attributes) must always be mappable to a machine name)

```terse
# Reference Examples
@Places.New York.Central Park
@Characters.Alex Sterling.Inventory
@Study.Test Subject 23.results

# Equivalent
@Places.New_York.Central_Park
@Characters.Alex_Sterling.Inventory
@Study.Test_Subject_23.results
```

### References and readability

```terse
✓ I used @Methodology.xyz_format     // Natural - underscore used and space before '@'
✗ used@Methodology.xyz format        // Awkward but valid
```

**Email attributes must be quoted**

email("joe@abc.com")

#### DON'T — reference placement

References (`@path`) are valid only on **object lines** (as the object identity or trailing on a plain object) and as **attribute values**. Anywhere else emits `TERSE029`.

| You wrote | Diagnostic | Fix |
|-----------|-----------|-----|
| `# @Places` | `TERSE029` | Container names are plain identifiers, not references. Use `# Places` and let objects under it carry the `@` references. |
| `## Resort @Places.X` | `TERSE029` | Same for nested containers. The container header is a name, not a reference target. |
| `(@bar: 5)` | `TERSE029` | The identifier name on the left of `: ` cannot be a reference. Use a plain name and put the reference on the *value* side, or attach it to an object line. |
| `notes(I used @Methodology.xyz)` | OK | A reference embedded in a plain (raw-value/flag) attribute is fine — the `@` lives in the value text, not as the attribute identifier. |

---

## Declarative Navigation Shortcuts

When declaring state, you can use path shortcuts to avoid repeating hierarchy:

```terse
# Characters.Kell
## Health
wounded
poisoned
## Inventory(empty)
lint(in pocket)
## Mind.Memories(confused)
thinking about something
```

This is equivalent to:
```terse
# Characters
## Kell
### Health
wounded
poisoned
### Inventory(empty)
lint(in pocket)
### Mind
#### Memories(confused)
thinking about something
```

**Recommendation:** Use shortcuts at `#` and `##` levels only for clarity.

### How Shortcuts Work

- `# Container.Path` navigates into the path using `.` notation
- `## SubContainer` continues from that context
- Each `#` count is its own navigation depth — re-using a count pops back to that level

**Example:**
```terse
# World.Locations.City
## Downtown
central park
## Harbor
docks

# World.Characters
## Guards
guard 1
```

#### Navigation rule: dot-paths only deepen at the entry depth

A `## D.E` declaration pops the navigation stack to depth 1, then pushes `D` at depth 2 and `E` at depth 3. A subsequent `## F` at depth 2 lands as a sibling of `D` (i.e. as a child of the depth-1 root the dot-path entered), **not** as a sibling of `E` or as a child of `E`.

```terse
# A
## B          // child of A
## D.E        // D child of A, E child of D
## F          // F is a sibling of D — child of A, NOT a child of E
```

The rule: dot-path navigation context applies only to *depth-1* entries. After a depth-2 dot-path declaration like `## D.E`, the active container at depth 2 is `D` (the entry), so the next `##` line lands as a child of `A`. If you actually want `F` under `E`, write `### F` (one deeper than `## D.E`'s tail).

#### Navigation reset to root: `# Bar` after `# Foo`

A new `#` declaration always pops back to the root and starts a fresh subtree. Anything that follows is a child of the new root, not nested under the previous one.

```terse
# Foo
## Deep
under_foo

# Bar          // resets to root — Bar is a TOP-LEVEL container
under_bar      // child of Bar, NOT of Foo or Deep
```

#### Intervening `?` queries don't push onto the stack

A `?` query line inside a declaration places its expansion as a child of the most recent enclosing container, but it **does not** push onto the navigation stack. Subsequent depth markers resume from the stack as it was *before* the query line.

```terse
# A
## B
? Other.Stuff      // expansion lands under B
## G                // G is a sibling of B — child of A, NOT nested under what '?' produced
```

The `?` line is transparent to subsequent navigation. This is what makes "iterate then continue" patterns work cleanly.

#### DON'T — wildcard / depth in queries

| You wrote | Diagnostic | Fix |
|-----------|-----------|-----|
| `? name.#.name2` | `TERSE037` | Depth bounds live in the tail. Use `? name.*.name2` for a mid-path wildcard, or add `[DEPTH n]` at the end. |
| `? Places.##.Bucket` | `TERSE037` | Same — `##` in a query path is invalid. Use `*` for the wildcard slot. |
| `? Places.##` | `TERSE037` | Trailing `.#`/`.##` is invalid. Use `? Places [DEPTH 2]` instead. |
| `? Places [DEPTH 2]` | OK | Directive tail carries depth. |
| `? ${IT}` | `TERSE023` (reserved future) | `${...}` placeholders are reserved for projection. Not legal. |
| `? path.?Id.*` | `TERSE022` | `?Name` iterator path segment is reserved for projection. Use `*` for path-segment wildcards. |
| Depth marker (`##`/`###`/...) followed by whitespace and `?` on the same line | `TERSE012` | Invalid placement form. Drop the leading depth marker — bare `?` is the only legal in-place form; the enclosing container declaration carries the placement level. |

#### DON'T — bare `#` count without a name

A `#` (or `##`, `###`) line with no name is **not** a legal declaration. Depth markers must accompany a container name (or a dot-path). The "navigation reset" effect happens only as a side-effect of declaring a new container at the new depth.

```terse
##                  ❌ Empty depth marker — TERSE013 (state without topic name).
## Reset            ✓ Declares container 'Reset' at depth 2.
```

---

## Comments

Comments start with `//` and are stripped by the parser:

```terse
# Characters
## Kell  // Main protagonist
health(hp: 25)  // Currently wounded
```

---

## Mutations

### Attribute Mutations

**There are TWO MODES of attribute declarations**, determined by prefix usage:

#### 1. REPLACEMENT Mode (Default)

When attributes are declared WITHOUT all having `+`/`-` prefixes, they **completely replace** whatever was there. What you declare IS the state:

```terse
# Characters
## Kell(wounded; hp: 25)
```

This sets Kell's attributes to exactly `wounded` and `hp: 25` — any previous attributes are discarded.

```terse
# World(ending; round)           // replaces ALL existing attributes with exactly: ending, round
health(hp: 25; wounded)          // replaces ALL health attributes with exactly: hp=25 and wounded
```

#### 2. MODIFY Mode

Triggered ONLY when **every** attribute in the list has a `+` or `-` prefix. This surgically adds/removes while leaving unmentioned attributes untouched:

```terse
# World(+saved; -ending)         // adds 'saved', removes 'ending', leaves 'round' and others
health(+hp: 30; -wounded)        // sets hp to 30, removes wounded flag, leaves other attrs alone
```

In modify mode:
- `+flag` adds a flag if not already present
- `+identifier: value` sets/updates the identifier value
- `-flag` removes the flag
- `-identifier` removes the entire identifier (name + value)
- Unlisted existing attributes are preserved

**Mixed prefixed/unprefixed = TERSE042.** The attribute list applies
no change; existing attributes are untouched. Processing continues
(the line's structural effects survive). Add `[MERGED]` to opt into
MODIFY without prefixing every attribute:
```terse
## Kell(+saved; ending)          // TERSE042 — attribute list discarded
## Kell(+saved; ending) [MERGED] // MODIFY — adds 'saved', adds 'ending'
```

#### Explicit MERGED Directive

Use the `MERGED` directive when you want modify/merge behavior without requiring `+`/`-` prefixes on every attribute:
```terse
## Kell(wounded; hp: 25) [MERGED]
```
This adds `wounded` and `hp: 25` to existing attributes without discarding them.

**Remove ALL attributes with empty parentheses `()`:**
```terse
## Kell()
```

**Multi-word mutations MUST use brackets:**
```terse
status(+[very confident]; -[under review])
notes([needs follow up]; -[requires attention]) [MERGED]
```

**Any attribute starting or ending with a `-` or a `+` MUST use brackets:**
```terse
modifier(-[-3 damage])
score(+[+340 Net])
```

#### DON'T — multi-word mutations

| You wrote | Verdict |
|-----------|---------|
| `(+very confident)` | ✗ Two-word value reads as `+very` (a mutation prefix on `very`) followed by stray `confident`. Use `(+[very confident])`. |
| `(-under review)` | ✗ Same — parser reads `-under` and `review` as two attribute items. Use `(-[under review])`. |
| `(-3 damage)` | ✗ `-3 damage` as a flag would parse `-3` as the start of an integer. Use `(-[-3 damage])` to mark "remove the multi-word flag `-3 damage`," or `[-3 damage]` to add it. |
| `(+[multi word])` | ✓ Add a multi-word flag. |
| `(-[multi word])` | ✓ Remove a multi-word flag. |

#### DON'T — mutation modes

Modify mode is triggered **only** when **every** attribute in the list has a `+` or `-` prefix. Mix even one unprefixed attribute and the whole list emits TERSE042 (no attribute change).

| You wrote | Mode | Effect |
|-----------|------|--------|
| `## Kell(+wounded; -healthy)` | modify | Adds `wounded`, removes `healthy`, leaves everything else alone. |
| `## Kell(+wounded; healthy)` | **TERSE042** | Mixed prefixed and bare — attribute list discarded, existing attrs untouched. Fix: prefix all, prefix none, or add `[MERGED]`. |
| `## Kell(wounded; hp: 25)` | replacement | Replaces all attributes. |
| `## Kell(wounded; hp: 25) [MERGED]` | modify | `[MERGED]` forces modify-mode without requiring per-attribute prefixes. |
| `## Kell()` | clear | Empty parens removes all attributes. Not the same as omitting the parens entirely. |

### Object and Container Removal

Use `[REMOVED]` in the directive tail to remove an object or container. This is the preferred, more readable syntax:

```terse
# Inventory
broken shield [REMOVED]
old map(torn; faded) [REMOVED]

# Places
## Abandoned Camp [REMOVED]
```

The `-` prefix shorthand is also supported:
```terse
# Inventory
-broken shield
```

Both forms are equivalent — they generate the same removal command. `REMOVED` works with spaced names, underscored names, and even objects that have attributes.

---

## Formatting Guidelines

### Inline Attributes (Few Attributes)

For 5-7 or fewer attributes, inline formatting is readable:
```terse
character(hp: 25; level: 5; class: fighter; wounded)
```

### Attribute Lists Are Single-Line

An attribute list MUST open and close on a single line. An unclosed
`(` at end of line is a hard `TERSE001` error and the entire line
drops. The lexer does not scan subsequent lines to complete an
attribute list — the closing `)` must appear on the same line as its
opening `(`.

If you have many attributes, write them all on one (long) line. If
you need free-form multi-line content, use a triple-quoted text
block (`"""…"""`).

```terse
# LEGAL — single line.
character(hp: 25; max hp: 80; level: 5; class: fighter; wounded)

# ILLEGAL — TERSE001, line drops.
character(
  hp: 25; max hp: 80
)
```

### Whitespace is Presentational (Within a Line)

Whitespace inside a single attribute list is normalized: runs of
whitespace inside a display NAME collapse to one space; quoted-string
bodies preserve internal whitespace verbatim. Newlines INSIDE an
attribute list are an error (see "Attribute Lists Are Single-Line"
above).

---

## Complete Examples

### Character Example
```terse
# Characters
## Kell Strongman(level: 5; class: fighter; alignment: good)
health(hp: 25; max hp: 80; wounded; poisoned)
current location @Places.Resort
### Equipment
sword(attack bonus: +3; enchanted; two-handed)
shield(defense: +1)
armor plate
### Mind
current thought(urgency high; focused on escape)
#### Memories(confused)
childhood memory
recent events
```

### Study Data Example
```terse
# Experiments.Trial 2024 03
## Subject S042(condition: control; session: 3; consented: true)
performance(correct: 47; incorrect: 3; accuracy: 0.94; reaction time avg: 347.5; improved: true)
metadata(completed date: 03/15/2024; equipment calibrated: true; notes available: false)
### Researcher Notes
"""
Subject showed improved focus during final trials.
Consider for follow-up study.
Notable improvement in reaction time compared to session 2.
"""
```

### Location Example
```terse
# Places
## Central Library(address: 42 Academic Lane, Boston, MA; established: 1898)
"A historic library with extensive archives and reading rooms"
### Floor 2
#### Science Section(capacity: 500 books; current: 472)
seats(available: 12)
### Floor 3
#### Reading Room
status(quiet; occupied; temperature: comfortable)
```

### Multi-Agent Analysis Example
```terse
# Summary
## Agent 323
### findings(confidence: 0.95; citations: 12)
"""
This paper presents groundbreaking work in quantum entanglement.
The methodology is sound and results are reproducible.
"""
### metadata(source: @Papers.Johnson 2024; methodology: @Standards.peer review protocol)
notes(I used @Methodology.xyz_format; verified @Results.statistical_significance)
## Agent 456  
### findings(confidence: 0.87; citations: 8)
"Strong empirical support but limited theoretical framework"
### metadata(contradicts: @Agent_323.findings.theoretical_model; supports: @Agent_323.findings.empirical_results)
```

## Common Patterns

### Container with Attributes
```terse
# Container Name(attribute: value; flag)
```

### Object with Attributes
```terse
object name(property: value; flag; another property: value)
```

### Hierarchical Structure
```terse
# Root
## Branch
### Leaf
object
```

### Object with No Attributes
```terse
# Container
simple object
```

### References in Context
```terse
# Analysis
## Finding 1
based on @Studies.previous_work
contradicts @Agent_042.conclusion
source: @Papers.Smith_2024
notes(I verified @Methodology.standard_protocol)
```

***

## Queries (Read-Only)

Queries are **read-only** — they return matching state without modifying it. Queries always start with `?` and ask the engine for a *partial-but-exact picture of live state*.

### Query Output Contract

Three rules govern every query result. Implementations must satisfy all three.

1. **No shaping.** Queries cannot reformat or relabel state. The output is real state, not a synthesized report. Whatever the query returns is valid TERSE source that could be re-parsed.
2. **Always unioned.** A query call may carry multiple expressions. All matches across all expressions are merged into a single deduplicated result set, ordered hierarchically. There are no per-query labels, metadata wrappers, or synthetic results-container nodes (no underscored "Query Results" wrapper, no per-call header).
3. **Ancestors preserved.** When a match lives below the root, every container along its path is included with its attributes intact, so the result is unambiguous about where each match sits in the tree.

### Basic Query Syntax

```terse
// Whole-state queries
?                      // entire state — every container, every object, all the way down
? *                    // equivalent to '?' (path-wildcard at root + subtree-default fills it in)
? [DEPTH 1]            // entire state capped at one level deep from root
? [DEPTH 2]            // entire state capped at two levels deep from root

// Named queries — return the named node and its full subtree
? Characters.Kell           // Kell + everything under Kell
? Characters.Kell.Health    // Health under Kell + its subtree
? Items.Sword               // any item named Sword
```

**Naming a node returns that node and its full subtree.** This is the default and the most common case. Use modifiers (in the directive tail) to deviate.

### Wildcards and Depth Bounds

TERSE queries use two distinct constructs for two distinct jobs.

- **`*`** — path-segment wildcard. Matches any single container at the path slot it occupies. Works mid-path or trailing.
- **`[DEPTH n]`** — depth bound on the matched subtree, carried in the directive tail. `? Places.Resort [DEPTH 2]` means "Resort plus two levels of descendants."

```terse
// Path wildcards (mid-path or trailing)
? Places.*                  // each direct child of Places + its subtree
? Places.*.Bucket           // any subcontainer of Places that contains a Bucket
? *.Inventory               // any root-level container's Inventory

// Depth bounds (via [DEPTH n] tail)
? Places.Resort             // Resort + full subtree (default)
? Places.Resort [DEPTH 1]   // Resort + 1 level (path form: base + 1)
? Places.Resort [DEPTH 2]   // Resort + 2 levels
? [DEPTH 1]                 // root form: roots only
? [DEPTH 2]                 // root form: roots + one level
```

**Counting rules:**
- Root form `? [DEPTH n]` counts total levels from root (1 = roots only).
- Path form `? path [DEPTH n]` counts levels under the base (1 = base + one level).

**Note:** `#` does not appear in query syntax. `.#` / `.##` / `.###`
in a query path is TERSE037 ("depth bounds live in [DEPTH n]").

### Subtree-only (Drop the Head)

Append `.*` after a literal-named tail to keep the subtree but drop the named node itself from the result:

```terse
? Places.Resort.*           // Resort's subtree with Resort omitted
```

In pure read-only mode, `? Places.Resort.*` and `? Places.Resort` emit the same lines (Resort appears either as match or as parent context). The form matters in in-place mode, where context is stripped — see *Declarative Commands* below.

### Query Directives (Read-Only)

Query directives filter or augment results without modifying state. All directives live in the directive tail — one `[...]` at the end of the query line, segments separated by `;`. Results still satisfy the output contract above.

**WHERE expr** — filter by predicate over each match's attributes:
```terse
? Characters.* [WHERE Its["status"] == "active"]
? Items.* [WHERE Its.damage > 30]
```
Internal parentheses stay for expression grouping:
```terse
? Cases.* [WHERE (Its.a OR Its.b) AND Its.c]
```

**REFERENCES** — include states reached via `@` notation in results:
```terse
? Characters.Hero [REFERENCES]   // Hero plus anything Hero references
```

**CONTAINERS** — return only containers, excluding objects and text:
```terse
? World.* [CONTAINERS]
```

**WHEN spec** — temporal filter over date attributes:
```terse
? Events.* [WHEN 2023]
? Logs.* [WHEN May 2023]
? History.* [WHEN 3/1/2022]
? Logs.* [WHEN 2026-07-08]              // ISO 8601 date
? Logs.* [WHEN 2026-07-08T14:30]        // ISO datetime (time collapses)
```

**CONTAINS "text"** — grep-shaped raw-text substring filter. The
candidate set is the path base plus its full subtree (bounded by
`[DEPTH n]` when present); each node is checked against its OWN
rendered decl line and its OWN TEXT. Descendants do NOT make an
ancestor match. Case-insensitive via Unicode simple case folding;
substring is byte-literal (a `\n` in the argument matches a real
newline in triple-quoted TEXT). Argument is exactly one quoted string;
malformed (missing, unquoted, or multiple strings) fires TERSE044.
Multiple `CONTAINS` segments compose conjunctively.

```terse
? People [CONTAINS "fishing"]                        // greps subtree
? [CONTAINS "fishing"]                               // root form
? People.* [CONTAINS "fishing"; WHERE Its.age > 40]  // AND WHERE
? Notes [DEPTH 2; CONTAINS "fishing"]                // depth-bounded
? Cases [CONTAINS "fish"; CONTAINS "lake"]           // conjunctive
```

Output: matches emit in state order under the standard output
contract. Each matching node's declaration line (and its TEXT) appears
with all ancestor containers preserved with their attributes intact —
the result is valid, re-promptable TERSE. Unlike a bare path query, a
matching container does NOT drag its full subtree into the result;
CONTAINS is grep-shaped.

Composition with REFERENCES: CONTAINS filters BEFORE REFERENCES
expands. Referenced-in nodes are not re-filtered by CONTAINS.

**FIRST n / LAST n** — match-set slicing on a query's result set. Slice
operates on the query expression's match set in state order, AFTER
filters (WHERE / WHEN / CONTAINS) and BEFORE REFERENCES expansion.
`LAST n` returns the final n matches in state order; `FIRST n` returns
the first n. Emission stays in state order (never reversed); the
output contract is unchanged (ancestors preserved, valid re-parseable
TERSE).

```terse
? RunLog.23.Records.* [LAST 5]                   // cheap tail-peek
? Events.* [FIRST 3]                             // first three, state order
? Log.Records.* [WHERE Its.active; LAST 10]      // filter, then slice
? Log.Records.* [LAST 3; MOVED]                  // decl-command: move the last 3
```

Semantics:

- `n > match count` → whole set (no error).
- `n` must be a positive integer. Zero, negative, or non-integer
  arguments emit `TERSE_QUERY_ERR` at parse time.
- At most one slice directive per tail. `FIRST n` and `LAST n`
  together in the same tail is meaningless (which end of the
  ordered match set do you want?) and emits `TERSE_QUERY_ERR`.
- Slice composes with `MOVED`, `NEW`, `FILL`, `AS name`, and
  `DEPTH n` (DEPTH bounds each surviving match's emitted subtree
  as usual; the `DEPTH + MOVED` TERSE038 rejection is unchanged).
- Multi-expression queries: each expression's match set is sliced
  independently before the union merges them.

Bare `FIRST` / `LAST` (no argument) remains the placement directive
for declarations and decl-command landings; a bare placement on a
**pure** query has no landing position and is rejected with
`TERSE_QUERY_ERR`. Use the `n`-arg form for pure-query slicing.

**HAS predicate in WHERE** — flag/marker existence check:
```terse
? Characters.* [WHERE Its HAS fighter]
? Cases.* [WHERE Its HAS "under review"]           // multi-word: quote it
? Characters.* [WHERE Its HAS fighter AND Its.hp > 30]
```

`Its HAS x` is true when the node carries an attribute whose NAME
handle-matches `x` — a flag with that text or an identifier key with
that name. Exact attribute-name match only — no substring (that's
CONTAINS's job; CONTAINS reaches values and TEXT, HAS reaches
attribute names). RHS is a bare word-run up to the next
operator/parenthesis, or a quoted string. Quoting is required when
the flag text would collide with WHERE syntax (`AND`/`OR`/`NOT`/parens).
Handle-matching uses the same normalization as names, so `under review`
and `under_review` agree. RHS is ALWAYS text — `HAS on` tests for a
flag named `on`, not the boolean `true`.

**WHERE edge semantics:**
- Missing attribute → *absent*; every comparison (including `==`) is
  silently false. `HAS` is false.
- Type mismatch → silently false, no coercion.
- No diagnostic — heterogeneous candidate sets are the normal case.
- Boolean composition proceeds: `false OR ...` may still match.

Directives compose within one tail:
```terse
? Characters.* [WHERE Its["status"] == "active"; REFERENCES]
? Places.* [DEPTH 2; WHERE Its.hp > 30; CONTAINERS]
? Notes.* [CONTAINS "urgent"; WHERE Its HAS priority]
```

Parenthesized directive-argument forms (`WHERE(...)`, `WHEN(...)`,
bare trailing `REFERENCES`) are not valid — they emit TERSE036.

**Dangling references.** `[REFERENCES]` / `@`-path resolution against
an absent target contributes no state and emits TERSE043 (warning,
non-fatal); the query proceeds and other results are unaffected.
Parse/apply time never errors on a dangling reference — a declaration
may legitimately reference state that arrives later in the same
session.

### Pure queries are read-only

A `?` query that is **not** placed inside a state declaration is read-only. It cannot mutate state. In particular:

- `? path APPEND "..."` — rejected with `TERSE_QUERY_ERR`. Pure queries may not carry mutation directives. To append text, use the container-level form: `## Notes [APPEND "..."]`.
- The same invariant applies to other mutation directives in pure-query position. Mutation directives belong on declarative-command lines (a `?` inside a state declaration), where the two-phase expand/process pipeline routes the result through the normal mutation machinery.
- Bare placement directives (`[FIRST]` / `[LAST]` / `[BEFORE x]` /
  `[AFTER x]`) require a landing container. On a pure query they
  have no target and are rejected with `TERSE_QUERY_ERR`. Use the
  slicing form `[FIRST n]` / `[LAST n]` if you want the first / last
  n matches instead — those ARE legal on a pure query (see §Query
  Directives — FIRST n / LAST n).
- A bare CAPS directive keyword dangling at the end of a query path
  (`? T.probe MOVED`) is rejected with `TERSE036`. Directives always
  live in the `[...]` tail. Interior CAPS words remain legal name
  text — only the FINAL whitespace-separated token of the path is
  inspected.

#### DON'T — pure-query mutation

| You wrote | Verdict |
|-----------|---------|
| `? Notes APPEND "more"` | ✗ `TERSE_QUERY_ERR` — query-position APPEND is invalid; APPEND is a container-level directive only. |
| `## Notes [APPEND "more"]` | ✓ Container-level APPEND adds text to the container's TEXT attribute. |
| Pure `? path MOVED` outside any declaration | ✗ Mutation directives have no meaning on a pure query. Move the query inside a declaration to apply mutations. |
| `? Characters.* [LAST]` (pure) | ✗ `TERSE_QUERY_ERR` — bare placement needs a landing. Use `[LAST 5]` for a slice, or place the query inside a decl-command. |
| `? Characters.* [LAST 5]` | ✓ Slice — returns the last five matches in state order. Legal on any query. |
| `? T.probe MOVED` | ✗ `TERSE036` — bare CAPS trailing after a path is invalid; write `[MOVED]` inside a decl-command. |

### Reserved for Future Use

The following constructs are **reserved** and must be rejected by the parser with a clear error. They are not legal source.

- The `?Name` form for naming an iteration variable inside a path is reserved for **projection** (a future feature for binding matched state during in-place expansion). Use plain `*` for now; named iterators arrive when projection lands.
- The `${...}` placeholder form is reserved for projection-style value substitution; emits `TERSE023`.
- Reserved directive keywords `FUZZY`, `LINQ`, `AUTONUMBER`, `MORE`, `ALL_OBJECTS`, `ALL_CONTAINERS`, `SOURCE` emit `TERSE023` when they appear as the first token of a segment inside a `[...]` tail.

---

## Declarative Commands (State Mutations)

Declarative commands modify state. They use the same `?` query syntax to select what to act on, but appear **inside state declarations** where their results are expanded inline and applied as commands.

This is a two-phase pipeline:
1. **Expand** — queries are resolved and replaced by their results
2. **Process** — the expanded state is applied as commands (replace, merge, or remove)

### Query-in-Place

A `?` line inside a declaration places its matches as children of the most recent enclosing container. **No level marker required** — the enclosing container declaration carries the placement level.

```terse
# Target
? Source.Items.*
```
Expands `Source.Items`'s subtree (minus `Items` itself) and places it under `Target`.

**Within iteration:**
```terse
# Characters.Kell.Inventory
? Templates.DefaultItems.*
```
Under `Characters.Kell.Inventory`, copies all direct children of `Templates.DefaultItems`. To repeat under every character, iterate at the declaration layer above.

### In-Place Context Stripping

Pure queries preserve ancestor containers; in-place queries strip them so the matched state lands cleanly under the enclosing container. The rule is precise:

> The literal-named prefix of the query path is stripped from the placed result. Any segment matched by a wildcard is preserved as part of the placed structure.

```terse
# My Resort
? Places.Resort        // → Resort + subtree, placed under My Resort.
                       //   Places is literal — stripped.

# My Buckets
? Places.*.Bucket      // → each *-matched container (Laundry Room, Machine Room, ...)
                       //   with its Bucket inside, placed under My Buckets.
                       //   Places is literal — stripped. * matches survive as the disambiguator.

# Just Children
? Places.Resort.*      // → Resort's subtree with Resort dropped.
                       //   Places.Resort is the literal prefix; .* extends below.
```

This rule is what makes `? Places.Resort` and `? Places.Resort.*` differ in in-place mode (Resort included vs. dropped) while emitting the same lines in pure mode (Resort appears either as match or as parent context). The asymmetry lives in the mode, not in `*`.

### Query Variables (For-Each)

*Reserved.* Named iteration variables inside query paths (the iterator path-segment form: a `?` — bare or followed immediately by an identifier such as a name token — used as a path segment) are part of the projection feature space and are **not legal**. Use plain `*` for path-position wildcards. See the *Reserved for Future Use* section under Queries.

### Attribute Modifications

**REPLACEMENT mode** — set attributes on expanded results (replaces all existing when not all prefixed):
```terse
? Source.Item(new flag; updated: true)
? Templates.Weapon(damage: 10; sharp)
```

**MODIFY mode** — use `+`/`-` prefixes on ALL attributes for surgical add/remove:
```terse
? Source.Item(+added flag; -unwanted flag)
```

Or use MERGED explicitly for merge without requiring all prefixes:
```terse
? Source.Item(added flag) [MERGED]
```

### Conflict resolution: default vs NEW vs FILL

When a `?` query inside a declaration produces an expansion, the expansion has to be reconciled with whatever already lives at the destination. Three modes exist; choose the one that matches the desired conflict-resolution behavior.

**Default (no directive)** — standard TERSE rules apply. Re-declared names have their attributes replaced (or modified per `+`/`-` prefixes). Existing children are preserved unless they are themselves redeclared. This is the merge/upsert path.

```terse
# Library
## Shelf A(label: fiction)
old book(yellowed)
? Templates.NewShelf            // expansion declares Shelf A(label: science)
                                //   + new book(crisp)
// Result: Shelf A's label becomes "science"; old book preserved; new book added.
```

**NEW** — pre-step wipes the destination subtree wholly, then default integration runs. On a container target, NEW deletes the entire subtree (children and attributes) before applying expansion. On an object target, attributes are replaced (objects have no children).
```terse
# Library
## Shelf A(label: fiction)
old book(yellowed)
? Templates.NewShelf [NEW]        // wipes Shelf A's children and attrs first.
// Result: Shelf A contains only what the expansion declared. old book is gone.
```

**FILL** — per-named-block guard. If the destination already has a child with the named container/object the expansion would declare, the **entire** declaration block is skipped — including all sub-state under it. If the destination is absent, FILL behaves like default integration.
```terse
# Library
## Shelf A(label: fiction)
old book                          // Shelf A already exists
? Templates.NewShelf [FILL]         // skipped — Shelf A name is already present at destination.
// Result: Shelf A unchanged; new content NOT applied.
```

NEW and FILL are mutually exclusive (`TERSE_QUERY_ERR`). They encode opposite intents — NEW says "overwrite," FILL says "fill in only if missing."

#### DON'T — directive combinations

| You wrote | Verdict |
|-----------|---------|
| `? path [NEW; FILL]` | ✗ `TERSE_QUERY_ERR` — NEW and FILL are mutually exclusive. |
| `? path [REMOVED; MOVED]` | ✗ `TERSE_QUERY_ERR` — REMOVED is standalone and cannot combine with any other directive (MOVED, AS, NEW, FILL). |
| `? path [REMOVED; AS NewName]` | ✗ Same — REMOVED accepts no companions. |
| `? path [REFERENCES; CONTAINERS]` | ✗ `TERSE_QUERY_ERR` — REFERENCES and CONTAINERS are mutually exclusive (contradictory scope). |
| `? path [AS NewName]` on a wildcard match | ✗ AS requires a single-match query. Multi-match → error. |
| `? path [MOVED; FILL]` (FILL skips) | OK — but the source is **not deleted**. MOVED's "delete source" effect runs only after a successful integration; FILL's skip suppresses both. |
| `? path [MOVED; FILL]` (FILL applies) | OK — source is deleted. |

### Command Directives

These directives **modify state**. They live in the directive tail on the query line (for query-in-place mutations) or on the container/object declaration line (for local mutations). They are only valid in declarative commands, not pure read-only queries.

**MOVED** — delete the source after copying. The delete runs only after a successful integration; if FILL skips integration, MOVED is a no-op:
```terse
? Inventory.Sword [MOVED]
```

**NEW** — see *Conflict resolution* above. Wipes destination subtree wholly, then default integration.
```terse
? Templates.Default.* [NEW]        // container NEW
health(hp: 50; rested) [NEW]       // object NEW (attrs only)
```

**FILL** — see *Conflict resolution* above. Skips the declaration block when the destination already has the named child. Mutually exclusive with NEW.
```terse
? Templates.Resort [FILL]
```

**AS name** — rename the item during copy. Single-match queries only; multi-match (e.g. wildcards that match more than one node) → error:
```terse
? Templates.Sword [AS Excalibur]
```

**WAS name** — declarative rename. Used on container/object declarations to identify the standing node by its previous name, so the declaration renames it rather than creating a new sibling. References elsewhere in the state are NOT rewritten and are not resolved through the rename (see §Reference Integrity):
```terse
## New Team Name [WAS Old Team Name]
Sword of Hope(blessed; damage: 15) [WAS Sword of Pain]
```

**MERGED** — force modify/merge behavior without requiring all `+`/`-` prefixes. Preserves unlisted attributes, adds new ones, updates identifiers by name. Use `-attr` within MERGED to remove specific attributes:
```terse
health(wounded; hp: 25) [MERGED]
## Resort(rating: 3) [MERGED]
status(-healthy; +wounded) [MERGED]
```

**REMOVED** — mark a node for removal. In query position, every match is removed; standalone — no companion directives (composing with placement is TERSE035):
```terse
broken shield [REMOVED]              // object-line form
## Abandoned Camp [REMOVED]          // container-line form
? Region.Old.* [REMOVED]             // remove every direct child of Region.Old
```

The `-name` prefix shorthand for REMOVED is retained: `-broken shield` is equivalent to `broken shield [REMOVED]`.

**APPEND "text"** — container-level only. APPEND lives on a **container** declaration line, not on a `?` query line. Three legal forms:

Single-line form:
```terse
## Notes [APPEND "Additional observation recorded."]
```

Pre-block form — APPEND on the header line, triple-quoted block follows:
```text
## Notes [APPEND]
"""
First line.
Second line.
"""
```

Post-block form — triple-quoted block first, trailing APPEND on the closing line:
```text
## Notes
"""
First line.
Second line.
""" [APPEND]
```

### Combining Directives

Multiple directives can be combined inside one tail, separated by `;`. Declarative commands always appear under a container context:
```terse
# Kell.Equipment
? Source.Item [MOVED; AS NewItem]

# Wizard.AttackSpells
? Templates.Spells.* [WHERE Its.damage > 30; NEW]

# Party Summary
? Characters.* [WHERE Its["status"] == "active"; REFERENCES]
```

Note: read-only directives (WHERE, REFERENCES, CONTAINERS, WHEN, DEPTH, CONTAINS) can also be used within declarative commands to filter before applying mutations — subject to composition rules (DEPTH + MOVED is rejected with TERSE038: depth-capped MOVED would discard descendants).

***

## Render-Side Guarantees

Every conforming implementation must provide a renderer that turns the live state tree back into TERSE source. The renderer satisfies three round-trip guarantees so that `parse(render(state)) == state` for every well-formed state.

### 1. String escapes are auto-applied

When emitting a quoted-string attribute value (or a `TEXT:` value), the renderer escapes every character that would otherwise re-open or terminate the string:

| Source character in value | Rendered as |
|---------------------------|-------------|
| `"` | `\"` |
| `\` | `\\` |
| newline (`\n`) | `\n` |

So a value containing `She said "hello"` renders as `"She said \"hello\""`. A path like `C:\Users\Name\file.txt` renders as `"C:\\Users\\Name\\file.txt"`. Re-parsing produces the original value.

### 2. Triple-quote text blocks escape literal `"""`

When emitting a triple-quoted text block, the renderer's only obligation is to ensure no literal `"""` substring survives unescaped into the output. Every occurrence of `"""` in the content becomes `\"""` (one backslash followed by three quotes — the four-char escape from §9b). Backslashes, lone quotes, and any other byte pass through verbatim. Re-parsing collapses each `\"""` back to `"""`.

```
state content:        Quote: """deeply meaningful""".
emitted block line:   Quote: \"""deeply meaningful\""".
re-parsed content:    Quote: """deeply meaningful""".
```

A content backslash that already precedes a `"""` substring (i.e. the value contains `\"""`) round-trips through emission as `\\"""` — the renderer does not touch the leading backslash; the escape pass on re-parse leaves the first `\` as a literal byte (its next three chars are `\""`, not `"""`) and consumes the second-`\` + three-quotes as the escape, restoring `\"""`.

### 3. Display name preservation

Names are stored as both `displayName` (what the author wrote) and `normalizedName` (the handle for machine access). The renderer always emits the `displayName`, never the normalized form. Normalized handles surface only in *addressable-handle* contexts — host-language code that needs a stable identifier, generated property names, etc. — never in the rendered TERSE source.

```
displayName:        "New York"
normalizedName:     New_York
emitted in source:  # New York               // display form, never New_York
emitted in @-ref:   @Places.New York         // display form (or New_York is also legal as input)
```

The author's chosen presentation is the source of truth for rendering; normalized handles are an internal detail that AI consumers can derive deterministically from the display form (see Token Catalog §8 on handleization).

### 4. Date form preservation

The renderer preserves the authored date form (ISO 8601 or
`MM/DD/YYYY`) until the value is mutated. On programmatic mutation or
newly created values, the renderer emits ISO 8601:
`YYYY-MM-DD` for a bare date, `YYYY-MM-DDTHH:MM:SS` for a datetime.

***

## Worked Examples

These end-to-end examples illustrate rules that are easy to misread when stated in the abstract. Each example pairs source with the result and the rule that produces it.

### Example 1 — Navigation stack with intervening queries

The four canonical placements: depth-3 declaration, dot-path declaration, navigation-stack pop, and navigation reset.

```terse
# A
## B           // [Case 1] B is a child of A.
? Other.Stuff  // expansion lands under B (most recent enclosing container).
## D.E         // [Case 2] D is a child of A; E is a child of D.
                //   The dot-path entry pops the stack to A and pushes D@2, E@3.
## F           // [Case 3] F is a sibling of D (child of A), NOT a child of E.
                //   Dot-path navigation context applies only to depth-1 entries.
# Bar          // [Case 4] Bar is a top-level container — `#` resets to root.
under_bar      // child of Bar, not of anything that came before.
```

| Case | Target | Rule |
|------|--------|------|
| 1 | `A.B` | `##` at the existing depth pushes B as a child of A. |
| `?` after Case 1 | under `A.B` | A `?` line places its expansion as a child of the enclosing container. The query does not push onto the navigation stack. |
| 2 | `A.D.E` | `##` with a dot-path enters at depth 2; tail's children/attrs go on E. |
| 3 | `A.F` | A subsequent `##` re-enters at depth 2; the active depth-2 container is `D` (the dot-path entry, not `E`), so F is a sibling of D under A. |
| 4 | top-level `Bar` | `#` always resets to root. |

### Example 2 — NEW vs FILL vs default conflict resolution

Same source and destination; three different directives produce three different outcomes.

```terse
// Initial state
# Library
## Shelf A(label: fiction)
old book(yellowed)

// Templates source
# Templates
## NewShelf(label: science)
new book(crisp)
```

Now apply each directive against `# Library` with `? Templates.NewShelf [AS Shelf A]` (or equivalent).

```terse
# Library
? Templates.NewShelf [AS Shelf A]              // DEFAULT
// Result: Shelf A(label: science)             // attrs replaced (default replacement-mode)
//          old book(yellowed)                 // preserved (not redeclared)
//          new book(crisp)                    // added

? Templates.NewShelf [AS Shelf A; NEW]         // NEW
// Result: Shelf A(label: science)             // attrs replaced
//          new book(crisp)                    // only the expansion's children
//          (old book gone — NEW wiped subtree first)

? Templates.NewShelf [AS Shelf A; FILL]        // FILL
// Result: Shelf A(label: fiction)             // unchanged
//          old book(yellowed)                 // unchanged
//          (entire block skipped — Shelf A name already present at destination)
```

### Example 3 — Attribute parsing edge cases

The `: ` (colon-space) discriminator and quote position rules in tension.

```terse
// (a) Bare ':' is a literal — no identifier-value split
schedule(at 12:00)         ✓ One flag attribute "at 12:00". No identifier here.
ratio(3:1)                 ✓ Same — bare ':' literal.
id(#1234)                  ✓ '#' is a legal char in plain attribute values.

// (b) ': ' (colon-space) splits into identifier-name and typed-value
person(hp: 25)             ✓ Identifier "hp" with int value 25.
person(name: "Alex")       ✓ Identifier "name" with string value "Alex".
person(name: Alex)         ✓ Unquoted string "Alex" (equivalent to `name: "Alex"`).

// (c) Quote positions (TERSE030)
desc("string with ; inside")         ✓ Quote at attribute-start; ';' lives inside the string.
desc("opens" trailing words)         ✗ TERSE030 — text after closing '"'.
desc(it's a "string")                ✗ TERSE030 — '"' is mid-attribute, not at attr-start.
desc("it's a \"string\"")            ✓ Properly quoted with escaped inner quotes.
```

### Example 4 — In-place expansion with attribute modifications

`? Templates.Room(+fancy) [FILL; AS Living Room]` traced step by step.

```terse
// State before
# Templates
## Room(basic)
floor(hardwood)
ceiling(plain)

# House
## Living Room(comfy)             // already present at destination

// Declaration
# House
? Templates.Room(+fancy) [FILL; AS Living Room]
```

Step-by-step:
1. **Match query**: `Templates.Room` → single match (single-node match — required by AS).
2. **Apply attribute mods on query line**: `(+fancy)` is modify-mode (single prefixed attribute, all attributes are prefixed). Adds `fancy` to the matched node's attribute set in the working copy.
3. **AS Living Room**: rename the matched node from `Room` to `Living Room` during expansion.
4. **In-place context stripping**: the literal prefix `Templates` is stripped; result is `Living Room(basic; fancy) / floor / ceiling` (Living Room is the renamed match).
5. **FILL guard**: destination `# House` already has a child named `Living Room`. **Block skipped.** No mutation occurs. Source `Templates.Room` is untouched (no MOVED) and `# House / ## Living Room(comfy)` remains exactly as it was.

If `# House` had **no** `Living Room` child, FILL would proceed: integration would land `Living Room(basic; fancy)` with `floor` and `ceiling` as children under `# House`.

### Example 5 — MOVED + AS combination (move-and-rename)

The canonical "move this and call it something else" idiom.

```terse
// State before
# Inventory
## Old Inventory
sword of pain(damage: 15)
shield(defense: 5)

# Hero

// Declaration
# Hero
? Inventory.Old Inventory.sword of pain [MOVED; AS Excalibur]

// State after
# Inventory
## Old Inventory
shield(defense: 5)              // sword of pain deleted from source

# Hero
Excalibur(damage: 15)           // renamed copy lives at the destination
```

Pipeline order: match → AS rename in working copy → integration under `# Hero` → MOVED deletes source. If FILL had been added and `# Hero` already had an `Excalibur`, both integration *and* the MOVED delete would be skipped — MOVED only fires after a successful integration.

### Example 6 — Round-trip with gnarly characters

A complex state including escaped quotes, backslashes, an embedded `"""`, a hyphenated display name, and a leading-digit name. After parse → render → parse, the AST must equal the original.

```terse
# Trial 2024 Results(verified: true)
## Test Subject 23
notes(quote: "She said \"go\""; path: "C:\\logs\\day-1.txt")
"""
First line.
Quoted: \"""deeply meaningful\""".
Last line.
"""
```

After parse, the state contains:
- Container `Trial 2024 Results` (handle: `Trial_2024_Results`) with attribute `verified: true`.
- Child container `Test Subject 23` (handle: `Test_Subject_23`).
- Object `notes` with two identifier attributes — `quote` = `She said "go"`, `path` = `C:\logs\day-1.txt`.
- Text block on `Test Subject 23` whose content includes a line with literal `"""`: `Quoted: """deeply meaningful""".`

After render, the source comes out byte-equivalent (modulo presentational whitespace) to the input above. The renderer:
- emits `\"` and `\\` inside the regular `"…"` string values for embedded quote/backslash characters (§9a),
- emits `\"""` for each literal `"""` substring inside the text block (§9b — the only block escape),
- leaves backslashes inside the text block alone (no doubling); the `notes` line above happens to live inside `"…"` strings so its backslashes are escaped under §9a, not §9b,
- emits the display names (`Trial 2024 Results`, `Test Subject 23`), not the normalized handles.

Re-parsing the output produces an AST that compares equal to the AST after the first parse.

---

## 13. Diagnostic Codes

This is the authoritative list of every code the language emits;
`syntax/01-token-catalog.md` §13 carries the implementer-facing
parse-time detail for each:

| Code | Sev | Condition |
|---|---|---|
| TERSE001 | error | Unbalanced parentheses. |
| TERSE002 | error | Line breaks inside attribute strings. |
| TERSE003 | error | Invalid content after closing `)`. |
| TERSE004 | error | Extra nested parentheses. |
| TERSE005 | warning | Deprecated `+` prefix on attribute (retained for MODIFY-mode triggering). |
| TERSE006 | error | Parentheses inside attribute values. |
| TERSE007 | — | Reserved; unused. |
| TERSE008 | — | Reserved; unused. |
| TERSE009 | error | Empty attribute segment (`;;`). |
| TERSE010 | — | Reserved; unused. Comma is plain attribute text. |
| TERSE011 | error | Query with function-call syntax `((`. |
| TERSE012 | error | Invalid query-in-place syntax (depth marker before `?`). |
| TERSE013 | error | State without topic name. |
| TERSE014 | warning | Duplicate identifier in a single attribute list (last value wins). |
| TERSE015 | error | Unexpanded query `?` in state. |
| TERSE016 | — | Reserved; unused. |
| TERSE017 | — | Reserved; unused. |
| TERSE018 | — | Reserved; unused. |
| TERSE019 | — | Reserved; unused. |
| TERSE020 | warning | Normalized identifier collides with a reserved word in Python, TypeScript, or C#. |
| TERSE021 | error | Identifier is empty after handleization. |
| TERSE022 | error | Reserved iterator path segment (`?Name` in a query path). |
| TERSE023 | error | Reserved future directive (`FUZZY`, `LINQ`, `AUTONUMBER`, `MORE`, `ALL_OBJECTS`, `ALL_CONTAINERS`, `SOURCE`) appearing as the first token of a segment inside a `[...]` directive tail. |
| TERSE024 | error | Malformed `WHERE` predicate. |
| TERSE025 | error | Malformed `WHEN` date specification. |
| TERSE026 | warning | Unknown escape sequence inside a regular quoted string. |
| TERSE027 | error | Unclosed triple-quote text block. |
| TERSE028 | error | Forbidden character in identifier position (any of `(`, `)`, `#`, `"`, `;`, `.`, `@`, `[`, `]`, newline, or the two-character sequence `: `). |
| TERSE029 | error | Reference `@` in disallowed position (container-name segment or identifier-attr key). |
| TERSE030 | error | Unescaped `"` outside a legal start-of-string or string-close position. |
| TERSE031 | error | Handle collision — two siblings with different display names that normalize to the same handle. |
| TERSE032 | error | Placement anchor unknown, not a sibling, or not the same kind (objects anchor to objects; containers to containers). Non-fatal: the bad placement is skipped. |
| TERSE033 | error | Placement cycle in a declaration (`A [AFTER B]`, `B [AFTER A]`). Non-fatal. |
| TERSE034 | error | Multiple placement directives on one line (`[FIRST; AFTER x]`). |
| TERSE035 | error | Placement combined with removal (`[FIRST; REMOVED]`). |
| TERSE036 | error | Parenthesized directive-argument form (`WAS(x)`, `AS(x)`, `WHERE(x)`, `WHEN(x)`, bare `APPEND "x"`, or a bare CAPS trailing directive after a query path) is invalid — directives use the `[...]` tail. |
| TERSE037 | error | `.#` / `.##` depth markers in a query path are invalid — use `[DEPTH n]`. |
| TERSE038 | error | `DEPTH` combined with `MOVED` in one query tail (depth-capped MOVED would silently discard descendants below the cap). |
| TERSE039 | error | Empty directive tail `[]`. |
| TERSE040 | error | Unknown directive keyword as the first token of a segment inside a `[...]` tail. |
| TERSE041 | warning | Declaration name ends in a directive-call-like pattern (`... WAS(`); likely unintended. |
| TERSE042 | error (non-fatal) | Mixed prefixed (`+`/`-`) and unprefixed attributes in one list. Applies no change; existing attributes untouched. Processing continues (the line's structural effects survive). Suppressed if the same line's tail carries `[MERGED]`. Pointer text: "mixed +/- and bare attributes — prefix all (MODIFY), prefix none (REPLACEMENT), or add [MERGED]". |
| TERSE043 | warning | Dangling reference resolved (`[REFERENCES]` / `@`-path follow); the reference contributes no state to the result. |
| TERSE044 | error | Malformed `CONTAINS` argument (missing, unquoted, or multiple strings in one segment). Fatal at the containing unit. |
| TERSE045 | warning | Duplicate non-append TEXT payload on a container — last declaration wins; the earlier payloads would otherwise disappear with zero diagnostics. Fix: add `[APPEND]` to the later payload to keep both. |
| TERSE_QUERY_ERR | error | Generic query-evaluation error (invalid directive combinations, query-position APPEND, other runtime query failures). |
| TERSE_SYS_001 | error | Implementation-emitted system-level error (I/O failure, lock timeout, missing file, etc.). Not part of the language grammar. |

Placement diagnostics (TERSE032, TERSE033) are non-fatal: they surface on the parser's diagnostics list and the state builds without the bad placement applied. TERSE034 / TERSE035 / TERSE036 / TERSE037 / TERSE038 / TERSE039 / TERSE040 / TERSE044 are fatal at the containing unit per the standard escalation policy. TERSE042 is a *non-fatal* error: the attribute list is discarded but the line's structural effects (node creation, child parsing, subsequent lines) still apply. TERSE043 is a warning.
