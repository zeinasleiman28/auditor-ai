"""The structured log: one JSON object per line on stderr, keys allow-listed.

``get_logger()`` returns the ``auditor_ai`` logger with one handler that writes JSON to
``sys.stderr``. The formatter emits ``ts``, ``level``, ``event`` (the message), ``trace_id``
and ``span_id``, and then only the record attributes whose names are in ``ALLOWED_KEYS``:
the fields of ``BatchMetrics`` and the summary properties of ``RunMetrics``. Any other
attribute, whatever put it there, is dropped. That is how a trace can never carry an account
code, a name, an amount or a client id: the formatter has no key for them.

The default level is WARNING, so an ordinary run logs nothing; ``AUDITOR_AI_LOG_LEVEL=INFO``
admits the per-batch and run-summary records. Nothing under ``auditor_ai.web`` installs a
handler, and uvicorn's own loggers are untouched (its access log is off).
"""

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from pathlib import PureWindowsPath
from types import FrameType
from typing import Any

from auditor_ai.config import get_settings
from auditor_ai.observability.metrics import BATCH_FIELDS, RUN_FIELDS

LOGGER_NAME = "auditor_ai"
PACKAGE = __name__.partition(".")[0]
HEADER_KEYS: tuple[str, ...] = ("ts", "level", "event", "trace_id", "span_id")
ALLOWED_KEYS: frozenset[str] = frozenset((*HEADER_KEYS, *BATCH_FIELDS, *RUN_FIELDS))
"""Every key a log line may carry. Built from the metrics dataclasses, so there is no second
list to keep in step; ``batches`` and ``started_at`` are not keys (they go to the metrics file)."""


class JsonFormatter(logging.Formatter):
    """One JSON object per record: the header keys, then the allowed attributes, nothing else."""

    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": record.getMessage(),
            "trace_id": getattr(record, "trace_id", None),
            "span_id": getattr(record, "span_id", None),
        }
        for key in sorted(ALLOWED_KEYS - set(HEADER_KEYS)):
            if hasattr(record, key):
                data[key] = getattr(record, key)
        return json.dumps(data, default=str, ensure_ascii=True)


class StderrHandler(logging.Handler):
    """Writes to whatever ``sys.stderr`` is at emit time, so a captured stream sees it."""

    def emit(self, record: logging.LogRecord) -> None:
        sys.stderr.write(self.format(record) + "\n")


def _where(frame: FrameType) -> str:
    """Where a frame's code lives, without the machine's path: for this package the path below
    the package, built from the module's name (``auditor_ai/web/state.py``); for any other code
    the module's name alone. On the firm's machine the absolute path holds the Windows user's
    name, which is personal data, so only its last part is ever looked at."""
    module = str(frame.f_globals.get("__name__", "?"))
    if module != PACKAGE and not module.startswith(PACKAGE + "."):
        return module
    is_package = PureWindowsPath(frame.f_code.co_filename).name == "__init__.py"
    return module.replace(".", "/") + ("/__init__.py" if is_package else ".py")


def log_failure(event: str, exc: BaseException, *, with_traceback: bool = False) -> None:
    """One WARNING record for a failure in a layer that must not touch the logger itself (the
    web layer, increment 6): ``event`` and the exception's class name, and with
    ``with_traceback`` the frames it passed through as place (``_where``), line and function.
    Not the source lines (a literal in code would be echoed), not the path on this machine, and
    never the exception's own text: it may hold a file name, a sheet name or a cell. ``event``
    is one of our own identifiers."""
    where = "".join(
        f'\n  File "{_where(frame)}", line {line}, in {frame.f_code.co_name}'
        for frame, line in traceback.walk_tb(exc.__traceback__ if with_traceback else None)
    )
    get_logger().warning("%s: %s%s", event, type(exc).__name__, where)


def get_logger() -> logging.Logger:
    """The ``auditor_ai`` logger, configured once: JSON to stderr, level from the settings."""
    logger = logging.getLogger(LOGGER_NAME)
    if not any(isinstance(h, StderrHandler) for h in logger.handlers):
        handler = StderrHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(get_settings().log_level)
    return logger
