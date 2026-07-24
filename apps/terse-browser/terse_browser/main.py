"""HTTP front for TERSE Browser.

Mirrors the MCP surface: namespace-scoped ``terse_command`` and
``terse_info`` (TERSE body). Paths stay server-side / operator health only.

Also serves the sibling cut/paste TERSE ↔ JSON converter from
``terse-extra/js`` (same port, loosely coupled) when that folder is found.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .channels import (
    ChannelError,
    resolve_terse_invocation,
    terse_command,
    terse_info,
)
from .namespaces import (
    NamespaceError,
    load_browser_config,
    operator_where,
    resolve_namespace,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def resolve_js_util_dir() -> Path | None:
    """Locate ``terse-extra/js`` (converter + terse_to_from_js).

    Order:
      1. ``TERSE_JS_DIR`` env
      2. Repo-relative and cwd-relative candidates
      3. Walk up from CWD looking for ``terse-extra/js``
    """
    env = os.environ.get("TERSE_JS_DIR")
    if env:
        p = Path(env).expanduser().resolve()
        if (p / "terse_to_from_js.js").is_file():
            return p

    candidates = [
        Path(__file__).resolve().parents[2] / "terse-extra" / "js",
        Path.cwd() / "terse-extra" / "js",
        Path.cwd().parent / "terse-extra" / "js",
    ]
    for p in candidates:
        try:
            rp = p.resolve()
        except OSError:
            continue
        if (rp / "terse_to_from_js.js").is_file():
            return rp

    cur = Path.cwd().resolve()
    for _ in range(6):
        hit = cur / "terse-extra" / "js"
        if (hit / "terse_to_from_js.js").is_file():
            return hit
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


JS_UTIL_DIR = resolve_js_util_dir()

app = FastAPI(title="TERSE Browser", version="0.3.0")

# Home-root config shared with MCP (paths never appear on command/info bodies).
_cfg = load_browser_config(
    home=os.environ.get("TERSE_HOME"),
)
_invocation = list(_cfg.terse_invocation) or resolve_terse_invocation()


class NamespaceBody(BaseModel):
    """Optional namespace token (default namespace when omitted)."""

    namespace: str = Field(
        default="default",
        description="Namespace token (not a filesystem path)",
    )


class CommandBody(NamespaceBody):
    """Mirrors MCP ``terse_command(declarations, queries, namespace)``."""

    declarations: str | None = Field(
        default=None,
        description="Mutations (apply); optional",
    )
    queries: str | None = Field(
        default=None,
        description="Post-mutation ? reads; optional",
    )


class InfoBody(BaseModel):
    """Mirrors MCP ``terse_info(namespace?)`` — omit for full inventory."""

    namespace: str | None = Field(
        default=None,
        description="If set, only this namespace entry; else full inventory",
    )


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/converter")
@app.get("/converter/")
def converter_page() -> RedirectResponse:
    """Cut/paste TERSE ↔ JSON UI (from terse-extra/js), same port as browser."""
    if JS_UTIL_DIR is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "Converter not found. Set TERSE_JS_DIR to the terse-extra/js "
                "folder (must contain terse_to_from_js.js)."
            ),
        )
    return RedirectResponse(url="/converter-assets/converter.html", status_code=307)


@app.get("/api/health")
def health() -> dict:
    """Operator health — may include paths (not the AI info surface)."""
    return {
        "ok": True,
        "terse_invocation": _invocation,
        "where": operator_where(_cfg),
        "converter": {
            "available": JS_UTIL_DIR is not None,
            "js_dir": str(JS_UTIL_DIR) if JS_UTIL_DIR else None,
            "url": "/converter" if JS_UTIL_DIR else None,
            "page": (
                "/converter-assets/converter.html" if JS_UTIL_DIR else None
            ),
        },
    }


@app.post("/api/namespace/check")
def namespace_check(body: NamespaceBody) -> dict:
    """Validate namespace + report existence (operator status bar)."""
    try:
        resolved = resolve_namespace(_cfg, body.namespace)
    except NamespaceError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "ok": True,
        "namespace": resolved.name,
        "exists": resolved.exists,
        "mapped": resolved.mapped,
        # Operator-only: path for the status strip; not part of terse_info.
        "path": str(resolved.path),
        "size_bytes": (
            resolved.path.stat().st_size if resolved.exists else None
        ),
    }


@app.post("/api/command")
def api_command(body: CommandBody) -> dict:
    """One call, two channels — same contract as MCP ``terse_command``."""
    try:
        result = terse_command(
            _cfg,
            declarations=body.declarations,
            queries=body.queries,
            namespace=body.namespace,
            invocation=_invocation,
        )
    except NamespaceError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ChannelError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return result.to_dict()


@app.post("/api/info")
def api_info(body: InfoBody | None = None) -> dict:
    """TERSE ``terse_info`` body — no paths, no JSON document."""
    ns = body.namespace if body is not None else None
    try:
        result = terse_info(_cfg, namespace=ns)
    except NamespaceError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return result.to_dict()


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

if JS_UTIL_DIR is not None:
    app.mount(
        "/converter-assets",
        StaticFiles(directory=JS_UTIL_DIR),
        name="converter_assets",
    )


def run() -> None:
    """Console entry: ``terse-browser``."""
    import uvicorn

    uvicorn.run(
        "terse_browser.main:app",
        host="127.0.0.1",
        port=8765,
        reload=False,
    )


if __name__ == "__main__":
    run()
