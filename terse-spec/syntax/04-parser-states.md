# TERSE 0.3.0 — Parser State Machine

> State diagrams for the TERSE line-oriented parser.
>
> Line-processing states each end with a **tail scan** as their final
> substate before `EOL`. After the line's name / attrs / reference are
> consumed, the parser peeks for `WS0 '['` (whitespace before the tail
> is optional per the iron-rule whitespace-lenience corollary — see
> the main spec §Iron Rule); on hit it enters `TailScan`:
>
> ```
> TailScan := '[' TailBody ']' EOL
> TailBody := DirectiveSeg { ';' DirectiveSeg }
> DirectiveSeg := WS0 CAPS_KEYWORD [ WS1 ArgText ]
> ArgText := (quote-aware + bracket-nesting-aware byte scan up to
>             the next TOP-LEVEL ';' or ']')
> ```
>
> Empty tail = TERSE039; unknown keyword first token = TERSE040;
> both are fatal at the containing line. A `[` in identifier-position
> (during Name capture) hits TERSE028 and drops the containing unit
> per iron-rule escalation.
>
> The Query line handler (bare `?`) also runs `TailScan` after its
> path is consumed, unifying query modifiers and mutation directives
> under the same tail machinery.
>
> The parser additionally maintains a **sibling tracker**
> (`_prev_sibling_norm`) keyed by parent-node id, stamping each fresh
> child's `prev_sibling_norm` field so the state builder can honor
> the anchor-above insertion default.

---

## Architecture Overview

The TERSE parser is **line-oriented** with a two-phase pipeline:

1. **Pre-parse** — classify each line, strip comments, track parenthesis balance
2. **Parse** — process each classified line through its state handler

The only multi-line construct is the triple-quoted text block
(`"""…"""`); it is handled by accumulation states that collect lines
before parsing. Multi-line attribute lists are not supported (see
`02-grammar.md` §10 and `01-token-catalog.md` §11b).

```mermaid
flowchart LR
    Input["Raw Lines"] --> PreParse["Pre-Parser<br/>(classify + strip)"]
    PreParse --> Dispatch["Line Dispatcher"]
    Dispatch --> CS["Container State"]
    Dispatch --> OS["Object State"]
    Dispatch --> TS["Text State"]
    Dispatch --> QS["Query State"]
    CS --> AST["AST Builder"]
    OS --> AST
    TS --> AST
    QS --> AST
```

---

## A. Top-Level Line Classification

The pre-parser examines the first non-whitespace character(s) of each line to
classify it. This is the entry point for every line.

### State Diagram

```mermaid
stateDiagram-v2
    [*] --> ReadLine

    ReadLine --> StripComment: has '//'
    ReadLine --> Classify: no comment
    StripComment --> Classify: comment removed

    Classify --> ContainerState: starts with '#'
    Classify --> TripleQuoteState: starts with '\"\"\"'
    Classify --> TextSugarState: starts with '\"'
    Classify --> QueryState: starts with '?'
    Classify --> ObjectState: other content
    Classify --> SkipBlank: empty / whitespace only

    SkipBlank --> [*]
    ContainerState --> [*]
    ObjectState --> [*]
    TextSugarState --> [*]
    TripleQuoteState --> [*]
    QueryState --> [*]
```

### States

| State | Entry Condition | Action |
|-------|----------------|--------|
| `ReadLine` | Start of every line | Read raw text, trim trailing whitespace |
| `StripComment` | Line contains `//` outside quotes | Remove comment text, preserve content |
| `Classify` | After stripping | Inspect first non-WS chars |
| `ContainerState` | First char is `#` | Delegate to container parser (§B) |
| `TripleQuoteState` | First 3 chars are `"""` | Toggle text block accumulation (§D) |
| `TextSugarState` | First char is `"` (not `"""`) | Parse single-line display text |
| `QueryState` | First char is `?` | Delegate to query parser (§C) |
| `ObjectState` | Any other content | Delegate to object parser (§B, object variant) |
| `SkipBlank` | Empty or whitespace-only | No AST node produced |

