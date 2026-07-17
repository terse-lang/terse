"""Host-side diagnostic logger.

By default writes to ``~/.terse/terse-py.log`` on POSIX and
``%APPDATA%\\terse-py\\terse-py.log`` on Windows. Overridable via
``--log-file`` (CLI flag) or the ``TERSE_LOG_FILE`` environment
variable, in that precedence order.

The log path is intentionally never surfaced to AI consumers via any
envelope — diagnostic state belongs to the host operator. Setup is
best-effort: if the log file can't be opened, the package logger gets a
``NullHandler`` so call sites can ``logger.info(...)`` unconditionally
without ever raising.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

LOGGER_NAME = "terse_py"
_DEFAULT_FILENAME = "terse-py.log"
_LOG_FORMAT = "%(asctime)s %(process)d %(levelname)s %(message)s"


def default_log_path() -> Path:
    """Return the default log-file path for the running platform."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "terse-py" / _DEFAULT_FILENAME
    return Path.home() / ".terse" / _DEFAULT_FILENAME


def resolve_log_path(explicit: str | None) -> Path:
    """Resolve the effective log path.

    Precedence: ``--log-file`` > ``TERSE_LOG_FILE`` env var > OS default.
    """
    if explicit:
        return Path(explicit)
    env = os.environ.get("TERSE_LOG_FILE")
    if env:
        return Path(env)
    return default_log_path()


def setup_logger(explicit: str | None) -> logging.Logger:
    """Configure the package logger. Best-effort, no-throw."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    # Idempotent across tests/repeat invocations
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    logger.propagate = False  # never bubble to root (root may print to stderr)

    path = resolve_log_path(explicit)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(str(path), mode="a", encoding="utf-8")
        handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())
    return logger
