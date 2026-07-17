"""Lockfile-based exclusive lock for state-file mutation.

Used by ``cli.cmd_apply`` to serialize concurrent in-place writes against
the same state file. The lock is a sidecar (``<state>.lock``) rather than
the data file itself: ``cmd_apply`` replaces the data file via
``os.replace`` (atomic rename), which changes its inode. A lock held on
the data inode would silently follow the old, soon-to-be-unlinked inode,
so a second writer that acquired a lock on the *new* inode would not
serialize against the first. Sidecar locks have no such race because
the lock file is never renamed.

Stdlib only: ``fcntl`` on POSIX, ``msvcrt`` on Windows.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl


class LockTimeout(Exception):
    """Raised when the lock cannot be acquired within the configured timeout."""


_POLL_INTERVAL = 0.05


class FileLock:
    """Exclusive advisory lock backed by a sidecar file.

    Args:
        path: The lock-file path (NOT the data file).
        timeout: Seconds to wait. 0 = single attempt, fail-fast.
                 >0 = retry until elapsed, then ``LockTimeout``.
    """

    def __init__(self, path: Path, timeout: float = 2.0) -> None:
        self.path = path
        self.timeout = max(0.0, float(timeout))
        self._fd: int | None = None

    def __enter__(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fd = os.open(str(self.path), os.O_CREAT | os.O_RDWR, 0o644)
        deadline = time.monotonic() + self.timeout
        while True:
            if self._try_acquire():
                return self
            if time.monotonic() >= deadline:
                os.close(self._fd)
                self._fd = None
                raise LockTimeout(
                    f"could not acquire lock within {self.timeout:g}s"
                )
            time.sleep(_POLL_INTERVAL)

    def __exit__(self, *exc: object) -> None:
        if self._fd is None:
            return
        try:
            self._release()
        finally:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def _try_acquire(self) -> bool:
        assert self._fd is not None
        if sys.platform == "win32":
            try:
                msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                return False
        else:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    def _release(self) -> None:
        assert self._fd is not None
        if sys.platform == "win32":
            try:
                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
