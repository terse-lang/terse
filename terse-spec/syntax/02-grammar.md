# TERSE 0.2.8 — Formal Grammar

> EBNF notation for the TERSE state language.
> Companion to the token catalog (`01-token-catalog.md`).

---

## Notation Conventions

| Symbol | Meaning |
|--------|---------|
| `=` | Definition |
| `\|` | Alternation |
| `{ … }` | Zero or more repetitions |
| `[ … ]` | Optional (zero or one) |
| `( … )` | Grouping |
| `"…"` | Terminal string literal |
| `'…'` | Terminal character literal |
| `/…/` | Regex pattern |
| `(*…*)` | Comment |

Whitespace between tokens in productions is **presentational only** unless otherwise noted.
The parser is **line-oriented**: line boundaries are significant (see §1).

---

## 1. Document Structure

A TERSE document is a sequence of lines. Each physical line is classified before parsing.

```ebnf
Document        = { Line } ;

Line            = ( ContainerLine
                  | ObjectLine
                  | TextLine
                  | QueryLine
                  | CommentLine
                  | BlankLine ) ;

BlankLine       = { WS } EOL ;
CommentLine     = { WS } Comment EOL ;
Comment         = "//" { ANY_CHAR } ;
EOL             = "\n" | "\r\n" | EOF ;
```

### Line Classification

Classification is determined by the first non-whitespace content on the line
(see `01-token-catalog.md` §12):

```ebnf
(* The parser peeks at the first non-WS character(s) to classify: *)
(*   '#'    → ContainerLine                                        *)
(*   '"'    → TextLine (single-line sugar)                         *)
(*   '"""'  → TextLine (triple-quote open/close)                   *)
(*   '?'    → QueryLine                                            *)
(*   other  → ObjectLine                                           *)
```

---

## 2. Containers

Containers define the structural hierarchy. Depth is determined by the count of `#` characters. All post-name directives sit inside the unified `DirectiveTail`.

### 2.0 The Directive Tail (unified across container / object / query)

```ebnf
DirectiveTail   = "[" DirectiveSeg { ";" DirectiveSeg } "]" ;
DirectiveSeg    = CAPS_KEYWORD [ WS1 ArgText ] ;
ArgText         = (* verbatim bytes up to the next TOP-LEVEL ";" or "]".
                     Quote-aware (";"/"]" inside "…" are bytes) and
                     bracket-nesting-aware (balanced "[…]" pairs inside
                     ArgText — e.g. Its["max hp"] — consumed as bytes). *) ;
CAPS_KEYWORD    = /[A-Z][A-Z_0-9]*/ ;
```

Empty tail `[]` = TERSE039; unknown keyword = TERSE040.

Directive inventory (see main spec §Directive Tail for the compatibility matrix):

| Keyword | Args | Legal on |
|---|---|---|
| WAS | old name | container / object decl |
| REMOVED | — | container / object decl |
| APPEND | quoted string | container decl |
| FIRST / LAST | — (bare) or positive integer `n` | bare: container / object decl; decl-command query (placement). `n`-arg (`FIRST n` / `LAST n`): pure query; decl-command query (match-set slice) |
| BEFORE / AFTER | sibling name | container / object decl; decl-command query |
| MOVED / NEW / FILL / MERGED | — | decl-command query |
| AS | new name | decl-command query |
| WHERE | expr | query tail |
| WHEN | date spec | query tail |
| REFERENCES / CONTAINERS | — | query tail |
| DEPTH | integer | query tail |
| CONTAINS | one quoted string | query tail; decl-command query tail (as filter before mutation directives apply) |

### 2.1 ContainerLine

```ebnf
ContainerLine   = DepthMarker WS1 ContainerDecl [ WS Comment ] EOL ;

DepthMarker     = "#" { "#" } ;
                  (* Count of '#' chars = hierarchy depth, 1–N *)

ContainerDecl   = ContainerPath [ WS AttrList ] [ WS DirectiveTail ] ;
                  (* Whitespace lenience: the WS between ContainerPath
                     and AttrList, and the WS between AttrList and
                     DirectiveTail, is silently trimmed on parse and is
                     never re-emitted between name and '('. Emission
                     restores the canonical single space before
                     '[TAIL]'. See main spec §Iron Rule. *)

ContainerPath   = Name { "." Name } ;
                  (* Dot-separated segments = navigation shortcut.
                     '# A.B.C' expands to # A / ## B / ### C *)
```

