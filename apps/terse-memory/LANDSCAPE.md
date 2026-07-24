# The agent-memory landscape (mid-2026)

Survey backing the [`terse-memory` spec](./SPEC.md). Everyone ships a memory
system now; this maps the field on three axes — **substrate** (where memories
live), **write trigger** (what causes a write), **retrieval** (how they come
back) — then names the gaps `terse-memory` is built into.

## Taxonomy

| System | Substrate | Write trigger | Retrieval |
|---|---|---|---|
| [Letta / MemGPT](https://www.letta.com/) | in-context "memory blocks" + archival DB | agent tool calls + sleep-time agent | blocks always in context; search tools |
| [Mem0](https://mem0.ai/) | vector DB (+ graph tier) | explicit API; LLM extract → ADD/UPDATE/DELETE | similarity (+ graph) |
| [Zep / Graphiti](https://blog.getzep.com/) | temporal knowledge graph | background pipeline on "episodes" | hybrid BM25 + vector + graph |
| [LangMem](https://www.langchain.com/blog/langmem-sdk-launch) | JSON docs, vector-indexed | tool calls or background manager | similarity |
| LlamaIndex Memory | FIFO buffer + pluggable blocks | implicit at token-limit flush | block injection / vector |
| [Cognee](https://github.com/topoteretes/cognee) | SQL + vector + graph | explicit batch "cognify" | vector + graph parallel |
| [Anthropic memory tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool) | client-side files (`/memories`) | model-initiated file ops, prompt protocol | whole-file reads, no search API |
| [ChatGPT memory](https://openai.com/index/chatgpt-memory-dreaming/) | server-side profile + history index | `bio` tool + offline "Dreaming" consolidation | injected context blocks |
| [Gemini Personal Context](https://winbuzzer.com/2025/08/13/google-gives-gemini-an-automatic-memory-balancing-personalization-with-new-privacy-controls-xcxwbn/) | server-side, automatic | on by default | injected |
| [Grok memory](https://techcrunch.com/2025/04/16/xai-adds-a-memory-feature-to-grok) | past-conversation references | automatic | referenced chats |
| [claude-mem](https://github.com/thedotmack/claude-mem) | SQLite + Chroma | 5 Claude Code lifecycle hooks | progressive-disclosure MCP search |
| [claude-memory-skill](https://github.com/hanfang/claude-memory-skill) / [Karpathy llm-wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) | markdown files | skill-prompted, agent-initiated | grep / file reads |
| [MCP server-memory](https://github.com/modelcontextprotocol/servers/tree/main/src/memory) | entity/relation/observation KG in JSONL | explicit tool calls, prompt-driven | graph search tools |
| [Honcho](https://github.com/plastic-labs/honcho) | theory-of-mind user model | background reasoning over sessions | natural-language dialectic queries |

## Four camps

**Vector-RAG-as-memory** (Mem0, Supermemory, LangMem). Extract facts, embed,
retrieve by similarity. Cheapest at scale; retrieval misses and duplicate/stale
facts are the chronic complaints. Mem0's paper ([arXiv 2504.19413](https://arxiv.org/abs/2504.19413))
claims ~90% token savings vs full-context — self-reported.

**Temporal knowledge graph** (Zep/Graphiti, Cognee, Hindsight). Entities and
typed edges with validity intervals; facts get invalidated, not deleted. Strong
on "what was true when"; heavy on infra (graph DB + background extraction
pipeline).

**Agent-managed context** (Letta). The agent edits its own pinned memory
blocks via tool calls; a sleep-time agent rewrites them offline
([arXiv 2504.13171](https://arxiv.org/abs/2504.13171)). The most opinionated
"memory is the agent's job" stance among the platforms.

**Plain files + agentic search** (Anthropic memory tool, CLAUDE.md/AGENTS.md,
claude-memory-skill, Karpathy's llm-wiki). No embeddings, no pipeline: the
model reads, greps, and rewrites files under a prompt protocol. Anthropic's
memory tool is exactly this at the platform level — client-side file ops
against `/memories`, driven by an injected "always view your memory directory
first" protocol ([analysis](https://www.shloked.com/writing/claude-memory-tool)).
Claude Code's deliberate no-embeddings, grep-first design is the same bet.

## What production teaches

Three converging signals from the serious players:

1. **Consolidation happens offline.** ChatGPT's "Dreaming" (June 2026)
   synthesizes memories across conversations in the background, including
   temporal updating ("going to Singapore" → "went to Singapore")
   ([OpenAI](https://openai.com/index/chatgpt-memory-dreaming/)). Letta's
   sleep-time agents are the same idea. Memory that never gets consolidated
   rots.
2. **The model is the memory manager.** Anthropic's memory tool makes the
   model the retriever, storer, and organizer in one reasoning loop — "the
   first time a model provider has taken an opinionated stance on how memory
   should work" ([Khemani](https://www.shloked.com/writing/claude-memory-tool)).
3. **Structure beats prose for maintenance.** Karpathy's llm-wiki gist
   (April 2026): the LLM "incrementally builds and maintains a persistent
   wiki" with ingest / query / **lint** operations — "the tedious part of
   maintaining a knowledge base is not the reading or the thinking — it's the
   bookkeeping" ([gist](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)).
   His earlier "system prompt learning" thread argues agents should learn by
   editing their own instructions, not weights
   ([tweet](https://x.com/karpathy/status/1921368644069765486)).

`terse-brain` is the lint-and-wiki pattern already; `terse-memory` applies the
same doctrine to the personalization plane.

## Benchmarks are theatre

Treat every memory leaderboard number as marketing. Zep's LoCoMo claim was
corrected downward after an arithmetic error; Mem0 re-ran Zep's pipeline 17
points lower; Zep counter-audited Mem0
([issue](https://github.com/getzep/zep-papers/issues/5),
[Zep's rebuttal](https://blog.getzep.com/lies-damn-lies-statistics-is-mem0-really-sota-in-agent-memory/)).
A May-2026 independent analysis found ~6.4% ground-truth errors in LoCoMo, a
54-point cross-vendor variance, and noted the benchmarks fit inside a frontier
context window — they measure context management, not memory
([analysis](https://essays.bloo-mind.ai/posts/2026-05-20-mem-eval/)).

The data point that matters for us: **a Letta agent scored 74% on LoCoMo
using only grep and file operations** — no vector store, no graph. At
personal scale, a capable model over legible state is competitive with the
entire retrieval-infrastructure industry.

## Failure modes people actually hit

- **Memory poisoning** — indirect prompt injection that persists across
  sessions ([Unit 42 on Gemini](https://unit42.paloaltonetworks.com/indirect-prompt-injection-poisons-ai-longterm-memory/),
  [WorkOS overview](https://workos.com/blog/ai-agent-memory-poisoning)).
- **Staleness and contradiction** — the reason Zep is bi-temporal and
  Supermemory ships expiry.
- **Retrieval misses** — similarity search failing on entity-heavy or
  temporal questions; the motivation for whole-file reads and graph traversal.
- **Hook brittleness and cost** — lifecycle-hook pipelines (claude-mem style)
  break across CLI updates; background extraction bills an LLM call per
  message.
- **Silent scope creep** — vendor memory applied when users didn't expect it,
  or memories vanishing without explanation.

## The gaps (and where TERSE sits)

The survey converges on five holes no incumbent fills:

1. **User-preference-driven memory policy.** No shipping system lets the user
   say "only remember what I ask you to" or "track everything, consolidate
   weekly" and have that *be the policy*. Products offer coarse toggles.
   → In `terse-memory`, policy is a queryable `# Policy` container in the
   store itself; changing it is a conversation, not a settings page.
2. **Memory without framework hooks.** The prompt/skill-driven camp is
   emerging (Anthropic's tool, claude-memory-skill) but relies on per-host
   glue. → `terse-memory` rides the MCP `instructions` handshake — the one
   "hook" every MCP host already honors.
3. **Structured-state / DSL memory.** Nearly everything stores prose chunks
   or embeddings; typed, diffable, lintable state exists only in fragments
   (Letta blocks, Graphiti edges). True language-based state memory is
   **unoccupied**. → That is literally TERSE.
4. **Personal / small-harness use.** Platforms assume servers and
   per-message extraction cost; file approaches assume one tool on one
   machine. → One `.terse` file, one MCP server, every host shares it.
5. **Cross-tool portability.** Memory is siloed per product; OpenMemory MCP
   is the lone attempt. → A TERSE memory namespace is host-neutral by
   construction: Claude Code, Cowork, Grok, and anything MCP-speaking read
   and write the same bytes.

One honest caveat from the same survey: the file/skill camp's known weakness
is **discipline** — no consolidation guarantees, no dedup, everything depends
on model diligence per session. The spec treats that as the central design
problem, not a footnote: policy in the store, primer at the handshake, lint
for drift, consolidation as a first-class chore.
