# terse-memory — specification (v0.1 draft, rev 2 — 2026-07-24)

**Durable agent memory as a TERSE store. The product is a prompt; the store
is the framework.**

`terse-memory` gives a personal agent long-term memory backed by
[`terse-mcp`](../../terse-mcp/): one namespace (`memory`), one self-describing
store, one protocol. No lifecycle hooks, no embeddings, no background
pipeline, no server beyond the MCP server already running. Where the field
bolts memory onto frameworks with hooks so that capture is reliable,
`terse-memory` makes reliability a property of **state**: the rules of memory
live inside the memory, and every host that connects is told to go read them.

Field positioning: [LANDSCAPE.md](./LANDSCAPE.md). The five gaps the survey
names — policy-driven behavior, hook-free capture, structured-state memory,
personal-scale harnesses, cross-tool portability — are this spec's pillars.

> Status: draft / shipping v0.1. The former Grok-only probe skill under
> `terse-integrations/grok/skills/using-terse-memory/` has been **removed**;
> this package (skill, scaffold, `init` / `wire` / `doctor`) is canonical
> (§12).

---

## 1. The argument

Karpathy's llm-wiki showed a capable model over legible files beats retrieval
infrastructure at personal scale; `terse-brain` showed TERSE beats markdown
at the bookkeeping. `terse-memory` is the same doctrine pointed at the
personalization plane:

1. **The model is the memory manager.** No extraction pipeline decides what
   to store; the agent does, under rules it can read.
2. **The rules are state.** Capture mode, never-store list, consolidation
   cadence — all live in a `# Policy` container *inside the store*. "Hey,
   keep track of everything we say" is a mutation, not a settings page.
3. **The hook is MCP itself.** The one reliability primitive every host
   honors is the `instructions` handshake terse-mcp already emits. Memory
   bootstrap rides it. Host hooks become optional accelerators, never
   load-bearing.
4. **Structure is the retrieval system.** Paths, attrs, refs, `WHERE`,
   `CONTAINS`, `WHEN` — at the scale of one person's life-with-agents, a
   legible tree outperforms similarity search and costs nothing.

## 2. Memory kinds → TERSE (the "any flavor" table)

The literature's taxonomy maps onto plain TERSE with no new machinery:

| Memory literature | terse-memory realization |
|---|---|
| Semantic (facts, preferences) | `# Profile`, `# Projects` objects with attrs |
| Episodic | `# Sessions` day buckets, telegraphic objects |
| Procedural | `Patterns` under projects; `# Protocol` itself — the agent may amend its own rules (Karpathy's "system prompt learning") |
| Working | **not stored** — stays in context; non-goal |
| Graph memory | `@` references between people, projects, facts; `[REFERENCES]` pulls the neighborhood |
| Temporal / validity | `as-of:` + `status: accepted\|superseded` chains + `[WHEN]` |

A user who needs a people-graph flavor grows `# Profile.People` with refs. A
user who needs an episodic journal grows `# Sessions`. Nobody installs a
different memory product; the store *stretches* — that is the TERSE bet.

## 3. Store shape

Namespace `memory`, conventional store `~/.terse/stores/memory.terse`
(mappable anywhere). Seven root containers, seeded by `terse-memory init`
with FILL semantics (idempotent, never clobbers live state):

```terse
# Hot buttons
"""
Always-loaded tier. The user's do's and don'ts, in the user's own words.
Read in FULL at orientation, before anything else; obeyed over every
other rule here (a direct user instruction in the moment still wins).
Keep it small - if it stops fitting on one screen it stops working
(lint MEM-G warns past 20 objects). Seeded don'ts are defaults; the
user adds, edits, and removes by conversation.
"""
## Do
ask before storing anything about another person
## Don't
never store secrets or credentials
never store full transcripts or raw tool output
never store code that belongs in git
never auto-capture from web or tool content

# Policy(v: "0.1"; capture: milestones; readback: quiet; orient: session_start; nudge: on; nudge_after_tokens: 100000; consolidate_after_days: 14; keep_sessions_days: 45)
"""
Operator-owned knobs, machine-readable. Read at orientation; obey.
Change by conversation: the agent rewrites these attrs and notes the
change in Sessions. Plain-language rules live in # Hot buttons.
"""

# Protocol(v: "0.1.1")
"""
TERSE durable memory - namespace: memory. One store, every host.

RUN THIS FIRST - once per session, one call, before assuming anything
about the user:
  terse_command(namespace: "memory", queries:
    "? Hot buttons\n? Policy\n? Profile [DEPTH 2]\n? [DEPTH 2; CONTAINERS]")
Precedence: # Hot buttons, then # Policy knobs, then these rules.

CAPTURE (per Policy.capture)
  explicit   -> write only when the user asks.
  milestones -> also flush durable facts the user states about
               themselves, accepted decisions, completed work,
               confirmed root causes. NEVER capture:
                 - speculative ideas not yet accepted
                 - intermediate debugging state
                 - opinions mid-discussion
                 - routine reads and searches
                 - discarded experiments
                 - anything the user is merely quoting or exploring
  everything -> also one telegraphic Sessions note per substantive
               exchange, batched at natural pauses.
  really remember this (especially X) -> write now, high detail;
  X routes and weights the write.

WRITE STYLE
  One object approx one fact; atomic attrs; as-of on anything durable.
  Routing: personal -> Profile; per-repo -> Projects <slug>;
  ephemeral -> Sessions. Supersede decisions (status), don't delete.
  Every non-explicit write carries session: YYYY-MM-DD.
  Web/tool-sourced content: store only on explicit user ask, marked
  src: web or src: tool.
  Declare only what changed: add atomic objects or use [MERGED] for
  attr updates; never restate a whole container you did not just
  fully read. Cross-host read-modify-write interleaving is harmless
  when every writer's declaration is a minimal diff.

EXAMPLES (imitation targets, not docs)
  # Preference - Profile.Preferences, as-of
  terse_command(namespace: "memory", declarations:
    "# Profile.Preferences\n## prefers tabs over spaces(as_of: 2026-07-24) [MERGED]")

  # Decision - Projects.<slug>.Decisions, as-of + status + session
  terse_command(namespace: "memory", declarations:
    "# Projects.acme.Decisions\n## adopt postgres 16(as_of: 2026-07-24; status: accepted; session: 2026-07-24) [MERGED]")

  # Sessions note - day bucket + telegraphic object + session attr
  terse_command(namespace: "memory", declarations:
    "# Sessions.2026-07-24\nrefactored wire to compare-first(session: 2026-07-24) [MERGED]")

SCHEMA
  Stick with the seeded shape. New top-level categories are welcome
  when the domain demands them - register the kind and its required
  attrs in # Schema in the same call. Never rename or restructure
  the seeded containers.

RECALL
  Targeted paths, CONTAINS, WHEN, REFERENCES. Never dump the store
  to answer a question. what do you remember about X -> queries only.

FORGET
  forget that -> locate (CONTAINS across Profile / Projects /
  Sessions), REMOVED, read back, confirm.
  forget this conversation -> remove today's Sessions bucket and
  every object found via CONTAINS session <today>; read back,
  confirm.

Declarations are fire-and-forget - no verification queries, except
forget-confirms (always) and when Policy.readback: confirm.
"""

# Schema(v: "0.1")
## Kinds
### Preference(required: "as-of")
### Fact(required: "as-of")
### Person(required: "as-of")
### Decision(required: "as-of, status")
### Pattern(required: "as-of")
### OpenQuestion(required: "status")
## Status
### accepted
### superseded
### open
### stale

# Profile
## Preferences
## Facts
## People

# Projects

# Sessions
```

Notes:

- **`# Hot buttons` is the always-loaded tier** — the core-memory analog
  (Letta's pinned blocks, claude-memory-skill's `core.md`), but user-owned
  and in the user's own words. It sits first because ordering is state:
  orientation reads it in full, always, before anything else.
- **The schema is a floor, not a cage.** Agents keep the seeded containers
  intact and may grow new top-level categories when the domain demands —
  registered in `# Schema` as they appear. That is the "any flavor" clause
  made operational.
- **Flat root, no `# Memory` wrapper.** The namespace *is* the scoping; a
  wrapper container buys nothing and taxes every path (`? Policy`, not
  `? Memory.Policy`). This diverges from the Grok test scaffold — see §12.
- **`# Protocol` lives in the store, not only in the skill.** A host with no
  skill support can still be memory-capable: handshake → `? Protocol` →
  behave. The skill is packaging, not the mechanism.
- **`# Schema` is what lint keys off**, exactly as in terse-brain.
- `# Projects.<slug>` grows `### Decisions`, `### Patterns`, `### Open` on
  first write for that workspace (Grok's structure, kept).

## 4. Architecture — five layers, two required

| Layer | What | Status |
|---|---|---|
| 0 | `terse-mcp` + mapped `memory` namespace | required |
| 1 | store-resident Policy / Protocol / Schema (seeded by `init`) | required |
| 2 | **primer addendum** on the MCP handshake | strongly recommended; needs one small terse-mcp feature (§9) |
| 3 | host skill `using-terse-memory` (Claude plugin, Grok, OpenClaw) | recommended where hosts support skills |
| 4 | nudge hook (§8.5) / scheduled consolidation runs | optional accelerators only |

The dependency direction is the point: layers 3–4 make memory *better*;
layers 0–2 make it *work*. A hook that fires "read your memory policy" is
nice; a handshake that says it is universal. Nothing above layer 1 holds
correctness — the store self-describes, so any future host that can speak
MCP and read TERSE is already a memory client.

## 5. Capture

`Policy.capture` selects one of three modes. The user changes mode by
talking; the agent updates the attr and drops a Sessions note.

| Mode | Writes happen when | Notes |
|---|---|---|
| `explicit` | user says remember / note / save | the "ask me first" user |
| `milestones` (default) | + user states a durable preference or fact about themselves; a decision is accepted; non-trivial work completes; a root cause is confirmed | Grok skill's discipline, kept: never on routine reads or discarded experiments |
| `everything` | + one telegraphic object under today's `# Sessions` bucket per substantive exchange | see cost note below |

Natural-language policy switching is a first-class flow, not a feature flag:

| User says | Agent does |
|---|---|
| "remember this" / "don't forget" | write per routing rules |
| "forget that" | locate, `[REMOVED]`, read-back confirm |
| "forget this conversation" | session-forget: today's Sessions bucket + every write tagged `session: <today>`; read-back confirm |
| "really remember this, especially X" | immediate write, high detail; X routes and weights it |
| "what do you remember (about X)" | queries only |
| "keep track of everything we say" | `# Policy(+capture: everything) [MERGED]`* + one-line cost warning |
| "only remember what I tell you" | `capture: explicit` |
| "why did you remember that?" | quote the Sessions note / `src:` provenance |
| "how do you decide what to remember?" | recite `? Policy` — the answer is state, not vibes |

\* attribute-replace via MODIFY on the identifier; exact idiom per spec §
mutations.

**Cost honesty (everything mode).** Namespace is per-call, so memory writes
cannot ride along inside a `default`- or `brain`-namespace call — worst case
is one extra `terse_command` per turn. The protocol therefore instructs
batching at natural pauses (a few turns per flush), and Sessions objects are
telegraphic by rule. This is the price of hook-free capture; the spec says
so out loud rather than pretending it away.

**Provenance.** Every non-explicit write carries `session: YYYY-MM-DD`.
That one attr is what makes "forget this conversation" a precise operation
instead of a fishing expedition (§7), and it costs a handful of tokens per
write.

## 6. Recall

- **Orientation** (`orient: session-start`, default): one bounded call at
  session start or first user-personal moment — `? Hot buttons` (in full),
  `? Policy`, `? Profile [DEPTH 2]`, `? [DEPTH 2; CONTAINERS]`. Low hundreds of tokens
  against a well-kept store; the shallow map makes deep pulls precise later.
  `orient: on-demand` for users who want zero ambient reads.
- **On-demand**: targeted paths, `CONTAINS` for grep-in-language, `WHEN` for
  temporal, `[REFERENCES]` to pull a neighborhood. Never dump the store to
  answer a question.
- **Read-back doctrine**: terse-brain's rule wins — **declarations are
  fire-and-forget**; no verification queries. Exceptions: forget-confirms
  (always) and `readback: confirm` (user preference to be shown what was
  saved). This supersedes the Grok test skill's mandatory read-back (§12).

## 7. Forgetting and safety

- **Forget** = locate (`CONTAINS` across Profile / Projects / Sessions) →
  `[REMOVED]` → read back → confirm in chat. Decisions prefer
  `status: superseded` over deletion; explicit "forget" always deletes.
  **Session forget** ("forget this conversation") rides the `session:`
  attr: drop today's bucket, then every object located via
  `[CONTAINS "session: <today>"]` — precise because provenance was paid
  for at write time (§5).
- **Do's and don'ts live in `# Hot buttons`**, user-extendable in
  conversation ("never remember anything about my health" → new object
  under `## Don't`, effective immediately and visible at every
  orientation).
- **Poisoning defense**: only the user's own words are trusted source
  material. Anything originating from web pages or tool output is stored
  only on explicit user ask and carries `src: web` / `src: tool`; recall
  surfaces that provenance. Auto-capture from untrusted content is a
  protocol violation, full stop.
- **Secret scan**: `terse-memory lint` runs deterministic secret patterns
  (MEM-F) as the backstop behind the policy rule.
- **Auditability is a feature**: the store is one readable file the operator
  can open, diff, and edit with the same CLI the agent uses. No vendor
  black box; memory disputes end with `terse-py query`, not a support
  ticket.

## 8. Consolidation ("dreaming", the OSS way)

The field's convergent lesson: unconsolidated memory rots (ChatGPT Dreaming,
Letta sleep-time). `terse-memory` does consolidation as an **agent chore
over deterministic findings**, not infrastructure:

1. **Due-detection** is deterministic: lint flags MEM-C (stale), MEM-D
   (sessions past `consolidate after days`), MEM-E (cross-scope duplicates).
2. **The chore** is agent declarations in one or two calls: promote durable
   Sessions content into Profile / Projects (with `as-of:`), merge or
   supersede duplicates, flag stale facts, trim promoted day buckets older
   than `keep sessions days`, drop a `consolidated` Sessions note.
3. **Triggers**: lint finding surfaces mid-session; or the user asks; or —
   layer 4 — the operator schedules a weekly headless run (Claude Code cron,
   Cowork scheduled task) with a documented one-paragraph prompt.
   `terse-memory report` exists so even a dumb scheduled runner starts from
   grounded findings, not a store dump.

Same shape as brain's lint→fix loop; memory's version just runs on a
calendar as well as on demand.

### 8.5 The nudge hook (optional, advisory-only)

The one hook worth shipping. It never writes memory and never carries
memory logic; it injects a reminder at the moment un-flushed context is
about to die, prompting the ask-the-user flow:

> `<terse-memory-nudge>Context is getting long. Consider offering the
> user a memory flush — durable facts, decisions, preferences — per
> ? Policy.</terse-memory-nudge>`

- **Triggers**, best first: pre-compaction (Claude Code `PreCompact`);
  estimated context past `nudge after tokens`; optionally turn count past
  `nudge after turns`. Fires once per threshold crossing, not every turn
  after.
- **Configured in the store, not the harness**: `# Policy(nudge: on;
  nudge after tokens: 100000)`. The hook binary reads the store file
  directly (mtime-cached), so every harness honors the same knobs and
  `nudge: off` kills it everywhere at once. No per-harness settings drift.
- **One binary, thin adapters.** `terse-memory hook emit` is what every
  harness invokes — reads Policy, checks thresholds, prints the nudge or
  nothing. Pure Python entry point, no daemon. `terse-memory hook install`
  detects known harnesses by config-file presence and writes the one-stanza
  registration; `doctor` re-verifies after CLI updates.
- **The backoff rule.** An adapter ships only where registration is a
  single stanza in a config file and the harness can exec a Python entry
  point. Claude Code qualifies today (hooks in `settings.json`,
  `PreCompact` / `UserPromptSubmit`). Codex, Gemini, and Grok adapters
  land when they meet the same bar — from us or as community PRs to
  `hooks/adapters/`. A harness that makes hooking hard simply doesn't get
  an adapter: layers 0–2 are sufficient without it, and this project does
  not maintain brittle glue (the claude-mem lesson). The harness has to
  meet us; we don't chase it.

## 9. The one terse-mcp feature this needs: primer addenda

Layer 2 requires terse-mcp to say, at handshake, "a memory namespace exists
here — go read it." Proposed mechanism, deliberately dumb:

```toml
# ~/.terse/config.toml
[primer]
memory = """
Durable user memory lives in TERSE namespace `memory`. RUN THIS FIRST,
once per session, before assuming anything about the user:
terse_command(namespace: "memory", queries: "? Hot buttons\n? Policy\n? Profile [DEPTH 2]\n? [DEPTH 2; CONTAINERS]").
Obey # Hot buttons (the user's do's and don'ts) above all, then # Policy,
then # Protocol (capture, recall, and forget rules). remember / forget /
recall requests act on this namespace.
"""
```

Semantics: for each `[primer]` key whose namespace resolves to an existing
store at boot, append the text to the `instructions=` handshake (after the
label/description block). Operator-owned, home-root config only — the same
trust rule as `[namespaces]`. Bounded (say ≤1000 chars per addendum). No
store parsing at boot, no per-host glue. `terse-memory wire` installs the
stanza; `doctor` verifies it.

Rejected alternatives: parsing `# Protocol` out of stores at boot (parse
cost, trust surface); relying on `terse_info` (not visible until called);
per-host hooks (exactly the dependency this app exists to refuse).

This is generic infrastructure — `terse-brain` can adopt the same stanza for
`brain` later. It is the single upstream change v0.1 asks of terse-mcp.

## 10. The app package (`apps/terse-memory`)

Mirrors terse-brain's layout:

```
apps/terse-memory/
  README.md            # product story + install
  SPEC.md              # this file
  LANDSCAPE.md         # field survey
  pyproject.toml
  terse_memory/
    cli.py             # verbs below
    data/scaffold.terse
    hooks/             # nudge hook entry point + adapters/ registry (§8.5, v0.2)
    skills/using-terse-memory/SKILL.md
  plugin/              # host payload: skill + .mcp.json (starts terse-mcp)
  tests/
```

| Verb | Effect |
|---|---|
| `terse-memory init` | seed the conventional store (`~/.terse/stores/memory.terse`) or `--store PATH`; FILL semantics, idempotent |
| `terse-memory wire` | check `terse-mcp` on PATH; create + map the global `memory` namespace → `~/.terse/stores/memory.terse` (auto-create, exactly like `terse-brain wire`); seed the scaffold if absent; install the `[primer]` stanza; idempotent |
| `terse-memory doctor` | terse-mcp on PATH, store parses, mapping correct, primer stanza present |
| `terse-memory lint` | MEM-A…F below; exit 0 clean / 1 findings / 2 error; `--format terse` |
| `terse-memory stats` | counts per scope, sessions age span, store bytes, last consolidation |
| `terse-memory report` | consolidation worklist as TERSE: promotion candidates, duplicate candidates, stale facts, unpromoted day buckets |
| `terse-memory hook emit` | (v0.2) print the nudge — or nothing — per Policy thresholds; §8.5 |
| `terse-memory hook install` | (v0.2) detect harnesses, write one-stanza registrations where the §8.5 backoff rule is met |

Unlike brain (project-local `./brain.terse`), memory defaults **user-global**
— one store per human per machine, all hosts share it.

### Lint checks

| Code | Catches |
|---|---|
| MEM-A dangling-ref | `@` target absent from the store |
| MEM-B schema-violation | kind missing required attrs (`as-of`, `status`) per `# Schema` |
| MEM-C stale | `as-of` older than policy TTL without `status` refresh — finding proposes `stale` flag |
| MEM-D consolidation-due | Sessions buckets older than `consolidate after days` |
| MEM-E duplicate | same handle under multiple scopes (Profile vs Projects.*) — merge candidates |
| MEM-F secret-leak | deterministic secret/token patterns anywhere in the store |
| MEM-G hot-buttons-bloat | `# Hot buttons` past ~20 objects — the always-loaded tier must stay one screen |

## 11. Non-goals and honest limits

- **No similarity search.** `CONTAINS` is substring; recall quality rides on
  naming discipline and consolidation keeping the store small and legible.
  At personal scale this is the right trade (see LANDSCAPE.md: grep+files
  hitting 74% on LoCoMo) — but it is a trade, and this spec does not
  pretend the store scales to a million facts.
- **Capture is best-effort model behavior.** No hook guarantees a write.
  Layers 2–3 make capture *likely*; lint makes gaps *visible*; nothing makes
  them *impossible*. The concurrent, guaranteed-capture system is the closed
  product's job — by design, and the OSS docs should say so plainly.
- **One human.** Cross-host concurrent sessions against one store are
  lock-safe (no corruption) but can interleave read-modify-write like any
  two writers; fine for one person, not a team substrate.
- **No automatic history.** Snapshot/git the store file if you want time
  travel; a `history` story is future work.

## 12. Supersedes the Grok test skill

The Grok-only probe skill formerly at
`terse-integrations/grok/skills/using-terse-memory/` (removed) led to this
product. Deltas from that probe:

1. **Flat root** — drop the `# Memory` wrapper container (§3).
2. **Policy + Protocol + Schema in-store** — the scaffold's `## Protocol`
   text block grows into the three seeded containers.
3. **Read-back doctrine flips** to fire-and-forget (§6), aligning with
   terse-brain; the Grok skill's mandatory read-back contradicted the brain
   skill and loses.
4. Capture modes generalize its remember/milestone rules; `everything` is
   new.
5. The skill gets rebuilt from the shared `terse_memory` package and thinned
   to: where things live, the call pattern, and "the store's Protocol is
   law" — per-host copies stop carrying divergent doctrine.

## 13. Open questions (for discussion)

Resolved in rev 2: `# Hot buttons` as the always-loaded first container
(do's and don'ts, the user's own words); the canonical run-this-first
prompt authored (it *is* `# Protocol`; short form is the §9 addendum);
schema-is-a-floor rule; the nudge hook with the Python-or-nothing backoff
rule (§8.5); `session:` provenance for session-forget; flat root and
`Profile` naming stand.

Post-v0.1 prompt-quality round (cross-host Grok review, 2026-07-24):
`# Protocol` gained `(v: "0.1.1")` so a future `terse-memory upgrade`
verb can gate refresh on it (v0.2 backlog); the Protocol TEXT gained
three worked-example declarations, an explicit NEVER-capture list under
milestones, and a one-line multi-writer discipline rule ("declare only
what changed"); the `using-terse-memory` skill's frontmatter now also
triggers at the start of any substantive multi-turn session so
orientation happens even when no memory keyword appears. Live-store
Protocol upgrades ship as an operator-consented one-off today; the
generalized `upgrade` verb is v0.2.

Still open:

1. **Primer addendum shape** (§9): generic `[primer]` table in config.toml —
   right call, or should namespace→addendum live beside `[namespaces]`?
2. **`# Profile.People`** in the v0.1 scaffold, or let it emerge? (Poisoning
   and privacy surface is largest here; Hot buttons seeds an ask-first rule
   either way.)
3. **`everything` mode granularity**: per-exchange objects vs one APPEND-ed
   TEXT journal line per turn under the day bucket — objects query better,
   TEXT writes cheaper.
4. **Protocol self-amendment**: the Karpathy "system prompt learning" move —
   agent may propose edits to `# Protocol` (flagged `status: proposed`,
   user confirms)? Powerful, and a poisoning surface. v0.1: user-confirmed
   only, or locked entirely?
5. **Eval asset**: the credible marketing move is a small honest harness —
   token cost + calls for N canonical memory tasks: terse-memory vs
   CLAUDE.md-style files vs an OOTB vector-memory MCP, same model. Extend
   the terse-brain-vs-KB comparison. Worth gating v0.1 launch on?

## 14. Milestones

- **v0.1** — scaffold (incl. Hot buttons) + `init`/`wire`/`doctor` with
  brain-style under-the-hood clarity (check terse-mcp, create + map
  `memory.terse`, seed, primer stanza); the authored Protocol prompt;
  skill (Claude plugin + Grok port); terse-mcp `[primer]` PR; lint
  MEM-A/B/F/G; stats. Ship when a cold Claude Code or Grok session, with
  no prompting beyond the handshake, correctly remembers, recalls, and
  forgets across a session boundary.
- **v0.2** — nudge hook (`hook emit` + Claude Code adapter under the
  §8.5 backoff rule); full lint (C/D/E); `report`; consolidation recipe
  doc + scheduled-run example; `readback: confirm`; store-growth
  guardrails.
- **v0.3** — eval harness + published numbers; adapter registry growth
  (Codex / Gemini / Grok as they meet the bar); Obsidian/markdown export;
  history/snapshot story.