### Transitions

| From | To | Trigger |
|------|------|---------|
| `ReadLine` | `StripComment` | `//` found outside quoted string |
| `ReadLine` | `Classify` | No comment marker |
| `Classify` | `ContainerState` | `/^#{1,}/` matches |
| `Classify` | `TripleQuoteState` | `/^"""/` matches |
| `Classify` | `TextSugarState` | `/^"[^"]/` matches |
| `Classify` | `QueryState` | `/^\?/` matches |
| `Classify` | `ObjectState` | No special prefix |
| `Classify` | `SkipBlank` | Line is empty |

---

## B. Container & Object Line Parsing

Container and object lines share a similar parsing flow: extract name, check
for directives, parse attributes, check for trailing reference.

### State Diagram

```mermaid
stateDiagram-v2
    [*] --> ParseDepth: container line

    ParseDepth --> ParseName: depth counted
    note right of ParseDepth: Count '#' chars

    [*] --> CheckRemovePrefix: object line
    CheckRemovePrefix --> ParseName: '-' consumed or absent

    ParseName --> CheckDot: name word ended
    CheckDot --> ParseName: '.' found (path segment)
    CheckDot --> CheckDirective: no '.'

    CheckDirective --> ParseWAS: 'WAS' keyword
    CheckDirective --> MarkRemoved: 'REMOVED' keyword
    CheckDirective --> CheckAttrList: no directive keyword

    ParseWAS --> ConsumeWASArg: '(' found
    ConsumeWASArg --> CheckAttrList: ')' found

    MarkRemoved --> CheckAttrList

    CheckAttrList --> EnterAttrParse: '(' found
    CheckAttrList --> CheckReference: no '('

    EnterAttrParse --> AttrListParsing: see §B-Attrs below
    AttrListParsing --> CheckReference: ')' found

    CheckReference --> ParseReference: '@' found
    CheckReference --> EmitNode: no '@'

    ParseReference --> EmitNode: reference path consumed

    EmitNode --> [*]
```

### Attribute List Sub-States

```mermaid
stateDiagram-v2
    [*] --> AttrStart: '(' consumed

    AttrStart --> CheckEmpty: peek next
    CheckEmpty --> EmitClear: ')' immediately (empty parens)
    CheckEmpty --> AttrItem: has content

    AttrItem --> CheckModifier: start of attribute
    CheckModifier --> ReadRemove: '-' found
    CheckModifier --> ReadDeprecatedAdd: '+' found
    CheckModifier --> ReadAttrContent: no modifier

    ReadRemove --> CheckBracket: after '-'
    CheckBracket --> ReadBracketed: '[' found
    CheckBracket --> ReadAttrContent: no '['

    ReadDeprecatedAdd --> ReadAttrContent: emit TERSE005

    ReadBracketed --> ReadAttrContent: ']' found

    ReadAttrContent --> TryColon: scan name chars
    TryColon --> ReadValue: ':' found (identifier attr)
    TryColon --> EmitFlag: ';' or ')' (flag attr)

    ReadValue --> ParseBool: 'true'/'false'
    ReadValue --> ParseNumber: digit or +/-
    ReadValue --> ParseDateTime: digit pattern MM/DD
    ReadValue --> ParseQuotedStr: '"' found
    ReadValue --> ValueError: none matched

    ParseBool --> EmitAttr
    ParseNumber --> CheckDecimal: '.' in number
    CheckDecimal --> EmitFloat: has decimal
    CheckDecimal --> EmitInt: no decimal
    ParseDateTime --> EmitAttr
    ParseQuotedStr --> ScanString: scan to closing '"'
    ScanString --> EmitAttr: '"' found
    EmitFloat --> EmitAttr
    EmitInt --> EmitAttr

    EmitFlag --> NextAttr
    EmitAttr --> NextAttr

    NextAttr --> AttrItem: ';' found
    NextAttr --> LegacySep: ',' found (emit TERSE010)
    LegacySep --> AttrItem
    NextAttr --> AttrDone: ')' found

    EmitClear --> [*]
    AttrDone --> [*]
```

