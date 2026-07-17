"""Copy the canonical TERSE language guide into terse-mcp's package_data.

The MCP server exposes ``terse://spec/full`` as a resource that the AI
can pull on demand. The resource handler reads
``terse_mcp/spec/TERSE.md`` via ``importlib.resources``, so the file
MUST live inside the installed package — bundling is gated by the
``[tool.setuptools.package-data]`` declaration in pyproject.toml.

This script copies the canonical guide from the mono-repo's
``terse-spec/`` tree into the package's ``spec/`` subdir. Run it before each release of
terse-mcp so the bundled copy matches source.

Usage:
    python tools/sync-spec.py

The script resolves paths relative to its own location, so it works
regardless of the cwd. If the canonical guide can't be found (e.g. the
sibling repo isn't checked out), the script exits 1 with a hint.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

# Filename is the operator/agent language guide (not the legacy layered
# narrative TERSE_Specification.md).
_CANONICAL_NAME = "TERSE.md"


def main() -> int:
    here = Path(__file__).resolve().parent
    # Layout: <mono-repo>/terse-mcp/tools/sync-spec.py
    # Canonical guide at <mono-repo>/terse-spec/TERSE.md.
    repo_root = here.parent
    canonical = repo_root.parent / "terse-spec" / _CANONICAL_NAME
    target = repo_root / "terse_mcp" / "spec" / _CANONICAL_NAME

    if not canonical.is_file():
        print(
            f"error: canonical guide not found at {canonical}. "
            "Make sure the mono-repo's 'terse-spec' tree exists next to "
            "terse-mcp and contains TERSE.md.",
            file=sys.stderr,
        )
        return 1

    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(canonical, target)

    # Drop the legacy bundled narrative if present so the wheel doesn't
    # ship two competing "full" docs.
    legacy = target.with_name("TERSE_Specification.md")
    if legacy.is_file():
        legacy.unlink()
        print(f"removed legacy bundle {legacy}")

    print(f"copied {canonical} -> {target}")
    print(f"  size: {target.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
