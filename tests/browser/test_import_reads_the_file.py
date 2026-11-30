"""The import reads the file by itself (plan of 29 Nov, step 1, ADR 0016), in a real browser.

The made-up workbook has the layout of the firm's export seen on 29 Nov: no title over the
account codes, "DB LL" / "CR LL" / "DB Bal LL" / "CR Bal LL", a totals row with no label,
summary accounts on four levels, two worksheets, and a name ending 31DEC18.

* It imports with no choice made: New engagement asks for no date and no currency, the check
  screen states the worksheet, the period, the currency and the columns with what was
  checked, and Import is ready.
* A copy in which one figure is wrong asks: the columns open with one sentence naming the
  rows that do not add up, and Import stays off until something is changed.

No model is asked (``agent=False``). Synthetic data only."""

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")
from test_interrupt_and_resume import (
    Program,
    isolated_settings,  # noqa: F401 (the fixture that lets the server read its settings)
    program,  # noqa: F401 (the fixture: the program over a fresh private folder)
)

from conftest import check_file
from workbooks import firm_export, firm_rows, save, workbook

pytestmark = pytest.mark.browser

FILE = "TB made-up 31DEC18.xlsx"
NOT_IN_BALANCE = 'Worksheet "4 level": the debits do not equal the credits in LBP.'
"""The one thing that refuses a file (ADR 0018, decision 1)."""


def line(page: Any, part: str) -> str:
    return " ".join(page.inner_text(f"#cf-line-{part}").split())


def new_engagement_by_its_name(page: Any, url: str) -> None:
    """New engagement as an accountant fills it: the name (the code follows it), the year end
    and the preparer."""
    page.goto(url)
    page.wait_for_selector("#home:not(.hidden)")
    page.click("#new-engagement")
    page.wait_for_selector("#start:not(.hidden)")
    assert page.locator("#start input").count() == 4  # the year end, and no currency
    page.click("#f-entity")
    page.keyboard.type("Made-up Trading S.A.R.L.")
    assert page.input_value("#f-client") == "made-up-trading-s-a-r-l"
    page.fill("#f-year-end", "2018")  # the year alone is its last day
    page.fill("#f-reviewer", "Zeina")
    page.click("#eng-create")
    page.wait_for_selector("#import-view:not(.hidden)")


def test_the_firms_layout_imports_with_no_choice_made(
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    page.set_default_timeout(30_000)
    new_engagement_by_its_name(page, program.start(agent=False))
    check_file(page, firm_export(tmp_path / FILE))
    page.wait_for_selector("#confirm:not(.hidden)")
    assert line(page, "sheet") == (
        'Worksheet 4 level The worksheet "TB" also adds up, with fewer account levels; it is '
        "not read. Change"
    )
    assert line(page, "period") == (
        "Period 1 January 2018 to 31 December 2018 The period of this engagement. Change"
    )
    assert line(page, "currency") == "Currency LBP Named in the column titles Change"
    columns = line(page, "columns")
    assert columns.startswith(
        "Columns Account code A · Account name B (Account Name) · Debit F (DB Bal LL) · "
        "Credit G (CR Bal LL)"
    )
    assert "Columns D and E give the same balance on every row as F and G" in columns
    assert " ".join(page.inner_text("#cf-proof").split()) == (
        "Checked: 8 accounts read; debits equal credits; 26 summary accounts equal their "
        "sub-accounts and are not counted twice; the totals row equals the accounts."
    )
    assert page.locator("#confirm-card input:visible, #confirm-card select:visible").count() == 0
    assert page.is_enabled("#cf-import")  # nothing to choose: one click
    page.click("#cf-import")
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector('#tabs .tab[data-tab="none"]')
    assert page.inner_text("#eng-period") == "2018-01-01 to 2018-12-31"
    assert page.inner_text("#eng-ccy") == "LBP"
    page.click('#tabs .tab[data-tab="none"]')
    page.wait_for_selector('#rows .row[data-code="5120000001"]')
    assert page.locator("#rows .row").count() == 8  # the accounts, never a summary account


def test_a_file_that_is_not_in_balance_asks_and_says_so(
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    page.set_default_timeout(30_000)
    new_engagement_by_its_name(page, program.start(agent=False))
    rows = firm_rows()
    account = next(i for i, row in enumerate(rows) if row and row[0] == 5120000001)
    rows[account][5] = 300001
    check_file(page, save(workbook({"4 level": rows}), tmp_path / FILE))
    page.wait_for_selector("#confirm:not(.hidden)")
    asked = [" ".join(t.split()) for t in page.locator("#confirm-card .cf-wrong").all_inner_texts()]
    asked = [text for text in asked if text]
    assert asked == [NOT_IN_BALANCE]
    assert page.locator("#cf-proof").count() == 0  # nothing is said to be checked
    assert page.input_value('select[data-col="debit"]') == "5"  # the reading is still shown
    assert page.is_disabled("#cf-import")  # the import would be refused for the same reason
    page.select_option('select[data-col="debit"]', "3")  # a change: the server checks it again
    assert page.is_enabled("#cf-import")
