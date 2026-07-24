"""The deterministic half of ingest: register a source file.

The intelligent half — extracting entities, concepts, and claims from the
source — is an agent workflow (see the ``using-terse-brain`` skill). This
module handles hashing, provenance capture, and the immutable-raw copy,
then applies a single declaration that upserts the ``# Raw`` entry and
appends a ``# Log`` entry.

Design decisions:

* **sha256 is the identity.** A registered source's identity is its
  content hash — same hash, same node. A file whose content changed
  gets the ``hash-changed`` marker on its Raw entry so the operator (and
  lint) can see drift immediately.
* **The raw dir is mirrored by handle**, not by original path. That
  keeps the brain portable — copy the store + raw dir to another
  machine and every ``@Raw.<title>`` reference still resolves. Original
  paths are recorded as an attribute for provenance only.
* **``--dry-run`` never touches disk**, not even the raw copy. The whole
  flow becomes a string transformation you can preview.
* **Every registration writes a Log entry.** No silent state changes.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import terse_py

from .config import BrainPaths
from .store import apply_declaration, dry_run, read_tree


DEFAULT_KIND = "article"

# The chunk size is a straight tradeoff of memory vs. syscall count. 1
# MiB keeps the peak memory bounded on any input and stays comfortably
# below the SSD read-buffer sweet spot on Windows.
_HASH_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class RegistrationResult:
    """Outcome of :func:`register_source`.

    - ``handle`` — the normalized display name (also the ``@Raw.<handle>``
      reference).
    - ``sha256`` — the computed hash of the source file's bytes.
    - ``size_bytes`` — file size at registration time.
    - ``already_present`` — True when a Raw entry with this handle exists
      and its hash is unchanged (no-op).
    - ``hash_changed`` — True when the file content differs from what the
      store recorded (flags the entry).
    - ``copied_to`` — resolved path of the raw-dir copy, or None when
      ``--no-copy`` was used or ``--dry-run`` skipped the copy.
    - ``declaration`` — the exact TERSE declaration applied to the store
      (or that would be applied, on dry-run). Handy for testing.
    """

    handle: str
    sha256: str
    size_bytes: int
    already_present: bool
    hash_changed: bool
    copied_to: Path | None
    declaration: str


def compute_sha256(path: Path) -> str:
    """Return the hex sha256 digest of ``path``'s bytes.

    Streamed in ``_HASH_CHUNK`` blocks so hashing a large source doesn't
    push memory. Public because tests want to reproduce the exact value
    the CLI records.
    """
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(_HASH_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _default_title(path: Path) -> str:
    """Fall back to the source filename's stem for the display title.

    The stem is preferred over the full name so ``notes.md`` and
    ``notes.txt`` land at ``@Raw.notes`` — the source of truth is what
    the user calls the piece, not what filesystem extension it happens
    to carry.
    """
    return path.stem or path.name


def _today_iso() -> str:
    """Today's date as ``YYYY-MM-DD``.

    Extracted so tests can monkey-patch the clock without freezing every
    call site in place.
    """
    return date.today().isoformat()


def _log_display_name() -> str:
    """A monotonically-increasing display name for a new log entry.

    ISO-8601 with microseconds gives us collision-free ordering under
    the append-only ``[LAST]`` regime — two registrations in the same
    second still sort deterministically.

    Format: ``YYYY-MM-DDTHH:MM:SS.ffffff`` — a legal TERSE datetime literal
    (fractional-second suffix is preserved as part of the name string).
    Emitting it as a display name (not a typed date attribute) keeps
    ``# Log.2026-07-19T13-45-02-123456`` addressable via
    ``@Log.<name>`` from anywhere in the tree.
    """
    now = datetime.now(tz=timezone.utc).replace(tzinfo=None)
    # ':' is illegal inside a TERSE name (see spec: forbidden chars). We
    # replace ':' with '-' and '.' with '-' to keep the raw ISO ordering
    # while landing a legal display name. The value is documented in the
    # skill; agents should reach for it verbatim.
    return now.strftime("%Y-%m-%dT%H-%M-%S-%f")


def _quote(value: str) -> str:
    """Escape a value for a TERSE quoted string literal.

    The only escape in TERSE strings is ``\\"`` — everything else is
    literal — so we double the double-quotes and wrap.
    """
    return '"' + value.replace('"', '\\"') + '"'


def _existing_raw_entry(
    tree: terse_py.StateTree, handle: str,
) -> terse_py.Container | terse_py.Object | None:
    """Look up an existing ``# Raw.<handle>`` node in the tree.

    Returns None if either the Raw root or the child is absent. Used to
    detect no-op re-registrations and hash-changed drift.
    """
    raw = tree.get_root("Raw")
    if raw is None:
        return None
    return raw.get_child(handle)


def _extract_recorded_sha(
    node: terse_py.Container | terse_py.Object,
) -> str | None:
    """Read the recorded ``sha256:`` attribute value off a Raw node."""
    attr = node.attrs.get("sha256")
    return attr.value if attr is not None and isinstance(attr.value, str) else None


def register_source(
    paths: BrainPaths,
    file: Path,
    title: str | None = None,
    kind: str = DEFAULT_KIND,
    copy: bool = True,
    dry_run_only: bool = False,
) -> RegistrationResult:
    """Register a source file with the brain.

    Preconditions:

    * ``file`` exists and is readable.
    * The store has been initialized (``ensure_brain``) — a Raw root
      must exist for the upsert to land under it.

    Postconditions (non-dry-run):

    * ``# Raw.<handle>`` carries ``sha256`` / ``size bytes`` /
      ``registered`` / ``kind`` / ``origin`` attributes. If the
      registered hash differs from the file on disk, the entry also
      carries the ``hash-changed`` marker — a signal the agent (and
      lint) can act on.
    * ``# Log.<timestamp>(op: ingest; ref: @Raw.<handle>)`` is appended.
    * When ``copy=True`` the file lives at
      ``<raw_dir>/<sha256>-<basename>`` so the raw layer is content-
      addressable AND retains the operator's filename for readability.

    Returns a :class:`RegistrationResult` describing the outcome.
    """
    if not file.exists():
        raise FileNotFoundError(f"source file not found: {file}")

    resolved_file = file.resolve()
    display = title if title else _default_title(resolved_file)

    sha = compute_sha256(resolved_file)
    size = resolved_file.stat().st_size
    today = _today_iso()

    tree = read_tree(paths)
    existing = _existing_raw_entry(tree, display)
    recorded_sha = _extract_recorded_sha(existing) if existing is not None else None

    hash_changed = existing is not None and recorded_sha != sha
    already_present = existing is not None and recorded_sha == sha

    # --------------------------------------------------------------
    # Optional copy into the raw dir
    # --------------------------------------------------------------
    copied_to: Path | None = None
    if copy and not dry_run_only:
        # Content-addressed name keeps two files with the same title but
        # different content from clobbering each other. Prefixing the
        # hash (not appending) keeps the extension usable for editors
        # that mime-type by suffix.
        target_name = f"{sha[:16]}-{resolved_file.name}"
        target_path = paths.raw_dir / target_name
        if not target_path.exists():
            shutil.copy2(resolved_file, target_path)
        copied_to = target_path

    # --------------------------------------------------------------
    # Build the declaration
    # --------------------------------------------------------------
    log_name = _log_display_name()
    origin_str = str(resolved_file).replace("\\", "/")

    attrs = [
        f"sha256: {_quote(sha)}",
        f"size bytes: {size}",
        f"registered: {today}",
        f"kind: {_quote(kind)}",
        f"origin: {_quote(origin_str)}",
    ]
    if hash_changed:
        # A marker in a MERGED payload adds without disturbing the rest.
        attrs.append("[hash-changed]")
        attr_line = "; ".join(a for a in attrs if not a.startswith("["))
        marker_seg = " [MERGED]"
        raw_line = f"## {display}({attr_line}; hash-changed){marker_seg}"
    else:
        attr_line = "; ".join(attrs)
        raw_line = f"## {display}({attr_line}) [MERGED]"

    declaration_lines = [
        "# Raw",
        raw_line,
        "",
        "# Log",
        f"## {log_name}(op: ingest; ref: @Raw.{display}; when: {today}) [LAST]",
    ]
    declaration = "\n".join(declaration_lines) + "\n"

    # --------------------------------------------------------------
    # Apply (or preview)
    # --------------------------------------------------------------
    if dry_run_only:
        dry_run(paths, declaration)  # validates parse only
    else:
        apply_declaration(paths, declaration)

    return RegistrationResult(
        handle=display,
        sha256=sha,
        size_bytes=size,
        already_present=already_present,
        hash_changed=hash_changed,
        copied_to=copied_to,
        declaration=declaration,
    )
