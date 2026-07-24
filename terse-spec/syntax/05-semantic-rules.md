# TERSE 0.3.0 — Semantic Rules

> Post-parse validation and transformation rules applied to the AST.
> These rules operate after parsing (see `04-parser-states.md`) and
> before the state tree is committed to the runtime model.

---

## 0. Ordering (mirrored from `TERSE_Specification.md` §Ordering)

Sibling order — containers AND objects — is significant state. The
semantic layer enforces:

### 0a. No sorting anywhere

- `serialize()` MUST NOT sort roots or children.
- Query results MUST emit matches in state (document) order.
- No operation moves an item that was not explicitly directed to move.

### 0b. Kind-scoped emission; legacy reopen parsing

Sibling order is kind-scoped: each parent maintains two independent
ordered runs — an object-run and a sub-container-run. The canonical
container body layout is: header (+ attrs) → TEXT → object-run →
sub-container-run. Objects always emit before sub-containers under
the same parent; order within each run is state and preserves
through parse → serialize.

Emitted source MUST NOT contain repeated bare parent-header lines to
encode ordering. Legacy inputs with bare parent-header reopens still
parse — the bare mention merges into the standing parent, and any
following un-headered objects join the parent's object-run in
encounter order — and re-emit in the canonical layout.

### 0c. Insertion defaults

For a NEW child under a parent (not carrying a placement directive):

1. If the source line above the child's declaration is a sibling
   under the same parent, insert immediately after that sibling
   ("anchor above").
2. Otherwise, append to the end of the parent's `children` list.

The parser stamps `prev_sibling_norm` on each fresh AST child; the
state builder threads that value into the anchor-above walk. Reopens
inherit the tracker so a merged-in child anchors on whatever was last
declared under any block of the same parent, in source order.

### 0d. Placement Resolution Algorithm

`[FIRST]` / `[LAST]` / `[BEFORE anchor]` / `[AFTER anchor]` directives
from the tail are collected per parent and applied as one batch
after removals and after insertion defaults have been applied to
NEW children:

1. Scan children in declaration order; collect
   `(norm_name, kind, anchor_display_or_None, span)` for every child
   whose `directives` list includes a placement.
2. Resolve as ONE batch, mutating an `OrderedDict[name → node]` in
   place:
   - `TERSE032`: skip a placement whose anchor is missing, is the
     directed node itself, or is not a sibling under the same
     parent.
   - `TERSE033`: skip cyclic placements
     (e.g. `A [AFTER B]` + `B [AFTER A]`).
   - Same-target lines form a RUN in declaration order — all
     `[FIRST]` lines land as one block at index 0; all `[LAST]`
     lines land as one block at the end; `[BEFORE x]` /
     `[AFTER x]` lines land as one contiguous block against the
     resolved current position of `x`.
3. Idempotence: re-applying the same declaration yields the same
   ordering. Repeated placement of an already-placed run against
   the same anchor is a no-op.

Placement diagnostics (TERSE032, TERSE033) are non-fatal: they
surface on `parser.diagnostics` and the state builds without the bad
placement applied. Other placements in the same batch continue.

### 0e. Composition rules

- At most one placement directive per line (TERSE034).
- Placement + REMOVED = TERSE035.
- Placement composes with MOVED / AS / attribute mutations on the
  same line (`[AFTER fetch; MOVED]`).
- DEPTH + MOVED = TERSE038 (a depth-capped MOVED would silently
  discard descendants below the cap).
- Match-set slicing (`FIRST n` / `LAST n`) runs AFTER filters
  (WHERE / WHEN / CONTAINS) and BEFORE REFERENCES expansion. Per-
  expression slicing happens before the union merges match sets.
  Slice composes with MOVED / NEW / FILL / AS / DEPTH (the DEPTH +
  MOVED TERSE038 rejection is unchanged). At most one slice
  directive per tail — `FIRST n` + `LAST n` together is
  TERSE_QUERY_ERR. `n < 1` or non-integer is TERSE_QUERY_ERR. Bare
  `[FIRST]` / `[LAST]` on a pure query (no landing container) is
  TERSE_QUERY_ERR — placement requires a declarative position.
  Emission stays in state order.

