"""The two-title-row Lebanese export on the import screen, in a real browser: a file whose
opening plus movement is not its closing balance gets no pre-selected amounts and says why;
the right file opens on the closing pair and the split code-and-name column, and imports.
Synthetic files only (``data/synthetic/layouts``)."""

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")
from test_interrupt_and_resume import (
    Program,
    isolated_settings,  # noqa: F401 (the fixture that lets the server read its settings)
    program,  # noqa: F401 (the fixture: the program over a fresh private folder)
)

from conftest import answer_what_is_asked, check_file, new_engagement

pytestmark = pytest.mark.browser

LAYOUTS = Path(__file__).parents[2] / "data" / "synthetic" / "layouts"


def chosen(page: Any, field: str) -> str:
    return str(page.input_value(f'#confirm-card select[data-col="{field}"]'))


def test_the_closing_pair_is_chosen_only_when_the_figures_roll_forward(
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
) -> None:
    page.set_default_timeout(30_000)
    new_engagement(page, program.start(agent=False), client="two-rows")
    check_file(page, LAYOUTS / "tb_two_row_header_bad_roll_forward.csv")
    page.wait_for_selector("#confirm:not(.hidden)")
    assert "does not equal the closing balance on row 6" in page.inner_text(
        "#confirm-card .cf-note"
    )
    assert page.locator("#confirm-card .cf-wrong:text('row 6')").count() == 0  # said once
    assert (chosen(page, "debit"), chosen(page, "credit")) == ("", "")
    assert page.is_disabled("#cf-import")

    page.click("#cf-back")
    check_file(page, LAYOUTS / "tb_two_row_header.csv")
    page.wait_for_selector("#confirm:not(.hidden)")
    assert page.locator("#confirm-card .cf-note").count() == 0
    # The figures roll forward and add up: the columns are one line, and Change shows them.
    columns = " ".join(page.inner_text("#cf-line-columns").split())
    assert "Account code and name A" in columns
    assert "Debit F (End Balance · Debit) · Credit G (End Balance · Credit)" in columns
    assert "debits equal credits" in page.inner_text("#cf-proof")
    page.click('[data-change="columns"]')
    picks = [chosen(page, f) for f in ("code", "name", "debit", "credit", "currency")]
    assert picks == ["0", "0", "5", "6", ""]
    option = page.inner_text('#confirm-card select[data-col="debit"] option[value="5"]')
    assert option == "F · End Balance · Debit"
    assert "Account code and name" in page.inner_text("#confirm-card table.pv thead")
    answer_what_is_asked(page)
    page.click("#cf-import")  # no AI: every account waits for a line, read from the closing pair
    page.wait_for_selector('#tabs .tab[data-tab="none"]')
    page.click('#tabs .tab[data-tab="none"]')
    page.wait_for_selector('#rows .row[data-code="21300000"]')
    assert "Dr 70000.00" in page.inner_text('#rows .row[data-code="21300000"]')
