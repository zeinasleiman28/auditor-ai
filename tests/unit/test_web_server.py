"""Unit tests for the server runner: the start URL and the exact uvicorn configuration."""

from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI

from auditor_ai.web import server
from auditor_ai.web.server import ServeConfig, run, start_url


def test_start_url_puts_the_token_in_the_fragment() -> None:
    config = ServeConfig("127.0.0.1", 8765, open_browser=False)
    assert start_url(config, "abc-DEF_123") == "http://127.0.0.1:8765/#token=abc-DEF_123"


def test_run_passes_loopback_port_and_no_access_log_to_the_runner() -> None:
    calls: list[tuple[Any, dict[str, Any]]] = []

    def runner(app: Any, **kwargs: Any) -> None:
        calls.append((app, kwargs))

    app = FastAPI()
    run(app, ServeConfig("127.0.0.1", 9000, open_browser=False), runner=runner)
    assert calls == [
        (app, {"host": "127.0.0.1", "port": 9000, "access_log": False, "log_level": "warning"})
    ]


def test_the_default_runner_is_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append(kwargs))
    assert server.uvicorn is uvicorn
    run(FastAPI(), ServeConfig("localhost", 8765, open_browser=True))
    assert calls == [
        {"host": "localhost", "port": 8765, "access_log": False, "log_level": "warning"}
    ]
