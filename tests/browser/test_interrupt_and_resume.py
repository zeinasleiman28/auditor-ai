"""The pilot path in a real browser, with no terminal step (increment 7, step 8, UI rule 8):
upload the synthetic sample, decide half the accounts, close the program in the middle, start
it again, continue the review, finish it, read the draft statements and the checks, sign off,
download the Excel file and the run summary, and start a new trial balance.

The model is the fake local server of ``test_upload_to_sign_off``. Every screen on the way is
also saved as a PNG under ``Claude outputs/overnight-1/`` (ignored by git), so a person can
look at what the accountant sees. Run with ``uv run pytest -m browser tests/browser -q``."""

import io
import os
import shutil
import tempfile
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from auditor_ai import cli
from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping import local_client as local_client_module

playwright_api = pytest.importorskip("playwright.sync_api")
from test_upload_to_sign_off import ENV, TRUTH, UNSURE, FakeLocalModel, wait_toast  # noqa: E402

from conftest import (  # noqa: E402
    FIXTURE,
    REPO,
    ServerThread,
    check_file,
    confirm_import,
    free_port,
    new_engagement,
    wait_until_up,
)

pytestmark = pytest.mark.browser

SHOTS = REPO / "Claude outputs" / "overnight-1"
CLIENT = "pilot-demo"
ENTITY = "Sample Trading SAL"


