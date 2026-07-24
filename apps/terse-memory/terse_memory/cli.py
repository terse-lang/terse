"""``terse-memory`` command-line interface.

Five verbs (v0.1):

* ``init``   — materialize a fresh memory store (FILL semantics)
* ``wire``   — ensure store + map ``memory`` namespace + install
               primer stanza via ``terse-mcp``
* ``doctor`` — non-mutating health check
* ``lint``   — deterministic checks over the store
* ``stats``  — one-screen snapshot

Exit codes:

* ``0`` — clean
* ``1`` — findings / soft error the operator can act on
* ``2`` — unrecoverable (missing store, parse failure, IO error)
"""

from __future__ import annotations

import argparse
import sys

import terse_py

from .config import DEFAULT_NAMESPACE, resolve_paths
from .init import ensure_memory
from .lint import lint
from .report import render_terse, render_text
from .stats import gather_stats, render_stats
from .wire import doctor, wire_memory


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    paths = resolve_paths(args.store)
    try:
        result = ensure_memory(paths)
    except terse_py.TerseError as e:
        print(
            f"error: store failed to parse: {e}\n"
            f"  store: {paths.store}\n"
            "  refusing to overwrite. Back the file up and re-run "
            "`terse-memory init` against a fresh path, or hand-edit "
            "the store to a parseable state first.",
            file=sys.stderr,
        )
        return 2

    if result.created and len(result.added_roots) == 7:
        print(f"memory seeded (7 roots): {paths.store}")
    elif result.added_roots:
        print(
            f"memory extended: {paths.store}\n"
            f"  added roots: {', '.join(result.added_roots)}"
        )
    else:
        print(f"memory ensured (already fully seeded): {paths.store}")

    if args.wire:
        report = wire_memory(paths, ensure=False)
        sys.stdout.write(report.render())
        return 0 if report.ok else 1
    print()
    print("Next step - wire the memory namespace and primer stanza:")
    print(f"  terse-memory wire --store {paths.store}")
    print("  (requires terse-mcp on PATH; re-run is safe)")
    return 0


# ---------------------------------------------------------------------------
# setup — one-shot init + wire + doctor
# ---------------------------------------------------------------------------

def cmd_setup(args: argparse.Namespace) -> int:
    """Documented quickstart path: init -> wire -> doctor.

    Runs the three verbs in sequence with one unified report. Any
    step failing short-circuits and returns its exit code (1 for
    findings / soft errors, 2 for unrecoverable errors like a
    corrupt store). The three individual verbs remain available for
    operators who want finer control.
    """
    paths = resolve_paths(args.store)

    # 1. init (FILL upsert; parseable-store guard yields 2).
    try:
        result = ensure_memory(paths)
    except terse_py.TerseError as e:
        print(
            f"error: store failed to parse: {e}\n"
            f"  store: {paths.store}\n"
            "  refusing to overwrite. Back the file up and re-run "
            "`terse-memory setup` (init will land the scaffold on a "
            "fresh path).",
            file=sys.stderr,
        )
        return 2

    if result.created and len(result.added_roots) == 7:
        print(f"[1/3 init]   seeded (7 roots): {paths.store}")
    elif result.added_roots:
        print(
            f"[1/3 init]   extended (+{', '.join(result.added_roots)}): "
            f"{paths.store}"
        )
    else:
        print(f"[1/3 init]   already fully seeded: {paths.store}")

    # 2. wire.
    print("[2/3 wire]")
    wire_report = wire_memory(paths, ensure=False)
    sys.stdout.write(wire_report.render())
    if not wire_report.ok:
        return 1

    # 3. doctor.
    print("[3/3 doctor]")
    doc_report = doctor(paths)
    sys.stdout.write(doc_report.render(verb="doctor"))
    return 0 if doc_report.ok else 1


# ---------------------------------------------------------------------------
# wire / doctor
# ---------------------------------------------------------------------------

def cmd_wire(args: argparse.Namespace) -> int:
    paths = resolve_paths(args.store)
    report = wire_memory(
        paths,
        namespace=args.namespace,
        ensure=not args.no_ensure,
        dry_run=args.dry_run,
    )
    sys.stdout.write(report.render())
    return 0 if report.ok else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    paths = resolve_paths(args.store)
    report = doctor(paths, namespace=args.namespace)
    sys.stdout.write(report.render(verb="doctor"))
    return 0 if report.ok else 1


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------

def cmd_lint(args: argparse.Namespace) -> int:
    paths = resolve_paths(args.store)
    if not paths.store.exists():
        print(
            f"error: no memory at {paths.store}. Run "
            "`terse-memory init` first.",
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
    paths = resolve_paths(args.store)
    if not paths.store.exists():
        print(
            f"error: no memory at {paths.store}. Run "
            "`terse-memory init` first.",
            file=sys.stderr,
        )
        return 2
    try:
        stats = gather_stats(paths)
    except terse_py.TerseError as e:
        print(f"error: store failed to parse: {e}", file=sys.stderr)
        return 2
    sys.stdout.write(render_stats(stats))
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------

def _add_common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--store",
        help="Path to the memory store file. Defaults to "
             "~/.terse/stores/memory.terse ($TERSE_HOME/stores/memory.terse "
             "when set).",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="terse-memory",
        description=(
            "Durable agent memory as a TERSE store - one namespace, one "
            "self-describing store, one protocol. The store's # Protocol "
            "is law; the wire and the primer just make sure every host "
            "reads it."
        ),
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<command>")

    p_setup = sub.add_parser(
        "setup",
        help="One-shot: init -> wire -> doctor. The documented "
             "quickstart path for a cold install.",
    )
    _add_common(p_setup)
    p_setup.set_defaults(func=cmd_setup)

    p_init = sub.add_parser(
        "init",
        help="Create the store file with the seven-container scaffold "
             "(SPEC §3). Idempotent (FILL semantics).",
    )
    _add_common(p_init)
    p_init.add_argument(
        "--wire",
        action="store_true",
        help="Also wire the MCP namespace + primer stanza (same as "
             "`terse-memory wire`).",
    )
    p_init.set_defaults(func=cmd_init)

    p_wire = sub.add_parser(
        "wire",
        help="Ensure the store exists, map MCP namespace -> memory.terse, "
             "and install the [primer] addendum so the FastMCP handshake "
             "carries the run-this-first blurb. Requires terse-mcp on "
             "PATH. Idempotent.",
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
        help="Do not create the store if missing (only map + primer).",
    )
    p_wire.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be done; do not map, primer, or create.",
    )
    p_wire.set_defaults(func=cmd_wire)

    p_doc = sub.add_parser(
        "doctor",
        help="Check terse-mcp install, store file, namespace mapping, "
             "and primer stanza.",
    )
    _add_common(p_doc)
    p_doc.add_argument(
        "--namespace",
        default=DEFAULT_NAMESPACE,
        help=f"MCP namespace token (default: {DEFAULT_NAMESPACE}).",
    )
    p_doc.set_defaults(func=cmd_doctor)

    p_lint = sub.add_parser(
        "lint",
        help="Run deterministic checks against the memory store "
             "(MEM-A/B/F/G).",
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

    p_stats = sub.add_parser(
        "stats", help="Summarize the memory store contents.",
    )
    _add_common(p_stats)
    p_stats.set_defaults(func=cmd_stats)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