### States Reference

| State | Description |
|-------|-------------|
| `ParseDepth` | Count consecutive `#` characters to determine container depth |
| `CheckRemovePrefix` | Check for leading `-` on object lines (removal shorthand) |
| `ParseName` | Accumulate identifier characters into display name |
| `CheckDot` | If `.` follows name, continue as path segment; otherwise move to directives |
| `CheckDirective` | Look for reserved keywords `WAS`, `REMOVED` after name |
| `ParseWAS` | Consume `[WAS OldName]` argument |
| `MarkRemoved` | Flag node for removal |
| `CheckAttrList` | Skip any whitespace after the name (silently trimmed off the name run — iron-rule lenience), then look for `(` to begin attribute parsing |
| `CheckEmpty` | Detect `()` empty parens → clear all attributes |
| `AttrItem` | Parse one attribute (flag, identifier, or raw value) |
| `CheckModifier` | Detect `-` (remove) or `+` (deprecated add) prefix |
| `ReadBracketed` | Read `[multi word name]` for bracketed mutations |
| `TryColon` | After reading name chars, check for `:` to determine flag vs identifier |
| `ReadValue` | Parse the typed value after `:` |
| `CheckReference` | After attrs, look for `@` to begin reference parsing |

### Diagnostic Emissions

| State | Diagnostic | Condition |
|-------|-----------|-----------|
| `ReadDeprecatedAdd` | `TERSE005` | `+` prefix used on attribute |
| `LegacySep` | `TERSE010` | `,` used as separator |
| `AttrStart` | `TERSE001` | Unbalanced parentheses |
| `ScanString` | `TERSE002` | Unescaped line break in string |
| `AttrDone` | `TERSE003` | Content after closing `)` (except `//` or `@`) |
| `AttrItem` | `TERSE004` | Nested `(` inside attribute list |
| `ReadValue` | `TERSE006` | `(` or `)` inside value |
| `ReadValue` | `TERSE007` | `#` inside value |
| `ReadValue` | `TERSE008` | `.` inside value |
| `NextAttr` | `TERSE009` | `;;` empty attribute segment |

---

## C. Query / Command Parsing

Queries (`?` prefix) are parsed differently in read-only context vs. inside
state declarations (declarative commands).

### State Diagram

