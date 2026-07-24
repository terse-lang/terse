# TERSE

**Token-Efficient Representation Semantically Expressed.**

A hierarchical state language for humans and AI agents. Readable like notes.
Queryable and patchable like data. The file *is* the state.

This document is the language as it stands — no archaeology. For lexer/grammar/
AST contracts used by implementers, see `syntax/`.

---

## The vibe (terse-ific)

TERSE is not a dump format. You stretch it until the domain *looks like
itself* on the page.

1. **Names carry meaning.** Intrinsic identity lives in the name, not a bag
   of attrs. Prefer `steel sword` over `item(type: sword; material: steel)`.
2. **Attributes are atomic.** Each slot in `(...)` is one property of *this*
   thing — a flag, a typed field, or a short raw note. Never a list of other
   things.
3. **Objects are things.** If it has its own life, condition, or history, it
   is a sibling line (or a child under a container), not an attribute.
4. **Variables only when a machine reads them.** `hp: 25` exists because
   queries and code need `Its.hp`. A flavor note stays a flag: `creaky`,
   not `condition: creaky`, unless something will filter on `condition`.
5. **No hierarchy for sport.** Depth is parenthood, not outline decoration.
   Flat under the right container beats nested for nesting’s sake.
6. **Conform to the domain.** A party sheet, a case file, a build pipeline —
   the shape should read as that domain to a stranger. Syntax serves the
   story; the story does not serve the syntax.
7. **Silence preserves.** What you do not restate, you do not change.

### Atomic attributes — the hard rule

```terse
// Wrong: attributes as a shopping list of other things
# Chars
## Kell
### Inventory(sword; shield; armor)

// Right: inventory is a place; items are things with their own atoms
# Chars
## Kell
### Inventory(almost full)
steel sword(good condition; damage: +1)
plate armor(creaky)
wooden shield(standard)
```

`almost full` is one property of the *inventory*. The sword is not a property
of the inventory — it is an object under it. That is the whole game.

| Put it in the name | Put it as a flag | Put it as `id: value` | Make it an object |
|---|---|---|---|
| What it *is* | Human descriptor | Machine will read/filter | Has its own attrs or children |
| `steel sword` | `creaky` | `damage: +1` | `steel sword(...)` under Inventory |
| `Kell Strongman` | `wounded` | `hp: 25` | `health(...)` if health is a bundle |

Semicolons separate attributes. Commas do not.

---

## Shape

### Containers (`#`)

Hierarchy. The number of `#` is depth. Containers hold containers and objects.

```terse
# Chars
## Kell
### Inventory
### Mind
```

Path shortcut — open deep without replaying the stack:

```terse
# Chars.Kell.Inventory
steel sword(good condition)
```

### Objects

Bare name lines under a container. No `#`. Optional `(attrs)`.

```terse
# Chars
## Kell(level: 5; class: fighter)
wounded
current thought(focused on escape)
```

Object names are unique under their parent.

### Two channels on a line

| Channel | Syntax | Carries | Default |
|---|---|---|---|
| Attributes | `(...)` | what it is | unchanged if omitted |
| Directive tail | `[...]` | what to do | nothing |

```terse
steel sword(damage: +2) [AFTER plate armor]
```

One directive tail per line, at the absolute end.

---

## Naming

Natural language. Spaces fine. Telegraphic.

**Forbidden in names** (and in identifier keys / path segments):  
`( ) ; " # @ . [ ]` and the two-char sequence `: `

**Fine:** letters of any script, digits, spaces, hyphens, apostrophes, most
punctuation (`! ? $ % & * ,` …).

Handles (for programs / WHERE) are derived, never stored over the display:

- spaces → `_`
- hyphens → `_`
- apostrophes, other non-identifier punctuation → dropped
- leading digit → `_` prefix

`New York` → `New_York`. `Stop-sign` → `Stop_sign`. `O'Brien` → `OBrien`.
Display always wins on render.

Siblings whose displays differ but normalize to the same handle are rejected
(handle collision).

---

## Attributes

Inside `(...)`, separated by `;`. One line only — attributes never span lines.

### Three kinds

**Flag** — no colon. Atomic descriptor.

```terse
plate armor(creaky; enchanted)
```

**Identifier** — `name: value` (colon **then space**). Machine-facing.

```terse
health(hp: 25; max hp: 80)
```

