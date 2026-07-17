"""Minimal MCP stdio client used to verify a blind install of terse-mcp.

Spawns ``terse-mcp`` (resolved from PATH), speaks JSON-RPC over stdio,
calls ``terse_command`` (both a mutation-only shape and a read-only
shape via the ``queries`` channel) against a fresh state file, and
prints the responses. Intended for the install-check scenario:
"could a future Cowork session, given only the README, get this
working?"

Usage:
    python blind_install_client.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

TERSE_MCP_EXE = shutil.which("terse-mcp")
if not TERSE_MCP_EXE:
    sys.stderr.write(
        "blind_install_client: terse-mcp not on PATH. "
        "Install with `pipx install terse-mcp` (after PyPI publish) "
        "or `pip install -e ./terse-mcp` from the repo root.\n"
    )
    sys.exit(2)

HOME_ROOT = Path(__file__).resolve().parent / "blind_install_home"
STATE_FILE = HOME_ROOT / "state.terse"

# Start clean each run so the install check is reproducible.
HOME_ROOT.mkdir(parents=True, exist_ok=True)
STATE_FILE.write_text("", encoding="utf-8")


def _drain_stderr(proc: subprocess.Popen) -> None:
    for line in proc.stderr:  # type: ignore[union-attr]
        sys.stderr.write(f"[mcp-stderr] {line}")


proc = subprocess.Popen(
    [TERSE_MCP_EXE, "--home", str(HOME_ROOT)],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    encoding="utf-8",
    bufsize=1,
)

threading.Thread(target=_drain_stderr, args=(proc,), daemon=True).start()


def send(msg: dict) -> None:
    line = json.dumps(msg) + "\n"
    assert proc.stdin is not None
    proc.stdin.write(line)
    proc.stdin.flush()


def recv() -> dict:
    assert proc.stdout is not None
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("server closed stdout")
    return json.loads(line)


next_id = 0


def rpc(method: str, params: dict | None = None) -> dict:
    global next_id
    next_id += 1
    send({"jsonrpc": "2.0", "id": next_id, "method": method, "params": params or {}})
    while True:
        msg = recv()
        if msg.get("id") == next_id:
            return msg


def notify(method: str, params: dict | None = None) -> None:
    send({"jsonrpc": "2.0", "method": method, "params": params or {}})


# 1. initialize
init = rpc(
    "initialize",
    {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "blind-install-client", "version": "0.1"},
    },
)
print("=== initialize ===")
print(json.dumps(init, indent=2))

notify("notifications/initialized")

# 2. list tools (sanity)
tools = rpc("tools/list")
print("\n=== tools/list ===")
print(json.dumps(tools, indent=2))

# 3. terse_command — declarations-only (mutation) shape
decl_input = "# Hello World(yes)"
cmd_resp = rpc(
    "tools/call",
    {"name": "terse_command", "arguments": {"declarations": decl_input}},
)
print("\n=== terse_command (declarations) input ===")
print(repr(decl_input))
print("=== terse_command response ===")
print(json.dumps(cmd_resp, indent=2))

# 4. terse_command — queries-only (pure read) shape
q_input = "?"
q_resp = rpc(
    "tools/call",
    {"name": "terse_command", "arguments": {"queries": q_input}},
)
print("\n=== terse_command (queries) input ===")
print(repr(q_input))
print("=== terse_command response ===")
print(json.dumps(q_resp, indent=2))

# 5. cleanup
proc.stdin.close()  # type: ignore[union-attr]
try:
    proc.wait(timeout=3)
except subprocess.TimeoutExpired:
    proc.terminate()

print("\n=== state file on disk ===")
if STATE_FILE.exists():
    print(STATE_FILE.read_text(encoding="utf-8"))
else:
    print("(no state file written)")