```mermaid
stateDiagram-v2
    [*] --> ConsumeQuestion: '?' at line start

    ConsumeQuestion --> CheckContext: determine context
    CheckContext --> ReadOnlyQuery: top-level or standalone
    CheckContext --> DeclCommand: inside container declaration
    CheckContext --> RejectDeclLevelMarker: depth marker preceded '?'

    ReadOnlyQuery --> ParseQueryPath
    DeclCommand --> ParseQueryPath
    RejectDeclLevelMarker --> [*]: emit TERSE012

    ParseQueryPath --> PathSegment: name chars
    PathSegment --> CheckPathOp: segment done

    CheckPathOp --> PathSegment: '.' then name
    CheckPathOp --> WildcardSeg: '.' then '*'
    CheckPathOp --> RejectPathDepth: '.' then '#'
    CheckPathOp --> ReservedRejection: '.' then '?'
    CheckPathOp --> DoneWithPath: space or EOL

    WildcardSeg --> CheckPathOp
    RejectPathDepth --> [*]: emit TERSE037

    ReservedRejection --> [*]: emit TERSE022

    DoneWithPath --> CheckAttrMods: '(' found
    DoneWithPath --> ScanDirectives: keyword follows
    DoneWithPath --> EmitQuery: EOL

    CheckAttrMods --> AttrListParsing: parse as attr list
    AttrListParsing --> ScanDirectives: ')' found

    ScanDirectives --> ParseWHERE: 'WHERE'
    ScanDirectives --> ParseREFERENCES: 'REFERENCES'
    ScanDirectives --> ParseCONTAINERS: 'CONTAINERS'
    ScanDirectives --> ParseWHEN: 'WHEN'
    ScanDirectives --> RejectReservedDirective: keyword is one of the reserved directives in 01-token-catalog.md §2d
    ScanDirectives --> ParseMOVED: 'MOVED' (decl only)
    ScanDirectives --> ParseNEW: 'NEW' (decl only)
    ScanDirectives --> ParseFILL: 'FILL' (decl only)
    ScanDirectives --> ParseAS: 'AS' (decl only)
    ScanDirectives --> ParseMERGED: 'MERGED' (decl only)
    ScanDirectives --> EmitQuery: no more directives

    RejectReservedDirective --> [*]: emit TERSE023

    ParseWHERE --> ConsumeParenExpr: '(' expression ')'
    ParseWHEN --> ConsumeParenExpr
    ParseAS --> ConsumeParenExpr
    ConsumeParenExpr --> ScanDirectives: ')' found

    ParseREFERENCES --> ScanDirectives: no argument
    ParseCONTAINERS --> ScanDirectives
    ParseMOVED --> ScanDirectives
    ParseNEW --> ScanDirectives
    ParseFILL --> ScanDirectives
    ParseMERGED --> ScanDirectives

    EmitQuery --> [*]
```

### States Reference

| State | Description |
|-------|-------------|
| `ConsumeQuestion` | Consume the leading `?` |
| `CheckContext` | Determine if query is read-only or declarative command |
| `RejectDeclLevelMarker` | A `DepthMarker` preceded the `?` on a declarative-command line. Emit `TERSE012`; bare `?` is the only legal placement form. |
| `ParseQueryPath` | Build path from segments separated by `.` |
| `PathSegment` | Read one named path segment |
| `WildcardSeg` | Consume `*` wildcard segment (mid-path or trailing) |
| `RejectPathDepth` | Reached when a path segment begins with `#`. Depth bounds live in the `[DEPTH n]` tail directive; any `#` inside a query path emits `TERSE037`. |
| `ReservedRejection` | Reached when a path segment begins with `?` (iterator form). Reserved for projection and rejected with `TERSE022`. |
| `RejectReservedDirective` | Reached when a directive keyword matches one of the reserved future directives listed in `01-token-catalog.md` §2d. Emit `TERSE023` and abort the line. |
| `CheckAttrMods` | Look for `(attr modifications)` on the query |
| `ScanDirectives` | Scan for directive keywords (`WHERE`, `MOVED`, etc.) |
| `ConsumeParenExpr` | Read parenthesized argument for directives |

### Diagnostic Emissions

| State | Diagnostic | Condition |
|-------|-----------|-----------|
| `ConsumeQuestion` | `TERSE011` | `?` followed immediately by `((` |
| `RejectDeclLevelMarker` | `TERSE012` | Declarative-command line begins with a depth marker before the `?`. |
| `RejectPathDepth` | `TERSE037` | `#` / `##` / `###` in a query path. Depth bounds live in the `[DEPTH n]` tail directive. |
| `ReservedRejection` | `TERSE022` | Iterator path segment (path-position `?` or `?Name`). Reserved for projection. |
| `RejectReservedDirective` | `TERSE023` | Directive keyword matches an entry in the reserved future-directive table (`01-token-catalog.md` §2d). |
| `EmitQuery` | `TERSE015` | Unexpanded `?` in final state |

---

## D. Text Block Parsing

Text blocks use triple quotes (`"""`) and span multiple lines. The parser
enters an accumulation mode.

### State Diagram

