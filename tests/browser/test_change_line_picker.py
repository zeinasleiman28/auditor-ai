"""The Change line picker has no default (increment 7, step 1), in a real browser.

Before this, the picker pre-selected the first allowed line in alphabetical order: for "Sales of
goods" that was "Finance income", so typing a note and pressing Save moved sales to finance
income. Now nothing is chosen, Save is off, and no request leaves the page until the accountant
picks a line other than the one the account already has.
Run with ``uv run pytest -m browser tests/browser -q``.
"""

from typing import Any

import pytest

pytestmark = pytest.mark.browser

SALES = "701"  # "Sales of goods", suggested to Cash and cash equivalents in the seeded session
CASH = "sofp.cash_and_cash_equivalents"


def save_button(page: Any) -> Any:
    return page.query_selector('button[data-act="save-edit"]')


def test_the_picker_opens_with_nothing_chosen_and_save_sends_nothing(
    page: Any, seeded_server: Any
) -> None:
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    page.goto(seeded_server.url)
    page.wait_for_selector(f'#rows .row[data-code="{SALES}"]')
    page.click(f'#rows .row[data-code="{SALES}"]')
    page.wait_for_selector(f'#panel .p-title .code:text-is("{SALES}")')
    page.keyboard.press("e")
    page.wait_for_selector("#pick-q")
    # Nothing is chosen, and the screen says so.
    assert page.query_selector("#panel .popt.chosen") is None
    assert "No line chosen yet" in page.inner_text("#panel .change")
    page.fill("#edit-note", "a note typed before choosing any line")
    assert save_button(page).is_disabled()
    assert "Choose a line above to save." in page.inner_text("#panel .p-foot")
    page.keyboard.press("Control+Enter")  # the keyboard way to save, from the note
    page.wait_for_function(
        "() => document.getElementById('toast').textContent.includes('Choose a line first')"
    )
    # The line the account already has changes nothing either.
    page.click(f'#panel .popt[data-line="{CASH}"]')
    page.wait_for_selector(f'#panel .popt.chosen[data-line="{CASH}"]')
    assert save_button(page).is_disabled()
    assert "This is the line the account already has." in page.inner_text("#panel .p-foot")
    assert page.input_value("#edit-note") == "a note typed before choosing any line"
    assert posts == []  # no request was sent
    decision = next(d for d in seeded_server.state.session.decisions if d.account.code == SALES)
    assert (decision.target_line_id, decision.status.value) == (CASH, "needs_review")
    # Another line turns Save on.
    other = page.query_selector("#panel .popt:not(.violates)")
    other.click()
    page.wait_for_selector("#panel .popt.chosen:not(.violates)")
    assert not save_button(page).is_disabled()
    assert posts == []