After `: `, the value types in order: bool → int → float → date → **string**.
Unquoted fall-through is a string: `class: fighter` ≡ `class: "fighter"`.
Quote to force string when the text would type differently: `count: "5"`.

Dates: `YYYY-MM-DD`, `YYYY-MM-DDTHH:MM[:SS]`, or `MM/DD/YYYY`.

Bare `:` without a following space is literal (not a split):

```terse
schedule(at 12:00)
ratio(3:1)
```

**Raw** — unkeyed value (number, quoted string). Human context only; not for
WHERE by name. Prefer a keyed identifier if a machine will need it. One raw
per object is plenty; at two, give them keys.

```terse
// Prefer flags / identifiers over a pile of raws
confidence(0.95; verified)
```

### Multi-word flags in mutations

Use brackets so `+`/`-` do not eat the first word:

```terse
status(+[very confident]; -[under review])
```

### What attributes are not

Not children. Not inventory contents. Not a substitute for structure.

```terse
// Domain stretch: a library case file — flat where flat works
# Cases
## 4412 outage(priority: high; open)
reporter(name: "Ada"; phone: "555-0100")
summary
"""
Night shift lost auth to the billing API.
"""
```

Here `open` is a flag; `priority: high` is machine-readable; the narrative is
TEXT — not three fake attributes pretending to be a story.

---

## TEXT

Only **containers** hold multi-line text.

```terse
# Places
## Resort
"A mountain lodge above the tree line."

# Notes
## Session 3
"""
Subject improved on the second block.
Keep the same equipment next visit.
"""
```

Bare `"..."` on its own line is sugar for container TEXT. Multi-line uses
`"""` … `"""` (close marker on its own line). Inside a block the only escape
is `\"""` → literal `"""`; everything else is literal bytes.

Two or more non-append TEXT payloads under one container resolve
last-wins and emit **`TERSE045`** — the earlier payload would otherwise
disappear with zero diagnostics. The fix is `[APPEND]` on the later
payload (see below).

### `APPEND` — join to existing TEXT

`APPEND` has three legal shapes; all join the payload to the
container's standing TEXT with a **single-newline separator** (block
content appends verbatim after that separator). If no TEXT stands, the
appended payload seeds it.

```terse
# Log
"first entry."

# Log [APPEND "second entry."]           // single-line

# Log [APPEND]                           // pre-block: header signals append
"""
third entry
that's multiline
"""

# Log                                    // post-block: close signals append
"""
fourth entry
""" [APPEND]
```

After the four declarations above, `Log`'s TEXT is:

```
first entry.
second entry.
third entry
that's multiline
fourth entry
```

Query-position `APPEND` (`? Path APPEND "..."`) is not supported —
`APPEND` is a container-declaration directive only.

---

## References

`@Path.With.Dots` points at a container, object, or identifier elsewhere.

Legal:

- object line: `@Items.steel sword`
- attribute value: `current location @Places.Resort`
- identifier value: `exit: door to @Resort.Hall`

Not legal in container names or on the left of `: `.

Quoted strings keep `@` literal: `email: "ada@example.com"`.

Absent targets contribute no state and warn (dangling ref). Parse/apply does
not fail the whole declaration for a dangler — state may arrive later.

Display or handle form both resolve: `@Places.New York` ≡ `@Places.New_York`.

---

## Directive tail `[...]`

One bracketed tail at end of line. Segments split on top-level `;`.
First token of each segment is an ALL-CAPS keyword.

```terse
## New Team [WAS Old Team]
test [FIRST]
billing dispute [AFTER outage 4412]
? Cases.* [WHERE Its.priority == "high"; DEPTH 2]
```

Empty `[]` and unknown keywords are errors. Directive keywords are ordinary
text in *names*; they are keywords only as the first token of a tail segment.

### Placement (order is state)

Sibling order is state, kind-scoped: each parent maintains an
object-run and a sub-container-run. Order within each run is state;
objects always emit before sub-containers under the same parent.
Never sorted.

| Directive | Meaning |
|---|---|
| `[FIRST]` / `[LAST]` | first / last within the item's OWN kind-run |
| `[BEFORE name]` / `[AFTER name]` | anchor is a **same-kind sibling** — objects anchor to objects; containers to containers |