### 0f. Attribute-level ordering

Attribute order within a `(…)` list is state. Variables (identifier
attributes) AND markers (named flags) upsert **in place**; raws
(anonymous slots) always append and cannot be targeted in-language.
New attributes append at the back. REPLACEMENT mode (redeclaring the
list) is the attribute reorder mechanism. There are **no**
attribute-level placement directives — the tail is line-level only.

---

## Overview

Semantic analysis runs in two major phases:

```mermaid
flowchart LR
    AST["Parsed AST"] --> Normalize["1. Normalization"]
    Normalize --> Validate["2. Validation"]
    Validate --> Resolve["3. Reference Resolution"]
    Resolve --> Expand["4. Query Expansion"]
    Expand --> Coerce["5. Type Coercion"]
    Coerce --> Mutate["6. Mutation Application"]
    Mutate --> Final["Committed State"]
```

---

## 1. Name Normalization

Every display name (container, object, attribute identifier) is normalized to
a machine-safe identifier. Normalization happens **once** after parsing and
the normalized form is stored alongside the display form.

### Algorithm

```
function normalize(displayName: string): string {
    let result = displayName

    // Step 1: NFKC normalize and rewrite '@' (handled by host).
    //         Then replace spaces with underscores.
    result = result.replace(/ /g, '_')

    // Step 2: Replace hyphen-minus with underscore. Hyphens are display
    //         sugar; the handle preserves the word-break they mark
    //         instead of eliding it. `Stop-sign` → `Stop_sign`.
    result = result.replace(/-/g, '_')

    // Step 3: Drop every character not in (XID_Continue ∪ '_').
    //         This drops apostrophes and other non-XID punctuation;
    //         underscores and identifier-continue characters survive.
    result = result.replace(/[^A-Za-z0-9_\p{XID_Continue}]/gu, '')

    // Step 4: Prefix with underscore if starts with digit
    if (/^[0-9]/.test(result)) {
        result = '_' + result
    }

    return result
}
```

### Normalization Examples

| Display Name | Normalized | Rule Applied |
|-------------|-----------|--------------|
| `New York` | `New_York` | spaces → `_` |
| `O'Brien` | `OBrien` | apostrophe dropped |
| `high-quality item` | `high_quality_item` | hyphen → `_`, space → `_` |
| `Don't enter` | `Dont_enter` | apostrophe dropped, space → `_` |
| `Jean-Paul's notes` | `Jean_Pauls_notes` | hyphen → `_`, apostrophe dropped, space → `_` |
| `Stop-sign` | `Stop_sign` | hyphen → `_` |
| `Trial 2024 Results` | `Trial_2024_Results` | spaces → `_` |
| `2024 Trial Results` | `_2024_Trial_Results` | digit prefix → `_` prefix |
| `step_00_first` | `step_00_first` | no change needed |

### Invariant

Normalized names match the pattern `[A-Za-z_][A-Za-z0-9_]*`, making them valid
identifiers in Python, JavaScript, C#, and most modern languages.

### Where Normalization Applies

- Container names (`ContainerNode.normalizedName`)
- Object names (`ObjectNode.normalizedName`)
- Attribute identifier names (`IdentifierAttrNode.normalizedName`)
- Flag names (`FlagAttrNode.normalizedName`)
- Reference path segments (`ReferenceNode.normalizedSegments`)

---

## 2. Uniqueness Constraints

After normalization, the following uniqueness rules are enforced.

### 2a. Object Name Uniqueness

**Rule:** Within a single container, no two objects may share the same
normalized name.

```terse
# Inventory
sword(damage: 10)
sword(damage: 20)        // merges into the existing sword; damage becomes 20 (last-write-wins)
```