### Examples

```terse
# Characters                          // depth 1, simple name
## Kell Strongman(level: 5)           // depth 2, with attributes
# World.Locations.City                // depth 1, path shortcut
## Old Name [WAS Previous Name]       // rename tracking, tail form
## Abandoned Camp [REMOVED]           // removal, tail form
## Returns Desk [BEFORE Circulation]  // placement
```

---

## 3. Objects

Objects are leaf entities that live under containers. They occupy lines that do not
start with `#`, `"`, `"""`, or `?`.

```ebnf
ObjectLine      = ObjectDecl [ WS Comment ] EOL ;

ObjectDecl      = [ RemovePrefix ] ObjectBody [ WS DirectiveTail ] ;
                  (* Whitespace lenience: the WS between ObjectBody
                     and DirectiveTail is optional (silently trimmed). *)

RemovePrefix    = "-" ;
                  (* Shorthand for [REMOVED] *)

ObjectBody      = ( ReferenceObject | PlainObject ) ;

PlainObject     = Name [ WS AttrList ]
                  [ WS Reference ] ;
                  (* Whitespace lenience: the WS between Name and
                     AttrList is trimmed off the name (silently). *)

ReferenceObject = [ PrefixText WS ] Reference [ AttrList ] ;
                  (* Object whose identity IS a reference *)

PrefixText      = { IDENT_CHAR | WS1 } ;
                  (* Descriptive text before @ *)
```

The directive tail sits after any reference and/or attribute list, at the absolute end of the line.

### Examples

```terse
health(hp: 25; max hp: 80; wounded)          // plain object with attrs
current location @Places.Resort              // object with reference
equipped weapon @Items.legendary sword       // prefix text + reference
-broken shield                               // removal shorthand
old map(torn; faded) [REMOVED]               // explicit removal, tail form
card 90417 [FIRST]                           // placement
billing dispute(escalated) [AFTER outage 4412]
```

---

## 4. Attribute Lists

Attribute lists are parenthesized, semicolon-separated sequences attached to
containers or objects.

```ebnf
AttrList        = "(" [ AttrItems ] ")" ;
                  (* Empty parens '()' = ATTR_CLEAR — remove all attributes *)

AttrItems       = AttrItem { ";" AttrItem } [ ";" ] ;
                  (* Trailing semicolon is permitted *)

AttrItem        = [ AttrModifier ] Attribute ;

AttrModifier    = "-"               (* Remove *)
                | "+"               (* Deprecated add — diagnostic TERSE005 *)
                ;

Attribute       = IdentifierAttr
                | FlagAttr
                | RawValueAttr ;

IdentifierAttr  = AttrName ":" WS Value ;
                  (* Machine-accessible named value *)

FlagAttr        = FlagName ;
                  (* Boolean presence flag *)

RawValueAttr    = RawValue ;
                  (* Human-readable positional value *)

AttrName        = Name ;
FlagName        = Name | BracketedName ;
RawValue        = QuotedString | Number | DateTime | BoolLiteral ;

BracketedName   = "[" { ANY_CHAR - "]" } "]" ;
                  (* Multi-word flag for mutation, e.g. [under review] *)
```

### Values

```ebnf
Value           = BoolLiteral
                | IntLiteral
                | FloatLiteral
                | DateTimeLiteral
                | QuotedString ;
                  (* Parsing priority: bool → int → float → datetime → string *)

BoolLiteral     = "true" | "false" ;

IntLiteral      = [ "+" | "-" ] DIGIT { DIGIT } ;

FloatLiteral    = [ "+" | "-" ] DIGIT { DIGIT } "." DIGIT { DIGIT } ;

DateTimeLiteral = DIGIT DIGIT "/" DIGIT DIGIT "/" DIGIT DIGIT DIGIT DIGIT ;
                  (* MM/DD/YYYY format *)

QuotedString    = '"' { StringChar } '"' ;

StringChar      = ANY_CHAR - ( '"' | '\\' )
                | EscapeSeq ;

EscapeSeq       = '\\' ( '"' | '\\' | 'n' ) ;
```

### Attribute Mutations

```ebnf
(* Removal of a multi-word attribute *)
RemoveBracketed = "-" BracketedName ;
                  (* e.g., -[under review] *)

(* Add a multi-word flag *)
AddBracketed    = BracketedName ;
                  (* e.g., [very confident] *)

(* Any value starting/ending with - or + MUST use brackets *)
(* e.g., [-3 damage] or [+340 Net] *)
```

