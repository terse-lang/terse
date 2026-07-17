# terse — OpenClaw wiring

[OpenClaw](https://openclaw.ai) install docs for the
[`terse-mcp`](../../terse-mcp/) server. OpenClaw natively installs
**Claude-format plugin bundles**, so the sibling
[`../claude-plugin/`](../claude-plugin/) directory is the OpenClaw
integration too — one install command gets both the MCP server and
the `using-terse` skill. This folder holds only the OpenClaw-native
install instructions and the manual MCP-only fallback.

## What OpenClaw gets

- **MCP tools** — `terse_command` (one call, two channels:
  `declarations` for mutations + `queries` for reads) and
  `terse_info` (introspection), the two tools exposed by `terse-mcp`.
  OpenClaw registers bundle MCP tools as `serverName__toolName`, so
  the model sees them as `terse__terse_command` and
  `terse__terse_info`. They land in the `bundle-mcp` tool group,
  which the built-in `coding` and `messaging` agent profiles include
  by default.
- **MCP resources** — `terse://spec/quickstart` and
  `terse://spec/full`, reached through the generated utility tools
  `terse__resources_list` and `terse__resources_read` (OpenClaw
  synthesizes those for any MCP server that advertises resources).
- **Skill** — `using-terse` (Path A only, from the shared plugin
  payload). Loaded through OpenClaw's normal skill loader
  (AgentSkills spec, SKILL.md + YAML frontmatter) and gated on
  `terse-mcp` being on `PATH` via `metadata.openclaw.requires.bins`.

## Prerequisite

The wiring does **not** vendor the server. Install it once, globally:

```
pip install terse-mcp
```

Or, zero-install (once published to PyPI):

```
uvx terse-mcp
```

If you use `uvx`, replace `terse-mcp` in the snippets below with
`uvx` and prepend `terse-mcp` to the arguments. Cold `uvx` / `npx`
launches can be slow; the `metadata.openclaw.requires.bins` gate on
the shipped skill also checks for `terse-mcp` on `PATH`, so pick one
install form and stick with it — a raw `uvx` shim without
`terse-mcp` linked will hide the skill.

## Path A — install the bundle (recommended)

The `claude-plugin/` directory is a valid Claude-format plugin
bundle. Install it directly from a checkout of this repo:

```
openclaw plugins install ./terse-integrations/claude-plugin
```

OpenClaw also accepts an archive (`./terse-integrations/claude-plugin.tgz`),
a git source, or a marketplace entry (`--marketplace <source>`).

Verify detection, then restart the gateway so the merged MCP config
takes effect:

```
openclaw plugins list
openclaw plugins inspect terse
openclaw gateway restart
```

`openclaw plugins inspect terse` should report `Format: bundle` and
`Bundle format: claude`. If it reports anything else (for example
`Format: native`), a stray `openclaw.plugin.json` or a `package.json`
with an `openclaw.extensions` block has slipped into the plugin
root — those markers take precedence over bundle detection and will
break this install path. See the note in
[`../claude-plugin/README.md`](../claude-plugin/README.md).

### Opting out per-agent

Bundle MCP tools ride under the `bundle-mcp` group. To hide them
from a specific agent profile without uninstalling the plugin, deny
the group in that profile's config:

```json5
{ tools: { deny: ["bundle-mcp"] } }
```

Deny wins over allow, so this suppresses `terse__*` (and any other
bundle MCP tools) for that agent while leaving the plugin
installed.

## Path B — manual MCP config (no plugin)

If you want the MCP server only — no skill, no bundle install —
declare `terse` under `mcp.servers` in `~/.openclaw/openclaw.json`:

```json
{
  "mcp": {
    "servers": {
      "terse": {
        "command": "terse-mcp"
      }
    }
  }
}
```

That's the whole zero-config path — `terse-mcp` uses `~/.terse/` as
its home root (relocate with `$TERSE_HOME`). HTTP transports are also
supported — see the OpenClaw docs — but stdio is what a locally-
installed `terse-mcp` expects.

Reload the gateway to pick up the change:

```
openclaw gateway restart
```

## Storage layout, home root, and flags

Per-namespace store locations live in `~/.terse/config.toml`'s
`[namespaces]` table, not in the host manifest. Add or edit mappings
with `terse-mcp map`:

```
terse-mcp map project-notes /home/me/code/proj/.notes.terse
```

The AI then addresses the store by token (`namespace: "project-notes"`)
and the manifest stays generic.

The `terse-mcp` CLI flags are host-agnostic. The
[claude-plugin README](../claude-plugin/README.md#3-power-users)
documents them all — `--home`, `--label`, `--description`,
`--allow-namespace-create`, `--lock-timeout`, `--timeout` — with a
worked example. Mirror any of them into `args`.

Minimal example pinning a per-host home root via env and enabling
session-driven namespace creation for unmapped tokens:

```json
{
  "mcp": {
    "servers": {
      "terse": {
        "command": "terse-mcp",
        "args": ["--allow-namespace-create"],
        "env": {
          "TERSE_HOME": "/absolute/path/to/root"
        }
      }
    }
  }
}
```

`TERSE_HOME` is equivalent to `--home` and keeps the manifest portable
across machines.

## Secrets

Reference environment variables through the `env` mapping rather
than embedding secrets in `args`. Do not commit tokens or absolute
per-user paths — keep the manifest portable across Windows, macOS,
and Linux.
