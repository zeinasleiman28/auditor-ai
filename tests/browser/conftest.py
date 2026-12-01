"""The Step B4 click-through as tests: a real server, a real browser (marker ``browser``).

Two servers, both on a free loopback port, both stopped at the end of the module:

* ``cli_server``: ``auditor-ai serve`` itself, on the synthetic fixture, ``--currency USD``,
  ``--no-browser``, no ``--agent``, to exercise the mapping view without detailed proposals.
* ``seeded_server``: ``create_app`` over a ``ReviewSession`` pre-seeded with agent proposals
  (the shape ``tests/unit/test_web_app.py`` uses: 18 proposals, one auto-passed, one to a
  wrong line, one account unproposed), so "needs review" is full without a model.

The fixtures clean up saved files for the synthetic client at teardown.
"""

import io
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from auditor_ai import cli
from auditor_ai.domain import AccountRef, MappingDecision, MappingSource
from auditor_ai.ingest import IngestNote, IngestOptions, load_trial_balance
from auditor_ai.mapping import FIRST_SIGHT_FLAG, ChartRules, MappingStore
from auditor_ai.review import ReleaseStore, ReviewSession
from auditor_ai.statements import triage_all
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth
from auditor_ai.taxonomy import load_framework
from auditor_ai.web.app import AppState, create_app
from auditor_ai.web.events import EventLog
from auditor_ai.web.upload import upload_app

playwright_api = pytest.importorskip("playwright.sync_api")

REPO = Path(__file__).parents[2]
FIXTURE = REPO / "data" / "synthetic" / "tb_small_usd.csv"
PRIVATE = REPO / "data" / "private"
CLIENT = "browser-demo"
ENTITY = "Sample Trading SAL"
PERIOD = (date(2025, 1, 1), date(2025, 12, 31))


@dataclass
class Served:
    """One running server: its page URL with the token, the port, and the state when seeded."""

    url: str
    token: str
    port: int
    state: AppState | None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}/"


class ServerThread:
    """Runs ``uvicorn.Server`` in a thread and stops it through ``should_exit``."""

    def __init__(self) -> None:
        self.server: uvicorn.Server | None = None
        self.thread: threading.Thread | None = None

    def runner(self, app: Any, **kwargs: Any) -> None:
        """Stands in for ``uvicorn.run`` with the same keyword arguments."""
        kwargs.setdefault("timeout_keep_alive", 0)
        if sys.platform == "win32":
            # Close test-server sockets synchronously when a browser session restarts.
            kwargs.setdefault("loop", "asyncio:SelectorEventLoop")
        self.server = uvicorn.Server(uvicorn.Config(app, **kwargs))
        self.server.run()

    def start(self, target: Any) -> None:
        self.thread = threading.Thread(target=target, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        if self.thread is not None:
            self.thread.join(timeout=15)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_until_up(port: int, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as reply:
                if reply.status == 200:
                    return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"the server on port {port} did not answer")


def remove_client_files() -> None:
    for sub in ("mappings", "releases"):
        shutil.rmtree(PRIVATE / sub / CLIENT, ignore_errors=True)


@pytest.fixture(scope="module")
def cli_server() -> Iterator[Served]:
    remove_client_files()
    port = free_port()
    thread = ServerThread()
    out, err = io.StringIO(), io.StringIO()
    argv = [
        "serve",
        str(FIXTURE),
        "--entity",
        ENTITY,
        "--period-start",
        PERIOD[0].isoformat(),
        "--period-end",
        PERIOD[1].isoformat(),
        "--currency",
        "USD",
        "--client",
        CLIENT,
        "--reviewer",
        "Zeina",
        "--no-browser",
        "--port",
        str(port),
    ]
    thread.start(lambda: cli.main(argv, out=out, err=err, runner=thread.runner))
    wait_until_up(port)
    line = next(line for line in out.getvalue().splitlines() if line.startswith("Review queue: "))
    url = line.removeprefix("Review queue: ")
    yield Served(url=url, token=url.partition("#token=")[2], port=port, state=None)
    thread.stop()
    remove_client_files()


def seeded_state(token: str) -> AppState:
    ifrs = load_framework("ifrs_full")
    rules = ChartRules.load(ifrs)
    tb = load_trial_balance(
        FIXTURE,
        entity=ENTITY,
        period_start=PERIOD[0],
        period_end=PERIOD[1],
        options=IngestOptions(currency="USD"),
    ).trial_balance
    truth = load_truth(FIXTURE.with_name(f"tb_small_usd{TRUTH_SUFFIX}")).mappings
    names = {r.account_code: r.account_name for r in tb.rows}
    proposals = [
        MappingDecision(
            account=AccountRef(code=code, name=names[code]),
            target_line_id="sofp.cash_and_cash_equivalents" if code == "701" else line,
            confidence=0.95 if code == "758" else 0.8,
            rationale="agent guess",
            source=MappingSource.AGENT,
            flags=() if code == "758" else (FIRST_SIGHT_FLAG,),
        )
        for code, line in truth.items()
        if code != "531"
    ]
    session = ReviewSession(
        tb,
        triage_all(tb, proposals, rules),
        ifrs,
        reviewer="Zeina",
        client_id=CLIENT,
        abstained={"531": "the name alone does not say which asset"},
        rules=rules,
    )
    return AppState(
        session=session,
        rules=rules,
        taxonomy=ifrs,
        store=MappingStore(PRIVATE / "mappings"),
        releases=ReleaseStore(PRIVATE / "releases"),
        events=EventLog(),
        token=token,
        file_name=FIXTURE.name,
        notes=(IngestNote(row=23, message="totals row skipped"),),
        export_path=None,
        propose_summary=f"No saved mappings for client {CLIENT!r}.",
        agent_ran=True,
        saved_found=False,
    )


@pytest.fixture(scope="module")
def seeded_server() -> Iterator[Served]:
    remove_client_files()
    port = free_port()
    token = secrets.token_urlsafe(32)
    state = seeded_state(token)
    thread = ServerThread()
    thread.start(
        lambda: thread.runner(
            create_app(state), host="127.0.0.1", port=port, access_log=False, log_level="warning"
        )
    )
    wait_until_up(port)
    yield Served(url=f"http://127.0.0.1:{port}/#token={token}", token=token, port=port, state=state)
    thread.stop()
    remove_client_files()


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as pw:
        chromium = pw.chromium.launch(headless=True)
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser: Any) -> Iterator[Any]:
    """A fresh tab per test, allowed to use the clipboard (item 6)."""
    context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
    page = context.new_page()
    page.set_default_timeout(10_000)
    yield page
    context.close()


@pytest.fixture
def upload_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Start a fresh upload server each time, sharing only this test's private data."""
    monkeypatch.setenv("AUDITOR_AI_PRIVATE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")

    def unexpected_agent(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("automatic mapping called the agent")

    monkeypatch.setattr(cli, "_agent_decisions", unexpected_agent)

    @contextmanager
    def run() -> Iterator[Served]:
        token = secrets.token_urlsafe(32)
        port = free_port()
        thread = ServerThread()
        thread.start(
            lambda: thread.runner(
                upload_app(token),
                host="127.0.0.1",
                port=port,
                access_log=False,
                log_level="warning",
            )
        )
        try:
            wait_until_up(port)
            yield Served(f"http://127.0.0.1:{port}/#token={token}", token, port, None)
        finally:
            thread.stop()

    return run