```mermaid
stateDiagram-v2
    [*] --> Idle

    Idle --> OpenBlock: line is '\"\"\"'
    note right of Idle: Normal line processing

    OpenBlock --> Accumulating: record block start
    note right of OpenBlock: Validate: must be<br/>child of container

    Accumulating --> Accumulating: line is not '\"\"\"'
    note right of Accumulating: Append line to buffer

    Accumulating --> CloseBlock: line is '\"\"\"'

    CloseBlock --> EmitTextNode: build TextContentNode
    EmitTextNode --> Idle

    Idle --> EmitSugarText: line starts with '"' (not '\"\"\"')
    note left of EmitSugarText: Single-line shorthand<br/>for TEXT attribute
    EmitSugarText --> Idle
```

### States Reference

| State | Description |
|-------|-------------|
| `Idle` | Not inside a text block; normal line classification |
| `OpenBlock` | `"""` encountered on its own line; begin accumulation |
| `Accumulating` | Inside a text block; every line is text content, with the single triple-quote block escape (`\"""`) applied |
| `CloseBlock` | Second `"""` encountered (unescaped, on its own line); finalize text content |
| `EmitTextNode` | Create `TextContentNode` with form `"block"` |
| `EmitSugarText` | Parse `"…"` as single-line text; create node with form `"sugar"` |

### Constraints

- `"""` must appear on its own line (no other content except optional comment).
- Only containers can have text blocks. If a text block appears under an object,
  the parser emits an error.
- The text block accumulation overrides normal line classification — lines inside
  a `"""` block are **not** classified as containers, objects, etc.
- **Escape processing.** A block has exactly one escape sequence —
  the four characters `\"""` collapse to the literal `"""`. Every
  other byte inside a block is literal (see `01-token-catalog.md`
  §9b). The close-marker scan compares against the unescaped source
  line, so an escaped `\"""` never closes the block. `TERSE026` does
  not fire inside a block — there are no "unknown escapes" here.
- An unclosed block (open `"""` with no matching close before EOF) emits
  `TERSE027` (error) so the writer's intent is not silently lost.

---

## E. Reference Parsing

Reference parsing is a sub-state entered from container/object line parsing
when `@` is encountered.

### State Diagram

```mermaid
stateDiagram-v2
    [*] --> DetectAt: '@' found

    DetectAt --> FirstSegment: start reading path

    FirstSegment --> ReadSegChars: accumulate name chars
    ReadSegChars --> CheckDot: non-name char

    CheckDot --> NextSegment: '.' found
    CheckDot --> EmitReference: space, '(', EOL, or '//'

    NextSegment --> ReadSegChars: continue path

    EmitReference --> [*]: ReferenceNode created
```

### States Reference

| State | Description |
|-------|-------------|
| `DetectAt` | `@` character consumed; begin reference path |
| `FirstSegment` | Read the first path segment (container name) |
| `ReadSegChars` | Accumulate valid identifier characters for current segment |
| `CheckDot` | If `.` follows, another segment exists; otherwise reference is complete |
| `NextSegment` | Start reading the next dot-separated segment |
| `EmitReference` | Create `ReferenceNode` with the accumulated segments |

### Character Acceptance

During `ReadSegChars`, the following characters are accepted:
- Letters (`a-z`, `A-Z`)
- Digits (`0-9`)
- Space (` `) — as part of multi-word names
- Hyphen (`-`)
- Underscore (`_`)
- Apostrophe (`'`)

Termination characters: `(`, `)`, `;`, `"`, `\n`, `//`, EOL.

### Path Resolution

The reference path `@A.B.C` is split into segments `["A", "B", "C"]`.
Each segment can use either the display name or the normalized name.
Resolution is performed in the semantic phase (see `05-semantic-rules.md` §3).

---

## F. Multi-Line Attribute Lists Are Not Supported

An attribute list MUST open and close on a single line. An unclosed
`(` at end of line is a hard `TERSE001` error and the entire line
drops; the lexer does not scan subsequent lines for the closing `)`.

See `02-grammar.md` §10 and `01-token-catalog.md` §11b for the
grammar- and token-level statements.

