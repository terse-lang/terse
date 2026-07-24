# terse-brain — host plugin

Claude Code / Grok / OpenClaw plugin payload for **TERSE Brain**
(Karpathy-style LLM wiki on TERSE).

This plugin does **not** ship a second MCP server. It reuses the shared
[`terse-mcp`](../../terse-mcp/) process (same as the base TERSE plugin)
and adds the **`using-terse-brain`** skill so the agent knows how to use
the **`brain`** namespace.

## What ships

| Piece | Role |
|--------|------|
| `.mcp.json` → `terse` | Shared `terse-mcp` (many namespaces; `terse_command` / `terse_info`) |
| `.mcp.json` → `terse-brain` | Product MCP: **`brain_diagram`** → self-contained HTML artifact |
| `skills/using-terse-brain/` | When/how to query & distill into `namespace="brain"` |
| **Not in the plugin** | Path mapping `brain` → your `brain.terse` — **CLI `wire`** |

### `brain_diagram` (artifact)

Creates an **artifact-ready, self-contained HTML** knowledge graph:

- One `.html` file with the graph JSON **embedded** (no live store read at view time)
- Open in a browser; no local web server after generation
- Force + Rings UI; optional sidecar `.json`
- CLI equivalent: `terse-brain diagram`

## Hard install requirement: wire the namespace

An AI host may already have other TERSE namespaces (`default`,
`memory`, project stores, …). **None of those is the brain** until you
map it.

**Deterministic step (not optional):**

```bash
pip install terse-mcp terse-brain

cd /path/to/my-brain          # folder that will hold brain.terse + raw/
terse-brain init
terse-brain wire              # maps MCP token "brain" → ./brain.terse
terse-brain doctor            # must report OK
```

`wire` will fail clearly if `terse-mcp` is not on PATH — install that
first. Re-running `wire` is safe.

From another directory:

```bash
terse-brain wire --store E:\vaults\research\brain.terse
```

After wiring, agents must call:

```text
terse_command(namespace="brain", queries="…")
terse_command(namespace="brain", declarations="…")
```

## Install the plugin in a host

### Prerequisites

```bash
pip install terse-mcp terse-brain
# confirm
terse-mcp map --list
terse-brain doctor
```

### Claude Code

Install this `plugin/` directory as a Claude-format bundle (marketplace
or local path — same pattern as `terse-integrations/claude-plugin`).

Then run `terse-brain wire` for your store (plugin install alone does
**not** know which `brain.terse` file is yours).

### Grok / OpenClaw

Same payload: root `plugin.json` (Grok) and `.claude-plugin/plugin.json`
(Claude/OpenClaw). Keep `version` in lockstep when releasing.

## Why mapping cannot be fully automatic in the plugin JSON

Host MCP config only starts `terse-mcp`. Store locations live in
`~/.terse/config.toml` (or `$TERSE_HOME`) via:

```bash
terse-mcp map brain /absolute/path/to/brain.terse
```

`terse-brain wire` is the product-facing wrapper that:

1. Detects `terse-mcp` on PATH  
2. Ensures `brain.terse` + `raw/` exist  
3. Runs that map for you  

That is the deterministic install story for multi-namespace TERSE.

## Skill vs generic `using-terse`

| Skill | Namespace | Job |
|--------|-----------|-----|
| `using-terse` (base TERSE plugin) | often `default` | general structured state |
| `using-terse-brain` (this plugin) | **`brain` only** | llm-wiki distill / query / lint fixes |

If both plugins are installed, prefer **brain** skill + `namespace="brain"`
for research knowledge-base work.
