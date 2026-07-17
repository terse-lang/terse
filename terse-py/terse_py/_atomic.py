"""Internal atomic file-write helper.

Shared by ``cli`` and ``api`` so every disk-mutating code path uses the
same write-temp + fsync + os.replace sequence. POSIX and Windows both
guarantee that a successful ``os.replace`` is atomic with respect to
concurrent readers — observers see the old bytes or the new bytes, never
a partially written file.

Windows note: CPython opens files without ``FILE_SHARE_DELETE`` by
default, so ``os.replace`` raises ``PermissionError`` (a subclass of
``OSError`` with ``winerror == 32``) if a reader has the target file
open at the exact moment of the rename. Readers typically hold the
handle for microseconds — a brief retry with exponential backoff turns
what would otherwise be a spurious system error into a successful
write. POSIX rename is inode-based and does not have this race, so the
retry loop is win32-only.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path


_WIN32_REPLACE_MAX_ATTEMPTS = 5
_WIN32_REPLACE_INITIAL_BACKOFF_S = 0.02


def _replace_with_retry(src: str, dst: Path) -> None:
    """Call ``os.replace(src, dst)``, retrying transient sharing errors on win32.

    POSIX platforms take a single attempt (byte-identical to the previous
    behavior). On win32, ``PermissionError`` is retried up to
    ``_WIN32_REPLACE_MAX_ATTEMPTS`` times with short exponential backoff
    starting at ``_WIN32_REPLACE_INITIAL_BACKOFF_S`` seconds. Any other
    exception, or a final ``PermissionError`` after the last attempt,
    re-raises unchanged.
    """
    if sys.platform != "win32":
        os.replace(src, dst)
        return

    backoff = _WIN32_REPLACE_INITIAL_BACKOFF_S
    for attempt in range(_WIN32_REPLACE_MAX_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == _WIN32_REPLACE_MAX_ATTEMPTS - 1:
                raise
            time.sleep(backoff)
            backoff *= 2


def atomic_write_text(target: Path, content: str) -> None:
    """Write ``content`` to ``target`` atomically on POSIX and Windows.

    Writes to a temp file in the same directory, fsyncs, then renames over
    the target. On win32, a transient ``PermissionError`` from a concurrent
    reader's open handle is retried briefly (see module docstring). On any
    final failure, the temp file is removed.
    """
    parent = target.parent
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=parent,
        prefix=".terse-tmp-",
        suffix=".terse",
        delete=False,
    ) as tmp:
        tmp_path = tmp.name
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    try:
        _replace_with_retry(tmp_path, target)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