Assertions, not relative steps — reapplying is idempotent. One
placement per line. Same-target lines form a **run** kept in
declaration order.

Cross-kind anchor → TERSE032 (extended message: "not the same kind
(objects anchor to objects; containers to containers)").

New item with no placement: insert after the same-kind sibling line
above it within its kind-run, else append to the end of its own
kind-run.

Unmentioned siblings do not move.

Canonical container body layout: header (+ attrs) → TEXT → objects
(ordered run) → sub-containers (ordered run). TEXT emits immediately
under the header, before objects. Emitted source never repeats bare
parent headers to encode ordering. Legacy inputs with bare reopens
still parse — their objects join the parent's object-run in encounter
order and re-emit in the canonical layout.

### Other common tails

| On declarations | |
|---|---|
| `[WAS old name]` | rename (old name still resolves for a beat) |
| `[REMOVED]` | drop node (`-name` shorthand also works) |
| `[MERGED]` | merge attrs without requiring every `+`/`-` |
| `[APPEND "text"]` | container only — append to TEXT |

| On queries / in-place | |
|---|---|
| `[WHERE expr]` | filter |
| `[WHEN date-spec]` | temporal filter |
| `[CONTAINS "text"]` | substring grep on each node’s own line + TEXT |
| `[DEPTH n]` | bound subtree depth |
| `[REFERENCES]` | also pull `@` targets |
| `[CONTAINERS]` | containers only |
| `[FIRST n]` / `[LAST n]` | slice match set — first/last n in state order (after filters, before REFERENCES). One slice per tail; `n >= 1`. |
| `[MOVED]` / `[NEW]` / `[FILL]` / `[AS name]` | in-place command modes |

Bare `[FIRST]` / `[LAST]` remains a placement directive on declarations
and decl-command landings. On a pure query it has no landing target
and is TERSE_QUERY_ERR — use the n-arg form (`[LAST 5]`) for slicing.
A bare CAPS directive keyword at the end of a query path (`? T.probe
MOVED`) is TERSE036 — directives always live in the `[...]` tail.

Example — tail-peek a large ordered log so an agent can mint the next id:

```terse
? RunLog 23.Records.* [LAST 5]                   // last five records
? RunLog 23.Records.* [WHERE Its.status == "open"; FIRST 3]
? Src.Records.* [LAST 3; MOVED]                  // move the final three
```

---

## Mutations

A declaration applied to empty state *is* the state. Applied to live state,
**silence defers**: bare order does not reorder; omitted attrs do not clear.

### Attribute modes

**REPLACEMENT** — default. No `+`/`-` prefixes. The list becomes the whole
attribute set:

```terse
## Kell(wounded; hp: 25)
```

**MODIFY** — every attribute has `+` or `-`:

```terse
## Kell(+wounded; -healthy; +hp: 30)
```

**Mixed** prefixed and bare → error, **no attribute change** (node still
exists). Fix: prefix all, prefix none, or add `[MERGED]`:

```terse
## Kell(+saved; ending)          // rejected mix — attrs untouched
## Kell(+saved; ending) [MERGED] // adds both, keeps the rest
## Kell(wounded; hp: 25) [MERGED]
```

Clear all attrs: `## Kell()`.

Remove node:

```terse
broken shield [REMOVED]
-old map
```

---

## Queries (read-only)

Start with `?`. Pure queries (outside a declaration) never mutate.

**Output contract**

1. No reshaping — result is real TERSE, re-parseable.
2. Multiple expressions union; no synthetic wrappers.
3. Ancestors of matches are preserved so location is clear.

```terse
?                              // whole state
? Chars.Kell                   // Kell + subtree
? Chars.*                      // each child of Chars + subtree
? Places.Resort [DEPTH 2]
? Items.* [WHERE Its.damage > 3]
? Chars.* [WHERE Its HAS wounded]
? Notes [CONTAINS "billing"]
? Events.* [WHEN 2026-07-08]
```

- `*` = one path segment wildcard.
- `[DEPTH n]` on path form counts levels *under* the base; root form
  `? [DEPTH n]` counts from root.
- `CONTAINS` is grep-in-language: case-folded substring on **that** node’s
  declaration + TEXT. Children do not make parents match. Argument is one
  quoted string. Multiple `CONTAINS` segments AND together.
- `Its HAS name` — attribute *name* exists (flag or identifier key).
  Handle-normalized. RHS is always text.
- Missing attr / type mismatch in WHERE → silently false (including `==`).

Do not grep the raw state file when `CONTAINS` or `WHERE` will do.

---

## Declarative commands

A `?` **inside** a declaration expands, then applies as structure under the
enclosing container (ancestors stripped for the literal path prefix).

```terse
# Chars.Kell.Inventory
? Templates.StarterGear.*
```

Conflict modes on the expansion:

| Mode | Behavior |
|---|---|
| default | upsert; unmentioned children stay |
| `[NEW]` | wipe destination subtree first, then integrate |
| `[FILL]` | skip whole block if name already present |
| `[MOVED]` | after successful integrate, delete source |
| `[AS name]` | rename on the way (single match only) |

Read filters (`WHERE`, `DEPTH`, …) can narrow before the write. `DEPTH` with
`MOVED` is rejected (would drop uncapped descendants).

Pure-query position cannot carry mutation directives.

---

## Navigation notes

- `# Name` always resets to a root-level container.
- After `## D.E`, a following `## F` is a sibling of `D`, not a child of `E`.
  Want under `E`? Use deeper markers: `### F`.
- A `?` inside a declaration does **not** push the navigation stack; the next
  `##` resumes as if the query line were transparent.

Sibling order is kind-scoped. Under any parent, objects always emit before
sub-containers — the canonical body layout is header (+ attrs) → TEXT →
object-run → sub-container-run. Emission never repeats bare parent headers
to encode ordering. Legacy inputs that reopen a parent bare still parse:
the bare mention merges, and the following objects join the parent's
object-run in encounter order, then re-emit in the canonical layout.

---

## Iron rule (round-trip)

Display text is sacred. Implementations may only normalize whitespace in
names (collapse runs, strip junk newlines). No swallowing bad characters
mid-token. Quoted bodies keep internal whitespace. Renderer emits display
names, not handles; escapes strings so re-parse equals state.

Errors drop at the largest clean unit (attribute → line → container
subtree), never by nibbling bytes.

**Two whitespace lenience corollaries** — extensions of the "normalize
whitespace in names" sanction, applied silently (no diagnostic):

- Trailing whitespace between the name and a following `(attrs)` block
  is trimmed off the name. `# Places (all cool)` and `# Places\t(all
  cool)` both parse as name `Places` + attr `all cool`. Applies on
  container headers, object lines, and query lines. Internal name
  spaces are untouched (`## 4412 outage (open)` stays `4412 outage`).
- The space between a closing `)` and a directive tail `[...]` is
  optional. `# Places(all cool)[MOVED]` parses the same as the
  canonical `# Places(all cool) [MOVED]`. Emission stays canonical —
  `Name(attrs)` (no space) and, when a tail survives, `) [TAIL]`
  (single space).

Bare-name-no-space (`Places[MOVED]`, no attr list) is *not* covered by
the second corollary — do not rely on it.

---

## Compact example (domain-shaped)

```terse
# Chars
## Kell Strongman(level: 5; class: fighter)
### Health(hp: 25; max hp: 80; wounded)
### Inventory(almost full)
steel sword(good condition; damage: +1)
plate armor(creaky)
wooden shield(standard)
### Mind
current thought(urgency high; focused on escape)
current location @Places.Resort

# Places
## Resort
"A mountain lodge above the tree line."
### Yard
### Hall

# Cases
## 4412 outage(priority: high; open) [FIRST]
reporter(name: "Ada")
## 4406 password reset(open)
```

Queries that match the modeling:

```terse
? Chars.Kell.Inventory
? Chars.* [WHERE Its HAS wounded]
? Cases.* [WHERE Its.priority == "high"]
? Chars [CONTAINS "sword"]
```

---

## Formal surface

| Need | Where |
|---|---|
| Normative language reference | `TERSE_Specification.md` |
| Token catalog, EBNF, AST, parser states, full semantics | `syntax/` |
| This guide | the language as operators and agents should write it |

Reserved tail keywords (rejected as directives, fine in names):  
`FUZZY`, `LINQ`, `AUTONUMBER`, `MORE`, `ALL_OBJECTS`, `ALL_CONTAINERS`, `SOURCE`.

Projection forms (`?Name` iterators, `${...}`) are not legal — plain `*` only.
