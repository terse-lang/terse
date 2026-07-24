# terse — Claude Code plugin

Bundles the [`terse-mcp`](../../terse-mcp/) server and a lightweight
discovery skill so Claude Code (and Cowork) sessions can read, write,
and query a [TERSE](https://github.com/terse-lang/terse) state store
out of the box.

## What ships in this plugin

- **MCP server** — `terse-mcp` launched over stdio.
- **Skill** `using-terse` — teaches Claude when to reach for TERSE and
  which tool to call for which intent. The heavy language spec is served
  by the MCP server itself as `terse://spec/quickstart` and
  `terse://spec/full`, so the skill stays small.

Durable agent memory (namespace `memory`) is a separate product:
[`apps/terse-memory/`](../../apps/terse-memory/) — install with
`pip install terse-memory` and `terse-memory setup`. Not part of this
shared plugin payload.

### Also installable under Grok and OpenClaw

This directory doubles as a Grok CLI plugin and an OpenClaw plugin
bundle — the `skills/` and `.mcp.json` payload is host-neutral. Two
manifests coexist at the plugin root: `.claude-plugin/plugin.json`
for Claude Code (and OpenClaw, which natively installs Claude-format
bundles) and `plugin.json` for Grok (and any other host that reads a
root manifest). Each host ignores the manifests it does not
recognize. **Keep the `version` field in lockstep** across the two
manifests when cutting a release. Do **not** add
`openclaw.plugin.json` or a `package.json` with an
`openclaw.extensions` block here: OpenClaw checks those native-plugin
markers before bundle markers, and either one would flip detection
away from the Claude bundle path.

See [`../grok/README.md`](../grok/README.md) for Grok-native install
steps (TOML MCP config and `grok plugin install`), and
[`../openclaw/README.md`](../openclaw/README.md) for OpenClaw
(`openclaw plugins install`, or a manual `mcp.servers` fallback).

## Install

### From this repository (via the mono-repo marketplace)

```
/plugin marketplace add terse-lang/terse
/plugin install terse@terse
```

Replace `terse-lang/terse` with your fork or local path
(`/plugin marketplace add ./` from the repo root also works for
development).

### Prerequisites

The plugin does **not** vendor the server. Install it once, globally:

```
pip install terse-mcp
```

Or, if you'd rather not manage a Python environment, use the
zero-install form (available once `terse-mcp` is published to PyPI):

```
uvx terse-mcp
```

To use `uvx`, replace the `command` in the plugin's `.mcp.json` (or in
your user MCP config) with `uvx` and prepend `terse-mcp` to `args`.

## Configuration

### 1. Zero configuration

Install the plugin, install `terse-mcp`, restart Claude Code. On first
run the server auto-creates the **home root** at `~/.terse/` (same
path on Windows, macOS, and Linux; relocate with `$TERSE_HOME`) with
an empty `default` store and a commented `config.toml` template
inside it.

Claude can call `terse_command` and `terse_info` immediately — no
flags to set, no directories to create. Run `terse-mcp where` from a
terminal any time you want to know where your data lives.

### 2. Namespaces

`terse_command` takes an optional lowercase `namespace` argument
(regex `^[a-z0-9][a-z0-9_-]{0,63}$`). Omitting it targets the
`default` store; any other token targets an isolated per-namespace
store — either an operator-mapped path from `~/.terse/config.toml` or
the conventional `<home_root>/stores/<ns>.terse` fallback. **No
cross-namespace queries or references** — one tool call, one
namespace — and the AI surface never sees filesystem paths (operators
inspect them via `terse-mcp where`).

By default, **the operator creates namespaces**, not the AI. That
call allocates real host resources, so a fresh session can't spin up
new stores unbidden. Three ways to enable a namespace:

```bash
# 1) Operator creates one specific namespaced store (idempotent).
terse-mcp init --namespace proj-a

# 2) Operator maps a namespace to a specific path — always writable
#    thereafter, mapping IS the operator's consent.
terse-mcp map proj-notes /home/me/code/proj/.notes.terse
```

```toml
# 3) Or opt in to session-driven auto-create in ~/.terse/config.toml.
allow_namespace_create = true
```

Equivalently, pass `--allow-namespace-create` on the CLI. Under that
policy, a `terse_command` with a `declarations` channel on a fresh
namespace auto-creates the store on first write; a queries-only call
against a missing namespace still errors regardless of policy — reads
never materialize storage. The AI reads `terse_info`'s
`allow_namespace_create` field to know which recovery path applies
when a namespace is missing.

### 3. Power users

Storage layout — which namespace lives at which path — lives in
`~/.terse/config.toml`'s `[namespaces]` table (edit directly or via
`terse-mcp map`). The plugin's `.mcp.json` stays generic; overrides
below are for identity or per-host home-root pinning:

| Flag | Purpose |
|---|---|
| `--home <path>` | Home root for this server. Overrides `$TERSE_HOME` and the `~/.terse/` default. |
| `--label <text>` | Short human label surfaced in the server's `instructions=` handshake and in `terse_info`. |
| `--description <text>` | Longer description surfaced the same way. Useful when several stores are wired into one session. |
| `--allow-namespace-create` | Let the MCP session create new namespaces implicitly by writing to them. Off by default (operator-only). Mapped namespaces are always writable regardless. |
| `--lock-timeout <seconds>` | How long to wait for the store's advisory file lock before giving up. Bump this on slow filesystems or under contention. |
| `--timeout <seconds>` | Overall per-request timeout for the server. |

The `TERSE_HOME` environment variable is equivalent to `--home` and
lets you keep the manifest generic while relocating the home root per
machine (for example, via a project-scoped `.env` or `.envrc`).

Example — pinning a per-host root, labeling it, and enabling
session-driven namespace creation:

```jsonc
{
  "mcpServers": {
    "terse": {
      "command": "terse-mcp",
      "args": [
        "--home", "./state",
        "--label", "project-notes",
        "--description", "Long-lived planning notes for this repo",
        "--allow-namespace-create",
        "--lock-timeout", "30"
      ]
    }
  }
}
```

Paths are resolved relative to the session's working directory. Keep
them relative so the manifest stays portable across Windows, macOS,
and Linux — the plugin ships nothing OS-specific.

**Fully separate stores at different disk locations.** Namespaces
share one home root's `config.toml`. For two independently-labeled
stores under two different roots — one for personal notes at
`~/.terse/` and one for a client engagement at
`~/clients/acme/.terse/` — wire them as **two labeled `mcpServers`
entries** with distinct `--home` values. Each entry is its own
server; each server is its own primer identity in the session.

## What Claude sees

When the plugin is enabled Claude gains:

- two tools — `mcp__terse__terse_command` (one call, two channels:
  `declarations` for mutations + `queries` for reads) and
  `mcp__terse__terse_info` (introspection);
- two MCP resources — `terse://spec/quickstart`, `terse://spec/full`;
- one skill — `using-terse`, describing when to reach for the tools.

Everything else (the full TERSE language) is fetched on demand from the
server so it costs nothing in the always-on context.
