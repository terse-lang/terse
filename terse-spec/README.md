# TERSE Language Specification

**TERSE 0.2.8** — a hierarchical state language for humans and AI
agents: structured enough to query and mutate by name, sparse enough
to keep in context.

**Start here:** [TERSE.md](TERSE.md) — a written-form guide with
terse-ific culture and careful examples.

## Documents

| Document | Audience |
|---|---|
| [TERSE.md](TERSE.md) | Operators & agents — how to *write* TERSE |
| [TERSE_Specification.md](TERSE_Specification.md) | Normative language reference |
| [syntax/](syntax/) | Implementers — tokens, EBNF, AST, parser, semantics |

### Implementer surface (`syntax/`)

| # | Document | Purpose |
|---|-|-|
| 01 | [Token Catalog](syntax/01-token-catalog.md) | Token types and valid contexts |
| 02 | [Grammar](syntax/02-grammar.md) | EBNF |
| 03 | [AST Nodes](syntax/03-ast-nodes.md) | **Conformance contract** |
| 04 | [Parser States](syntax/04-parser-states.md) | Lexer/parser state machine |
| 05 | [Semantic Rules](syntax/05-semantic-rules.md) | Normalization, resolution, directives |

## Principles

**Tokens are a resource.** JSON taxes every key; free prose resists safe
mutation. TERSE sits between them.

**Query and mutation are first-class.** Agents patch by declaration, not by
rewriting a whole document in host memory.

**Familiar syntax.** `#` hierarchy, `@` references, `key: value` fields.

**AI & human first.** When readability and machine elegance conflict,
readability wins. The parser absorbs the cost.

**Terse-ific modeling.** Names carry identity; attributes are atomic; objects
are things; hierarchy is parenthood, not outline decoration; typed variables
only when a machine will read them. See [TERSE.md](TERSE.md).

## At a glance

Key mutation modes:

* `object(a; b; c)` — **replacement**: attributes become exactly these
* `object(+a; -b)` — **modify**: every attr must be prefixed
* `()` — clear all attributes
* mixed `+`/`-` and bare → no attribute change (error); use `[MERGED]` to merge without prefixing everything

## Conforming implementations

* **Python**: [terse-py](https://github.com/terse-lang/terse-py)
* **TypeScript**: [terse-ts](https://github.com/terse-lang/terse-ts) *(planned)*

If you're building a new implementation, the AST node contract in document 03 is what you're conforming to. A shared test vector suite lives at [conformance](https://github.com/terse-lang/conformance) *(planned)*.

## Status

TERSE 0.2.8 is a pre-1.0 draft. The surface is stable enough for
tooling to build against; the version numbering will move to 1.0 when
the language is declared frozen.

## Contributing

Spec changes follow a deliberate process:

1. Open an issue describing the motivation and proposed change
2. Discussion happens in the issue
3. If accepted, a PR updates the relevant document(s) with a changelog entry
4. Version number bumps on merge to `main`

Implementations track spec releases by version tag, e.g. `spec-0.2.8`.

## License

Apache-2.0 — see [LICENSE](LICENSE). Copyright (c) 2026 Lou R. Houlemarde and Tourbillon AI, Inc. The spec is open so that any implementation, commercial or otherwise, can build on it.

