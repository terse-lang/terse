# terse — Hermes Agent wiring

[Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous
Research) install docs for the [`terse-mcp`](../../terse-mcp/) server.
There is **no Hermes plugin bundle** — Hermes has no single-manifest
plugin format that carries both MCP config and skills. MCP wiring and
the (optional) `using-terse` skill are two separate steps; this folder
holds only the Hermes-native MCP wiring instructions.

## What Hermes gets

- **MCP tools** — `terse_command` (one call, two channels:
  `declarations` for mutations + `queries` for reads) and
  `terse_info` (introspection), the two tools exposed by `terse-mcp`,
  same as under Claude Code and Grok. Hermes registers MCP tools
  under an `mcp_<server>_` prefix, so the model sees them as
  `mcp_terse_terse_command` and `mcp_terse_terse_info`.
- **MCP resources** — `terse://spec/quickstart` and
  `terse://spec/full`, reached through Hermes's per-server resource
  wrappers `mcp_terse_list_resources` and `mcp_terse_read_resource`.
  These wrappers are enabled by default and are how the model fetches
  the TERSE language guide on demand.
- **Optional skill** — `using-terse` (from the shared plugin payload).
  Install path differs from MCP; see "Optional skill" below.

## Prerequisite

The wiring does **not** vendor the server. Install it once, globally:

```
pip install terse-mcp
```

Or, zero-install (once published to PyPI):

```
uvx terse-mcp
```

If you use `uvx`, replace `command = "terse-mcp"` in the snippets
below with `command = "uvx"` and prepend `"terse-mcp"` to `args`.
Also consider a generous `connect_timeout` — cold `uvx`/`npx`
launches can exceed Hermes's default.

## Install — MCP config

Hermes reads MCP server definitions from `~/.hermes/config.yaml`. Add
a `terse` entry under `mcp_servers`:

```yaml
mcp_servers:
  terse:
    command: "terse-mcp"
    args: []
```

That's the whole zero-config path. On first run `terse-mcp`
auto-creates `~/.terse/` (the home root) with an empty `default`
store and a commented `config.toml` template — no directories to
create by hand. See [`terse-mcp/README.md`](../../terse-mcp/README.md)
for the layout.

### CLI alternative

You can add the same entry from the Hermes CLI instead of editing
YAML:

```
hermes mcp add terse --command terse-mcp
```

`hermes mcp` alone opens an interactive picker. Verify the wiring
with:

```
hermes mcp test terse
```

If Hermes is already running, apply the new config in-session with
`/reload-mcp`. When you edit `config.yaml` from *inside* a running
Hermes session, MCP is auto-reloaded — no `/reload-mcp` needed.

### Per-project stores via the mapping table

Keep the host manifest generic and drop per-namespace routing into
`~/.terse/config.toml`. For a project store:

```
terse-mcp map project-notes /home/me/code/project-notes/.notes.terse
```

Then the AI can address it by token — `namespace: "project-notes"` —
and the file lives wherever you told it to. No per-host pin needed.

If you truly want a per-host home root (multiple Hermes profiles, each
with its own root), set it via env — Hermes only forwards explicitly-
configured env keys, so declare it:

```yaml
mcp_servers:
  terse:
    command: "terse-mcp"
    args: []
    env:
      TERSE_HOME: "/absolute/path/to/root"
```

Never commit absolute per-user paths.

### Power-user variant

The `terse-mcp` CLI flags are host-agnostic — mirror any of them into
`args`:

```yaml
mcp_servers:
  terse:
    command: "terse-mcp"
    args:
      - "--home"
      - "/absolute/path/to/root"
      - "--label"
      - "project-notes"
      - "--description"
      - "Long-lived planning notes for this repo"
      - "--allow-namespace-create"
      - "--lock-timeout"
      - "30"
    enabled: true
    connect_timeout: 30
    timeout: 60
    supports_parallel_tool_calls: false
```

| Flag | Purpose |
|---|---|
| `--home <path>` | Home root for this server. Overrides `$TERSE_HOME` and the `~/.terse/` default. |
| `--label <text>` | Short human label surfaced in the server's `instructions=` handshake and in `terse_info`. |
| `--description <text>` | Longer description surfaced the same way. |
| `--allow-namespace-create` | Let the session create new namespaces implicitly by writing to them. Off by default (operator-only). Mapped namespaces are always writable regardless. |
| `--lock-timeout <seconds>` | How long to wait for the store's advisory file lock. |

Hermes-side keys used above:

| Key | Purpose |
|---|---|
| `enabled` | Toggle the server without deleting the block. |
| `connect_timeout` | How long Hermes waits for the subprocess to come up. Bump for cold `uvx`/`npx` starts. |
| `timeout` | Per-tool-call timeout. |
| `supports_parallel_tool_calls` | Leave **off** for terse (see below). |

Hermes also honors per-server `tools.include` / `tools.exclude`
filters. Terse only exposes three tools, so filtering is rarely
useful here — skip it.

## What the agent sees

With the wiring in place, Hermes exposes:

- two tools — `mcp_terse_terse_command` (one call, two channels:
  `declarations` for mutations + `queries` for reads) and
  `mcp_terse_terse_info` (introspect);
- two MCP resources — `terse://spec/quickstart` and
  `terse://spec/full`, reached via `mcp_terse_list_resources` /
  `mcp_terse_read_resource`.

**Do not set `tools.resources: false` for this server.** The
resource wrappers are how the model retrieves the TERSE language
guide on demand; disabling them strips the model's primary route to
the spec.

## How the model learns TERSE here

Three layers, in order of reliability under Hermes:

1. **Tool descriptions.** Each of the three tools carries a
   description ending with a hint to fetch `terse://spec/quickstart`
   (and `terse://spec/full` for the complete guide). This channel is
   guaranteed to reach the model on every call.
2. **The spec resources.** `terse://spec/quickstart` is a ~700-token
   cheat sheet; `terse://spec/full` is the language reference. The
   model fetches either through Hermes's resource wrappers.
3. **The MCP `instructions=` handshake primer.** `terse-mcp` sets a
   compact primer via FastMCP `instructions=`. Claude Code surfaces
   this to the model; Hermes's documentation does not state that it
   forwards the `initialize` handshake `instructions` field, so
   assume it does not arrive. The two channels above are what the
   model actually relies on under Hermes.

## Parallel tool calls

Keep `supports_parallel_tool_calls: false` (Hermes's default).
`terse_command`'s `declarations` channel mutates shared store state
under an advisory file lock — two concurrent mutations would
serialize on the lock and one would eventually time out. There is no
throughput win to unlock.

## Optional skill (`using-terse`)

Hermes has a skills system built on the [SKILL.md open
standard](https://agentskills.io). The skill shipped in
[`../claude-plugin/skills/using-terse/SKILL.md`](../claude-plugin/skills/using-terse/SKILL.md)
is format-compatible and can be dropped into Hermes's skill
directory. Skill install and MCP config are two separate steps in
Hermes — there is no plugin bundle that carries both. Consult
Hermes's *Working with Skills* guide for the correct install
location on your system.

## Secrets

Reference environment variables through the `env` mapping rather
than embedding them in `args`. Do not commit tokens or absolute
per-user paths — keep the manifest portable across Windows, macOS,
and Linux.
