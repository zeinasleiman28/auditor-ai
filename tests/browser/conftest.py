"""The Step B4 click-through as tests: a real server, a real browser (marker ``browser``).

Two servers, both on a free loopback port, both stopped at the end of the module:

* ``cli_server``: ``auditor-ai serve`` itself, on the synthetic fixture, ``--currency USD``,
  ``--no-browser``, no ``--agent``, so nothing is proposed (the empty queue says why).
* ``seeded_server``: ``create_app`` over a ``ReviewSession`` pre-seeded with agent proposals
  (the shape ``tests/unit/test_web_app.py`` uses: 18 proposals, one auto-passed, one to a
  wrong line, one account unproposed), so "needs review" is full without a model.

Every server writes under a temporary private folder (``AUDITOR_AI_PRIVATE_DATA_DIR``), never
under the repository's ``data/private/``; the folder is removed at teardown.
"""

import gc
import io
import os
import secrets
import shutil
import socket
import tempfile
import threading
import time
import urllib.request
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from auditor_ai import cli
from auditor_ai.config import get_settings
from auditor_ai.domain import AccountRef, MappingDecision, MappingSource
from auditor_ai.ingest import IngestNote, IngestOptions, load_trial_balance
from auditor_ai.mapping import FIRST_SIGHT_FLAG, ChartRules, MappingStore
from auditor_ai.review import ReleaseStore, ReviewSession
from auditor_ai.statements import triage_all
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth
from auditor_ai.taxonomy import load_framework
from auditor_ai.web.app import AppState, create_app
from auditor_ai.web.events import EventLog

playwright_api = pytest.importorskip("playwright.sync_api")

REPO = Path(__file__).parents[2]
FIXTURE = REPO / "data" / "synthetic" / "tb_small_usd.csv"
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
        # The browser's connections are still open when the server is told to stop, and on
        # Windows their transports are then closed by the garbage collector with a
        # ResourceWarning. Collect them here: left for later, the warning lands in whichever
        # test happens to run next and fails it (22 Nov 2026, failure-matrix row 110).
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)
            gc.collect()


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


@pytest.fixture(scope="module")
def private_dir() -> Iterator[Path]:
    """A temporary private folder for every server of the module (never ``data/private``)."""
    folder = Path(tempfile.mkdtemp(prefix="auditor-ai-browser-"))
    previous = os.environ.get("AUDITOR_AI_PRIVATE_DATA_DIR")
    os.environ["AUDITOR_AI_PRIVATE_DATA_DIR"] = str(folder)
    get_settings.cache_clear()
    yield folder
    if previous is None:
        os.environ.pop("AUDITOR_AI_PRIVATE_DATA_DIR", None)
    else:
        os.environ["AUDITOR_AI_PRIVATE_DATA_DIR"] = previous
    get_settings.cache_clear()
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="module")
def cli_server(private_dir: Path) -> Iterator[Served]:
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


def seeded_state(token: str, private: Path) -> AppState:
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
        store=MappingStore(private / "mappings"),
        releases=ReleaseStore(private / "releases"),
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
def seeded_server(private_dir: Path) -> Iterator[Served]:
    port = free_port()
    token = secrets.token_urlsafe(32)
    state = seeded_state(token, private_dir)
    thread = ServerThread()
    thread.start(
        lambda: thread.runner(
            create_app(state), host="127.0.0.1", port=port, access_log=False, log_level="warning"
        )
    )
    wait_until_up(port)
    yield Served(url=f"http://127.0.0.1:{port}/#token={token}", token=token, port=port, state=state)
    thread.stop()


def new_engagement(  # noqa: PLR0913 (the details of one engagement, each named)
    page: Any,
    url: str,
    *,
    client: str,
    entity: str = ENTITY,
    currency: str = "USD",
    reviewer: str = "Zeina",
) -> None:
    """Open the program on Home, create a new engagement for a new client, and wait for it
    to open on its Data section, where the trial balance is imported. The dialog asks for no
    date: the period is read from the file and confirmed with it (ADR 0015)."""
    page.goto(url)
    page.wait_for_selector("#home:not(.hidden)")
    page.click("#new-engagement")
    page.wait_for_selector("#start:not(.hidden)")
    page.fill("#f-entity", entity)
    page.fill("#f-client", client)
    page.fill("#f-currency", currency)  # no default currency: the accountant types it
    page.fill("#f-reviewer", reviewer)
    page.click("#eng-create")
    page.wait_for_selector("#import-view:not(.hidden)")


def check_file(page: Any, file: Path | None) -> None:
    """In the open engagement's Data section: choose the trial balance file (None: leave the
    box empty) and send it to be looked at."""
    if file is not None:
        page.set_input_files("#f-file", str(file))
    page.click("#start-button")


def confirm_import(page: Any, year: str = "2025") -> None:
    """The screen after Start: the file's worksheet, period and columns as they were
    recognised. Import them as shown; a file that does not say its period gets ``year``,
    typed as an accountant would."""
    page.wait_for_selector("#confirm:not(.hidden)")
    if page.locator("#cf-to").count() and page.input_value("#cf-to") == "":
        page.click("#cf-to")
        page.keyboard.type(year)
        page.keyboard.press("Tab")
    page.click("#cf-import")


def sample_for(year: int, folder: Path) -> Path:
    """The synthetic sample as the same client's export for another year: the same accounts,
    the heading's date changed. Written under the test's own temporary folder."""
    text = FIXTURE.read_text(encoding="utf-8")
    assert "31/12/2025" in text
    path = folder / FIXTURE.name
    path.write_text(text.replace("31/12/2025", f"31/12/{year}"), encoding="utf-8", newline="")
    return path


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
