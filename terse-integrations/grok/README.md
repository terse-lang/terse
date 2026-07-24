# terse — Grok CLI wiring

Grok (xAI's coding CLI) install docs for the
[`terse-mcp`](../../terse-mcp/) server. There is **no separate Grok
plugin directory** — the sibling [`../claude-plugin/`](../claude-plugin/)
is dual-compatible and installs cleanly under Grok as well. This folder
holds only Grok-native wiring instructions.

## What Grok gets

- **Primary tool — one call, three params** — `terse_command`:

  | Param | Channel | Role |
  |---|---|---|
  | `declarations` | write | mutations (apply); optional |
  | `queries` | read | one or more `?` lines; optional |
  | `namespace` | scope | store pick (default: `default`) |

  Think of **declarations ∥ queries side by side** mapping straight onto
  that single call. At least one of the two channels is required. When
  both are present, declarations run first and queries always run
  **after** against the same store (read observes the just-applied
  write). **Commands never return results** — the queries channel is the
  only read path. Never split a write and its read-back into two calls.

- **Secondary tool** — `terse_info` (introspection only: label,
  description, `allow_namespace_create`, namespace inventory). Not part
  of the write/read surface.

- **Optional skill** — `using-terse` (from the shared plugin payload) if you install the full plugin (Option B below).
- **Durable memory** — not in this folder. Use
  [`apps/terse-memory/`](../../apps/terse-memory/) (`pip install terse-memory`,
  then `terse-memory setup`). That product owns the `memory` namespace,
  primer, lint, and the `using-terse-memory` skill for every host.


## Default store — does MCP create one?

Yes. On first start, `terse-mcp` materializes the **home root** at
`~/.terse/` (same path on Windows, macOS, and Linux; relocate with
`$TERSE_HOME`) and drops an empty **default** namespace store inside
it. The on-disk name is **`state.terse`**, not `default.terse`:

| Namespace | Path (unmapped default) |
|---|---|
| `default` (omit `namespace` or pass `"default"`) | `<home_root>/state.terse` |
| any other (`proj-a`, …) | `<home_root>/stores/<ns>.terse` |

An operator can point any namespace anywhere via the `[namespaces]`
table in `~/.terse/config.toml` (edit it directly, or use
`terse-mcp map`). Confirm anytime with:

```
terse-mcp where
# or, with a pin:
terse-mcp --home <path> where
```

There is no `default.terse` filename by design. Operator UI and docs
should say **default namespace → `state.terse`**.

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
Also consider bumping `startup_timeout_sec` — cold `uvx`/`npx`
launches can exceed Grok's default.

## Option A — MCP only (Grok-native, recommended)

Grok's preferred MCP configuration format is TOML. Add a
`[mcp_servers.terse]` block to `~/.grok/config.toml` (user scope,
default) or `.grok/config.toml` (project scope):

```toml
[mcp_servers.terse]
command = "terse-mcp"
args = []
enabled = true
startup_timeout_sec = 30
```

Or add it from the CLI — everything after `--` is the server command:

```
grok mcp add terse -- terse-mcp
```

Use `--scope project` to write to `.grok/config.toml` in the current
repo instead of the user-scoped config.

Verify with:

```
grok mcp list
grok mcp doctor terse
terse-mcp where
```

### Per-project stores via the mapping table

Storage layout lives in `~/.terse/config.toml`, not in the host
manifest. To route a per-project store:

```
terse-mcp map project-notes /home/me/code/project-notes/.notes.terse
```

Then the AI uses `namespace: "project-notes"` and the store lives
wherever you told it to. The Grok manifest can stay minimal across
projects.

If you truly want to override the home root per host (e.g. multiple
Grok scopes each with their own root), use `TERSE_HOME`:

```toml
[mcp_servers.terse]
command = "terse-mcp"
args = []
env = { TERSE_HOME = "${TERSE_HOME}" }
enabled = true
startup_timeout_sec = 30
```

`${ENV_VAR}` in TOML strings is interpolated at load time — use this
for anything sensitive; never commit literal tokens.

### Power-user variant

The same flags documented for the Claude plugin apply verbatim — they
are `terse-mcp` CLI flags, not host-specific. Mirror them into `args`:

```toml
[mcp_servers.terse]
command = "terse-mcp"
args = [
  "--home", "/absolute/path/to/root",
  "--label", "project-notes",
  "--description", "Long-lived planning notes for this repo",
  "--allow-namespace-create",
  "--lock-timeout", "30",
]
enabled = true
startup_timeout_sec = 30
```

| Flag | Purpose |
|---|---|
| `--home <path>` | Home root for this server. Overrides `$TERSE_HOME` and the `~/.terse/` default. |
| `--label <text>` | Short human label surfaced in the server's `instructions=` handshake and in `terse_info`. |
| `--description <text>` | Longer description surfaced the same way. |
| `--allow-namespace-create` | Let the session create new namespaces implicitly by writing to them. Off by default (operator-only). Mapped namespaces are always writable regardless. |
| `--lock-timeout <seconds>` | How long to wait for the store's advisory file lock. |

The equivalent CLI one-liner with env and flags:

```
grok mcp add terse -e TERSE_HOME=${TERSE_HOME} \
  -- terse-mcp --label project-notes --lock-timeout 30
```

## Option B — full plugin (MCP + `using-terse` skill)

The `claude-plugin/` directory is a valid Grok plugin as well: it has
a root `plugin.json` (for Grok), a `.claude-plugin/plugin.json` (for
Claude Code), and a shared payload of `skills/` and `.mcp.json` that
both hosts read. Both hosts ignore the other's manifest.

From a checkout of this repo:

```
grok plugin install ./terse-integrations/claude-plugin --trust
```

`--trust` is required to activate the bundled MCP server. Verify with:

```
grok plugin validate ./terse-integrations/claude-plugin
grok plugin list
```

Dev alternative — symlink (or copy) the directory into Grok's plugin
search path:

```
# User scope (auto-trusted):
ln -s "$(pwd)/terse-integrations/claude-plugin" ~/.grok/plugins/terse

# Project scope (needs trust):
ln -s "$(pwd)/terse-integrations/claude-plugin" .grok/plugins/terse
```

On Windows PowerShell:

```
New-Item -ItemType SymbolicLink -Path "$env:USERPROFILE\.grok\plugins\terse" `
  -Target "$(Resolve-Path .\terse-integrations\claude-plugin)"
```

## Merge priority (heads-up)

If a machine has both a Claude MCP config and a Grok `config.toml`
entry for `terse`, Grok resolves in this order:

1. `config.toml` (`[mcp_servers.terse]`)
2. Claude Code config
3. Cursor config
4. Root `.mcp.json`

Pick one path per machine to avoid surprises.

## Secrets

Use `${ENV_VAR}` interpolation in TOML strings. Do not commit tokens
or absolute per-user paths — keep the manifest portable across
Windows, macOS, and Linux.

## Operator UI alignment (out of this folder)

Any chatlog / browser UI that mirrors the AI surface should present
**declarations** and **queries as side-by-side inputs** (plus optional
namespace), then issue **one** `terse_command` with both filled.
Separate command/query mode toggles fight the one-call model.

That UI lives outside `terse-integrations/grok` (e.g. TERSE Browser).
This folder only documents the Grok wiring contract.