### Examples

```terse
attrs(hp: 25; max hp: 80; wounded; poisoned)
weapon(damage: +3; enchanted; two-handed; cursed)
status(+[very confident]; -[under review])
modifier(-[-3 damage])
clear()                                        // clear all
```

---

## 5. Names and Identifiers

```ebnf
Name            = NameStart { NameContinue } { WS1 NameWord } ;
                  (* 1-4 words recommended, telegraphic style *)

NameWord        = NameStart { NameContinue } ;

NameStart       = LETTER | DIGIT | '_' ;
NameContinue    = LETTER | DIGIT | '_' | "'" | '-' ;

LETTER          = /[A-Za-z]/ ;
DIGIT           = /[0-9]/ ;
IDENT_CHAR      = LETTER | DIGIT | ' ' | '-' | '_' | "'" ;

WS              = { ' ' | '\t' } ;
WS1             = ( ' ' | '\t' ) { ' ' | '\t' } ;
                  (* At least one whitespace character *)
```

### Name Normalization (see `05-semantic-rules.md`)

Display names are normalized for machine access:
- Spaces → `_`
- Hyphens → dropped (e.g., `Stop-sign` → `Stopsign`)
- Apostrophes → dropped (e.g., `O'Brien` → `OBrien`)
- Leading digit → prefix `_`

---

## 6. References

References point to other nodes in the state tree using `@` + dot-path.

```ebnf
Reference       = "@" ReferencePath ;

ReferencePath   = PathSegment { "." PathSegment } ;
                  (* Minimum two segments recommended for disambiguation *)

PathSegment     = Name ;
                  (* Can use display name or normalized name *)
```

### Examples

```terse
@Places.Resort
@Characters.Alex_Sterling.Inventory
@Study.Test_Subject_23.results
@Container.SubContainer.Object.IdentifierAttribute
```

---

## 7. Queries (Read-Only)

Queries begin with `?` and return matching state without modification. All query modifiers (WHERE, WHEN, REFERENCES, CONTAINERS, DEPTH, CONTAINS) live inside a single directive tail at the absolute end of the line.

```ebnf
QueryLine       = "?" QueryExpr [ WS Comment ] EOL ;

QueryExpr       = WS1 QueryPath [ WS DirectiveTail ]
                | WS1 DirectiveTail             (* root form with tail-only *)
                | (* empty *) ;
                  (* A query introducer `?` followed immediately by a
                     non-whitespace character is TERSE_QUERY_ERR. The
                     empty alternative covers the bare `?` form.
                     Whitespace lenience: WS between QueryPath / its
                     trailing AttrList and DirectiveTail is optional
                     (silently trimmed on parse). *)

(* QueryPath contains NO depth markers — depth lives in the
   [DEPTH n] tail directive. '#'/'##'/'###' inside a query path is
   TERSE037. Two legal shapes:
     1. Bare query           — empty body (entire state)
     2. Path query           — path segments (no depth marker) *)

QueryPath       = RootQuery | PathQuery ;

RootQuery       = (* empty — bare '?' returns the entire state *) ;

PathQuery       = PathElement { "." PathElement } ;

PathElement     = PathSegment
                | "*" ;             (* path-segment wildcard, mid-path or trailing *)
```

> **Note on `*`.** The wildcard `*` is the **only** path-segment wildcard, and the same syntax in both pure-query and in-place-query modes. Whether a `*` segment is preserved or dropped from in-place output is decided by the *In-Place Context Stripping* semantic rule (`05-semantic-rules.md`), not by `*` itself having two jobs.



### Query Directives (in the tail)

The `DirectiveTail` (§2.0) carries query modifiers as segments:

