"""Importing a workbook with several worksheets, in a real browser, with no terminal step
(UI rule 8). Synthetic workbooks only, built in the test's temporary folder.

* The workbook an accountant really sends (a cover sheet first, the trial balance second under
  a title, an empty sheet, a hidden sheet): the import screen lists the four worksheets, opens
  on the trial balance with its columns recognised and its first rows shown; the accountant
  imports it, approves by group, decides the pinned account, signs off and downloads.
* Two worksheets that both look like a trial balance: nothing is chosen for the accountant and
  Import stays off until one is chosen.
* One signed balance column under unknown titles: the accountant chooses the columns and says
  which side a positive amount is on.

Run with ``uv run pytest -m browser tests/browser -q``."""

from pathlib import Path
from typing import Any

import pytest

playwright_api = pytest.importorskip("playwright.sync_api")
from test_upload_to_sign_off import (  # noqa: E402
    UNSURE,
    approve_every_group,
    decide_the_pinned_account,
    empty_server,  # noqa: F401 (the fixture: the program with a fake local model)
    isolated_settings,  # noqa: F401 (the fixture that lets the server read its settings)
    pinned_codes,
    sign_off_and_download,
)

from conftest import check_file, new_engagement  # noqa: E402
from workbooks import NOTES, multi_sheet, save, small_usd_rows, tb_rows, workbook  # noqa: E402

pytestmark = pytest.mark.browser

TODO = "#confirm-card .cf-todo"


def look_at(page: Any, file: Path) -> None:
    """In the open engagement: choose the file and wait for the screen that describes it."""
    check_file(page, file)
    page.wait_for_selector("#confirm:not(.hidden)")


def sheet_lines(page: Any) -> list[str]:
    return [" ".join(text.split()) for text in page.locator(".cf-sheet").all_inner_texts()]


def signed_small_usd() -> list[list[object]]:
    """The sample's accounts with one net balance each (credits negative), under titles the
    program does not know."""
    rows: list[list[object]] = [["Sample Trading SAL"], [], ["Ref", "Label", "Net"]]
    for code, name, debit, credit in small_usd_rows()[3:-1]:
        amount = str(debit) if debit else f"({credit})"
        rows.append([code, name, amount])
    return rows


