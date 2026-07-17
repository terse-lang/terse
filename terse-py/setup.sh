#!/usr/bin/env bash
# setup.sh — one-shot dev setup for terse-py on macOS / Linux.
# Creates .venv, installs the package in editable mode, runs a smoke test.

set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

# 1. Verify Python.
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "Could not find '$PYTHON'. Install Python 3.12+ and re-run." >&2
    echo "Override the interpreter with: PYTHON=python3.12 ./setup.sh" >&2
    exit 1
fi
echo "Found: $($PYTHON --version)"

# 2. Create venv if missing.
if [[ ! -x ".venv/bin/python" ]]; then
    echo "Creating .venv ..."
    "$PYTHON" -m venv .venv
else
    echo ".venv already exists, reusing."
fi

# 3. Install in editable mode with dev extras.
echo "Installing terse-py[dev] in editable mode ..."
./.venv/bin/python -m pip install --upgrade pip --quiet
./.venv/bin/python -m pip install -e ".[dev]" --quiet

# 4. Smoke test: write a state file, query it.
echo ""
echo "Running smoke test ..."
SMOKE_FILE="$(mktemp -t terse-smoke.XXXXXX.terse)"
trap 'rm -f "$SMOKE_FILE"' EXIT
printf '# World\nHello(nice to meet you)\n' > "$SMOKE_FILE"
EXPECTED=$'# World\nHello(nice to meet you)'
ACTUAL="$(./.venv/bin/terse-py query "$SMOKE_FILE" '?World' 2>/dev/null)"

if [[ "$(echo "$ACTUAL" | tr -d '[:space:]')" == "$(echo "$EXPECTED" | tr -d '[:space:]')" ]]; then
    echo ""
    echo "Setup complete."
    echo "Activate the venv with:  source .venv/bin/activate"
    echo "Run tests with:          pytest"
else
    echo "Smoke test failed." >&2
    echo "Expected: $EXPECTED" >&2
    echo "Got:      $ACTUAL"   >&2
    exit 1
fi
