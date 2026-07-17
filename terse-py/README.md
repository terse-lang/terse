# terse-py

Python implementation of the [TERSE](https://github.com/terse-lang/spec) state language — parser, AST, state tree, library API, and CLI.

Single-process, file-backed, zero runtime dependencies. Designed for local AI workflows where one operator and one AI agent share a state file on disk. For multi-tenant or high-contention workloads, use the commercial backend.

> Most users want the **MCP server** rather than this library directly. If you're wiring TERSE into Claude Desktop / Claude Code / any MCP host, jump to [terse-mcp](https://github.com/terse-lang/terse-mcp) — `terse-py` is its engine, but you don't have to touch it directly.

## Install — pick one

**Option A — `uv` / `uvx` (recommended, zero-setup):**

```bash
uvx terse-py --version          # one-shot run, no install
```

**Option B — `pipx` (CLI on your PATH):**

```bash
pipx install terse-py
terse-py --version
```

**Option C — venv + pip (for development):**

```bash
git clone https://github.com/terse-lang/terse-py
cd terse-py
python -m venv .venv
.venv\Scripts\Activate.ps1     # Windows PowerShell
# source .venv/bin/activate    # macOS / Linux
pip install -e ".[dev]"
```

If PowerShell blocks `Activate.ps1`, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` once, or use `cmd` and `.venv\Scripts\activate.bat`.

Requires Python 3.12+.

There are also one-shot setup scripts in this repo for the dev path:

```bash
.\setup.ps1     # Windows PowerShell
./setup.sh      # macOS / Linux
```

Each creates `.venv`, installs the package in editable mode, and runs the smoke test below.

## 30-second smoke test

After installing by any path above:

**Windows (PowerShell):**

```powershell
"# World`nHello(nice to meet you)" | Set-Content hello.terse -NoNewline
terse-py query hello.terse "?World"
```

**macOS / Linux:**

```bash
printf '# World\nHello(nice to meet you)\n' > hello.terse
terse-py query hello.terse '?World'
```

Expected output:

```
# World
Hello(nice to meet you)
```

If you see that, you're done. If not, see [Troubleshooting](#troubleshooting).

## Where is my data?

For the **CLI**, your data lives wherever you point it: the `state_file` argument you pass to `terse-py query`, `terse-py apply`, etc. There is no implicit default — `terse-py` does not own a workspace, you do. Pass an absolute path if you want to be sure where it landed.

For the **MCP server** ([terse-mcp](https://github.com/terse-lang/terse-mcp)) the convention is different: it ships with a per-OS default workspace folder under your home directory so AI hosts have somewhere to put `state.terse` without configuration. If you're driving terse-py through Claude Desktop / Claude Code / another MCP host, see the terse-mcp README for that convention.

## CLI

```
terse-py validate <file>              Parse and report diagnostics.
terse-py parse <file>                 Parse and emit canonical TERSE.
terse-py fmt <file>                   Re-serialize in canonical form.
terse-py query <state> <expr>         Run a query (e.g. '?World' or 'Characters.*').
terse-py apply <state> <change> -i    Apply a change file in-place.
```

Add `--format=tagged` for the three-envelope output (`<SYSTEM MESSAGES>` / `<OUTPUT>` / `<ERRORS>`) used as a CLI-multiplex convenience for human users. See [Tagged-envelope output](#tagged-envelope-output).

## Library API

```python
import terse_py as terse

tree = terse.parse("""
# Characters
## Kell(level: 5; class: "fighter")
health(hp: 25; max hp: 80; wounded)
current location @Places.Resort
""")
```

### Navigation — dot

Dot reaches handle-bearing things: child containers, child objects, and variables (the typed `name: value` attribute kind). Returns the Python value for variables, the node itself for children.

```python
kell = tree.Characters.Kell        # → Container
kell.level                         # → 5            (variable)
kell.health.hp                     # → 25
kell.health.max_hp                 # → 80           (handle of "max hp")
```

Markers (bare tokens like `wounded`) and raw strings have no handle and are NOT reachable via dot — use bracket / `in` instead. This is deliberate: a marker named `wounded` and a real variable `wounded: true` would otherwise be indistinguishable.

### Attributes — bracket and `in`

Brackets are **attribute-only** and return an `Attribute` wrapper for any kind. `in` does the same lookup and returns a bool. Children are *not* matched — use dot for children, brackets for attributes.

```python
kell.health["hp"].value            # → 25            (variable's value)
kell.health["hp"].is_variable      # → True
kell.health["wounded"].is_marker   # → True          (no .value — marker)
"wounded" in kell.health           # → True          (presence check)
"hp" in kell.health                # → True
"Kell" in tree.Characters          # → False         (Kell is a child, not an attribute)
```

`.kind` on any Attribute returns `"variable" | "marker" | "raw"`. Type predicates `.is_string / .is_int / .is_float / .is_bool / .is_date` work over `.value` (markers have value=None so all type predicates are False on them).

### Mutation — three explicit kinds

```python
# Variables — typed values, name + value
kell.health.hp = 30                          # dot upsert
kell.health["shield"] = 10                   # bracket upsert (variable)
kell.health.attrs.add_var("max hp", 100)     # explicit form

# Markers — presence-only, name is a literal string
kell.health.attrs.add("healing")             # add a marker
kell.health.attrs.add("42")                  # marker named "42" — bare numeric tokens
                                             # parse as markers, no type inference
del kell.health["wounded"]                   # remove (any kind by lookup)

# Raw strings — string-only by design (the only kind a quoted source
# literal parses to). Use add_var for typed values; use add for a marker
# even when the name looks like a number or date.
kell.health.attrs.add_string("note from healer")
```

`node.attrs` exposes a uniform view: `add` / `add_marker` / `add_var` / `add_string` / `remove(key)` / `clear()` / `__iter__` / `__len__` / `__contains__`. Kind changes raise `ValueError` — turning a marker into a variable (or vice versa) requires explicit removal first.

### Walking the tree

```python
for node in tree.walk():           # depth-first; yields self before descendants
    if node.is_container:
        ...
    elif node.is_object:
        ...

for node in kell.walk():           # walk a subtree
    ...
```

`is_container` / `is_object` discriminator predicates let you branch without `isinstance()`.

### Container text

A container's text content (the `"..."` block in source) is `container.text` — read, set, or `del` to clear:

```python
doc = tree.Document
doc.text                           # → str | None
doc.text = "summary"
del doc.text                       # resets to None
doc.TEXT                           # alias for spec consistency: spec uses
                                   # `Container.TEXT` as the path-resolution
                                   # token for a container's text content
```

### Round-trip and files

```python
output = terse.dumps(tree)         # serialize to canonical TERSE
tree = terse.load("state.terse")
terse.dump(tree, "output.terse")
results = terse.query(tree, "Characters.*")
```

Serialization emits children in **state (insertion) order** — TERSE 2.5 treats sibling order as significant state. `dumps` / `dump` never sort. When an object follows a container sibling in state order, the serializer re-emits the parent's bare header line before the object so re-parse binds it under the correct parent (the "interleave re-open rule"; see `spec/TERSE_Specification.md` §Ordering).

**Language level implemented: TERSE v2.6.** In addition to v2.5 (directive tail, placement, ordering), this build ships the v2.6 deltas:

- `CONTAINS "text"` read-only tail directive — grep-shaped raw-text substring filter.
- `HAS name` operator in WHERE — attribute-name existence check.
- Unquoted string values normative (`class: fighter` ≡ `class: "fighter"`).
- ISO 8601 date/datetime literals (`YYYY-MM-DD`, `YYYY-MM-DDTHH:MM[:SS]`) alongside `MM/DD/YYYY`.
- Mixed prefixed/unprefixed attributes emit `TERSE042` (non-fatal) instead of silently reinterpreting as REPLACEMENT.
- Dangling references emit `TERSE043` (warning) and contribute no state.
- WHERE edge semantics: missing / type-mismatch silently false, including `==`.

See `SPEC_2_6_DELTA.md` at the repo root and `spec/TERSE_Specification.md` §"What Changed in v2.6" for the full rationale.

## Architecture

| Module        | Responsibility                                               |
|---------------|--------------------------------------------------------------|
| `tokens.py`   | Token type enum and `Token` dataclass                        |
| `lexer.py`    | State-machine lexer (line-oriented, not regex)               |
| `ast_nodes.py`| Typed AST nodes matching the [spec](https://github.com/terse-lang/spec/blob/main/syntax/03-ast-nodes.md) |
| `parser.py`   | Classified lines → AST                                       |
| `semantic.py` | Name normalization, type coercion, reference resolution      |
| `state.py`    | Runtime model: `StateTree`, `Container`, `Object`, `Attribute` |
| `api.py`      | High-level API: `parse()`, `load()`, `query()`, `dumps()`    |
| `cli.py`      | Command-line entry point                                     |
| `errors.py`   | Exception types and diagnostics                              |

## Tagged-envelope output

`--format=tagged` is a **CLI-multiplex convenience for human users** — it packs three streams (system messages, output, diagnostics) into a single stdout payload so you can capture or pipe them as one blob. It is **not** the AI contract.

AI hosts do not consume tagged envelopes directly. They go through [terse-mcp](https://github.com/terse-lang/terse-mcp), which speaks the MCP protocol over structured channels (stdout / stderr / exit code) and packs them into MCP response fields. That separation is deliberate: tag parsing on untrusted state content is an injection vector, and the MCP path avoids it entirely.

When you do use `--format=tagged` from a terminal, the CLI emits three envelopes on stdout, in fixed order, always present even when empty:

```
<SYSTEM MESSAGES>...</SYSTEM MESSAGES>
<OUTPUT>...</OUTPUT>
<ERRORS>...</ERRORS>
```

| Envelope            | Carries                                                              | Audience           |
|---------------------|----------------------------------------------------------------------|--------------------|
| `<SYSTEM MESSAGES>` | Host-level errors (I/O, lock timeout). Opaque: `TERSE_SYS_001` only. | The user           |
| `<OUTPUT>`          | The result body in canonical TERSE.                                  | The human / caller |
| `<ERRORS>`          | Protocol diagnostics (syntax, semantic, validation). Descriptive.    | The human / caller |

Under `--format=tagged`, **stderr is silent**. Under `--format=plain` (default), stdout has results and stderr has diagnostics, Unix-style.

## Logging

Every CLI invocation writes a host-side log for the operator. It is intentionally never surfaced through any output envelope.

| Platform | Default path                              |
|----------|-------------------------------------------|
| POSIX    | `~/.terse/terse-py.log`                   |
| Windows  | `%APPDATA%\terse-py\terse-py.log`         |

Override with `--log-file=PATH` or `TERSE_LOG_FILE`.

## Concurrency

`apply -i` takes an exclusive lock on a sidecar `<state>.lock` file for the read–modify–write transaction. Default timeout 2s; `--lock-timeout=N` to override (`0` = fail-fast). Past the timeout the operation surfaces a `TERSE_SYS_001` rather than blocking forever.

`query` does not lock — atomic-rename writes give torn-read safety.

**Lock model.** The lock is the sidecar file (`<state>.lock`), not the data file itself. Its purpose is to serialize the read → parse → write cycle of `apply -i` so two concurrent writers can't lose each other's updates. On POSIX the kernel lock is `fcntl.flock`; on Windows it is `msvcrt.locking`. In both cases the kernel releases the lock as soon as the holding process exits, so a stale `.lock` file left on disk after a crash is harmless — the *file* is not the lock, the *kernel lock on the fd* is. `terse-py` intentionally never deletes the lock file.

**Multi-writer bursts.** On Windows, if a reader (yours or someone else's tool) has the state file open at the exact moment `apply -i` performs its atomic rename, CPython's default open flags produce a `PermissionError`. That window is microseconds wide, so `terse-py` retries the rename briefly (short exponential backoff, up to a handful of attempts) before surfacing the error. POSIX rename is inode-based and does not need this — behavior there is unchanged.

For high-fanout use (e.g. multiple AI agents sharing one state file via `terse-mcp`), raise `--lock-timeout` so queued writers wait patiently rather than failing fast. The CLI default stays 2.0s because human CLI use wants a fast fail; the MCP server exposes its own operator-tunable ceiling with more headroom.

## Troubleshooting

**`terse-py: command not found` after install.** Run `pipx ensurepath` (pipx) or `uv tool update-shell` (uv), then open a fresh shell.

**PowerShell blocks `Activate.ps1`.** `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` once per session, or use `cmd` with `activate.bat`.

**Tests hang from `python -c "..."`.** Known quirk on Windows. Use the `pytest` CLI directly.

## Development

```bash
git clone https://github.com/terse-lang/terse-py
cd terse-py
python -m venv .venv && source .venv/bin/activate    # or Activate.ps1 on Windows
pip install -e ".[dev]"
pytest
```

## Related

- **[spec](https://github.com/terse-lang/spec)** — the normative language definition.
- **[terse-mcp](https://github.com/terse-lang/terse-mcp)** — MCP server built on `terse-py`. The path most users want.

## License

Apache-2.0 — see [LICENSE](LICENSE). Copyright (c) 2026 Lou R. Houlemarde and Tourbillon AI, Inc.
