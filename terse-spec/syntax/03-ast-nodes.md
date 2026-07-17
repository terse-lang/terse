# TERSE 0.2.8 — AST Node Types

> TypeScript-style interface definitions for the Abstract Syntax Tree
> produced by the TERSE parser. Companion to the grammar
> (`02-grammar.md`).
>
> Container and Object nodes carry:
>
> - `directives: MutationDirective[]` — the parsed directive tail
>   (`[WAS x]`, `[REMOVED]`, `[FIRST]`, `[BEFORE x]`, etc.). One entry
>   per segment; MutationDirective kinds include the placement forms
>   `FIRST`, `LAST`, `BEFORE`, `AFTER` plus the WAS / REMOVED /
>   APPEND / MOVED / NEW / FILL / AS / MERGED / DEPTH keywords.
>   Query modifiers (WHERE / WHEN / REFERENCES / CONTAINERS /
>   CONTAINS) that appear on `?` lines are also parsed as
>   MutationDirective entries on the QueryNode.
> - `prev_sibling_norm: string | null` — normalized name of the
>   sibling declared on the source line above this node's declaration
>   line under the same parent, or null for the first sibling at that
>   level. Used by the state builder for the anchor-above insertion
>   default; survives the parser's AST-level reopen collapse.
>
> Query nodes carry an optional `depth: number | null` derived from
> the tail's `[DEPTH n]` segment. `.#` / `.##` in a query path is
> TERSE037.

---

## Overview

The TERSE AST is a tree of nodes rooted at a `Document`. The hierarchy is:

```
Document
 └─ Container (depth 1+)
     ├─ Container (nested)
     ├─ Object
     │   ├─ Attribute (flag, identifier, raw)
     │   └─ Reference
     ├─ Attribute (on the container itself)
     ├─ TextContent
     └─ Query / DeclCommand
```

All nodes share a common base. Positions track source locations for diagnostics.

---

## 1. Base Types

```typescript
/** Source location for diagnostics and editor integration */
interface SourceSpan {
  line: number;          // 1-based line number
  col: number;           // 1-based column
  length: number;        // character length of the token/span
}

/** Every AST node extends this base */
interface BaseNode {
  kind: NodeKind;        // discriminant tag
  span: SourceSpan;      // source location
  diagnostics?: Diagnostic[];  // attached warnings/errors
}

/** Diagnostic attached to a node */
interface Diagnostic {
  code: string;          // e.g. "TERSE005", "TERSE010"
  severity: "error" | "warning";
  message: string;
  span: SourceSpan;
}

/** Discriminant union of all node types */
type NodeKind =
  | "Document"
  | "Container"
  | "Object"
  | "IdentifierAttr"
  | "FlagAttr"
  | "RawValueAttr"
  | "Reference"
  | "TextContent"
  | "Query"
  | "DeclCommand"
  | "Directive"
  | "Comment";
```

---

## 2. Document Node

The root of the AST. Contains top-level containers and any orphaned comments.

```typescript
interface DocumentNode extends BaseNode {
  kind: "Document";
  children: ContainerNode[];    // top-level containers (depth = 1)
  comments: CommentNode[];      // top-level comments not attached to nodes
}
```

---

## 3. Container Node

Represents a `#`-prefixed hierarchy level. Containers can hold other containers,
objects, text content, attributes, and queries/commands.

```typescript
interface ContainerNode extends BaseNode {
  kind: "Container";
  depth: number;                 // count of '#' markers (1–N)
  displayName: string;           // original name as written
  normalizedName: string;        // machine-safe identifier (see 05-semantic-rules.md)
  pathSegments: string[];        // if dot-path shortcut was used, each segment
                                 // e.g. "A.B.C" → ["A", "B", "C"]
  attributes: AttributeNode[];   // inline attributes from (…)
  children: ChildNode[];         // containers, objects, text, queries
  directives: DirectiveNode[];   // WAS, REMOVED, SOURCE, APPEND, etc.
  isRemoved: boolean;            // true if REMOVED or - prefix
  wasName?: string;              // previous name from [WAS OldName]
}

type ChildNode =
  | ContainerNode
  | ObjectNode
  | TextContentNode
  | QueryNode
  | DeclCommandNode
  | CommentNode;
```

### Container Examples

```terse
## Kell Strongman(level: 5; class: fighter)
```