| Segment | Args | Semantics |
|---|---|---|
| `WHERE expr` | expression, ArgText scan is quote- and bracket-nesting-aware | Filter by boolean predicate over each match's attrs |
| `WHEN spec` | year / month-year / MM/DD/YYYY / ISO 8601 | Temporal filter |
| `REFERENCES` | — | Include states referenced via `@`. Unresolved refs contribute no state and emit TERSE043 |
| `CONTAINERS` | — | Return only containers |
| `DEPTH n` | integer ≥ 0 | Bound subtree depth |
| `CONTAINS "text"` | one quoted string | Grep-shaped raw-text substring filter over the candidate set (path base + subtree, bounded by DEPTH). Case-folded, byte-literal, no line scoping. Multiple segments conjunctive |
| `FIRST n` / `LAST n` | positive integer | Match-set slice — keep the first / last `n` matches in state order. Runs AFTER filters (WHERE / WHEN / CONTAINS), BEFORE REFERENCES expansion. Each expression's match set is sliced independently before the union. At most one slice directive per tail (`FIRST n` + `LAST n` together is TERSE_QUERY_ERR). `n < 1` or non-integer emits TERSE_QUERY_ERR. Bare `FIRST` / `LAST` on a pure query has no landing container and is TERSE_QUERY_ERR — the bare form is a declaration/decl-command placement directive. |

Composition: `[WHERE Its.hp > 30; CONTAINERS; DEPTH 2]`. TERSE038 rejects `[DEPTH n; MOVED]` because a depth-capped MOVED would silently discard descendants.

**CONTAINS composition and shape.** CONTAINS filters BEFORE
REFERENCES expands (grep semantics: matches are selected first; the
referenced-in nodes are not re-filtered by CONTAINS). Unlike a bare path
query, a matching container does NOT drag its full subtree into the
result — descendants appear only if they match on their own. TEXT is
included byte-literal in the match domain (newlines match a literal
`\n`); attribute values contribute unquoted, unescaped. Match is
case-insensitive via Unicode simple case folding.

### 3.3 WHERE predicate grammar

```ebnf
WhereExpr   = OrExpr ;
OrExpr      = AndExpr { "OR" AndExpr } ;
AndExpr     = NotExpr { "AND" NotExpr } ;
NotExpr     = "NOT" NotExpr | Comparison ;
Comparison  = Operand ( CmpOp Operand | "HAS" HasRhs )? ;
CmpOp       = "==" | "!=" | "<" | "<=" | ">" | ">=" ;
Operand     = Literal | AttrRef | "(" OrExpr ")" ;
AttrRef     = Ident | "Its" "." Ident | "Its" "[" QuotedString "]" ;
Literal     = Int | Float | Bool | QuotedString | DateLiteral ;
DateLiteral = MMDDYYYY | ISODate | ISODateTime ;
HasRhs      = QuotedString | BareWordRun ;
BareWordRun = (* text up to next `(`, `)`, or a top-level AND/OR/NOT
                keyword at a word boundary; whitespace preserved *) ;
```

**HAS predicate.** `Its HAS name` is true when the node carries an
attribute whose name handle-matches `name`. Handle-matching uses the
same normalization as declarations (so `under review` /
`under_review` agree). HAS reaches attribute NAMES only — flag/marker
names and identifier keys — never values. RHS is ALWAYS text:
`Its HAS on` tests for an attribute named `on`, not the boolean
`true`. Quote the RHS when the flag text would collide with WHERE
syntax (contains `AND`/`OR`/`NOT`/parens).

**WHERE edge semantics.** A missing attribute yields *absent*; every
comparison against absent (including `==`) is silently false, and
`HAS` is false. Type-mismatched comparisons (e.g. `Its.hp > 30` where
hp is the string `"unknown"`) evaluate false with no coercion and no
diagnostic. Boolean composition proceeds normally (`false OR ...` may
still match). Applies identically to read-only WHERE and decl-command
WHERE.

### Examples

```terse
?                                              (* entire state *)
? *                                            (* equivalent to '?' *)
? [DEPTH 1]                                    (* roots only *)
? [DEPTH 2]                                    (* roots + one level *)
? Places [DEPTH 2]                             (* Places + 2 levels *)
? Characters.*                                 (* each direct child of Characters + its subtree *)
? Characters.Kell                              (* Kell + full subtree *)
? Characters.* [WHERE Its["status"] == "active"]
? Characters.Hero [REFERENCES]
? World.* [CONTAINERS]
? Events.* [WHEN 2023]
? Places.*.Bucket                              (* mid-path wildcard *)
? *.Inventory                                  (* leading wildcard *)
? Places.* [WHERE Its.hp > 30; CONTAINERS; DEPTH 2]   (* composed *)
```

Depth markers in query paths (`? Places.##`) emit TERSE037; parenthesized directive-argument forms (`? Characters.* WHERE(...)`, `? Events.* WHEN(...)`) emit TERSE036. Depth bounds and directives live in the `[...]` tail.

---

## 8. Declarative Commands

