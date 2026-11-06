"""The local server: uvicorn on loopback, access log off, nothing logged (ADR 0007).

Account codes appear in ``/api/accounts/{code}`` paths, so the access log must be
off and the log level at ``warning``; a test asserts the runner is called with
exactly that. The start URL carries the per-run token in the fragment, which the
browser never sends to the server.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import uvicorn
from fastapi import FastAPI


@dataclass(frozen=True)
class ServeConfig:
    host: str
    port: int
    open_browser: bool


def start_url(config: ServeConfig, token: str) -> str:
    """``http://127.0.0.1:<port>/#token=<t>``: the token travels in the fragment only."""
    return f"http://{config.host}:{config.port}/#token={token}"


def run(app: FastAPI, config: ServeConfig, *, runner: Callable[..., Any] | None = None) -> None:
    """Serve ``app`` until the process is stopped. ``runner`` defaults to ``uvicorn.run``."""
    (runner or uvicorn.run)(
        app, host=config.host, port=config.port, access_log=False, log_level="warning"
    )