def shot(page: Any, name: str) -> None:
    """Save what is on screen now, for the review of the screens (not an assertion)."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=False)


class Program:
    """``auditor-ai serve --agent`` with no file, as the desktop launcher starts it. It can be
    stopped and started again over the same private folder: a new port and a new key each time,
    as on the firm's machine."""

    def __init__(self) -> None:
        self.thread: ServerThread | None = None

    def start(self, *, agent: bool = True) -> str:
        port = free_port()
        thread = ServerThread()
        out, err = io.StringIO(), io.StringIO()
        argv = ["serve", "--no-browser", "--port", str(port)]
        if agent:
            argv.append("--agent")
        thread.start(lambda: cli.main(argv, out=out, err=err, runner=thread.runner))
        wait_until_up(port)
        self.thread = thread
        line = next(x for x in out.getvalue().splitlines() if x.startswith("Review queue: "))
        return line.removeprefix("Review queue: ")

    def stop(self) -> None:
        if self.thread is not None:
            self.thread.stop()
            self.thread = None


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """As in ``test_upload_to_sign_off``: the server reads the environment while the test
    runs, so the suite-wide fixture that deletes every ``AUDITOR_AI_*`` variable is replaced."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def program() -> Iterator[Program]:
    """A fresh private folder, the local backend on the fake model, and the program."""
    folder = Path(tempfile.mkdtemp(prefix="auditor-ai-pilot-"))
    saved = {key: os.environ.get(key) for key in ENV}
    os.environ["AUDITOR_AI_PRIVATE_DATA_DIR"] = str(folder)
    os.environ["AUDITOR_AI_LLM_BACKEND"] = "local"
    os.environ["AUDITOR_AI_LOCAL_LLM_MODEL"] = "fake"
    get_settings.cache_clear()
    real_opener = local_client_module._HTTP_ONLY
    local_client_module._HTTP_ONLY = FakeLocalModel()  # type: ignore[assignment]
    running = Program()
    yield running
    running.stop()
    local_client_module._HTTP_ONLY = real_opener
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()
    shutil.rmtree(folder, ignore_errors=True)


def upload(page: Any, url: str, *, first: bool = True) -> None:
    if first:
        page.goto(url)
        page.wait_for_selector("#home:not(.hidden)")
        shot(page, "01-home")
    new_engagement(page, url, client=CLIENT, entity=ENTITY)
    if first:
        shot(page, "02-engagement-open-import-the-trial-balance")
    check_file(page, FIXTURE)
    confirm_import(page)
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row")


def counts(page: Any) -> dict[str, int]:
    return {
        tab.get_attribute("data-tab"): int(tab.query_selector("b").inner_text())
        for tab in page.query_selector_all("#tabs .tab")
    }


def approve_groups(page: Any, at_most: int | None = None) -> int:
    done = 0
    while page.query_selector("#rows button[data-group]") is not None:
        if at_most is not None and done >= at_most:
            break
        group = page.query_selector("#rows button[data-group]")
        title = group.get_attribute("data-title")
        group.click()
        wait_toast(page, f"approved under {title}")
        page.wait_for_selector(f'#rows button[data-title="{title}"]', state="detached")
        done += 1
    return done


def decide_half_then_lose_the_program(page: Any, program: Program) -> dict[str, int]:
    """Upload, decide about half the accounts, then the black window is closed."""
    upload(page, program.start())
    shot(page, "03-review-queue")
    total = counts(page)["all"]
    assert total == 19
    page.click('#rows .row[data-code="622"]')
    page.keyboard.press("e")
    page.wait_for_selector("#pick-q")
    page.fill("#edit-note", "Rent classified as other operating expense for this demonstration")
    page.click('#panel .popt[data-line="pl.other_expense_by_function"]')
    page.click('button[data-act="save-edit"]')
    wait_toast(page, "622 changed")
    approve_groups(page, at_most=6)
    before = counts(page)
    assert 6 <= before["approved"] < total
    assert before["check"] > 0  # the review is unfinished
    shot(page, "04-review-half-done")
    program.stop()
    page.click("#rows .row")  # the page asks for the account: nothing answers
    page.wait_for_selector("#offline:not(.hidden)")
    banner = page.inner_text("#offline-text")
    assert "Your decisions are saved" in banner
    assert "lost" not in banner.replace("lost its connection", "")
    shot(page, "05-connection-lost-work-saved")
    return before


def continue_after_a_restart(page: Any, program: Program, before: dict[str, int]) -> None:
    """The program is started again: a new key, the same private folder."""
    page.goto(program.start())
    page.wait_for_selector("#home-open:not(.hidden)")
    card = page.inner_text("#home-open")
    assert "Open engagement" in card  # shown on Home, above the clients
    assert f"{ENTITY}, 2025-01-01 to 2025-12-31" in card
    assert "Every decision made so far is saved." in card
    assert page.locator("#home .btn-accent").count() == 1  # one primary: continue
    assert page.inner_text("#home .btn-accent") == "Continue"
    assert page.is_disabled("#new-engagement")  # one engagement at a time
    assert "Continue or discard the open engagement first." in page.inner_text("#home")
    assert page.is_hidden("#start")  # no upload form over an unfinished review
    shot(page, "06-open-engagement-on-home")
    page.click("#saved-continue")
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row")
    assert counts(page) == before  # every decision is back
    page.click('#tabs .tab[data-tab="approved"]')
    page.click('#rows .row[data-code="622"]')
    page.wait_for_selector('#panel .p-title .code:text-is("622")')
    assert "Rent classified as other operating expense" in page.inner_text("#panel")
    page.click('#tabs .tab[data-tab="check"]')
    assert page.inner_text("#eng-entity") == ENTITY
    shot(page, "07-review-continued")


def finish_the_review(page: Any) -> None:
    """The remaining groups, then the account the AI was unsure about."""
    approve_groups(page)
    page.click(f'#rows .row[data-code="{UNSURE}"]')
    page.wait_for_selector(f'#panel .p-title .code:text-is("{UNSURE}")')
    shot(page, "08-account-ai-unsure")
    page.keyboard.press("a")
    wait_toast(page, f"{UNSURE} approved")
    page.wait_for_selector("#rows .row", state="detached")
    assert "Nothing left to check here." in page.inner_text("#rows")
    shot(page, "09-nothing-left-to-check")


def read_the_statements_and_sign(page: Any) -> None:
    """The draft statements and the checks, before anything is signed; then the sign-off."""
    page.click("#nav-release")
    page.wait_for_selector("#so-button:not([disabled])")
    draft = page.inner_text("#release-view")
    assert "draft, not signed yet" in draft.lower()
    assert "Statement of financial position" in draft
    assert "135000.00" in draft
    chips = [
        chip.text_content().strip()
        for chip in page.query_selector_all("#release-view .gates .chip")
    ]
    assert chips
    assert set(chips) == {"OK"}
    assert page.locator("#release-view .btn-accent").count() == 1
    page.click('#release-view .fs-row summary:has-text("Cash and cash equivalents")')
    shot(page, "10-draft-statements-and-checks")
    page.fill("#so-name", "Zeina")
    page.check("#so-confirm")
    page.evaluate("document.getElementById('so-button').scrollIntoView()")
    shot(page, "11-sign-off-box")
    page.click("#so-button")
    page.wait_for_selector("#release-view .locked")
    page.wait_for_selector('#release-view .fs-head .chip:text-is("Signed")')
    assert page.locator("#release-view .btn-accent").count() == 1
    # The result and its downloads are in view at once: the sign-off box was at the bottom.
    box = page.locator("#so-download").bounding_box()
    assert box is not None
    assert 0 <= box["y"] < page.viewport_size["height"]
    assert page.inner_text("#guide").startswith("These statements are signed off.")
    shot(page, "12-signed-results")


def download_both_files(page: Any, tmp_path: Path) -> None:
    with page.expect_download() as excel:
        page.click("#so-download")
    assert excel.value.suggested_filename == f"statements-{CLIENT}-2025-12-31.xlsx"
    workbook = tmp_path / excel.value.suggested_filename
    excel.value.save_as(str(workbook))
    assert workbook.read_bytes().startswith(b"PK")
    book = load_workbook(workbook, data_only=True)
    values = {
        row[1]: Decimal(str(row[2]))
        for sheet in book.worksheets[1:3]
        for row in sheet.iter_rows(min_row=2, values_only=True)
        if row[1] and isinstance(row[2], (int, float))
    }
    assert values["sofp.assets"] == Decimal("135000")
    assert values["sofp.liabilities"] == Decimal("31000")
    assert values["sofp.equity_including_profit"] == Decimal("104000")
    assert values["pl.profit_loss"] == Decimal("44000")
    assert values["pl.other_expense_by_function"] == Decimal("8000")
    mapping = next(row for row in book["Mappings"].values if row[0] == "622")
    assert mapping[2:4] == ("pl.other_expense_by_function", "approved")
    book.close()
    wait_toast(page, "Excel file downloaded")
    with page.expect_download() as summary:
        page.click("#so-summary")
    assert summary.value.suggested_filename == "run-summary.txt"
    report = tmp_path / "run-summary.txt"
    summary.value.save_as(str(report))
    text = report.read_text(encoding="utf-8")
    assert "Accounts: 19" in text
    assert "Suggestions changed by the accountant: 1" in text
    for private in (ENTITY, "Sample", CLIENT, "tb_small_usd", "Zeina", "135000", "2025"):
        assert private not in text, private
    wait_toast(page, "Run summary downloaded")


def start_the_next_trial_balance(page: Any) -> None:
    """With no restart: Home again, the signed period listed, the signed client offered,
    nothing left over."""
    assert page.inner_text("#so-new") == "Go to Home"
    page.click("#so-new")
    page.wait_for_selector("#home table")
    assert page.is_hidden("#home-open")  # signed: nothing is left to continue
    row = " ".join(page.inner_text("#home tbody tr").split())
    assert row.startswith(f"{ENTITY} {CLIENT} 31 December 2025 Zeina")
    page.click(f'#home button[data-home-client="{CLIENT}"]')
    period = " ".join(page.inner_text("#home .home-periods").split())
    assert period.startswith("Period ending 31 December 2025 Signed by Zeina on ")
    assert page.inner_text(f'#home button[data-next-client="{CLIENT}"]') == "Start next period"
    shot(page, "13a-home-after-sign-off")
    page.click("#new-engagement")
    page.wait_for_selector("#start:not(.hidden)")
    assert page.input_value("#f-reviewer") == "Zeina"  # remembered on this computer
    options = page.eval_on_selector_all("#f-known option", "els => els.map(e => e.textContent)")
    assert options == [
        "New client",
        f"{ENTITY} ({CLIENT}), last signed off for the year ending 2025-12-31",
    ]
    assert page.input_value("#f-entity") == ""  # nothing is filled in by itself
    assert page.inner_text("#eng-entity") == "Loading"  # nothing of the signed review remains
    assert page.query_selector("#rows .row") is None
    assert not page.evaluate("document.getElementById('f-client').readOnly")
    page.select_option("#f-known", CLIENT)
    assert page.input_value("#f-entity") == ENTITY
    assert page.input_value("#f-client") == CLIENT
    assert page.locator("#f-currency").count() == 0  # the currency is read from the file
    # The code of a client signed off before cannot be edited: one different character would
    # be a new client, and last period's choices would be lost.
    assert page.evaluate("document.getElementById('f-client').readOnly")
    assert page.is_visible("#f-client-note")
    assert page.locator("#start input[type=date]").count() == 0  # no calendar
    assert page.inner_text("#eng-lead").startswith("Enter the client and its year end once.")
    shot(page, "13-new-engagement-known-client")
    # "Start next period" opens the same dialog with the client chosen. The year end is
    # filled in and the period expected is named: from the day after the last signed period
    # end to one year later.
    page.click("#start-cancel")
    page.wait_for_selector("#start", state="hidden")
    page.click(f'#home button[data-next-client="{CLIENT}"]')
    page.wait_for_selector("#start:not(.hidden)")
    assert page.input_value("#f-known") == CLIENT
    assert page.input_value("#f-entity") == ENTITY
    assert page.input_value("#f-client") == CLIENT
    assert page.evaluate("document.getElementById('f-client').readOnly")
    assert page.inner_text("#eng-lead").startswith(
        "The next period for this client: 1 January 2026 to 31 December 2026."
    )
    assert page.locator("#start input[type=date]").count() == 0
    assert page.input_value("#f-year-end") == "31/12/2026"
    assert page.locator("#f-currency").count() == 0  # the currency is read from the file
    assert page.input_value("#f-reviewer") == "Zeina"
    shot(page, "13b-start-next-period")
    a_period_already_signed_is_refused_where_the_period_is_confirmed(page)


def a_period_already_signed_is_refused_where_the_period_is_confirmed(page: Any) -> None:
    """The period already signed is refused on the screen that checks the file, not at
    sign-off. The file is no longer read for its period (ADR 0018, decision 5): last year's
    file is shown under the engagement's period, and changing the period to the signed one
    says it is signed and keeps the import off."""
    page.click("#eng-create")
    page.wait_for_selector("#import-view:not(.hidden)")
    check_file(page, FIXTURE)
    page.wait_for_selector("#confirm:not(.hidden)")
    assert " ".join(page.inner_text("#cf-line-period").split()) == (
        "Period 1 January 2026 to 31 December 2026 The period of this engagement. Change"
    )
    assert page.locator("#cf-period-choices").count() == 0  # the file's own date is not read
    page.click('[data-change="period"]')
    page.fill("#cf-from", "01/01/2025")
    page.fill("#cf-to", "31/12/2025")
    page.wait_for_selector("#cf-period-problem:not(:empty)")
    assert page.inner_text("#cf-period-problem").startswith(
        "The period ending 31 December 2025 is already signed off for this client."
    )
    assert page.is_disabled("#cf-import")


def test_the_pilot_path_survives_the_program_being_closed_in_the_middle(
    page: Any, program: Program, tmp_path: Path
) -> None:
    page.set_default_timeout(30_000)
    before = decide_half_then_lose_the_program(page, program)
    continue_after_a_restart(page, program, before)
    finish_the_review(page)
    read_the_statements_and_sign(page)
    download_both_files(page, tmp_path)
    start_the_next_trial_balance(page)


def test_an_unfinished_review_can_be_discarded_after_one_question(
    page: Any, program: Program
) -> None:
    page.set_default_timeout(30_000)
    upload(page, program.start(), first=False)
    approve_groups(page, at_most=1)
    program.stop()
    page.goto(program.start())
    page.wait_for_selector("#home-open:not(.hidden)")
    page.click("#saved-discard")
    page.wait_for_selector("#unfinished:not(.hidden)")
    question = page.inner_text("#unfinished-card")
    assert "Discard this engagement?" in question
    assert "The decisions made in it will be lost." in question
    assert page.locator("#unfinished .btn-accent").count() == 0  # no primary on a destructive ask
    shot(page, "14-discard-question")
    page.click("#saved-keep")  # "No, keep it": the offer is back, nothing was deleted
    page.wait_for_selector("#unfinished", state="hidden")
    assert "Open engagement" in page.inner_text("#home-open")
    page.click("#saved-discard")
    page.click("#saved-discard-yes")
    page.wait_for_selector("#new-engagement:not([disabled])")
    assert page.is_hidden("#unfinished")
    assert page.is_hidden("#home-open")
    page.reload()
    page.wait_for_selector("#home:not(.hidden)")
    page.wait_for_selector("#new-engagement:not([disabled])")
    assert page.is_hidden("#home-open")


def test_an_engagement_with_no_trial_balance_is_still_open_after_a_restart(
    page: Any, program: Program
) -> None:
    page.set_default_timeout(30_000)
    new_engagement(page, program.start(), client=CLIENT, entity=ENTITY)
    program.stop()  # closed before any file was imported
    page.goto(program.start())
    page.wait_for_selector("#home-open:not(.hidden)")
    card = page.inner_text("#home-open")
    assert f"{ENTITY}, 2025-01-01 to 2025-12-31" in card  # the year end typed in the dialog
    assert "No trial balance has been imported in it yet." in card
    assert page.inner_text("#home .btn-accent") == "Continue"
    page.click("#saved-continue")
    page.wait_for_selector("#import-view:not(.hidden)")
    assert page.inner_text("#eng-entity") == ENTITY
    assert page.inner_text("#eng-period") == "2025-01-01 to 2025-12-31"
    # Home, from the open engagement: it is left as it is and waits there.
    page.click("#go-home")
    page.wait_for_selector("#home-open:not(.hidden)")
    page.click("#saved-discard")
    page.wait_for_selector("#unfinished:not(.hidden)")
    assert "No trial balance was imported in it, so no decision is lost." in page.inner_text(
        "#unfinished-card"
    )
    page.click("#saved-discard-yes")
    page.wait_for_selector("#new-engagement:not([disabled])")
    assert page.is_hidden("#home-open")


def test_manual_review_without_a_model(page: Any, program: Program, tmp_path: Path) -> None:
    """The usable fallback when the local model is unavailable; no model is called."""
    broken = tmp_path / "broken.csv"
    broken.write_text("code,name,debit,credit\n512,Bank,wrong,0\n", encoding="utf-8")
    new_engagement(page, program.start(agent=False), client=CLIENT, entity=ENTITY)
    check_file(page, broken)
    # The titles are fine; the bad amount is found before the import, named by its row, and
    # the import stays off.
    page.wait_for_selector("#confirm:not(.hidden)")
    assert "Row 2: the debit is not an amount" in page.inner_text("#confirm-card")
    assert page.is_disabled("#cf-import")
    page.click("#cf-back")
    page.wait_for_selector("#import-view:not(.hidden)")
    check_file(page, FIXTURE)
    confirm_import(page)
    page.wait_for_selector("#tabs .tab.active")
    page.click('#tabs .tab[data-tab="none"]')
    for index, (code, line) in enumerate(TRUTH.items()):
        page.click(f'#rows .row[data-code="{code}"]')
        page.keyboard.press("e")
        page.wait_for_selector("#pick-q")
        page.fill("#edit-note", "Checked against the synthetic reference mapping")
        page.click(f'#panel .popt[data-line="{line}"]')
        page.click('button[data-act="save-edit"]')
        wait_toast(page, f"{code} changed")
        if index == 7:
            program.stop()
            page.goto(program.start(agent=False))
            page.wait_for_selector("#saved-continue")
            page.click("#saved-continue")
            page.wait_for_selector("#tabs .tab.active")
            assert counts(page)["approved"] == 8
            page.click('#tabs .tab[data-tab="none"]')
    read_the_statements_and_sign(page)
    with page.expect_download() as download:
        page.click("#so-download")
    target = tmp_path / "manual.xlsx"
    download.value.save_as(str(target))
    book = load_workbook(target, data_only=True)
    mappings = {row[0]: row[2] for row in list(book["Mappings"].values)[1:]}
    assert mappings == TRUTH
    values = {row[1]: row[2] for row in book.worksheets[1].values if row[1]}
    assert Decimal(str(values["sofp.assets"])) == Decimal("135000")
    assert Decimal(str(values["sofp.liabilities"])) + Decimal(
        str(values["sofp.equity_including_profit"])
    ) == Decimal("135000")
    book.close()
