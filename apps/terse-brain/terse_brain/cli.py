"""``terse-brain`` command-line interface.

Seven verbs:

* ``init``            — materialize a fresh store + raw dir
* ``wire``            — ensure store + map MCP namespace ``brain`` → store
* ``doctor``          — check terse-mcp, store, and namespace mapping
* ``register-source`` — hash / provenance / optional copy, log entry
* ``lint``            — deterministic checks; text or terse-format report
* ``stats``           — counts + tail of the log
* ``diagram``         — interactive HTML brain graph (force + ring views)

The CLI is deliberately thin: every verb dispatches to the equivalent
Python function in :mod:`terse_brain` and formats the result. Exit codes
are the operator's contract:

* ``0`` — clean
* ``1`` — findings (lint) / soft error the operator can act on
* ``2`` — unrecoverable (missing brain, parse failure, IO error)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import terse_py

from .config import resolve_paths
from .diagram import write_diagram
from .init import ensure_brain
from .ingest import register_source
from .lint import lint
from .report import render_terse, render_text
from .stats import gather_stats, render_stats
from .wire import DEFAULT_NAMESPACE, doctor, wire_brain


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    """Materialize a brain (idempotent)."""
    paths = resolve_paths(args.store, args.raw_dir)
    result = ensure_brain(paths)

    verb = "created" if result.created else "ensured"
    print(f"brain {verb}: {paths.store}")
    print(f"raw dir  {'created' if result.raw_dir_created else 'ensured'}: {paths.raw_dir}")

    if args.map:
        # Full wire path (detect terse-mcp, map namespace).
        report = wire_brain(paths, namespace=DEFAULT_NAMESPACE, ensure=False)
        sys.stdout.write(report.render())
        return 0 if report.ok else 1

    print()
    print("Next step — register this store as the MCP `brain` namespace:")
    print(f"  terse-brain wire --store {paths.store}")
    print("  (requires terse-mcp on PATH; re-run is safe)")
    return 0


# ---------------------------------------------------------------------------
# register-source
# ---------------------------------------------------------------------------

def cmd_register_source(args: argparse.Namespace) -> int:
    """Hash, capture provenance, apply the Raw + Log declaration."""
    paths = resolve_paths(args.store, args.raw_dir)
    if not paths.store.exists():
        print(
            f"error: no brain at {paths.store}. Run `terse-brain init` first.",
            file=sys.stderr,
        )
        return 2

    src = Path(args.file)
    try:
        result = register_source(
            paths=paths,
            file=src,
            title=args.title,
            kind=args.kind,
            copy=args.copy,
            dry_run_only=args.dry_run,
        )
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except terse_py.TerseError as e:
        print(f"error: brain declaration failed to parse: {e}", file=sys.stderr)
        return 2

    if args.dry_run:
        print("--- would apply ---")
        print(result.declaration)
        print(f"handle:   {result.handle}")
        print(f"sha256:   {result.sha256}")
        print(f"size:     {result.size_bytes} bytes")
        if result.already_present:
            print("state:    already present (no-op)")
        elif result.hash_changed:
            print("state:    hash CHANGED — hash-changed marker would be set")
        else:
            print("state:    new")
        return 0

    if result.already_present:
        print(f"registered (no change): @Raw.{result.handle}")
    elif result.hash_changed:
        print(f"registered (hash changed): @Raw.{result.handle}")
    else:
        print(f"registered: @Raw.{result.handle}")
    print(f"sha256: {result.sha256}")
    print(f"size:   {result.size_bytes} bytes")
    if result.copied_to is not None:
        print(f"copied: {result.copied_to}")
    return 0


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------

def cmd_lint(args: argparse.Namespace) -> int:
    """Run the six checks; render text or terse."""
    paths = resolve_paths(args.store, args.raw_dir)
    if not paths.store.exists():
        print(
            f"error: no brain at {paths.store}. Run `terse-brain init` first.",
            file=sys.stderr,
        )
        return 2
    try:
        report = lint(paths)
    except terse_py.TerseError as e:
        print(f"error: store failed to parse: {e}", file=sys.stderr)
        return 2

    if args.format == "terse":
        sys.stdout.write(render_terse(report))
    else:
        sys.stdout.write(render_text(report))
    return 0 if report.clean else 1


# ---------------------------------------------------------------------------
# stats
# ---------------------------------------------------------------------------

def cmd_stats(args: argparse.Namespace) -> int:
    """Print a one-screen snapshot of the store."""
    paths = resolve_paths(args.store, args.raw_dir)
    if not paths.store.exists():
        print(
            f"error: no brain at {paths.store}. Run `terse-brain init` first.",
            file=sys.stderr,
        )
        return 2
    try:
        stats = gather_stats(paths, recent_n=args.recent)
    except terse_py.TerseError as e:
        print(f"error: store failed to parse: {e}", file=sys.stderr)
        return 2
    sys.stdout.write(render_stats(stats))
    return 0


# ---------------------------------------------------------------------------
# wire / doctor — MCP namespace registration
# ---------------------------------------------------------------------------

def cmd_wire(args: argparse.Namespace) -> int:
    """Ensure the brain store exists and map it as an MCP namespace.

    This is the deterministic install step agents cannot invent: without
    ``terse-mcp map brain <store>``, ``namespace=brain`` does not hit
    this file. Other TERSE namespaces remain separate.
    """
    paths = resolve_paths(args.store, args.raw_dir)
    report = wire_brain(
        paths,
        namespace=args.namespace,
        ensure=not args.no_ensure,
        dry_run=args.dry_run,
    )
    sys.stdout.write(report.render())
    return 0 if report.ok else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    """Non-mutating check: terse-mcp on PATH, store present, mapping OK."""
    paths = resolve_paths(args.store, args.raw_dir)
    report = doctor(paths, namespace=args.namespace)
    sys.stdout.write(report.render())
    return 0 if report.ok else 1


# ---------------------------------------------------------------------------
# diagram
# ---------------------------------------------------------------------------

def cmd_diagram(args: argparse.Namespace) -> int:
    """Render an interactive HTML graph of the brain store."""
    paths = resolve_paths(args.store, args.raw_dir)
    if not paths.store.exists():
        print(
            f"error: no brain at {paths.store}. Run `terse-brain init` first.",
            file=sys.stderr,
        )
        return 2

    out = Path(args.out) if args.out else paths.store.with_name("brain-diagram.html")
    try:
        written = write_diagram(
            paths,
            out,
            include_log=args.include_log,
            also_json=not args.no_json,
        )
    except terse_py.TerseError as e:
        print(f"error: store failed to parse: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"error: could not write diagram: {e}", file=sys.stderr)
        return 2

    print(f"wrote {written}")
    if not args.no_json:
        print(f"wrote {written.with_suffix('.json')}")
    print("Open the HTML file in a browser (needs network once for the graph CDN).")
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------

def _add_common(sub: argparse.ArgumentParser) -> None:
    """Every subcommand accepts --store / --raw-dir overrides."""
    sub.add_argument(
        "--store",
        help="Path to the brain store file. Defaults to ./brain.terse.",
    )
    sub.add_argument(
        "--raw-dir",
        help=(
            "Path to the immutable raw-sources directory. Defaults to "
            "<store parent>/raw/."
        ),
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="terse-brain",
        description=(
            "The TERSE-native 1:1 of Karpathy's llm-wiki brain — "
            "computed indexes, typed logs, parser-caught references, "
            "transactional ingest. Personal-scale knowledge base for a "
            "single operator + agent."
        ),
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<command>")

    p_init = sub.add_parser(
        "init",
        help="Create the store file + raw directory, seeded with the "
             "Schema container. Idempotent (FILL semantics).",
    )
    _add_common(p_init)
    p_init.add_argument(
        "--map",
        action="store_true",
        help=(
            "Also wire the MCP namespace (same as `terse-brain wire`). "
            "Preferred install path is `terse-brain wire` after init."
        ),
    )
    p_init.set_defaults(func=cmd_init)

    p_wire = sub.add_parser(
        "wire",
        help="Ensure the store exists and map MCP namespace → brain.terse. "
             "Requires terse-mcp on PATH. Idempotent.",
    )
    _add_common(p_wire)
    p_wire.add_argument(
        "--namespace",
        default=DEFAULT_NAMESPACE,
        help=f"MCP namespace token (default: {DEFAULT_NAMESPACE}).",
    )
    p_wire.add_argument(
        "--no-ensure",
        action="store_true",
        help="Do not create the store if missing (only map).",
    )
    p_wire.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be done; do not map or create.",
    )
    p_wire.set_defaults(func=cmd_wire)

    p_doc = sub.add_parser(
        "doctor",
        help="Check terse-mcp install, store file, and namespace mapping.",
    )
    _add_common(p_doc)
    p_doc.add_argument(
        "--namespace",
        default=DEFAULT_NAMESPACE,
        help=f"MCP namespace token (default: {DEFAULT_NAMESPACE}).",
    )
    p_doc.set_defaults(func=cmd_doctor)

    p_reg = sub.add_parser(
        "register-source",
        help="Compute sha256 + size, optionally copy into raw/, apply a "
             "declaration that upserts # Raw.<title> and appends a Log "
             "entry. Idempotent on unchanged files.",
    )
    _add_common(p_reg)
    p_reg.add_argument("file", help="Path to the source file to register.")
    p_reg.add_argument(
        "--title",
        help="Display name for the Raw entry. Defaults to the file's stem.",
    )
    p_reg.add_argument(
        "--kind",
        default="article",
        help="Source kind (article, transcript, code, ...). Default: article.",
    )
    copy_group = p_reg.add_mutually_exclusive_group()
    copy_group.add_argument(
        "--copy",
        dest="copy",
        action="store_true",
        default=True,
        help="Copy the source into <raw-dir>/ (default).",
    )
    copy_group.add_argument(
        "--no-copy",
        dest="copy",
        action="store_false",
        help="Skip the copy; record provenance only.",
    )
    p_reg.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the declaration that would be applied and exit.",
    )
    p_reg.set_defaults(func=cmd_register_source)

    p_lint = sub.add_parser(
        "lint",
        help="Run deterministic checks against the store.",
    )
    _add_common(p_lint)
    p_lint.add_argument(
        "--format",
        choices=["text", "terse"],
        default="text",
        help="Output format. 'terse' emits a re-parseable TERSE report "
             "an agent can ingest.",
    )
    p_lint.set_defaults(func=cmd_lint)

    p_stats = sub.add_parser("stats", help="Summarize the store contents.")
    _add_common(p_stats)
    p_stats.add_argument(
        "--recent",
        type=int,
        default=5,
        help="How many recent log entries to display (default 5).",
    )
    p_stats.set_defaults(func=cmd_stats)

    p_diag = sub.add_parser(
        "diagram",
        help="Write an interactive HTML brain graph (force + ring layouts).",
    )
    _add_common(p_diag)
    p_diag.add_argument(
        "--out",
        metavar="PATH",
        help="HTML output path. Default: <store-dir>/brain-diagram.html.",
    )
    p_diag.add_argument(
        "--include-log",
        action="store_true",
        help="Include # Log entries as nodes (noisy; off by default).",
    )
    p_diag.add_argument(
        "--no-json",
        action="store_true",
        help="Skip writing the companion .json graph payload.",
    )
    p_diag.set_defaults(func=cmd_diagram)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
