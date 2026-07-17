# terse-mcp

`terse-mcp` is the OSS, file-backed MCP server for the [TERSE protocol](https://github.com/terse-lang/spec), intended for **local single-user agentic workflows** — one operator, one AI host, one state file on disk. For multi-tenant or production-grade deployments, see the enterprise product ([link TBD]) which uses an MVCC engine and a real database backend behind the same protocol.

**Language level served: TERSE** (via bundled `terse-py`). Connecting
hosts get a short primer (`terse://spec/quickstart`) plus the current
language guide at `terse://spec/full` (bundled from `spec/TERSE.md` —
terse-ific culture, atomic attributes, query/mutation surface). Sync
with `python tools/sync-spec.py` before packaging.

It runs `terse-py` as a subprocess for each tool call and reads `stdout`, `stderr`, and the exit code as three structurally-separated channels, then packs them into the MCP response. The state file on disk is the source of truth — there is no in-memory cache. The human operator can edit the same file directly with `terse-py` while the AI session is live; both sides see the same bytes.

## Quick install

`terse-py` is bundled as a dependency, so installing `terse-mcp` is one command. Python 3.12+.

**Right now (against this checkout):**

`terse-mcp` declares `terse-py` as a dependency, but `terse-py` isn't on PyPI yet — so install both packages from the local checkout, terse-py first:

```bash
pip install -e ./terse-py
pip install -e ./terse-mcp
terse-mcp --help
```

That's the path that works today. The two paths below are aspirational — they depend on PyPI publication, which is a separate ticket.

**(After PyPI publish) Option A — `uvx` (zero install):**

```bash
uvx terse-mcp
```

**(After PyPI publish) Option B — `pipx` (CLI on your PATH):**

```bash
pipx install terse-mcp
pipx ensurepath        # so the new binary is reachable from a fresh shell
terse-mcp --help
```

There is **no `--terse-exe` flag** to set in any of these paths — `terse-mcp` resolves `terse-py` automatically (via the same Python interpreter it's running under, since `terse-py` is a declared dependency). If you have a non-standard install and want to override, `--terse-exe PATH` is still accepted.

## Layout — the `~/.terse/` home root

`terse-mcp` centralises operator-owned state in a single trusted
directory called the **home root**:

```
~/.terse/
├── config.toml     # your config (auto-generated commented template)
├── state.terse     # the "default" namespace's store
├── stores/         # conventional namespaced stores
│   ├── proj-a.terse
│   └── notes.terse
└── mcp.log         # operator-facing diagnostics
```

Same path on Windows, macOS, and Linux (`%USERPROFILE%\.terse\` on
Windows). Relocate the entire root with the `TERSE_HOME` env var if
you'd rather keep it elsewhere.

The principle is **centralise trust, not state.** The home root is
the one operator-owned place terse-mcp reads config from; the stores
it points to can live anywhere on disk (see [Namespace
mappings](#namespace-mappings) below). Repo-local, cwd-local, and
workspace-local `config.toml` files are **never read** — see [Why
repo-local config is never read](#why-repo-local-config-is-never-read).

You don't need to create the root — `terse-mcp` auto-creates the
folder, an empty `state.terse`, and a commented `config.toml` on
first start (or `terse-mcp init` / `terse-mcp register` if you'd
rather seed it before connecting).

**To find out where everything resolved to:**

```bash
terse-mcp where
```

Prints the home root, config file path, default store path, the
conventional stores dir, and every active `[namespaces]` mapping.
This is the operator-facing surface — paths appear here on purpose;
the AI never sees them.

**To create the root ahead of time:**

```bash
terse-mcp init                       # uses the default (~/.terse/)
terse-mcp init --namespace proj-a    # also materialize the proj-a store
```

`init` respects your `[namespaces]` mapping: if you've mapped `proj-a`
in `config.toml`, `init --namespace proj-a` creates the mapped target
(and parent dirs) instead of the conventional `stores/proj-a.terse`.

**To relocate the root for a single run** (precedence: flag > env > default):

```bash
terse-mcp --home /path/to/dir              # CLI flag
TERSE_HOME=/path/to/dir terse-mcp          # env var
```

## Namespace mappings

The wire-facing "namespace" concept and the on-disk store location
are decoupled. By default a namespace token resolves to the
conventional path under the home root — `default` →
`<root>/state.terse`, everything else → `<root>/stores/<token>.terse`.
But an operator can override that mapping in `config.toml`:

```toml
[namespaces]
default = "state.terse"                             # relative to the home root
repo-notes = "/home/me/code/project-a/.notes.terse"  # anywhere on disk
scratch = "/tmp/scratch.terse"
```

Absolute paths are used as-is; relative paths anchor at the home root
so short names still make sense. Tokens must pass the same regex the
wire enforces (`^[a-z0-9][a-z0-9_-]{0,63}$`); a bad token in
`config.toml` fails startup loudly instead of silently misrouting.

Think of the mapping table as **`~/.ssh/config` for TERSE stores** —
one trusted file in the home dir, mapping short names to paths
anywhere. The wire never learns the paths; it still only speaks the
name.

**A mapped namespace is always writable.** The mapping itself is the
operator's consent — declaring `repo-notes = "..."` opts that
namespace into auto-create on first write, regardless of the global
`allow_namespace_create` policy. Queries against a missing mapped
store still error; reads never allocate storage.

**Edit mappings with `terse-mcp map`:**

```bash
terse-mcp map                                       # list current mappings
terse-mcp map repo-notes /home/me/code/proj/.notes.terse   # add or replace
terse-mcp map --remove scratch                      # delete a mapping
```

Rewrites just the `[namespaces]` section atomically, with a
timestamped backup, preserving every comment outside that section.

### Why repo-local config is never read

The mapping table can point any readable file into a namespace. If
`config.toml` were auto-discovered from cwd or a repo checkout, a
cloned repository could ship a `config.toml` that says
`secrets = "/etc/passwd"` — and the next `?` query against that
namespace would exfiltrate the file through the queries channel.

`terse-mcp` therefore reads config only from **exactly one trusted
path**: `<home_root>/config.toml` (auto), or `--config PATH`
(explicit, operator-typed). A `config.toml` anywhere else is
ignored. The trust boundary sits at the operator-owned home root on
purpose.

## Connect Claude Desktop / Claude Code

Edit your MCP host's config file and add a `terse` entry under `mcpServers`. The entry is one line — no paths to figure out, no workspace to pin:

```json
{
  "mcpServers": {
    "terse": {
      "command": "terse-mcp"
    }
  }
}
```

Restart the host. The `terse_command` and `terse_info` tools should appear in the tools picker, and your data lives at `~/.terse/` (the home root).

Storage layout is edited in one place — `~/.terse/config.toml` (via `terse-mcp map` for the `[namespaces]` table) — not in each host's JSON. If you genuinely need a per-host home root override (rare — usually the shared `$TERSE_HOME` is what you want), pass `--home`:

```json
{
  "mcpServers": {
    "terse": {
      "command": "terse-mcp",
      "args": ["--home", "/path/to/alt-root"]
    }
  }
}
```

`terse-mcp register --host <name> --key terse` writes the JSON for you and materializes the home root at the same time.

## Smoke test without an MCP host

Confirm the server starts cleanly from a terminal:

```bash
terse-mcp
```

A clean start logs the resolved invocation to `<home_root>/mcp.log` and blocks waiting for JSON-RPC on stdio. Press `Ctrl+C` to exit.

For an end-to-end check including tool calls, run the bundled blind-install client:

```bash
python terse-mcp/tests/blind_install_client.py
```

It spawns `terse-mcp`, calls `terse_command` in both its
mutation-only (`declarations`) and read-only (`queries`) shapes, and
prints the structured responses.

## What the two tools do

| Tool            | Purpose                                                                                                        |
|-----------------|----------------------------------------------------------------------------------------------------------------|
| `terse_command` | One call, two channels — apply mutations (`declarations`), then optionally read post-mutation state (`queries`). |
| `terse_info`    | Introspection — store label / description, `allow_namespace_create` policy, inventory of known namespaces.     |

`terse_command` carries **two optional channels per call**:
`declarations` for mutations and `queries` for a post-mutation read
(one or more `?` expressions, one per line, `//` comments allowed).
Both channels are multiline strings and at least one must be supplied.
When `queries` is present it runs *after* the mutations, against the
same store, and its output is the returned content. `terse_command`
never returns results of its own — the `queries` channel is the only
read path in this call. Batch every mutation for a turn into one
payload and attach the follow-up read as `queries`: **one call does
everything — never split a write and its read-back into two calls.**

Channel-presence rules (evaluated at the MCP layer before any
subprocess spawn):

* A channel is ABSENT if omitted, `null`, empty, or whitespace-only.
* `queries` is also ABSENT if only `//` comment lines remain after
  filtering.
* Both channels absent → protocol error `"at least one channel
  required: pass declarations (mutations), queries (reads), or both."`

Example `terse_command` — declarations only (mutation):

```jsonc
{
  "declarations": "# Characters\n## Alice(level: 99; role: \"wizard\")\n## Bob(role: \"rogue\") [AFTER Alice]"
}
```

Example `terse_command` — queries only (pure read):

```jsonc
{
  "queries": "? Characters.Alice.level\n? Characters.* [WHERE Its.role == \"rogue\"]\n? Characters [DEPTH 1]"
}
```

Example `terse_command` with both channels — mutate then read the
post-mutation state in one call:

```jsonc
{
  "declarations": "## Alice(level: 100)\n## Cara(role: \"bard\")",
  "queries":      "? Characters.*"
}
```

The response's primary content block is the queries output (the
deduplicated union across every `?` in the payload; see below). If
`queries` is omitted the primary block is empty and only the
side-effect landed.

The `queries` channel accepts multiple `?` expressions, one per line
(`//` comments allowed). The result is always the **deduplicated
union** across every expression, hierarchically sorted with ancestors
preserved (TERSE spec §7.2). One call, many questions — batch reads
instead of alternating calls.

**In-document `?` inside a `declarations` payload is a mutation, not a
read.** The state-copy idiom (`# My state copy` followed by `?`, per
spec §7a/§7b) tells `apply` to duplicate the whole state under the
new container; the result lands on disk and no read is returned. Use
the `queries` *parameter* whenever you want values back.

## Namespaces (multi-store support)

`terse_command` accepts an optional `namespace` argument. It picks
*which* store the tool call runs against. Omitting the argument (or
passing `"default"`) targets the operator-configured state file —
this is the back-compat path; 0.1.x configurations behave
identically.

Any other lowercase token — matching `^[a-z0-9][a-z0-9_-]{0,63}$` —
targets an independent per-namespace store. An operator can point it
anywhere on disk via the `[namespaces]` table (see [Namespace
mappings](#namespace-mappings)); unmapped tokens fall back to the
conventional layout under the home root.

| Namespace          | Store file (unmapped default)            |
|--------------------|------------------------------------------|
| `default` (or omitted) | `<home_root>/state.terse`            |
| `proj-1`           | `<home_root>/stores/proj-1.terse`        |
| `agent_2`          | `<home_root>/stores/agent_2.terse`       |

**Creation is an operator decision by default.** Allocating a store
allocates real resources on the operator's host. That call belongs to
the operator, not the wire. In the default configuration, an MCP
session cannot materialize a new namespace by writing to it — the
call returns a hard protocol error naming the missing namespace and
directing the AI to ask the operator (or ask the operator to flip the
policy).

The operator has two ways to make a namespace usable:

```bash
# Create one specific store, idempotently.
terse-mcp init --namespace proj-a

# Or opt in to session-driven auto-create for THIS server, either via
# the CLI switch (per launch) or the TOML key (persisted).
terse-mcp --allow-namespace-create ...
# terse-mcp.toml:
#     allow_namespace_create = true
```

Under `allow_namespace_create = true`, a `terse_command` with a
`declarations` channel on a fresh namespace auto-creates the store —
the "let agents spin up their own state" mode. A queries-only
`terse_command` on a missing namespace errors in both modes; reading
a nonexistent store cannot produce anything useful, and auto-creating
on a *read* would only mask typos (a mistyped `proj_1` shouldn't
silently succeed against an empty store the caller didn't mean to
create). The error text tracks the active policy so the AI knows the
correct next step: ask the operator, or write to create it.

The `default` namespace is unaffected by the policy — it is the
operator-configured state file, materialized at boot as part of the
zero-config install story, and always writable.

**Validation rule.** The regex — lowercase alphanumerics plus `-`/`_`,
1-64 chars, must start alphanumeric — is enforced *before* path
resolution. Rejecting `../evil`, `Foo`, `a/b`, etc. therefore emits an
error message that mentions the offending token but never a resolved
filesystem path. The `default` token is reserved for the operator-
configured store. The uppercase restriction is deliberate: Windows
filenames are case-insensitive, so allowing `Foo` would make it alias
`foo` on Windows but not Linux — a portability trap the validator
closes.

**Cross-namespace operations are out of scope.** No wildcard over
namespaces, no cross-namespace references or queries, no move-between-
namespaces. One tool call, one namespace. Splitting state into stores
is a policy the caller opts into per-call; if you want the two stores
merged, do it in your own code with two calls.

**Introspection.** `terse_info` returns the store's identity as a
**TERSE document** (0.2.4 — the introspection tool answers in its own
language, so every response is also a conformance sample). Shape:

```
# Terse Info(label: "…"; allow_namespace_create: false)
"operator-supplied description, when set"
## Namespaces
default(size bytes: 552; modified: 2026-07-10T04:20:28)
proj-x(absent)
```

Unset `label` / `description` are **omitted entirely** — TERSE has
no null. The current `allow_namespace_create` policy is always
present so the AI can plan the correct next step when a namespace
is missing (ask the operator vs. just write). Present namespaces
carry `size bytes` + ISO 8601 UTC `modified`; a probed namespace
that does not yet exist carries the `absent` flag rather than a
null-shaped identifier soup. Pass `terse_info(namespace="x")` to
narrow the inventory to one entry. The response carries **no
filesystem path** — operators looking for paths run `terse-mcp where`
in a terminal instead.

**Future work (not built).** Per-namespace labels/descriptions,
namespace deletion via a tool, per-namespace size caps or quotas, and
introspective listing of stores that survive across restarts are all
in-scope for a later release. File an issue if any of these become
load-bearing for your workflow.

## How the channel model works

`terse-mcp` runs `terse-py --format=plain` as a subprocess and reads three OS-level streams:

| Channel       | What it carries                                                   |
|---------------|-------------------------------------------------------------------|
| `stdout`      | The result body (matched state, formatted state).                 |
| `stderr`      | Diagnostics — protocol errors at exit 1, host detail at exit 2.   |
| `exit code`   | `0` success, `1` protocol error, `2` system error.                |

The MCP response is built by branching on the exit code:

| terse-py rc   | MCP `isError` | Content block(s)                                                              |
|---------------|---------------|-------------------------------------------------------------------------------|
| `0` (success) | `false`       | `stdout` body. If `stderr` is non-empty (warnings), it's a second block.      |
| `1` (protocol)| `true`        | `stderr` (descriptive — the AI fixes its own input from the diagnostic).      |
| `2` (system)  | `true`        | A fixed `TERSE_SYS_001` opaque message — never the real stderr.               |

`_meta.terse` mirrors the channels (`output`, `errors`, `system`, `returncode`) for tools that want machine access alongside the human-readable content blocks.

**Two-channel `terse_command` — how the phases map.** A single
`terse_command` call runs *up to two* `terse-py` subprocesses in
order, one per present channel:

1. **Declarations phase** (only when the `declarations` channel is
   present). `terse-py apply -i <store> --lock-timeout N -` with the
   `declarations` payload on stdin — the mutations land on disk (or
   partially land, at rc=1 lenient mode).
2. **Queries phase** (only when the `queries` channel is present AND
   the declarations phase did not hit a system error). `terse-py
   query <store> --queries-file -` with the `queries` payload on
   stdin — the result is the call's primary content block
   (deduplicated union across every `?`, spec §7.2).

The two subprocesses run against the same store file; on a local
single-user setup the atomic rename that finalizes `apply` gives the
follow-up query a consistent read. The tiny between-process race is
acceptable for this server's design center.

| Declarations phase | Queries phase behavior                                                                          |
|--------------------|-------------------------------------------------------------------------------------------------|
| rc=0 (success)     | Runs. Response carries queries output as the primary block; warnings from either phase attach.  |
| rc=1 (protocol)    | **Runs anyway.** Partial mutations landed; the queries phase reports what actually made it to disk. Response carries the declarations diagnostics AND the queries output; `isError=true`. |
| rc=2 / timeout     | **Skipped.** Primary content is the opaque `TERSE_SYS_001` message; nothing else runs.          |
| (absent)           | Not run. Queries phase runs standalone (pure read); a missing non-default namespace errors — reads never auto-create. |

`_meta.terse` on a `terse_command` response extends the flat pre-0.3.0
shape (`output`, `errors`, `system`, `returncode` — mirroring the phase
that produced the primary content block) with two nested per-phase
blocks: `_meta.terse.declarations` (present when the declarations
phase ran, `null` otherwise) and `_meta.terse.queries` (present when
the queries phase ran, `null` otherwise). Callers that read the flat
fields keep working; callers that want the pre-mutation vs.
post-mutation split read the nested blocks.

**Why channels and not the tagged envelope:** state content can legitimately contain literal `<OUTPUT>` / `</ERRORS>` text — it's just bytes. If `terse-mcp` were tag-parsing on the MCP path, that text could inject structural confusion into the AI-facing surface. Reading three discrete OS streams sidesteps that vector entirely. **AI hosts never see tagged-envelope text on the MCP path.** The CLI's `--format=tagged` is a multiplex convenience for human users only.

**Why opaque system errors:** when `terse-py` exits 2, its plain-mode stderr legitimately leaks host detail (paths, errnos) for the human operator's CLI use. `terse-mcp` does NOT forward that; it substitutes a fixed `TERSE_SYS_001` message and routes the real stderr to `<home_root>/mcp.log`. The AI's response policy is to notify the user, not to debug.

## Multi-writer behavior

`terse-mcp` is designed around one operator and one AI, but there is a common intermediate case: a single operator running several AI agents that share one state file through one `terse-mcp` instance. Every `terse_command` shells out to `terse-py apply -i`, which serializes writers on a sidecar kernel lock (`<state>.terse.lock`) — writers queue, they do not corrupt each other's bytes.

Two operator-tunable timeouts govern how patiently `terse-mcp` waits:

| Key                      | Default | What it bounds                                                     |
|--------------------------|---------|--------------------------------------------------------------------|
| `lock_timeout_seconds`   | `5.0`   | Seconds `terse-py apply -i` waits for the sidecar write lock.      |
| `timeout_seconds`        | `15`    | Seconds `terse-mcp` waits for the whole `terse-py` subprocess.     |

**Headroom rule (enforced at server boot).** `timeout_seconds` must be strictly greater than `lock_timeout_seconds`. The subprocess timeout has to leave room for parse + write *after* the writer acquires the lock — otherwise a writer that acquires the lock at the last moment can still be killed mid-commit. If the invariant is violated `terse-mcp` refuses to start and prints both offending values.

**The sidecar `<state>.terse.lock` file is not a resource leak.** The kernel lock is held on the file descriptor, not on the pathname; the kernel releases the lock as soon as the holding process exits, so a `.lock` file left behind after a crash is harmless. `terse-mcp` (and `terse-py`) intentionally never delete it.

**Windows-specific:** on win32, a concurrent reader having the state file open at the exact moment of the atomic rename can produce a transient `PermissionError`. `terse-py` retries the rename briefly and transparently; you should not see this surface as an error under normal load.

Neither timeout is exposed on the MCP wire. They are operator config only — passed via `--timeout` / `--lock-timeout` at server launch, or set in `terse-mcp.toml`. No `terse_command` / `terse_info` argument can influence them.

## Cloud-synced home roots

`terse-mcp` works fine when the home root (or a mapped store) lives inside a cloud-synced folder (Dropbox, OneDrive, iCloud Drive). Point `TERSE_HOME` at the synced path, or map individual namespaces at synced targets via `terse-mcp map`. The single-user single-machine design center remains: if you have an AI session live on machine A while the sync agent on machine B writes to the same `state.terse`, you'll see classic read–modify–write races, and possibly a sync conflict on `state.terse.lock` during `apply -i`. Run one operator at a time per state file.

## Operator + AI workflow

The architectural point: **the file is the source of truth, and the operator uses the same `terse-py` CLI that the AI uses.** While an AI session is live, you can run queries and mutations from your terminal against the same state file:

```bash
# AI is mutating ~/.terse/state.terse via Claude Desktop.
# In a separate terminal, peek at what it has done:
terse-py query ~/.terse/state.terse "?Characters.*"

# Or assert something the AI will see on its next query:
echo "## Narrator(omniscient: true)" | terse-py apply -i ~/.terse/state.terse -
```

There is no operator-vs-AI tool gap. Anything the AI can do, you can do, against the same bytes on disk.

## Troubleshooting

**State file permission error.** `terse-mcp` couldn't open or write the state file. Common causes: a parent directory you don't own, a file you've made read-only, or antivirus quarantine. Confirm you can write it manually: `echo test > <home_root>/state.terse`. Detail is in `<home_root>/mcp.log`.

**Sync conflicts on the lockfile.** `state.terse.lock` is the sidecar lock used during `apply -i`. If your sync agent versions it (e.g. `state.terse.lock (Conflicted copy)`), you'll see lock acquisition flap. Pause sync briefly while you work, or move the home root outside the synced folder.

**Operator log location.** `<home_root>/mcp.log` — tells you the resolved `terse-py` invocation, any subprocess errors, and the real stderr behind any `TERSE_SYS_001` the AI surfaced. The first line of the log on each run is the boot record (invocation, home root, state file, timeout).

**Tool calls time out.** Default 15 seconds per call; `--timeout 30` to extend. If you legitimately need longer than 30s, you're outside this server's design center — see [Limitations](#limitations).

**Operator edit doesn't seem to be visible to the AI.** It is — there is no cache. Have the AI re-run a `terse_command` with the `queries` channel. If it queried earlier in the same conversation, the AI may be answering from its own message history rather than re-reading state.

## Limitations

This is a deliberately small v1. Known limits:

- **Single AI host per `terse-mcp` instance.** No multi-client concurrency. Two AIs sharing state need two servers against two state files, or the commercial product.
- **Operator and AI editing simultaneously can lose updates.** This is *not* corruption — file locking prevents that — but classic read–modify–write races: if both sides write between each other's read and commit, the later write silently overwrites the earlier one. Worse than git (which surfaces conflicts; this does not). Acceptable for v1 single-user workflows; the commercial product handles concurrency at the database layer.
- **No automatic checkpointing.** If you want history, snapshot the state file yourself:

  ```bash
  cp <home_root>/state.terse "<home_root>/checkpoints/state_$(date +%Y%m%dT%H%M%S).terse"
  ```

- **Subprocess startup latency, ~100–300ms per tool call.** Fine for AI-driven traffic patterns (low QPS, conversational pacing). Not suitable for >10K ops/sec — that's not what this is for.

If any of these constraints bite you, that's the signal to look at the commercial product rather than to file an issue here.

## Configuration file

The trusted config path is `<home_root>/config.toml` — auto-discovered
at boot, auto-generated (commented, all keys shown) on first `init` /
`register`. Edit it in place:

```toml
# ~/.terse/config.toml
[terse_mcp]
label = "personal notes"
description = "Long-lived planning notes for my day-to-day."
timeout_seconds = 15
lock_timeout_seconds = 5.0    # must be strictly less than timeout_seconds

[namespaces]
project-a = "stores/project-a.terse"
repo-notes = "/home/me/code/project-a/.notes.terse"
```

CLI flags override TOML values. Point at a different config with
`--config PATH` when you need to test one — but note that a
`config.toml` in cwd or anywhere else is NEVER auto-discovered (see
[Why repo-local config is never read](#why-repo-local-config-is-never-read)).
See [`terse-mcp.toml.example`](./terse-mcp.toml.example) for the full
key set with commentary.

## Links

- TERSE protocol specification: [spec repo TBD]
- `terse-py` (the engine `terse-mcp` shells out to): [terse-py repo TBD]
- Enterprise product (multi-tenant, MVCC, DB-backed): [link TBD]
- Model Context Protocol: https://modelcontextprotocol.io/

## License

Apache-2.0 (see [LICENSE](LICENSE)). Copyright (c) 2026 Lou R. Houlemarde and Tourbillon AI, Inc.