Declarative commands are queries that appear **inside state declarations** and mutate state. They use the same path syntax as read-only queries but carry mutation directives inside the directive tail alongside filter directives.

```ebnf
(* Bare '?' is the ONLY legal placement form.
   The enclosing container declaration carries the placement level. *)

DeclQueryLine   = "?" DeclQueryExpr [ WS Comment ] EOL ;

DeclQueryExpr   = WS QueryPath [ WS AttrList ] [ WS DirectiveTail ]
                | WS DirectiveTail ;
                  (* Directive tail carries BOTH mutation directives
                     (MOVED, NEW, FILL, AS x, MERGED, REMOVED) and
                     query modifiers (WHERE, WHEN, REFERENCES,
                     CONTAINERS, DEPTH, CONTAINS) as segments in one tail.
                     Whitespace lenience: WS between path and AttrList,
                     and WS between AttrList and DirectiveTail, is
                     optional (silently trimmed on parse). *)

(* Placement directives (FIRST/LAST/BEFORE/AFTER) may also appear on
   decl-command query lines and are resolved against the enclosing
   parent's siblings. *)

(* MovedDir / NewDir / FillDir / AsDir / RemovedDir / AppendDir /
   MergedDir are all DirectiveSeg forms of the CAPS keyword — no
   separate productions. *)
```

### Wildcard Iteration in Declarations

```ebnf
(* Container with wildcard — iterates over all matches *)
WildcardDecl    = DepthMarker WS1 PathSegment { "." PathSegment } ".*" EOL
                  { Line } ;
                  (* Lines under this container repeat for each match *)
```

### Examples

```terse
// Copy items into Target
# Target
? Source.Items.*

// Move with rename
# Kell.Equipment
? Source.Item [MOVED; AS NewItem]

// Filter then replace
# Wizard.AttackSpells
? Templates.Spells.* [WHERE Its.damage > 30; NEW]

// Append text
## Notes [APPEND "Additional observation recorded."]

// FILL — skip the block if the target name already exists
# Places
? Templates.Resort [FILL]

// Move + placement composition
# Runs.build_2115.Steps
? Src.X [MOVED; BEFORE summary]
```

---

## 9. Text Blocks

Text content for containers. Three forms exist.

```ebnf
(* Form 1: TEXT attribute in attr list *)
TextAttr        = "TEXT" ":" WS QuotedString ;
                  (* e.g., ## Resort(TEXT: "A beautiful resort") *)

(* Form 2: Single-line display sugar *)
TextSugarLine   = '"' { StringChar } '"' [ WS Comment ] EOL ;
                  (* Shorthand for TEXT: "..." on a standalone line *)

(* Form 3: Triple-quoted multi-line block *)
TripleQuoteOpen = '"""' EOL ;
TripleQuoteClose= '"""' EOL ;
TextBlock       = TripleQuoteOpen { TextBlockLine } TripleQuoteClose ;
TextBlockLine   = { ANY_CHAR } EOL ;
                  (* Raw text, no escaping needed *)
```

### Constraints

- Only **containers** may have TEXT / text blocks. Objects cannot.
- `"""` must appear on its own line (open and close).
- Single-line sugar `"…"` on a standalone line is equivalent to `TEXT: "…"`.

### Examples

```terse
## Resort(TEXT: "A beautiful mountain resort")

## Resort
"A beautiful mountain resort with stunning views"

# Document
"""
This is a longer text
that spans multiple lines.
"""
```

---

## 10. Multi-Line Attribute Lists Are Not Supported

An attribute list MUST open and close on a single line; an unclosed
`(` at end of line is a hard `TERSE001` error and the entire line
drops.

If you need a long attribute list, write it on one (long) line. If
you need free-form multi-line content, use a triple-quoted text block
(`"""…"""`) — the only multi-line construct.

See `01-token-catalog.md` §11b for the token-level rationale.

---

## 11. Deprecated Productions

```ebnf
(* Comma separator — plain attribute text; TERSE010 is unused *)
LegacyAttrItems = AttrItem { "," AttrItem } ;

(* Explicit add prefix — retained for MODIFY-mode triggering, TERSE005 warning *)
ExplicitAdd     = "+" Attribute ;
```

---

## 12. Complete Production Index