**Rationale:** Objects are addressed by name within their parent container.
A same-display re-declaration merges into the existing object, so a name always resolves to exactly one object — no ambiguity.

**Resolution:** The second occurrence either merges with the first (if it has
the same display name) or is rejected with `TERSE031` (§2b.1) if display names differ but
normalize to the same value.

### 2b. Container Name Uniqueness

**Rule:** Within a single parent, no two sibling containers may share the
same normalized name at the same depth.

```terse
# World
## City
## City                   // duplicate container 'City' — merges into the existing City
```

**Note:** Re-declaring a container with the **same display name** is **not**
an error — the parser treats it as re-entering the existing container.
Attributes and children are merged.

### 2b.1 Handle Collision (different displays, same handle)

**Rule:** When two siblings (containers OR objects) have **different display
names** that **normalize to the same handle**, parsing rejects the second
declaration with `TERSE031`. This blocks the silent merging of distinct
authored names into one node.

```terse
# Big Resort
# Big_Resort              // ERROR TERSE031: 'Big_Resort' collides with 'Big Resort' (handle: Big_Resort)

# Stop sign
# Stop-sign               // ERROR TERSE031: 'Stop-sign' collides with 'Stop sign' (handle: Stop_sign)
```

**Rationale:** Same-display merges are intentional (re-opening a container).
Different-display merges are almost always an authoring mistake — the second
author wrote a new node and didn't realize their name normalized into an
existing one.

**Diagnostic message:**
> `Cannot add <display>: mapped identifier <handle> already exists in this scope (existing display: <other_display>).`

### 2c. Attribute Identifier Uniqueness

**Rule:** Within a single attribute list, each identifier name (normalized)
must be unique. The last value wins.

```terse
health(hp: 25; hp: 30)    // hp resolves to 30 — last-write-wins
```

**Flags** do not have this constraint — duplicate flags are idempotent.

---

## 3. Reference Resolution

References (`@`-paths) are resolved after the full document has been parsed.
Resolution uses a path-matching algorithm.

### Resolution Algorithm

```
function resolveReference(ref: ReferenceNode, stateTree: DocumentNode): Node? {
    let segments = ref.normalizedSegments  // e.g. ["Characters", "Kell"]

    // Phase 1: Try exact match from root
    let node = walkPath(stateTree, segments)
    if (node) return node

    // Phase 2: Try partial match (search for first segment as container name)
    for each container in stateTree.allContainers() {
        if (container.normalizedName == segments[0]) {
            let node = walkPath(container, segments.slice(1))
            if (node) return node
        }
    }

    return null  // unresolved reference
}

function walkPath(root: Node, segments: string[]): Node? {
    let current = root
    for each segment in segments {
        let child = current.children.find(c =>
            c.normalizedName == segment || c.displayName == segment
        )
        if (!child) return null
        current = child
    }
    return current
}
```

### Resolution Rules

1. **Display or normalized** — path segments match against both `displayName` and
   `normalizedName` of each node. `@Characters.Alex Sterling` and
   `@Characters.Alex_Sterling` resolve to the same node.

2. **Minimum depth** — references with only one segment are ambiguous; two or
   more segments are recommended for reliable resolution.

3. **Valid targets** — references can point to containers, objects, or identifier
   attributes. They **cannot** point to flags or raw values.

4. **TEXT path** — `@Container.TEXT` resolves to the container's text content.

5. **Unresolved references** — remain in the AST as-is. They are not errors at
   parse time (the target may be defined later or externally).

### 3.1 Reference integrity

References are pointers, not constraints. The runtime does not maintain
referential integrity between declarations and reference targets:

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

### Examples

```terse
# Characters
## Kell
current location @Places.Resort     // resolves to Container 'Resort' under 'Places'
remembering @Characters.Anya        // resolves to Container 'Anya' under 'Characters'

# Relationships
connection @Characters.Kell         // resolves to Container 'Kell'
```

