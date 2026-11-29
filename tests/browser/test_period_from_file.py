"""The period comes from the trial balance (ADR 0015), in a real browser with no terminal step.

The whole path with a file whose heading has the date is ``test_engagement_flow``: Home, New
engagement with a client and no dates, the period already filled in, the review, the
sign-off, Home, Start next period, the following year's file, "Same as last period". Here:

* a file with no date: the import stays off, the cursor waits in To, ``2022`` is typed, and
  Enter imports;
* "Start next period" with the wrong year's file: both periods are named, nothing is chosen,
  and the accountant picks one;
* every typed form of ``tests/typed_dates.json``, read by the page as the server reads it.

Synthetic data only; the model is the fake local server of ``test_upload_to_sign_off``."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

playwright_api = pytest.importorskip("playwright.sync_api")
from test_engagement_flow import (  # noqa: E402
    home_shows_the_signed_period,
    import_the_sample,
    review_everything,
    start_the_next_period,
)
from test_interrupt_and_resume import (  # noqa: E402
    CLIENT,
    ENTITY,
    Program,
    isolated_settings,  # noqa: F401 (autouse here too: the server reads the environment)
    program,  # noqa: F401 (the fixture: the program over a fresh private folder)
    read_the_statements_and_sign,
)

from conftest import FIXTURE, check_file, new_engagement, sample_for  # noqa: E402

pytestmark = pytest.mark.browser

TABLE = json.loads((Path(__file__).parents[1] / "typed_dates.json").read_text(encoding="utf-8"))
MONTHS = [date(2000, month, 1).strftime("%B") for month in range(1, 13)]
NOT_FOUND = "Not found in the file. Type the year."


def no_date_file(folder: Path) -> Path:
    """The synthetic sample without its heading, under a name that says nothing either."""
    lines = FIXTURE.read_text(encoding="utf-8").splitlines(keepends=True)
    assert "31/12/2025" in lines[0]
    path = folder / "export.csv"
    path.write_text("".join(lines[2:]), encoding="utf-8", newline="")
    return path


def in_words(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{int(day)} {MONTHS[int(month) - 1]} {year}"


def period_fields(page: Any) -> tuple[str, str]:
    return page.input_value("#cf-from"), page.input_value("#cf-to")


def look_at_the_file_with_no_date(page: Any, folder: Path) -> None:
    check_file(page, no_date_file(folder))
    page.wait_for_selector("#confirm:not(.hidden)")
    assert page.inner_text("#cf-period-note") == NOT_FOUND


def test_a_file_with_no_date_waits_for_the_year_and_enter_imports(
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    page.set_default_timeout(30_000)
    new_engagement(page, program.start(), client=CLIENT, entity=ENTITY)
    assert page.inner_text("#eng-period") == "Period not set yet"
    look_at_the_file_with_no_date(page, tmp_path)
    assert period_fields(page) == ("", "")
    assert page.is_disabled("#cf-import")  # off until the period is valid
    assert page.evaluate("document.activeElement.id") == "cf-to"  # the cursor waits in To
    assert page.locator("input[type=date]").count() == 0  # no calendar anywhere on the page
    assert page.inner_text("label:has(#cf-from)").startswith("From")  # visible labels
    assert page.inner_text("label:has(#cf-to)").startswith("To")
    assert page.is_hidden("#cf-period-problem")  # nothing typed yet: no error either
    # By keyboard alone: the year, four keystrokes, is the whole year.
    page.keyboard.type("2022")
    page.wait_for_selector("#cf-import:enabled")
    assert page.inner_text("#cf-from-words") == "1 January 2022"
    assert page.inner_text("#cf-to-words") == "31 December 2022"
    page.keyboard.press("Enter")  # Enter does what the import button does
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row")
    assert page.inner_text("#eng-period") == "2022-01-01 to 2022-12-31"


def test_a_date_is_typed_fast_and_read_as_the_server_reads_it(  # noqa: PLR0915 (one screen)
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    page.set_default_timeout(30_000)
    new_engagement(page, program.start(agent=False), client=CLIENT, entity=ENTITY)
    look_at_the_file_with_no_date(page, tmp_path)
    rules = page.evaluate("fetch('/api/status').then(() => new Date().getFullYear() + 1)")
    assert rules == TABLE["last_year"], "the table is written for this year: update it"
    # Every form of the table, in the field it is for.
    for case in TABLE["dates"]:
        field = case["field"]
        page.fill("#cf-from", "")
        page.fill("#cf-to", "")
        page.fill(f"#cf-{field}", case["typed"])
        words = page.inner_text(f"#cf-{field}-words")
        problem = page.inner_text(f"#cf-{field}-problem")
        if case["date"] is not None:
            assert (words, problem) == (in_words(case["date"]), ""), case
        elif case["typed"].strip():
            which = "start" if field == "from" else "end"
            assert words == "", case
            assert problem.startswith(f"The {which} of the period is not a date"), case
            assert page.is_disabled("#cf-import"), case
        else:
            assert (words, problem) == ("", ""), case
    # Digits typed one after the other get their separators; leaving the field writes the
    # date out in full and gives it its start.
    page.fill("#cf-from", "")
    page.fill("#cf-to", "")
    page.click("#cf-to")
    page.keyboard.type("31122022")
    assert page.input_value("#cf-to") == "31/12/2022"
    page.fill("#cf-to", "")
    page.click("#cf-to")
    page.keyboard.type("311222")
    assert page.input_value("#cf-to") == "31/12/22"
    page.fill("#cf-to", "")
    page.keyboard.type("1/2/2022")  # typed with its own separators: left as typed
    assert page.input_value("#cf-to") == "1/2/2022"
    assert page.inner_text("#cf-to-words") == "1 February 2022"
    page.fill("#cf-to", "")
    page.keyboard.type("311222")
    page.keyboard.press("Tab")
    assert period_fields(page) == ("01/01/2022", "31/12/2022")
    assert page.inner_text("#cf-to-words") == "31 December 2022"
    # A year alone in To fills both fields, whatever From held.
    page.fill("#cf-from", "01/07/2021")
    page.fill("#cf-to", "")
    page.click("#cf-to")
    page.keyboard.type("2023")
    page.keyboard.press("Tab")
    assert period_fields(page) == ("01/01/2023", "31/12/2023")
    # A swapped day and month is seen in words before the import.
    page.fill("#cf-to", "03/04/2023")
    assert page.inner_text("#cf-to-words") == "3 April 2023"
    # From after To: one plain sentence, and the import stays off.
    page.fill("#cf-from", "01/01/2024")
    page.wait_for_selector("#cf-import:disabled")
    assert page.inner_text("#cf-period-problem") == (
        "The period must start before it ends. Check the two dates."
    )
    # Enter does nothing while the period is not valid.
    page.press("#cf-from", "Enter")
    assert page.is_visible("#confirm")
    assert page.is_hidden("#working")


def test_start_next_period_with_the_wrong_years_file(
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    page.set_default_timeout(30_000)
    url = program.start()
    new_engagement(page, url, client=CLIENT, entity=ENTITY)
    import_the_sample(page)
    review_everything(page)
    read_the_statements_and_sign(page)
    home_shows_the_signed_period(page)
    start_the_next_period(page)  # expects 1 January 2026 to 31 December 2026
    # Last year's file again: both periods are named and nothing is chosen.
    check_file(page, FIXTURE)
    page.wait_for_selector("#confirm:not(.hidden)")
    assert page.inner_text("#cf-period-note") == (
        "This engagement is for 1 January 2026 to 31 December 2026, but the file says "
        "1 January 2025 to 31 December 2025. Choose the period this file is for."
    )
    assert period_fields(page) == ("", "")
    assert page.is_disabled("#cf-import")
    offered = page.eval_on_selector_all(
        "#cf-period-choices button", "els => els.map(e => e.textContent)"
    )
    assert offered == [
        "Use 1 January 2026 to 31 December 2026",
        "Use 1 January 2025 to 31 December 2025",
    ]
    # The file's own period is last year's, already signed: said here, not at the sign-off.
    page.click('#cf-period-choices button[data-period-end="2025-12-31"]')
    page.wait_for_selector("#cf-period-problem:not(:empty)")
    assert period_fields(page) == ("01/01/2025", "31/12/2025")
    assert page.inner_text("#cf-period-problem").startswith(
        "The period ending 31 December 2025 is already signed off for this client."
    )
    assert page.is_disabled("#cf-import")
    page.click('#cf-period-choices button[data-period-end="2026-12-31"]')
    page.wait_for_selector("#cf-import:enabled")
    assert period_fields(page) == ("01/01/2026", "31/12/2026")
    page.click("#cf-back")
    page.wait_for_selector("#import-view:not(.hidden)")
    # A file that says nothing: the expected period is used, and the screen says so.
    check_file(page, no_date_file(tmp_path))
    page.wait_for_selector("#confirm:not(.hidden)")
    assert page.inner_text("#cf-period-note") == (
        "Not found in the file. The period of this engagement is used."
    )
    assert period_fields(page) == ("01/01/2026", "31/12/2026")
    assert page.is_enabled("#cf-import")
    page.click("#cf-back")
    page.wait_for_selector("#import-view:not(.hidden)")
    # The right year's file agrees: shown, with no extra click.
    check_file(page, sample_for(2026, tmp_path))
    page.wait_for_selector("#confirm:not(.hidden)")
    assert page.inner_text("#cf-period-note") == "Found in the file's heading"
    assert period_fields(page) == ("01/01/2026", "31/12/2026")
    assert page.locator("#cf-period-choices").count() == 0
    assert page.is_enabled("#cf-import")