| # | Production | Section | Description |
|---|-----------|---------|-------------|
| 1 | `Document` | §1 | Top-level entry point |
| 2 | `Line` | §1 | Single classified line |
| 3 | `ContainerLine` | §2 | `#`-prefixed container declaration |
| 4 | `ContainerDecl` | §2 | Name + optional path + attrs |
| 5 | `ContainerPath` | §2 | Dot-separated navigation shortcut |
| 6 | `DepthMarker` | §2 | One or more `#` characters |
| 7 | `ObjectLine` | §3 | Object declaration line |
| 8 | `ObjectDecl` | §3 | Optional `-` prefix + body |
| 9 | `PlainObject` | §3 | Name + attrs + optional ref |
| 10 | `ReferenceObject` | §3 | Object defined by `@`-reference |
| 11 | `AttrList` | §4 | Parenthesized attribute sequence |
| 12 | `AttrItem` | §4 | Single attribute (flag/ident/raw) |
| 13 | `IdentifierAttr` | §4 | `name: value` pair |
| 14 | `FlagAttr` | §4 | Presence flag |
| 15 | `RawValueAttr` | §4 | Positional value |
| 16 | `Value` | §4 | Typed value literal |
| 17 | `Name` | §5 | Display name (1+ words) |
| 18 | `Reference` | §6 | `@path.to.node` |
| 19 | `QueryExpr` | §7 | Read-only query expression |
| 20 | `QueryDirective` | §7 | WHERE / REFERENCES / etc. |
| 21 | `DeclQueryExpr` | §8 | Mutation query expression |
| 22 | `DeclDirective` | §8 | MOVED / NEW / AS / etc. |
| 23 | `TextBlock` | §9 | Triple-quoted text |
| 24 | `TextSugarLine` | §9 | Single-line `"…"` shorthand |
| 25 | `BracketedName` | §4 | `[multi word]` in mutations |

---

## 13. Reserved Productions (rejected by conforming parsers)

The following productions are **not legal**. Conforming parsers must
reject any source text matching these forms with the listed
diagnostic. They are listed here so implementations and tooling can
recognize the shape and emit a clear "reserved for future use" message
rather than a generic syntax error.

```ebnf
(* RESERVED — iterator path segment.
   Reserved for the future projection feature. *)
ReservedIteratorSeg     = "?" [ Name ] ;            (* → TERSE022 *)

(* RESERVED — mid-path or trailing depth bound in a query path.
   Depth bounds live in the [DEPTH n] tail directive. *)
ReservedPathDepth       = "." DepthSpec ;           (* → TERSE037 *)

(* RESERVED — declarative-command level marker.
   Bare '?' is the only legal placement form; a depth marker before
   the '?' on a query-in-place line is invalid. *)
ReservedDeclLevelMarker = DepthMarker WS1 "?" DeclQueryExpr ;  (* → TERSE012 *)

(* RESERVED — future directive keywords, all rejected as the first
   token of a segment inside a [...] tail. *)
ReservedFuzzyDir        = "FUZZY" ;                    (* → TERSE023 *)
ReservedLinqDir         = "LINQ" ;                     (* → TERSE023 *)
ReservedAutonumberDir   = "AUTONUMBER" ;               (* → TERSE023 *)
ReservedMoreDir         = "MORE" ;                     (* → TERSE023 *)
ReservedAllObjectsDir   = "ALL_OBJECTS" ;              (* → TERSE023 *)
ReservedAllContainersDir= "ALL_CONTAINERS" ;           (* → TERSE023 *)
ReservedSourceDir       = "SOURCE" ;                   (* → TERSE023 *)
```

| Reserved production | Diagnostic | Fix |
|---------------------|------------|-----|
| `ReservedIteratorSeg` | `TERSE022` | Use `*` for path-position wildcards. Named iterators arrive when projection lands. |
| `ReservedPathDepth` | `TERSE037` | Move the depth bound to the tail: `[DEPTH n]`. For mid-path wildcards use `*`. |
| `ReservedDeclLevelMarker` | `TERSE012` | Drop the leading `## `. The enclosing container declaration carries the placement level. |
| `ReservedFuzzyDir` / `ReservedLinqDir` / `ReservedAutonumberDir` / `ReservedMoreDir` / `ReservedAllObjectsDir` / `ReservedAllContainersDir` / `ReservedSourceDir` | `TERSE023` | Reserved for future use. |

---

## Cross-References

- **Token definitions** → `01-token-catalog.md`
- **AST mapping** → `03-ast-nodes.md`
- **Parser state machine** → `04-parser-states.md`
- **Semantic validation** → `05-semantic-rules.md`