---

## 4. Type Coercion

Values in identifier attributes are parsed according to a strict priority order.
No implicit coercion occurs — the parser determines the type at parse time.

### Parsing Priority

```mermaid
flowchart TD
    V["Raw value text"] --> Bool{"Is 'true' or 'false'?"}
    Bool -->|yes| BoolType["bool"]
    Bool -->|no| Int{"Matches /^[+-]?\\d+$/?"}
    Int -->|yes| IntType["int"]
    Int -->|no| Float{"Matches /^[+-]?\\d+\\.\\d+$/?"}
    Float -->|yes| FloatType["float"]
    Float -->|no| DT{"Matches MM/DD/YYYY?"}
    DT -->|yes| DateTimeType["datetime"]
    DT -->|no| Str{"Starts with '\"'?"}
    Str -->|yes| StringType["string"]
    Str -->|no| Error["INVALID — unquoted text"]
```

### Rules

| Value Text | Parsed As | Notes |
|-----------|-----------|-------|
| `true` | `bool(true)` | Case-sensitive |
| `false` | `bool(false)` | Case-sensitive |
| `25` | `int(25)` | Plain digits |
| `+3` | `int(3)` | Sign prefix + digits |
| `-5` | `int(-5)` | Sign prefix + digits |
| `0.94` | `float(0.94)` | Decimal point present |
| `3.14` | `float(3.14)` | |
| `03/15/2024` | `datetime(2024-03-15)` | MM/DD/YYYY format only |
| `"hello"` | `string("hello")` | Quoted |
| `doom` | **ERROR** | Unquoted text after `:` is invalid |

### Sign Handling

- `+` or `-` followed by digits → parsed as integer value
- `damage: +3` → `int(3)` (the `+3` encodes "plus three")
- `modifier: -5` → `int(-5)`
- `+` or `-` NOT followed by digits → attribute mutation prefix (see §6)

### Coercion in Predicate Expressions

Within `WHERE` expressions, values are compared using their parsed types.
The comparison engine does **not** coerce between types:

- `int == int` → valid
- `string == string` → valid
- `int == string` → always `false`

---

## 5. Container Path Expansion (Navigation Shortcuts)

Dot-path shortcuts in container declarations are expanded into nested containers
during semantic analysis.

### Expansion Rule

A container declared as `# A.B.C` at depth 1 is equivalent to:

```terse
# A
## B
### C
```

### Algorithm

```
function expandPath(container: ContainerNode): ContainerNode[] {
    if (container.pathSegments.length <= 1) return [container]

    let nodes = []
    let baseDepth = container.depth

    for (let i = 0; i < container.pathSegments.length; i++) {
        let node = createContainer({
            depth: baseDepth + i,
            displayName: container.pathSegments[i],
            // Only the last segment gets the original attrs/children
            attributes: i === last ? container.attributes : [],
            children: i === last ? container.children : []
        })
        nodes.push(node)
    }

    return nodes  // nested parent → child chain
}
```

### Example

```terse
# Characters.Kell
## Health
wounded
```

Expands to:

```terse
# Characters
## Kell
### Health
wounded
```

### Merge Behavior

If the intermediate containers already exist in the state tree, the expansion
**merges** into them rather than creating duplicates:

```terse
# Characters
## Anya
brave

# Characters.Kell     // 'Characters' already exists — merges
## Health
wounded
```

Result: `Characters` has two children: `Anya` and `Kell`.

---

## 6. Mutation Semantics

TERSE uses a **replace-by-default** model for attributes. The mutation mode is
determined by whether ALL attributes in the list have explicit `+`/`-` prefixes.

### 6a. Attribute Mutation Modes

**REPLACEMENT mode** (default): When NOT all attributes have `+`/`-` prefixes,
the declared attributes **completely replace** all existing attributes.

```terse
## Kell(wounded; hp: 25)        // replaces ALL existing attrs with exactly these
health(hp: 25; wounded)          // replaces ALL health attrs with exactly these
```

