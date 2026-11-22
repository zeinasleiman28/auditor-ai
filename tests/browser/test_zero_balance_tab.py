"""The "Zero balance" tab with a very large list: 5,000 accounts set aside are drawn at once and
the page stays usable (marker ``browser``; made-up accounts only)."""

import secrets
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")
from auditor_ai.domain import TrialBalanceRow
from auditor_ai.web.app import create_app
from conftest import (
    Served,
    ServerThread,
    free_port,
    seeded_state,
    wait_until_up,
)

ROWS = 5000
BUDGET_SECONDS = 5.0


@pytest.fixture(scope="module")
def zero_server(private_dir: Path) -> Iterator[Served]:
    port, token = free_port(), secrets.token_urlsafe(32)
    state = seeded_state(token, private_dir)
    extra = tuple(
        TrialBalanceRow(
            account_code=f"7{n:05d}",
            account_name=f"Unused account {n}",
            debit=Decimal(0),
            credit=Decimal(0),
            currency="USD",
        )
        for n in range(ROWS)
    )
    session = state.session
    session.tb = session.tb.model_copy(update={"rows": (*session.tb.rows, *extra)})
    state.set_aside = tuple(row.account_code for row in extra)
    thread = ServerThread()
    thread.start(
        lambda: thread.runner(
            create_app(state), host="127.0.0.1", port=port, access_log=False, log_level="warning"
        )
    )
    wait_until_up(port)
    yield Served(url=f"http://127.0.0.1:{port}/#token={token}", token=token, port=port, state=state)
    thread.stop()


@pytest.mark.browser
def test_five_thousand_zero_accounts_are_drawn_and_the_page_stays_usable(
    page: Any, zero_server: Served
) -> None:
    page.goto(zero_server.url)
    page.wait_for_selector("#tabs .tab.active")
    note = page.inner_text("#set-aside-note")
    assert note == f"{ROWS} accounts with a zero balance were set aside: they change no figure."
    started = time.monotonic()
    page.click('#tabs .tab[data-tab="zero"]')
    page.wait_for_function(
        f"() => document.querySelectorAll('#rows .zrow').length === {ROWS}", timeout=15_000
    )
    drawn = time.monotonic() - started
    assert drawn < BUDGET_SECONDS, f"drawing {ROWS} rows took {drawn:.1f} s"
    # Nothing to click, tick or decide on a set-aside account.
    assert page.query_selector("#rows .row") is None
    assert page.query_selector("#rows button") is None
    # The page answers at once, and the list can be left and filtered.
    started = time.monotonic()
    assert page.evaluate("1 + 1") == 2
    page.fill("#filter", "Unused account 4999")
    page.wait_for_function("() => document.querySelectorAll('#rows .zrow').length === 1")
    page.fill("#filter", "")
    page.click('#tabs .tab[data-tab="check"]')
    page.wait_for_selector("#rows .row")
    assert time.monotonic() - started < BUDGET_SECONDS