```
ContainerNode {
  kind: "Container",
  depth: 2,
  displayName: "Kell Strongman",
  normalizedName: "Kell_Strongman",
  pathSegments: ["Kell Strongman"],
  attributes: [
    IdentifierAttrNode { name: "level", value: IntValue(5) },
    IdentifierAttrNode { name: "class", value: StringValue("fighter") }
  ],
  children: [],
  directives: [],
  isRemoved: false
}
```

---

## 4. Object Node

Leaf entities under containers. Objects may have attributes and/or a reference.

```typescript
interface ObjectNode extends BaseNode {
  kind: "Object";
  displayName: string;           // original name
  normalizedName: string;        // machine-safe identifier
  attributes: AttributeNode[];   // from (…)
  reference?: ReferenceNode;     // trailing @path or reference-as-identity
  prefixText?: string;           // descriptive text before @ in ref objects
  directives: DirectiveNode[];   // REMOVED, WAS
  isRemoved: boolean;            // true if REMOVED or - prefix
  wasName?: string;              // from [WAS OldName]
}
```

### Object Examples

```terse
health(hp: 25; max hp: 80; wounded)
```

```
ObjectNode {
  kind: "Object",
  displayName: "health",
  normalizedName: "health",
  attributes: [
    IdentifierAttrNode { name: "hp", value: IntValue(25) },
    IdentifierAttrNode { name: "max hp", value: IntValue(80) },
    FlagAttrNode { name: "wounded" }
  ],
  reference: undefined,
  isRemoved: false
}
```

```terse
current location @Places.Resort
```

```
ObjectNode {
  kind: "Object",
  displayName: "current location",
  normalizedName: "current_location",
  attributes: [],
  reference: ReferenceNode { path: ["Places", "Resort"] },
  prefixText: undefined,
  isRemoved: false
}
```

---

## 5. Attribute Nodes

Three attribute variants share a union type.

```typescript
type AttributeNode =
  | IdentifierAttrNode
  | FlagAttrNode
  | RawValueAttrNode;

/** Named key-value pair — machine-accessible via WHERE expressions */
interface IdentifierAttrNode extends BaseNode {
  kind: "IdentifierAttr";
  displayName: string;           // e.g. "max hp"
  normalizedName: string;        // e.g. "max_hp"
  value: TypedValue;             // parsed typed value
  mutation: AttrMutation;        // "add" | "remove" | "merge"
}

/** Boolean presence flag */
interface FlagAttrNode extends BaseNode {
  kind: "FlagAttr";
  displayName: string;           // e.g. "wounded" or "[under review]"
  normalizedName: string;
  isBracketed: boolean;          // true if written as [multi word]
  mutation: AttrMutation;
}

/** Positional value without a name — human-readable only */
interface RawValueAttrNode extends BaseNode {
  kind: "RawValueAttr";
  value: TypedValue;
  mutation: AttrMutation;
}

type AttrMutation = "merge" | "remove" | "clear";
// "merge" = default add-or-update
// "remove" = prefixed with -
// "clear" = empty parens ()
```

### Typed Values

```typescript
type TypedValue =
  | { type: "bool";     value: boolean }
  | { type: "int";      value: number }
  | { type: "float";    value: number }
  | { type: "datetime"; value: Date | DateTime; raw: string }
  | { type: "string";   value: string };

// Parsing priority: bool → int → float → datetime → string
//
// The datetime variant accepts both a bare date (MM/DD/YYYY or
// YYYY-MM-DD) and an ISO 8601 datetime (YYYY-MM-DDTHH:MM[:SS]).
// The `raw` field preserves the authored text so the renderer can
// round-trip the authored form; on programmatic mutation the
// renderer emits ISO 8601.
//
// The string variant covers both quoted literals and the unquoted
// fall-through — a value after `: ` that fails to lex as
// bool/int/float/date is a string, equal to the trimmed raw text.
```

---

## 6. Reference Node

Points to another node in the state tree via `@`-path.

```typescript
interface ReferenceNode extends BaseNode {
  kind: "Reference";
  rawPath: string;               // original text after @, e.g. "Places.Resort"
  segments: string[];            // split path, e.g. ["Places", "Resort"]
  normalizedSegments: string[];  // each segment normalized
}
```

### Reference Examples