**MODIFY mode**: Triggered ONLY when **every** attribute in the list has a `+`
or `-` prefix. This surgically adds/removes while preserving unmentioned attributes.

```terse
## Kell(+wounded; -healthy)      // adds 'wounded', removes 'healthy', preserves rest
health(+hp: 30; -wounded)        // sets hp to 30, removes wounded, preserves rest
```

**Mixed prefixed/unprefixed** = TERSE042. The attribute list applies
no change; existing attributes on the target are untouched. The line's
structural effects survive (the node is still created if new; children
and subsequent lines still apply). Add `[MERGED]` to opt into MODIFY
without prefixing every attribute:
```terse
## Kell(+saved; ending)          // TERSE042 — attribute list discarded
## Kell(+saved; ending) [MERGED] // MODIFY — adds 'saved', adds 'ending'
```

### 6b. Attribute Operations

| Operation | Syntax | Mode | Behavior |
|-----------|--------|------|----------|
| **Set flag** | `flag_name` | Replace | Part of replacement set |
| **Set identifier** | `name: value` | Replace | Part of replacement set |
| **Add flag** | `+flag_name` | Modify | Flag added if absent; no-op if present |
| **Add/Update identifier** | `+name: value` | Modify | Value set; replaces existing value for that name |
| **Remove flag** | `-flag_name` | Modify | Flag removed if present; no-op if absent |
| **Remove identifier** | `-name` | Modify | Entire identifier (name + value) removed |
| **Remove bracketed** | `-[multi word]` | Modify | Multi-word flag/identifier removed |
| **Add bracketed** | `+[multi word]` | Modify | Multi-word flag added |
| **Clear all** | `()` | — | All attributes removed from the node |

**Note:** The `+` prefix is NOT deprecated — it is essential for triggering modify mode.

### 6c. Object Mutations

| Operation | Syntax | Behavior |
|-----------|--------|----------|
| **Add/Update** | `object_name(attrs)` | Object created or attributes replaced/modified per mode |
| **Remove (keyword)** | `object_name [REMOVED]` | Object marked for deletion |
| **Remove (prefix)** | `-object_name` | Same as `[REMOVED]` |

### 6d. Container Mutations

| Operation | Syntax | Behavior |
|-----------|--------|----------|
| **Add/Update** | `## Name(attrs)` | Container created or attributes replaced/modified per mode |
| **Remove** | `## Name [REMOVED]` | Container and all children removed |
| **Rename** | `## NewName [WAS OldName]` | Old name tracked; node is renamed |
| **Clear attrs** | `## Name()` | Attributes cleared, children preserved |

### 6e. Mutation Ordering

Mutations within a single declaration are applied **in document order**:

1. Container declarations processed top-to-bottom
2. Object lines processed in order within each container
3. Attribute items processed left-to-right within `(…)`

This means later declarations can override earlier ones:

```terse
# Characters
## Kell(wounded)          // 1: add flag 'wounded'
## Kell(-wounded; +healed) // 2: remove 'wounded', add 'healed'
```

Result: Kell has `healed` but not `wounded`.

---

## 7. Query Output Contract

Three normative rules govern every read-only query result. Conforming
implementations must satisfy all three:

1. **No shaping.** Output is real state, re-parseable as TERSE source. The
   engine must not synthesize wrappers, header containers, per-query labels,
   or report-style metadata. No synthetic results container ("Query Results",
   underscored or otherwise), no per-query `Query_N(…)` header line. Whatever
   the query returns is valid TERSE that could be loaded back into the
   engine as state.
2. **Always unioned.** A query call may carry multiple `?` expressions. All
   matches across all expressions are merged into a single deduplicated result
   set, sorted hierarchically. There are no per-query labels, separators, or
   metadata wrappers that group output by source expression.
3. **Ancestors preserved.** When a match lives below the root, every container
   along the path from root to the match is included in the output with its
   attributes intact. The result is unambiguous about where each match sits in
   the tree.