def test_two_candidate_worksheets_then_signed_balances_then_the_whole_review(  # noqa: PLR0915
    page: Any,
    empty_server: str,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    page.set_default_timeout(30_000)

    # 1. Two worksheets look like a trial balance: nothing is chosen, Import is off.
    twice = save(
        workbook({"TB 2025": tb_rows(), "TB 2024": tb_rows(), "Notes": NOTES}),
        tmp_path / "two-candidates.xlsx",
    )
    new_engagement(page, empty_server, client="browser-upload")  # once, for the three files
    look_at(page, twice)
    assert page.inner_text("#confirm-card h1") == "Check the file before importing"
    assert sheet_lines(page) == [
        "TB 2025 Looks like a trial balance",
        "TB 2024 Looks like a trial balance",
        "Notes No trial balance table found",
    ]
    assert page.locator('input[name="cf-sheet"]:checked').count() == 0
    assert page.is_disabled("#cf-import")
    assert page.inner_text(TODO) == "Choose the worksheet that holds the trial balance."
    assert page.locator(".cf-preview").count() == 0
    page.check('input[name="cf-sheet"][value="1"]')
    page.wait_for_selector("#cf-line-columns")  # its figures add up: the columns are one line
    assert page.locator(TODO).count() == 0
    assert "debits equal credits" in page.inner_text("#cf-proof")
    assert page.is_disabled("#cf-import")  # the file does not say its currency
    page.fill("#cf-currency", "USD")
    assert page.is_enabled("#cf-import")
    page.click('[data-change="columns"]')
    page.wait_for_selector(".cf-preview")
    assert "Share capital" in page.inner_text(".cf-preview")
    page.click("#cf-back")  # nothing was imported: back to where the file is chosen
    page.wait_for_selector("#import-view:not(.hidden)")

    # 2. One balance column under unknown titles: the columns are found by what they hold,
    # and only the sign is asked (a file with the sign reversed adds up as well).
    signed = save(
        workbook({"Cover": NOTES, "Balances": signed_small_usd()}), tmp_path / "signed.xlsx"
    )
    look_at(page, signed)
    assert page.locator('input[name="cf-sheet"]:checked').count() == 0  # nothing proven
    page.check('input[name="cf-sheet"][value="1"]')
    page.wait_for_selector("#cf-header")
    # Nothing in this file says its period, and nothing needs to: it is the engagement's.
    assert " ".join(page.inner_text("#cf-line-period").split()) == (
        "Period 1 January 2025 to 31 December 2025 The period of this engagement. Change"
    )
    page.fill("#cf-currency", "USD")
    assert page.input_value("#cf-header") == "3"
    assert page.is_checked('input[name="cf-amounts"][value="balance"]')
    for field, column in (("code", "0"), ("name", "1"), ("balance", "2")):
        assert page.input_value(f'select[data-col="{field}"]') == column
    assert page.inner_text(TODO) == "Choose whether a positive amount is a debit or a credit."
    assert page.locator('input[name="cf-sign"]:checked').count() == 0
    assert page.is_disabled("#cf-import")
    page.check('input[name="cf-sign"][value="debit_positive"]')
    # The columns chosen are read by the server before the import: their control totals are
    # shown, and the import is tied to them (F-04).
    page.wait_for_selector("#cf-import:enabled")
    assert page.inner_text("#cf-totals").startswith("Control totals:")
    letters = " ".join(page.inner_text(".pv thead").split())
    assert letters == "A Account code B Account name C Balance"  # each column says its use
    page.click("#cf-back")
    page.wait_for_selector("#import-view:not(.hidden)")

    # 3. The workbook an accountant really sends, from the file to the signed statements.
    client_file = multi_sheet(tmp_path / "client-workbook.xlsx")
    look_at(page, client_file)
    sheet = " ".join(page.inner_text("#cf-line-sheet").split())
    assert sheet == "Worksheet TB 2025 The worksheet whose figures add up Change"
    page.fill("#cf-currency", "USD")
    page.click('[data-change="sheet"]')
    assert sheet_lines(page) == [
        "Cover No trial balance table found",
        "TB 2025 Looks like a trial balance",
        "Empty Empty",
        "Old notes No trial balance table found · Hidden in the workbook",
    ]
    assert page.is_checked('input[name="cf-sheet"][value="1"]')  # the one that adds up
    assert page.is_disabled('input[name="cf-sheet"][value="2"]')  # an empty sheet
    page.click('[data-change="columns"]')
    assert page.input_value("#cf-header") == "3"  # under the title row and a blank row
    for field, column in (("code", "0"), ("name", "1"), ("debit", "2"), ("credit", "3")):
        assert page.input_value(f'select[data-col="{field}"]') == column
    assert page.input_value('select[data-col="currency"]') == ""
    assert "Not in the file (USD is used)" in page.inner_text('select[data-col="currency"]')
    preview = page.inner_text(".cf-preview")
    assert "Share capital" in preview
    assert "50,000.00" in preview  # as it is in the file
    text = page.inner_text("#confirm-card")
    assert "client-workbook.xlsx" in text
    assert "Which statement line each account goes to is checked on the next screen." in text
    assert page.locator("#confirm-card .btn-accent").count() == 1
    assert page.inner_text("#cf-import") == "Import trial balance"
    page.click("#cf-import")
    page.wait_for_selector("#working:not(.hidden)")
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row")
    assert page.inner_text("#eng-entity") == "Sample Trading SAL"
    assert page.inner_text("#eng-file") == "client-workbook.xlsx"
    # The account-to-statement-line review, exactly as for a CSV: 19 accounts, one pinned.
    assert pinned_codes(page) == [UNSURE]
    assert "Approve group (" in page.inner_text("#rows")
    approve_every_group(page)
    decide_the_pinned_account(page)
    sign_off_and_download(page, tmp_path)  # checks the total assets, 135000.00, among others
    assert sorted(p.name for p in tmp_path.glob("*workbook.xlsx")) == ["client-workbook.xlsx"]
