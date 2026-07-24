# terse-memory — host plugin

Claude Code / Grok / OpenClaw plugin payload for **TERSE Memory**
(durable agent memory on TERSE).

This plugin does **not** ship a second MCP server. It reuses the
shared [`terse-mcp`](../../../terse-mcp/) process (same as the base
TERSE plugin and terse-brain) and adds the **`using-terse-memory`**
skill so the agent knows how to use the **`memory`** namespace.

## What ships

| Piece | Role |
|-------|------|
| `.mcp.json` → `terse` | Shared `terse-mcp` (many namespaces; `terse_command` / `terse_info`). |
| `skills/using-terse-memory/` | When/how to remember, recall, forget in `namespace="memory"`. |
| **Not in the plugin** | Path mapping `memory` → your `memory.terse` — that is **CLI `wire`**. |
| **Not in the plugin** | The `[primer]` handshake stanza that tells every host the store exists — also `wire`. |

## Hard install requirement: wire the namespace

An AI host may already have other TERSE namespaces (`default`,
`brain`, project stores). **None of those is memory** until you map
it.

**Deterministic step (not optional):**

```bash
pip install terse-mcp terse-memory

terse-memory init             # seeds ~/.terse/stores/memory.terse
terse-memory wire             # maps `memory` + installs primer stanza
terse-memory doctor           # must report OK
```

`wire` will fail clearly if `terse-mcp` is not on PATH — install that
first. Re-running `wire` is safe. The primer stanza is what makes
every MCP host tell the model "durable user memory lives here — go
read it" without shipping a per-host adapter.

## Install the plugin in a host

### Prerequisites

```bash
pip install terse-mcp terse-memory
terse-memory doctor
```

### Claude Code

Install this `plugin/` directory as a Claude-format bundle (marketplace
or local path — same pattern as `terse-integrations/claude-plugin`).
Then run `terse-memory wire`; plugin install alone does **not** know
which `memory.terse` file is yours.

### Grok / OpenClaw

Same payload: `plugin.json` at the root works for Grok; wrap under
`.claude-plugin/plugin.json` for the Claude/OpenClaw bundle shape.

## Why mapping cannot be fully automatic in the plugin JSON

Host MCP config only starts `terse-mcp`. Store locations live in
`~/.terse/config.toml` (or `$TERSE_HOME`) via:

```bash
terse-mcp map memory /absolute/path/to/memory.terse
terse-mcp primer memory "<addendum>"
```

`terse-memory wire` is the product-facing wrapper that:

1. Detects `terse-mcp` on PATH.
2. Ensures `memory.terse` exists.
3. Runs the `map` for you.
4. Installs the `[primer]` addendum so the handshake carries the
   run-this-first blurb.

That is the deterministic install story for multi-namespace TERSE.

## Skill vs generic `using-terse`

| Skill | Namespace | Job |
|-------|-----------|-----|
| `using-terse` (base TERSE plugin) | often `default` | general structured state |
| `using-terse-brain` (brain plugin) | **`brain`** | llm-wiki research knowledge base |
| `using-terse-memory` (this plugin) | **`memory`** | remember / forget / recall — durable user memory |

If more than one is installed, prefer the memory skill + `namespace="memory"`
for memory work.