These rules apply in pure read-only mode. In-place mode adds the additional
context-stripping rule in §7a below; the three rules above are not weakened
by in-place placement — they govern what gets emitted, in-place mode only
governs *where* the emitted state is placed and which prefix segments are
stripped.

---

## 7a. In-Place Context Stripping

When a query runs in declarative position (a `?` line inside a state
declaration), its matches are placed as children of the most recent enclosing
container. The literal-named prefix of the query path is **stripped** from the
placed result; segments matched by a wildcard are **preserved** as part of the
placed structure.

> **Rule.** The literal-named prefix of the query path is stripped from the
> placed result. Any segment matched by a wildcard is preserved as part of
> the placed structure.

This rule is what makes the following pair behave differently in in-place
mode while emitting the same lines in pure read-only mode:

```terse
# My Resort
? Places.Resort        // Resort + its subtree placed under My Resort.
                       //   `Places` is the literal prefix — stripped.

# My Buckets
? Places.*.Bucket      // Each *-matched container (with its Bucket child)
                       //   placed under My Buckets. `Places` is the literal
                       //   prefix — stripped. The * match is preserved as
                       //   the disambiguating outer container.

# Just Children
? Places.Resort.*      // Resort's subtree (with Resort itself dropped)
                       //   placed under Just Children. The literal
                       //   prefix `Places.Resort` is stripped; `.*`
                       //   keeps the subtree below.
```

In-place context stripping is purely a **placement-time semantic rule**. It
does not change the path/navigation grammar (queries always parse the same
way) and it does not give `*` a second job. The asymmetry between
`? Path.Name` and `? Path.Name.*` in in-place mode emerges entirely from the
literal-prefix-stripping rule applied to a path that does or does not extend
past the literal tail. `*` remains the path-segment wildcard in both pure
and in-place modes.

---

## 7b. Query Expansion (Two-Phase Pipeline)

Declarative commands (queries inside declarations) are processed in two phases.

### Phase 1: Expand

All `?` queries in the document are resolved against the **current state tree**
and replaced by their results.

```mermaid
flowchart LR
    DeclDoc["Declaration with ?"] --> Resolve["Resolve query paths"]
    Resolve --> Match["Find matching nodes"]
    Match --> Filter["Apply read-only directives<br/>(WHERE, WHEN, etc.)"]
    Filter --> Substitute["Replace ? line with<br/>matched state"]
    Substitute --> Expanded["Fully expanded document<br/>(no ? lines remain)"]
```

#### Expansion Rules

| Query Form | Expansion |
|-----------|-----------|
| `? Path.Name` | Single matched node + its full subtree copied inline |
| `? Path.*` | Each direct child of `Path` (with its subtree) copied inline |
| `? Path [DEPTH 2]` | Path's subtree, depth-bounded to 2 levels, copied inline |
| `? *.Inventory` | Each `Inventory` node anywhere a leading wildcard matches, copied inline |
| `? Path.*.Bucket` | Each `*`-matched container that has a `Bucket` child, copied inline (with the matching containers preserved as the disambiguating context) |

In every form, the placement level is carried by the **enclosing
container declaration**. The bare `?` line is the sole
declarative-command shape; a leading depth marker before the `?` is a
parse error (`TERSE012`). See the *In-Place Context Stripping* rule
above for how the literal-named prefix of the query path interacts
with placement.

#### Attribute Modifications on Queries

Attributes on the query line are applied to **each** expanded result:

```terse
# Target
? Source.Item(+added flag; -unwanted)
```

Each item copied from `Source` gets `added flag` added and `unwanted`
removed. The list is fully prefixed, so it is MODIFY mode; a mixed
list would trip TERSE042.

### Phase 2: Process

The fully expanded document (with no `?` lines remaining) is processed as
normal state declarations. All the standard mutation rules (§6) apply.