Triple-quoted text blocks (`"""…"""`) are the only multi-line
construct and are handled by the text-block states (§E, rows 40–43
in the inventory below).

---

## G. Complete State Inventory

| # | State | Machine | Description |
|---|-------|---------|-------------|
| 1 | `ReadLine` | Top-level | Read and trim raw input |
| 2 | `StripComment` | Top-level | Remove `//` comments |
| 3 | `Classify` | Top-level | Route to appropriate parser |
| 4 | `SkipBlank` | Top-level | Ignore empty lines |
| 5 | `ParseDepth` | Container | Count `#` markers |
| 6 | `ParseName` | Container/Object | Accumulate name characters |
| 7 | `CheckDot` | Container | Detect path shortcuts |
| 8 | `CheckDirective` | Container/Object | Scan for WAS/REMOVED |
| 9 | `ParseWAS` | Container/Object | Consume [WAS OldName] |
| 10 | `MarkRemoved` | Container/Object | Flag for deletion |
| 11 | `CheckRemovePrefix` | Object | Detect leading `-` |
| 12 | `CheckAttrList` | Container/Object | Detect `(` |
| 13 | `AttrStart` | Attributes | Enter attribute parsing |
| 14 | `CheckEmpty` | Attributes | Detect `()` clear |
| 15 | `AttrItem` | Attributes | Begin one attribute |
| 16 | `CheckModifier` | Attributes | Detect `-` / `+` prefix |
| 17 | `ReadBracketed` | Attributes | Read `[…]` multi-word |
| 18 | `ReadAttrContent` | Attributes | Scan attribute name |
| 19 | `TryColon` | Attributes | Determine flag vs identifier |
| 20 | `ReadValue` | Attributes | Parse typed value after `:` |
| 21 | `ParseBool` | Values | Match `true`/`false` |
| 22 | `ParseNumber` | Values | Parse int or float |
| 23 | `ParseDateTime` | Values | Parse `MM/DD/YYYY` |
| 24 | `ParseQuotedStr` | Values | Scan quoted string |
| 25 | `NextAttr` | Attributes | Separator or close |
| 26 | `CheckReference` | Container/Object | Detect trailing `@` |
| 27 | `DetectAt` | Reference | Consume `@` |
| 28 | `ReadSegChars` | Reference | Accumulate path segment |
| 29 | `ConsumeQuestion` | Query | Consume `?` |
| 30 | `CheckContext` | Query | Read-only vs declarative |
| 31 | `ParseQueryPath` | Query | Build query path |
| 32 | `WildcardSeg` | Query | Consume `*` (mid-path or trailing) |
| 33 | `RejectPathDepth` | Query | Reject `#` inside a query path — depth bounds live in `[DEPTH n]`; emits `TERSE037` |
| 34 | `ReservedRejection` | Query | Reject reserved projection constructs (`?Name` iterator) — emits `TERSE022` |
| 35 | `RejectDeclLevelMarker` | Query | Reject declarative placement form with a depth marker preceding `?` — emits `TERSE012` |
| 36 | `RejectReservedDirective` | Query | Reject directive keywords listed in the reserved future-directive table (`01-token-catalog.md` §2d) — emits `TERSE023` |
| 37 | `ScanDirectives` | Query | Match active directive keywords |
| 38 | `ConsumeParenExpr` | Query | Read `(expression)` |
| 39 | `TailScan` | All | Consume the `[...]` directive tail at end of line |
| 40 | `Idle` | Text | Not in text block |
| 41 | `OpenBlock` | Text | `"""` open |
| 42 | `Accumulating` | Text | Inside text block |
| 43 | `CloseBlock` | Text | `"""` close |

---

## Cross-References

- **Token definitions** → `01-token-catalog.md`
- **Grammar productions** → `02-grammar.md`
- **AST nodes produced** → `03-ast-nodes.md`
- **Semantic validation** → `05-semantic-rules.md`
