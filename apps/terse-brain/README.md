# terse-brain

**The 1:1 Karpathy `llm-wiki` brain, rebuilt on TERSE.**

`terse-brain` is a personal knowledge base that an LLM incrementally
builds and maintains — the same pattern Andrej Karpathy sketched in his
April-2026 `llm-wiki` gist, ported to a language that gives you every
bookkeeping structure for free.

## The 1:1 mapping

| Karpathy's `llm-wiki` (markdown) | terse-brain (TERSE) | Why it's structurally better |
|---|---|---|
| `raw/` folder with source files | `# Raw` container + immutable `raw/` dir on disk | Provenance layer typed and hashed; the CLI captures sha256, size, kind, and origin at register time — you can't add a source without recording where it came from. |
| Hand-written `index.md` catalog | `? [DEPTH 2; CONTAINERS]` (a query) | The index is **computed**. Markdown needs a hand-written catalog because it can't enumerate itself; TERSE can. No stale index to forget to update. |
| Hand-written `log.md` journal | `# Log` container, append-only | Log entries are **typed** objects (`op:`, `when:`, `ref: @Raw.<name>`). Placement is state — new entries land with `[LAST]`. `terse-brain lint` catches out-of-order entries the moment they happen. |
| Prose `[[wikilinks]]` (Obsidian-style) | `@Path.To.Node` references | References are **parser-known**. Dangling refs surface as `BRAIN-A` findings; every claim's `source:` must resolve to a real `# Raw` entry (`BRAIN-F`). |
| Separate `schema.md` prompt file | `# Schema` container inside the store | The store **is** the schema. An agent that connects cold can `? Schema [DEPTH 3]` and start writing. No side file to drift. |
| Ad-hoc `disputed:`, `superseded:` markdown notes | `disputed`, `superseded`, `stale` flags — vocabulary declared in `# Schema.Status` | Status is a first-class marker. `? Claims.* [WHERE Its HAS disputed]` returns every contested claim in one shot. |
| Ingest = "read source, edit N files by hand" | Ingest = one `terse_command` call | One transactional apply: wiki upserts + contradiction flags + log entry, all in one payload. terse-mcp gives you the batched-write surface for free. |

Karpathy's known failure mode — **drift** — becomes six lint checks
(`BRAIN-A` … `BRAIN-F`) you can run at any time.

## Install

```bash
pip install terse-mcp             # shared MCP server (multi-namespace)
pip install -e ./terse-brain      # CLI + skill package data
```

### Wire the `brain` namespace (required)

`terse-mcp` can serve **many** stores (`default`, `memory`, projects, …).
The brain is only visible to agents after you **map** a token to your
store file. That step is deterministic and product-owned:

```bash
cd /path/to/my-brain
terse-brain init
terse-brain wire          # requires terse-mcp on PATH; maps brain → ./brain.terse
terse-brain doctor        # must be OK
```

From anywhere:

```bash
terse-brain wire --store E:\vaults\research\brain.terse
```

Agents must then call tools with **`namespace="brain"`**. Mixing brain
writes into `default` is a bug.

### Host plugin (skill + MCP entry)

See [`plugin/`](./plugin/) — Claude/Grok/OpenClaw payload that starts
`terse-mcp` and ships `using-terse-brain`. **Plugin install does not
replace `wire`:** the host cannot know which `brain.terse` is yours.

## Quick start

```bash
# 1–2. Create store + register MCP namespace "brain"
terse-brain init
terse-brain wire
terse-brain doctor

# 3. Register a source (copy into raw/ + # Raw provenance)
terse-brain register-source ./notes/paper.pdf --kind article

# 4. Agent uses terse-mcp with namespace="brain" (see skill)

# 5. Lint / stats / diagram
terse-brain lint
terse-brain stats
terse-brain diagram
# Agents: MCP tool brain_diagram (terse-brain-mcp) → same self-contained HTML artifact
```

### Brain diagram (CLI + MCP)

`terse-brain diagram` (CLI) and MCP tool **`brain_diagram`** (server
`terse-brain-mcp`) walk the store and write an **artifact-ready,
self-contained HTML** file (graph JSON embedded; open in a browser, no
app server after generation). The host plugin starts both `terse-mcp`
and `terse-brain-mcp`.

```bash
terse-brain diagram --store ./brain.terse --out ./brain-diagram.html
# MCP: brain_diagram(store=…, out=…)  → same contract
```

Modes:

| Mode | What you see |
|------|----------------|
| **Force** | Dark force-directed graph — the visual people post from Obsidian graph view |
| **Rings** | Concentric layers: Raw → Entities/Concepts → Claims → Syntheses |

Nodes are colored by kind; edges are `cites` (`@Raw.*`), `ref` (wiki
`@` links), hierarchy, and supersede/dispute. Click a node for
attributes, body text, and neighbors. Filters hide kinds, edge types,
or non-flagged nodes.

```bash
terse-brain diagram --store ./brain.terse --out ./brain-diagram.html
terse-brain diagram --include-log   # optional: show # Log entries too
```

## What lives in a brain

Four top-level containers, always:

```terse
# Schema(v: 0.1)         # documentation you can query
## Kinds
### Raw(required: "sha256, size bytes, registered, kind")
### Entity(required: "born")
### Concept(required: "born")
### Claim(required: "source, confidence, born")
### Synthesis(required: "born, question")
### LogEntry(required: "when, op")
## Status
### disputed
### superseded
### stale

# Raw                   # provenance layer, CLI-managed
## paper(sha256: "…"; registered: 2026-07-19; kind: article)

# Wiki                  # LLM-owned
## Entities
## Concepts
## Claims
## Synthesis

# Log                   # append-only
## 2026-07-19T14-02-11-000000(op: ingest; ref: @Raw.paper)
```

There is **no** `# Index` container. Karpathy needs one because markdown
can't enumerate itself. TERSE can — `? [DEPTH 2; CONTAINERS]` is the
index, always fresh.

## The six lint checks

| Code | What it catches |
|---|---|
| `BRAIN-A` dangling-ref | Any `@` reference whose target is absent from the store. |
| `BRAIN-B` orphan | A `Wiki.Concepts` child with no inbound `@`-reference from anywhere else. |
| `BRAIN-C` raw-drift | A registered source file whose hash changed on disk, or whose origin path no longer exists. |
| `BRAIN-D` log-integrity | Log entries out of chronological order, or missing `when` / `op`. |
| `BRAIN-E` schema-violation | A Wiki node missing a required attribute for its declared kind. |
| `BRAIN-F` unsourced-claim | A `Wiki.Claims` child without a `source:` — or with a `source:` that doesn't point at a real `# Raw` entry. |

`terse-brain lint --format terse` emits a report that IS valid TERSE, so
the agent can ingest its own lint report and reason about findings.

## CLI verbs

| Verb | Effect |
|---|---|
| `terse-brain init` | Create the store and `raw/` dir, seeded with the Schema container. Idempotent (FILL semantics). |
| `terse-brain wire` | Ensure store exists; `terse-mcp map brain <store>`. Fails if terse-mcp missing. Idempotent. |
| `terse-brain doctor` | Check terse-mcp on PATH, store file, and that `brain` maps to this store. |
| `terse-brain register-source FILE` | Hash + capture provenance, mirror the file into `raw/`, apply the Raw upsert + Log entry. Idempotent on unchanged files. |
| `terse-brain lint` | Six deterministic checks. Exit 0 clean, 1 findings, 2 error. |
| `terse-brain stats` | Node counts per kind, source count, last N log entries, store bytes. |

## Scope

**In scope.** Personal / single-operator knowledge bases at roughly
Karpathy's scale — a hundred-ish sources, hundreds of wiki nodes, a few
thousand log entries. Everything a single agent + operator generate in
the course of daily use.

**Out of scope (for now).** Multi-tenant deployments. Vector search.
Millions of nodes. Any UI beyond the CLI. Obsidian export (planned).
Micro-benchmarks (planned as `terse-bench`).

## The agent skill

The wheel ships a Claude Code skill at
`terse_brain/skills/using-terse-brain/SKILL.md`. It teaches an agent the
four workflows against the `brain` namespace via `terse_command`:

1. **Ingest** — register the source with the CLI, then one batched
   `terse_command` call that upserts wiki nodes, flags contradictions,
   appends a log entry, and reads it all back via the `queries`
   channel.
2. **Query** — orient → targeted pull → synthesis, filed back into
   `Wiki.Synthesis` so the answer compounds.
3. **Lint** — run `terse-brain lint --format terse`, ingest the report,
   fix findings with declarations, log the pass.
4. **Recovery** — empty result = wrong guess, not missing data.
   Re-orient via `? [DEPTH 2; CONTAINERS]`; the Schema container is
   readable documentation.

## License

Apache-2.0.
