# TERSE Browser

Chatlog-style operator UI for a TERSE state store. You drive the **same
surface** as the AI through MCP:

| Surface | What |
|---------|------|
| **terse_command** | One call: `declarations` + `queries` + `namespace` |
| **terse_info** | TERSE document — label, policy, namespace inventory |

**Declarations and queries sit side by side at the bottom.** One **Send**
issues one `terse_command`. When both are filled, declarations run first
and queries run **after** against the same namespace.

**Addressing is by namespace**, not filesystem path. The browser resolves
tokens the same way as `terse-mcp` (`~/.terse/` home root + optional
`[namespaces]` map). Paths appear only in operator health / Check hover —
never in the `terse_info` body.

## Principles

- **Namespace at the top** — default is `default` (→ `<home>/state.terse`).
- **Info is TERSE** — not JSON; no paths; no `tool_call_count`.
- **One call does everything** — write + read-back in a single Send.
- **nowrap** — TERSE text never soft-wraps; scroll horizontally.
- **Create namespaces out of band** — `terse-mcp init --namespace <ns>`
  (or enable `allow_namespace_create` for the MCP/home config).

## Requirements

- Python 3.12+
- `terse-py` and `terse-mcp` (config / home-root resolution)

## Run

```powershell
cd terse-browser
pip install -e ".[dev]"
terse-browser
# or: python -m terse_browser.main
```

Optional: `TERSE_HOME` to relocate the home root (same as MCP).

Open **http://127.0.0.1:8765**

| URL | What |
|-----|------|
| `/` | Chatlog — namespace + side-by-side channels |
| `/converter` | Cut/paste TERSE ↔ JSON (from `terse-extra/js`) |

## API

```
POST /api/command
{
  "namespace": "default",
  "declarations": "# optional mutations\n",
  "queries": "? optional reads\n"
}

POST /api/info
{ "namespace": "default" }   // omit or null for full inventory

POST /api/namespace/check
{ "namespace": "default" }   // operator status (includes path)

GET  /api/health             // operator where + converter
```

## Tests

```powershell
pytest -q
```

## Layout

```
terse_browser/
  namespaces.py  # home root + namespace resolve (via terse-mcp config)
  channels.py    # plain-mode shell-out (MCP-shaped)
  main.py        # FastAPI
  static/        # liquid-glass chatlog UI
```
