"""The question screen in a real browser, with no AI configured (the default): a starter
question brings the looked-up figures, the page says why there is no wording, the Document
Map opens a part of the statements, and nothing in the review changes.
Run with ``uv run pytest -m browser tests/browser -q``."""

from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")
from conftest import Served

pytestmark = pytest.mark.browser


def test_a_starter_question_shows_the_figures_and_says_the_ai_is_off(
    page: Any, seeded_server: Served
) -> None:
    page.goto(seeded_server.url)
    page.wait_for_selector("#rows .row")
    waiting = page.inner_text("#nav-badge")
    page.click("#nav-ask")
    page.wait_for_selector("#ask-starters .btn")
    assert page.is_hidden("#queue-view")
    assert page.is_hidden("#tabs")  # the account tabs belong to Data only
    assert "the AI only words the answer" in page.inner_text("#guide")
    page.click('#ask-starters .btn:has-text("Which checks are not OK yet?")')
    page.wait_for_selector(".ask-card .ask-table")
    card = page.inner_text(".ask-card")
    assert "Which checks are not OK yet?" in card
    assert "AUDIT ANALYSIS" in card.upper()
    assert "Figures only" in card
    assert "The AI is switched off on this computer" in card
    assert "Checks before sign-off" in card
    assert "not OK yet" in card  # the seeded review is unfinished
    assert "A suggestion to check" not in card  # no AI wording, so nothing to call a suggestion
    page.click(".ask-steps summary")
    assert "Read the checks before sign-off" in page.inner_text(".ask-steps")
    # A typed question, sent with Enter.
    page.fill("#ask-input", "Which balances look unusual?")
    page.press("#ask-input", "Enter")
    # While the question is being answered the newest card is the "Looking up the figures"
    # one: wait for the answer itself (a card with who answered), not for a second card.
    page.wait_for_function(
        "() => { const cards = document.querySelectorAll('.ask-card');"
        " return cards.length === 2 && cards[0].querySelector('.ask-meta') !== null; }"
    )
    newest = page.inner_text(".ask-card >> nth=0")
    assert "Which balances look unusual?" in newest
    assert "Balances a deterministic test picked out" in newest
    assert page.input_value("#ask-input") == ""
    # The technical record lists both questions' steps.
    page.click("#ask-record-button")
    page.wait_for_selector("#ask-record table")
    record = page.inner_text("#ask-record")
    assert "checks" in record
    assert "unusual_balances" in record
    # Asking changed nothing: the same number of accounts still waits.
    page.click("#nav-queue")
    page.wait_for_selector("#rows .row")
    assert page.inner_text("#nav-badge") == waiting
    assert page.is_visible("#tabs")


def test_issues_and_the_document_map_open_their_part_of_the_statements(
    page: Any, seeded_server: Served
) -> None:
    page.goto(seeded_server.url)
    page.wait_for_selector("#rows .row")
    page.click("#nav-issues")
    page.wait_for_selector("#release-view .gates li")
    assert "active" in (page.get_attribute("#nav-issues", "class") or "")
    assert page.inner_text("#nav-issues-badge").isdigit()
    assert page.is_visible("#nav-issues-badge")  # something is still to settle
    assert page.inner_text(".docmap-title") == "Document Map"
    assert page.inner_text(".docmap-status").startswith("To settle before sign-off: ")
    entries = page.eval_on_selector_all(".docmap li button", "els => els.map(e => e.textContent)")
    assert entries == [
        "Statements",
        "Checks before sign-off",
        "Large changes since last year",
        "Sign-off",
    ]
    page.click('.docmap li button:text-is("Sign-off")')
    assert "active" in (page.get_attribute('.docmap [data-doc="doc-signoff"]', "class") or "")
    assert page.is_visible("#so-button")
    page.click("#nav-release")
    assert "active" in (page.get_attribute("#nav-release", "class") or "")
