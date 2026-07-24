# terse-memory

**Durable agent memory as a TERSE store. The product is a prompt; the
store is the framework.**

`terse-memory` gives a personal agent long-term memory backed by
[`terse-mcp`](../../terse-mcp/): one namespace (`memory`), one
self-describing store, one protocol. No lifecycle hooks, no
embeddings, no background pipeline, no server beyond the MCP server
already running. Where the field bolts memory onto frameworks with
hooks so that capture is reliable, `terse-memory` makes reliability a
property of **state**: the rules of memory live inside the memory,
and every MCP host that connects is told at handshake time to go
read them.

Full argument, taxonomy, and gap analysis: [SPEC.md](./SPEC.md),
[LANDSCAPE.md](./LANDSCAPE.md).

## Quickstart

From the repo root:

```bash
pip install -e ./terse-py -e ./terse-mcp -e ./apps/terse-memory
terse-memory setup
```

That's the two-liner. `setup` runs `init` → `wire` → `doctor` in
sequence and prints one unified report. If everything is green,
restart your MCP host(s) so the FastMCP handshake picks up the
primer stanza (the addendum only injects at connect time).

For finer control the three verbs remain available:

```bash
terse-memory init             # seed ~/.terse/stores/memory.terse
terse-memory wire             # map `memory` namespace + primer stanza
terse-memory doctor           # verify
```

`wire` needs `terse-mcp` on PATH and is idempotent — a re-run against
matching config skips both `map` and `primer` and stays quiet about
restarting.

`init` writes the seven-container scaffold (SPEC §3) with FILL
semantics — re-running against a populated store is a no-op, never a
clobber. `wire` registers the `memory` token in
`~/.terse/config.toml`'s `[namespaces]` table and installs the
`[primer]` addendum so every MCP host that connects at boot gets a
"run this first" instruction pointing the model at your store.

Restart your MCP host after `wire` so the FastMCP handshake picks up
the new primer stanza.

## What lives in a memory store

Seven root containers, always:

- **`# Hot buttons`** — always-loaded tier, the user's do's and don'ts
  in their own words. Read in full at orientation before anything
  else. Kept one screen (lint MEM-G warns past 20 objects).
- **`# Policy`** — operator-owned knobs (capture mode, orient timing,
  read-back discipline, consolidation cadence). The user changes
  these by talking.
- **`# Protocol`** — the run-this-first prompt, capture rules, write
  style, recall, and forget flows. Lives IN the store so hosts with
  no skill support are still memory-capable via a plain
  handshake + `? Protocol`.
- **`# Schema`** — declared kinds and their required attributes;
  status vocabulary. Lint checks the store against it (MEM-B).
- **`# Profile`** — Preferences, Facts, People about the user.
- **`# Projects.<slug>`** — per-repo Decisions, Patterns, and open
  questions.
- **`# Sessions`** — day-bucket telegraphic notes; supports
  "forget this conversation" as a precise operation via the
  `session:` attr every non-explicit write carries.

## What you get

- A single file the operator can open, diff, and edit with the same
  CLI the agent uses. No vendor black box. Memory disputes end with
  `terse-py query`, not a support ticket.
- Cross-host portability by construction: Claude Code, Grok,
  OpenClaw, Cowork, and anything else MCP-speaking read and write
  the same bytes.
- Policy that IS the memory: "only remember what I tell you" and
  "keep track of everything" are attribute-replaces on
  `# Policy.capture`, not a settings-page toggle.
- Structure as retrieval: paths, `CONTAINS`, `[WHEN]`,
  `[REFERENCES]`. A capable model over legible state beats
  similarity search at personal scale (LoCoMo 74% on grep + files;
  see LANDSCAPE.md).

## Verbs

| Verb | Effect |
|------|--------|
| `terse-memory setup` | one-shot: `init` → `wire` → `doctor` with a unified report. The documented quickstart path |
| `terse-memory init` | FILL upsert against the conventional store (or `--store PATH`): missing scaffold roots are appended verbatim; existing content stays byte-for-byte |
| `terse-memory wire` | check `terse-mcp` on PATH; ensure the store; map the `memory` namespace and install the `[primer]` stanza. Change-detected — no-op re-runs stay quiet |
| `terse-memory doctor` | non-mutating check: `terse-mcp` on PATH, store parses and carries all seven scaffold roots, mapping correct, primer stanza present. Every finding line carries its exact fix command |
| `terse-memory lint` | MEM-A/B/F/G deterministic checks; exit 0 clean / 1 findings / 2 error; `--format terse` |
| `terse-memory stats` | counts per scope, sessions age span, store bytes |

`--store PATH` overrides the default location on every subcommand.

## Lint checks (v0.1)

| Code | Catches |
|------|---------|
| MEM-A dangling-ref | `@` target absent from the store |
| MEM-B schema-violation | kind missing required attrs (`as-of`, `status`) per `# Schema` |
| MEM-F secret-leak | deterministic secret/token patterns anywhere in the store |
| MEM-G hot-buttons-bloat | `# Hot buttons` past ~20 objects — the always-loaded tier must stay one screen |

Deferred to v0.2 (SPEC §14): MEM-C stale, MEM-D consolidation-due,
MEM-E duplicate, the nudge hook, `report`, `readback: confirm`, eval
harness, `# Profile.People` seeding, Obsidian export.

## Honest limits

- **No similarity search.** `CONTAINS` is substring; recall quality
  rides on naming discipline and consolidation keeping the store
  small and legible. This is the right trade at personal scale; it is
  not a trade that scales to a million facts. This README does not
  pretend otherwise.
- **Capture is best-effort model behavior.** No hook guarantees a
  write. The `[primer]` handshake + the `using-terse-memory` skill
  make capture *likely*; lint makes gaps *visible*; nothing makes
  them *impossible*. The concurrent, guaranteed-capture system is a
  different product — by design.
- **One human.** Cross-host concurrent sessions against one store are
  lock-safe (no corruption) but can interleave read-modify-write like
  any two writers. Fine for one person, not a team substrate.
- **No automatic history.** Snapshot / git the store file if you want
  time travel; a `history` story is future work.

## The plugin

[`plugin/`](./plugin/) is a Claude Code / Grok / OpenClaw payload:
plugin manifest + `using-terse-memory` skill. It does NOT ship a
second MCP server — it reuses the shared `terse-mcp`.

## The `[primer]` mechanism

`terse-memory wire` writes a `[primer]` stanza to
`~/.terse/config.toml`. At boot, `terse-mcp` appends the addendum to
the FastMCP `instructions=` handshake — but only for namespaces
whose stores actually exist on disk. That is the one "hook" every MCP
host already honors, and it is how the model gets told about your
memory store without needing a per-host adapter (SPEC §9).

## License

Apache 2.0. See [LICENSE](./LICENSE).