```terse
@Characters.Alex Sterling.Inventory
```

```
ReferenceNode {
  kind: "Reference",
  rawPath: "Characters.Alex Sterling.Inventory",
  segments: ["Characters", "Alex Sterling", "Inventory"],
  normalizedSegments: ["Characters", "Alex_Sterling", "Inventory"]
}
```

---

## 7. Text Content Node

Text associated with a container. Three source forms collapse to one AST node.

```typescript
interface TextContentNode extends BaseNode {
  kind: "TextContent";
  content: string;               // the actual text
  form: "attribute" | "sugar" | "block";
  // "attribute" = TEXT: "..." in attr list
  // "sugar"     = standalone "..." line
  // "block"     = triple-quoted """ ... """
}
```

### Examples

```terse
## Resort(TEXT: "A beautiful mountain resort")
```
→ `TextContentNode { form: "attribute", content: "A beautiful mountain resort" }`

```terse
"A beautiful mountain resort with stunning views"
```
→ `TextContentNode { form: "sugar", content: "A beautiful mountain resort with stunning views" }`

```terse
"""
Multi-line text
spanning several lines.
"""
```
→ `TextContentNode { form: "block", content: "Multi-line text\nspanning several lines." }`

---

## 8. Query Node (Read-Only)

Represents a `?` query that returns state without modification.

```typescript
interface QueryNode extends BaseNode {
  kind: "Query";
  path: QueryPath;
  directives: QueryDirectiveNode[];
}

interface QueryPath {
  segments: QueryPathSegment[];
  isRootQuery: boolean;          // bare '?' with no path
}

type QueryPathSegment =
  | { type: "name";     value: string }
  | { type: "wildcard" };                   // * — path-segment wildcard

// NOTE: A "variable" segment (the iterator form written as a bare or
// named '?' inside a path) is RESERVED. Parsers must reject such
// input with diagnostic TERSE022 ("reserved projection construct").
// It does not appear in the AST of any conforming document.
// Depth bounds live in the [DEPTH n] tail directive, not in the path.
```

---

## 9. Declarative Command Node

A query embedded in a state declaration that mutates state. Produced during
the expansion phase (see `05-semantic-rules.md` §7).

```typescript
interface DeclCommandNode extends BaseNode {
  kind: "DeclCommand";
  path: QueryPath;
  // NOTE: the bare '?' line is the sole declarative-command shape;
  // the enclosing container declaration carries the placement level.
  // Parsers must reject a leading depth marker before '?' with
  // diagnostic TERSE012.
  attributes?: AttributeNode[];  // attribute modifications on results
  queryDirectives: QueryDirectiveNode[];    // WHERE, WHEN, etc.
  mutationDirectives: MutationDirectiveNode[];  // MOVED, NEW, AS, etc.
}
```

---

## 10. Directive Nodes

```typescript
type DirectiveNode =
  | QueryDirectiveNode
  | MutationDirectiveNode;

interface QueryDirectiveNode extends BaseNode {
  kind: "Directive";
  directive: QueryDirectiveKind;
  argument?: string;             // expression inside (…)
}

type QueryDirectiveKind =
  | "WHERE"
  | "REFERENCES"
  | "CONTAINERS"
  | "WHEN"
  | "DEPTH"
  | "CONTAINS";

// NOTE: the reserved future directives listed in `01-token-catalog.md`
// §2d (FUZZY, LINQ, AUTONUMBER, MORE, ALL_OBJECTS, ALL_CONTAINERS,
// SOURCE) are rejected inside the tail with diagnostic TERSE023 and
// never appear as QueryDirectiveKind or MutationDirectiveKind values.

interface MutationDirectiveNode extends BaseNode {
  kind: "Directive";
  directive: MutationDirectiveKind;
  argument?: string | AttributeNode[];
}

type MutationDirectiveKind =
  | "MOVED"
  | "NEW"
  | "FILL"
  | "AS"
  | "WAS"
  | "REMOVED"
  | "APPEND"
  | "MERGED"
  | "FIRST"
  | "LAST"
  | "BEFORE"
  | "AFTER";
```

---

## 11. Comment Node

```typescript
interface CommentNode extends BaseNode {
  kind: "Comment";
  text: string;                  // content after '//', trimmed
}
```

---

## 12. AST Tree Diagram