```mermaid
flowchart LR
    Expanded["Expanded doc"] --> Parse["Parse as declarations"]
    Parse --> Apply["Apply mutations to state"]
    Apply --> State["Updated state tree"]
```

### Mutation Directives in Expansion

Mutation directives modify how expansion interacts with the state tree:

| Directive | Phase | Effect |
|-----------|-------|--------|
| `MOVED` | Expand | Source node is deleted after copying to target |
| `NEW` | Process | Target's named subtree is cleared before applying expanded results |
| `FILL` | Process | Whole declaration block is skipped if the target already has the named child |
| `[AS Name]` | Expand | Matched node is renamed during copy (single-node only) |
| `REMOVED` | Process | Node is marked for deletion |
| `APPEND "text"` | Process | Text appended to container's TEXT attribute |
| `MERGED` | Expand | Forces modify-mode for query-line attribute changes without requiring `+`/`-` prefixes |

### Example: Full Pipeline

Input:
```terse
# Party
## Inventory
? Loot.Chest.*                    // expand: copy all Chest children
? Templates.Sword [AS Excalibur]  // expand: copy Sword, rename
old broken shield [REMOVED]       // process: mark for removal
```

After Phase 1 (Expand):
```terse
# Party
## Inventory
gold coins(quantity: 50)          // from Loot.Chest
health potion(charges: 3)         // from Loot.Chest
Excalibur(damage: 10; enchanted)  // from Templates.Sword, renamed
old broken shield REMOVED
```

After Phase 2 (Process):
- `gold coins` merged into `Party.Inventory`
- `health potion` merged into `Party.Inventory`
- `Excalibur` merged into `Party.Inventory`
- `old broken shield` removed from `Party.Inventory`

---

## 8. Directive Compatibility

Not all directives can be combined. The following table defines valid
combinations.

### Read-Only Directive Compatibility

| | WHERE | REFERENCES | CONTAINERS | WHEN | CONTAINS |
|--|:---:|:---:|:---:|:---:|:---:|
| **WHERE** | — | yes | yes | yes | yes |
| **REFERENCES** | yes | — | no | yes | yes¹ |
| **CONTAINERS** | yes | no | — | yes | yes |
| **WHEN** | yes | yes | yes | — | yes |
| **CONTAINS** | yes | yes¹ | yes | yes | yes |

- `REFERENCES` and `CONTAINERS` are **mutually exclusive** (contradictory scope).
- ¹ **CONTAINS + REFERENCES**: CONTAINS filters BEFORE REFERENCES
  expands. Referenced-in nodes are not re-filtered by CONTAINS.
- Reserved future directives (see `01-token-catalog.md` §2d) are
  rejected with diagnostic `TERSE023` and cannot appear in any
  compatibility row.

### WHERE edge semantics

- **Missing attribute:** `Its.x` on a node without `x` yields *absent*.
  Every comparison against absent is **false** (including `==`); `HAS`
  is false. No diagnostic — heterogeneous candidate sets are the
  normal case for filters.
- **Type mismatch:** a comparison whose operands cannot be compared
  under the value's type (e.g. `Its.hp > 30` where hp is the string
  `"unknown"`) evaluates **false**. No coercion, no diagnostic.
- Boolean composition proceeds normally (`false OR ...` can still
  match).
- These rules apply identically in read-only WHERE and decl-command
  WHERE.

### Match-set slicing (`FIRST n` / `LAST n`)

- The `n`-arg form is a query-tail directive; it composes with every
  read-only directive above. Slicing runs AFTER filters
  (WHERE / WHEN / CONTAINS) and BEFORE REFERENCES expansion.
- Multi-expression queries slice each expression's match set
  independently before the union merges them.
- At most one slice directive per tail — `FIRST n` + `LAST n`
  together is TERSE_QUERY_ERR.
- Composes with MOVED / NEW / FILL / AS / DEPTH on decl-command
  queries (the DEPTH + MOVED TERSE038 rejection is unchanged).
