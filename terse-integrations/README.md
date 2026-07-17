# terse-integrations

Per-harness glue that lets AI coding tools talk to TERSE state stores. The
heavy lifting lives one level up in [`terse-mcp/`](../terse-mcp/) (the MCP
server) and [`terse-py/`](../terse-py/) (the parser, state tree, and
library API). Everything here is thin adapter code that wires those into a
specific host.

## What's here

| Directory | Description |
|---|---|
| [`claude-plugin/`](claude-plugin/) | Claude Code / Cowork plugin — one-command install, ships the MCP server config and a lightweight discovery skill |
| [`grok/`](grok/) | Grok CLI wiring — TOML MCP config for `~/.grok/config.toml` plus install docs for the shared plugin directory (`claude-plugin/` is dual-compatible) |
| [`hermes/`](hermes/) | Hermes Agent wiring — YAML MCP config for `~/.hermes/config.yaml` (or `hermes mcp add`); MCP + optional skill are separate steps, no plugin bundle |
| [`openclaw/`](openclaw/) | OpenClaw install docs — `openclaw plugins install` on the shared plugin directory (native Claude-format bundle support), plus a manual `mcp.servers` fallback |

Each integration is a self-contained subdirectory. The `terse-mcp` server
is the single pillar they all target; per-harness folders exist only to
carry the manifest, glue, and install docs that their host expects.