The following diagram maps a concrete TERSE document to its AST nodes.

### Source Document

```terse
# Characters
## Kell Strongman(level: 5; wounded)
health(hp: 25; max hp: 80)
current location @Places.Resort
### Equipment
sword(attack bonus: +3; enchanted)
### Mind
"""
Thinking about escape.
Must find the key.
"""
```

### AST Tree

```mermaid
graph TD
    D[DocumentNode] --> C1[ContainerNode<br/>depth=1<br/>'Characters']
    C1 --> C2[ContainerNode<br/>depth=2<br/>'Kell Strongman']
    C2 --> IA1["IdentifierAttrNode<br/>level: 5"]
    C2 --> FA1["FlagAttrNode<br/>wounded"]
    C2 --> O1[ObjectNode<br/>'health']
    O1 --> IA2["IdentifierAttrNode<br/>hp: 25"]
    O1 --> IA3["IdentifierAttrNode<br/>max hp: 80"]
    C2 --> O2[ObjectNode<br/>'current location']
    O2 --> R1["ReferenceNode<br/>@Places.Resort"]
    C2 --> C3[ContainerNode<br/>depth=3<br/>'Equipment']
    C3 --> O3[ObjectNode<br/>'sword']
    O3 --> IA4["IdentifierAttrNode<br/>attack bonus: +3"]
    O3 --> FA2["FlagAttrNode<br/>enchanted"]
    C2 --> C4[ContainerNode<br/>depth=3<br/>'Mind']
    C4 --> T1["TextContentNode<br/>form='block'<br/>'Thinking about escape...'"]

    style D fill:#e1f5fe
    style C1 fill:#fff3e0
    style C2 fill:#fff3e0
    style C3 fill:#fff3e0
    style C4 fill:#fff3e0
    style O1 fill:#e8f5e9
    style O2 fill:#e8f5e9
    style O3 fill:#e8f5e9
    style R1 fill:#f3e5f5
    style T1 fill:#fce4ec
    style IA1 fill:#f1f8e9
    style IA2 fill:#f1f8e9
    style IA3 fill:#f1f8e9
    style IA4 fill:#f1f8e9
    style FA1 fill:#f1f8e9
    style FA2 fill:#f1f8e9
```

### Textual Tree View

```
Document
└── Container "Characters" (depth=1)
    └── Container "Kell Strongman" (depth=2)
        ├── IdentifierAttr "level" = Int(5)
        ├── FlagAttr "wounded"
        ├── Object "health"
        │   ├── IdentifierAttr "hp" = Int(25)
        │   └── IdentifierAttr "max hp" = Int(80)
        ├── Object "current location"
        │   └── Reference @Places.Resort
        ├── Container "Equipment" (depth=3)
        │   └── Object "sword"
        │       ├── IdentifierAttr "attack bonus" = Int(3)
        │       └── FlagAttr "enchanted"
        └── Container "Mind" (depth=3)
            └── TextContent (block)
                "Thinking about escape.\nMust find the key."
```

---

## 13. Node Relationships Summary

| Parent Node | Valid Children |
|-------------|---------------|
| `Document` | `Container` (depth=1), `Comment` |
| `Container` | `Container` (depth+1), `Object`, `TextContent`, `Query`, `DeclCommand`, `Comment` |
| `Object` | `IdentifierAttr`, `FlagAttr`, `RawValueAttr`, `Reference` |
| `Container` (attrs) | `IdentifierAttr`, `FlagAttr`, `RawValueAttr` |
| `Query` | `QueryDirective` |
| `DeclCommand` | `QueryDirective`, `MutationDirective`, `IdentifierAttr`, `FlagAttr` |

### Constraints

- A `Container` at depth _d_ can only be a child of a `Container` at depth _d-1_ (or `Document` if _d_=1).
- An `Object` cannot contain other objects or containers.
- `TextContent` can only be a child of a `Container`, never an `Object`.
- A node may have at most **one** `Reference`.
- `Reference` nodes cannot appear on containers or as identifier attribute names.
- Object names must be **unique** within their parent container.

---

## Cross-References

- **Token definitions** → `01-token-catalog.md`
- **Grammar productions** → `02-grammar.md`
- **Parser states** → `04-parser-states.md`
- **Semantic validation rules** → `05-semantic-rules.md`