- Bare `[FIRST]` / `[LAST]` (no argument) is the placement
  directive on declarations and decl-command landings. On a pure
  query it has no landing container and is TERSE_QUERY_ERR — use
  the `n`-arg form for pure-query slicing.
- Emission stays in state order (never reversed).

### Mutation Directive Compatibility

| | MOVED | NEW | FILL | AS | REMOVED |
|--|:---:|:---:|:---:|:---:|:---:|
| **MOVED** | — | yes | yes¹ | yes | no |
| **NEW** | yes | — | no | yes | no |
| **FILL** | yes¹ | no | — | yes | no |
| **AS** | yes | yes | yes | — | no |
| **REMOVED** | no | no | no | no | — |

- `REMOVED` is always standalone — it cannot combine with copy/move operations.
- `AS` requires a single-node query (not wildcards) — diagnostic error otherwise.
- `MOVED` + `AS` = move and rename in one operation.
- `NEW` + `FILL` are mutually exclusive (contradictory conflict-resolution modes) → `TERSE_QUERY_ERR`.
- ¹ `MOVED` + `FILL`: when `FILL` skips integration (target name already
  present), `MOVED` does **not** delete the source. The MOVED effect is
  "after the move completes" — if no move happened, the source stays.

### Read-Only + Mutation Combination

Read-only directives (WHERE, WHEN, etc.) can appear **before** mutation
directives inside the same tail to filter which nodes are affected:

```terse
? Characters.* [WHERE Its.hp < 10; NEW]
```

Order: filter with `WHERE` first, then run the conflict-resolution
mutation (here: replace each filtered match wholesale via `NEW`).

---

## 9. WAS Directive Semantics

`[WAS OldName]` enables rename tracking across state updates.

### Rules

1. **Recording**: `## NewName [WAS OldName]` stores the mapping
   `OldName → NewName` on the container/object node.

2. **Query Resolution**: When a query references `OldName` and no
   node with that name exists, the resolver checks WAS mappings and
   redirects to `NewName`.

3. **Transitivity**: WAS chains are followed: if `C [WAS B]` and
   `B [WAS A]`, then a query for `A` resolves to `C`.

4. **Scope**: WAS applies to the node and its normalized variants.
   `[WAS Old Name]` also matches `Old_Name`.

### Example

```terse
# Teams
## Engineering [WAS Development]  // renamed from Development

// Later, a query for Development resolves to Engineering
? Teams.Development               // → Teams.Engineering
```

---

## 10. Validation Summary

All semantic validations, ordered by phase:

| # | Phase | Rule | Error If Violated |
|---|-------|------|-------------------|
| 1 | Normalize | All names must normalize to valid identifiers | Invalid character in name |
| 2 | Validate | Object names resolve to one node per container (§2a) | Merge (same display) or `TERSE031` |
| 3 | Validate | Container names unique per parent+depth (§2b) | Merge or error |
| 4 | Validate | Identifier attrs unique per list (§2c) | Last-write-wins (warning) |
| 5 | Validate | Text content only on containers | Text block under object → error |
| 6 | Validate | `AS` requires single-node query | `AS` on wildcard → error |
| 7 | Validate | Directive compatibility (§8) | Incompatible directive combo → error |
| 8 | Resolve | References resolved (§3) | Unresolved → warning (not error) |
| 9 | Expand | Query targets exist | No matches → empty expansion |
| 10 | Expand | `MOVED` source must exist | Missing source → error |
| 11 | Coerce | Values after `:` must be typed (§4) | Unquoted text → error |
| 12 | Mutate | `REMOVED` node must exist | Missing target → warning |
| 13 | Mutate | `()` clear — node must exist | Missing target → no-op |

---

## Cross-References

- **Token definitions** → `01-token-catalog.md`
- **Grammar productions** → `02-grammar.md`
- **AST node types** → `03-ast-nodes.md`
- **Parser state machine** → `04-parser-states.md`
