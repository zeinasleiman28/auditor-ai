"""Browser checks for account mapping and optional sign-off in an existing review."""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from auditor_ai.synthetic import load_truth

playwright_errors = pytest.importorskip("playwright._impl._errors")

pytestmark = pytest.mark.browser

Served = Any  # tests/browser/conftest.py::Served (url, token, port, state)
REPO = Path(__file__).parents[2]
PRIVATE = REPO / "data" / "private"
CLIENT = "browser-demo"


def open_queue(page: Any, served: Served) -> None:
    page.goto(served.url)
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row, #rows .empty-state")


def tab_counts(page: Any) -> dict[str, int]:
    counts = {}
    for tab in page.query_selector_all("#tabs .tab"):
        counts[tab.get_attribute("data-tab")] = int(tab.query_selector("b").inner_text())
    return counts


def focused_code(page: Any) -> str:
    return str(page.inner_text("#rows .row.focused .cell.code")).strip()


def wait_toast(page: Any, text: str) -> None:
    """Wait for a visible toast that carries ``text`` (an earlier toast may still be showing)."""
    try:
        page.wait_for_function(
            "t => { const el = document.getElementById('toast');"
            " return !el.classList.contains('hidden') && el.textContent.includes(t); }",
            arg=text,
        )
    except playwright_errors.TimeoutError as exc:
        shown = page.text_content("#toast")
        raise AssertionError(f"no toast with {text!r}; the toast shows {shown!r}") from exc


def select_tab(page: Any, name: str) -> None:
    page.click(f'#tabs .tab[data-tab="{name}"]')
    page.wait_for_selector(f'#tabs .tab.active[data-tab="{name}"]')


def click_row(page: Any, code: str) -> None:
    page.click(f'#rows .row[data-code="{code}"]')
    page.wait_for_selector(f'#rows .row.focused[data-code="{code}"]')
    page.wait_for_selector(f'#panel .p-title .code:text-is("{code}")')


# 1. Account Mapping opens with every account visible.


@pytest.mark.parametrize("which", ["cli_server", "seeded_server"])
def test_01_landing_tab_shows_actionable_accounts_and_counts_add_up(
    page: Any, which: str, request: pytest.FixtureRequest
) -> None:
    served: Served = request.getfixturevalue(which)
    open_queue(page, served)
    assert page.get_attribute("#tabs .tab.active", "data-tab") == "all"
    assert page.locator("nav button").all_text_contents() == [
        "Account Mapping",
        "Balance Sheet",
        "Income Statement",
    ]
    counts = tab_counts(page)
    total = counts.pop("all")
    assert total == 19
    assert sum(counts.values()) == total
    assert page.locator("#rows .row").count() == total


# 2. ↓ moves focus; the panel follows; the amounts show the currency code after the number.


def test_02_arrow_down_moves_focus_and_the_panel_follows(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    first = focused_code(page)
    page.keyboard.press("ArrowDown")
    page.wait_for_function(
        "code => document.querySelector('#rows .row.focused .cell.code').textContent !== code",
        arg=first,
    )
    second = focused_code(page)
    assert second != first
    page.wait_for_selector(f'#panel .p-title .code:text-is("{second}")')
    amounts = page.query_selector_all("#panel .p-sub .amt")
    assert amounts
    for amount in amounts:
        text = amount.inner_text().strip()
        assert re.search(r"\d\s*USD$", text), text  # number, then the currency code
        assert amount.query_selector(".n + .ccy") is not None


def test_03_a_confirms_the_focused_mapping(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    select_tab(page, "needs_review")
    before = tab_counts(page)
    code = focused_code(page)
    page.keyboard.press("a")
    wait_toast(page, "Mapping confirmed")
    page.wait_for_selector(f'#rows .row[data-code="{code}"]', state="detached")
    after = tab_counts(page)
    assert after["mapped"] == before["mapped"] + 1
    assert after["needs_review"] == before["needs_review"] - 1
    select_tab(page, "mapped")
    assert page.locator(f'#rows .row[data-code="{code}"] .chip').inner_text() == "Manually mapped"


def test_04_e_opens_the_picker_and_a_correction_needs_a_note(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    click_row(page, "701")
    page.keyboard.press("e")
    page.wait_for_selector("#pick-q")
    warning = page.locator("#panel .popt .tag:text-is('Check classification')").first
    assert warning.count()
    new_line = "pl.revenue"
    page.locator(f'#panel [data-line="{new_line}"]').click()
    page.click('button[data-act="save-edit"]')
    wait_toast(page, "Enter a reason")
    page.fill("#edit-note", "checked against the ledger")
    page.click('button[data-act="save-edit"]')
    wait_toast(page, "Mapping saved")
    click_row(page, "701")
    assert page.locator('#rows .row[data-code="701"] .chip').inner_text() == "Manually mapped"
    page.click("#panel .account-notes summary")
    history = page.inner_text("#panel .hist")
    assert new_line in history
    assert "checked against the ledger" in history


def test_05_partial_mapping_keeps_statement_tabs_disabled(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    assert page.locator("#nav-balance").is_disabled()
    assert page.locator("#nav-income").is_disabled()
    assert "To unlock both statements" in page.inner_text("#progress-message")
    assert page.locator("nav #nav-release").count() == 0


# 6. Shift+↓ selects two rows → the selection bar appears; Copy as TSV → three columns.


def test_06_shift_down_selects_two_rows_and_copies_three_tsv_columns(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    page.keyboard.press("Shift+ArrowDown")
    page.wait_for_selector("#selbar:not(.hidden)")
    assert page.inner_text("#sel-count").strip() == "2"
    assert len(page.query_selector_all("#rows .row.selected")) == 2
    page.click("#sel-copy")
    wait_toast(page, "copied 2 rows as TSV")
    text = page.evaluate("navigator.clipboard.readText()")
    lines = text.replace("\r", "").split("\n")  # Windows clipboards add CR
    assert len(lines) == 2
    for line in lines:
        assert len(line.split("\t")) == 3, line
    page.keyboard.press("Escape")
    page.wait_for_selector("#selbar.hidden", state="attached")  # hidden again


# 7. Complete the account mappings, open the statements, and check the optional gates.


def gate_chips(page: Any) -> dict[str, str]:
    page.wait_for_selector("#release-view .gates li")
    chips = {}
    for item in page.query_selector_all("#release-view .gates li"):
        name = item.query_selector("div > div").inner_text().strip()
        chips[name] = item.query_selector(".chip").text_content().strip()
    return chips


def test_07_statement_views_unlock_before_signoff(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    truth = load_truth(REPO / "data" / "synthetic" / "tb_small_usd.truth.yaml").mappings
    select_tab(page, "needs_review")
    while page.locator("#rows .row").count():
        code = focused_code(page)
        confirm = page.locator('#panel [data-act="approve"]')
        # Wait for the asynchronous details panel to catch up with the table.
        click_row(page, code)
        if confirm.count():
            confirm.click()
            wait_toast(page, "Mapping confirmed")
        else:
            page.click('#panel [data-act="edit"]')
            page.locator(f'#panel [data-line="{truth[code]}"]').click()
            page.fill("#edit-note", "Checked against the ledger")
            page.click('#panel [data-act="save-edit"]')
            wait_toast(page, "Mapping saved")
        page.wait_for_selector(f'#rows .row[data-code="{code}"]', state="detached")
    assert page.locator("#nav-balance").is_enabled()
    assert page.locator("#nav-income").is_enabled()
    page.click("#nav-balance")
    page.wait_for_selector("#total-assets")
    assert "Balanced" in page.inner_text("#reconciliation")
    page.click("#nav-release")
    chips = gate_chips(page)
    assert set(chips.values()) == {"PASS"}, chips


# 8. Sign-off validates the reviewer, saves the files, and locks editing.


def test_08_sign_off_refuses_a_wrong_name_then_locks_the_session(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    page.click("#nav-balance")
    page.click("#nav-release")
    page.wait_for_selector("#so-button:not([disabled])")
    page.fill("#so-name", "Someone Else")
    page.check("#so-confirm")
    page.click("#so-button")
    wait_toast(page, "does not match")
    assert page.query_selector("#release-view .locked") is None
    page.fill("#so-name", "Zeina")
    page.click("#so-button")
    page.wait_for_selector("#release-view .locked")
    paths = page.inner_text("#release-view .paths")
    assert "mappings:" in paths
    assert "statements:" in paths
    assert "sign-off:" in paths
    assert page.inner_text("#sb-right").strip() == "Signed off · read only"
    page.click("#nav-queue")
    select_tab(page, "all")
    page.wait_for_selector("#rows .row.focused")
    page.wait_for_selector('#panel button[data-act="edit"][disabled]')
    before = tab_counts(page)
    page.keyboard.press("a")
    assert tab_counts(page) == before


# 9. The three files appeared under data/private/ and git status does not show them.


def test_09_three_files_under_data_private_and_not_in_git_status(seeded_server: Served) -> None:
    period = seeded_server.state.session.tb.period_end.isoformat() if seeded_server.state else ""
    files = [
        PRIVATE / "mappings" / CLIENT / f"{period}.yaml",
        PRIVATE / "releases" / CLIENT / f"{period}.statements.json",
        PRIVATE / "releases" / CLIENT / f"{period}.signoff.yaml",
    ]
    for path in files:
        assert path.is_file(), path
    git = shutil.which("git")
    assert git is not None
    status = subprocess.run(  # noqa: S603 (fixed executable and arguments, the repo root)
        [git, "status", "--porcelain", "--untracked-files=all"],
        check=True,
        capture_output=True,
        text=True,
        cwd=REPO,
    ).stdout
    assert "data/private" not in status


# 10. The URL without the fragment → the page says "open the URL printed by auditor-ai serve".


def test_10_url_without_the_fragment_shows_the_blocker(page: Any, cli_server: Served) -> None:
    page.goto(cli_server.base)
    page.wait_for_selector("#blocker:not(.hidden)")
    text = page.inner_text("#blocker")
    assert "Open the URL printed by auditor-ai serve" in text
    assert page.query_selector("#rows .row") is None


def test_phone_layout_keeps_accounts_and_actions_in_view(page: Any, cli_server: Served) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    open_queue(page, cli_server)
    assign = page.locator('button[data-act="edit"]')
    assign.wait_for()
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    assert page.locator("#rows .row").first.bounding_box()["height"] > 0
    assign.click()
    page.locator("#pick-q").wait_for()
    assert page.locator("#nav-balance").is_disabled()


def import_workbook(page: Any, server: Served, path: Path, company: str) -> None:
    page.goto(server.url)
    page.locator("details > summary").click()
    page.fill("#year", "2025")
    page.fill("#company_id", company)
    page.locator("#file").set_input_files(path)
    page.click("#import")
    page.get_by_role("link", name="Open review").click()
    page.wait_for_selector("#rows .row")


def edit_mapping(page: Any, code: str, target: str, *, subcategory: str | None = None) -> None:
    click_row(page, code)
    page.get_by_role("button", name="Edit mapping").click()
    page.locator(f'#panel [data-line="{target}"]').click()
    if subcategory is not None:
        page.fill("#edit-subcategory", subcategory)
    page.fill("#edit-note", "Checked the posting against the ledger.")
    page.get_by_role("button", name="Save mapping").click()
    wait_toast(page, "Mapping saved")


@pytest.fixture
def statement_workbook(tmp_path: Path) -> Path:
    path = tmp_path / "trial-balance.xlsx"
    workbook = Workbook()
    ledger = workbook.active
    ledger.append(("Account code", "Account name", "Debit", "Credit", "Currency"))
    for row in (
        ("2", "Fixed assets rollup", 800, 0),
        ("224001", "Industrial machinery", 1000, 0),
        ("282001", "Accumulated depreciation", 0, 200),
        ("101001", "Share capital", 0, 700),
        ("701001", "Sales", 0, 300),
        ("62615001", "Office telephone", 100, 0),
        ("801001", "Special account", 100, 0),
    ):
        ledger.append((*row, "USD"))
    workbook.save(path)
    workbook.close()
    return path


def check_fixed_assets_drilldown(page: Any) -> None:
    group = page.locator('[data-group="fixed_assets"]')
    group.locator(":scope > summary").click()
    assert group.locator(".statement-subcategory").count() == 2
    assert group.locator("tr").first.is_hidden()
    for summary in group.locator(".statement-subcategory > summary").all():
        summary.click()
    assert "(200.00)" in group.locator('tr:has-text("282001")').inner_text()
    assert "1,000.00" in group.locator('tr:has-text("224001")').inner_text()


def test_excel_upload_statements_recalculate_and_company_override_survives_restart(
    page: Any, upload_server: Any, statement_workbook: Path
) -> None:
    path = statement_workbook

    with upload_server() as first:
        import_workbook(page, first, path, "machine-shop")
        assert page.locator("#nav-queue").get_attribute("aria-current") == "page"
        assert page.locator("#nav-balance").is_disabled()
        assert page.locator("#nav-income").is_disabled()
        assert page.locator('#rows [data-code="2"]').count() == 0
        assert (
            page.locator('#rows [data-code="224001"] .chip').inner_text() == "Automatically mapped"
        )
        assert (
            page.locator('#rows [data-code="282001"] .chip').inner_text() == "Automatically mapped"
        )
        select_tab(page, "unmapped")
        assert page.locator("#rows .row").count() == 1
        edit_mapping(page, "801001", "category.expenses")
        assert "6 of 6 required accounts mapped" in page.inner_text("#progress-count")
        assert page.locator("#nav-balance").is_enabled()
        assert page.locator("#nav-income").is_enabled()
        page.click("#nav-balance")
        assert page.inner_text("#total-assets .n") == "800.00"
        assert page.inner_text("#total-liabilities-equity .n") == "800.00"
        assert page.inner_text("#reconciliation .n") == "0.00"
        assert page.locator('[data-group="inventory"]').count() == 0
        check_fixed_assets_drilldown(page)
        page.click("#nav-income")
        assert page.inner_text("#net-result .n") == "100.00"

        page.click("#nav-queue")
        select_tab(page, "all")
        edit_mapping(page, "224001", "category.expenses", subcategory="Equipment expense")
        page.click("#nav-balance")
        assert page.inner_text("#total-assets .n") == "(200.00)"
        assert page.inner_text("#total-liabilities-equity .n") == "(200.00)"
        page.click("#nav-income")
        assert page.inner_text("#net-result .n") == "(900.00)"
        page.goto("about:blank")

    with upload_server() as restarted:
        import_workbook(page, restarted, path, "machine-shop")
        row = page.locator('#rows [data-code="224001"]')
        assert row.locator(".chip").inner_text() == "Manually mapped"
        assert row.get_by_text("Equipment expense", exact=True).is_visible()
        page.click("#nav-income")
        assert page.inner_text("#net-result .n") == "(900.00)"
        page.click("#nav-queue")
        click_row(page, "224001")
        page.get_by_role("button", name="Reset to automatic").click()
        wait_toast(page, "Automatic mapping restored")
        page.click("#nav-income")
        assert page.inner_text("#net-result .n") == "100.00"

        import_workbook(page, restarted, path, "unrelated-company")
        assert page.locator("#nav-income").is_disabled()
        assert page.locator('#rows [data-code="801001"] .chip').inner_text() == "Unmapped"
        page.goto("about:blank")


def test_vat_mapping_editor_preselects_chart_match_and_unlocks_statements(
    page: Any, upload_server: Any, tmp_path: Path
) -> None:
    path = tmp_path / "vat-trial-balance.csv"
    path.write_text(
        "Code,Name,Debit,Credit,Currency\n"
        "4425100000,VAT TO BE PAID,25,0,USD\n"
        "10130001,Subscribed capital,0,25,USD\n",
        encoding="utf-8",
    )
    with upload_server() as server:
        import_workbook(page, server, path, "vat-test")
        assert page.inner_text("#progress-count") == "2 of 2 required accounts mapped"
        assert page.locator("#nav-balance").is_disabled()
        page.get_by_role("button", name="Review statement placement").click()
        assert page.locator("#rows .row").count() == 1
        vat = page.locator('#rows [data-code="4425100000"]')
        assert vat.get_by_text("Automatically mapped").is_visible()
        assert vat.get_by_text("Choose statement section").is_visible()

        page.get_by_role("button", name="Edit mapping").click()
        page.locator("#edit-subcategory").wait_for()
        for category in (
            "equity_liabilities",
            "fixed_assets",
            "inventory",
            "receivables_payables",
            "financial_accounts",
            "expenses",
            "revenues",
        ):
            assert page.locator(f'#panel [data-line="category.{category}"]').count() == 1
        chosen = page.locator('#panel [data-line="category.receivables_payables"]')
        assert chosen.get_attribute("aria-pressed") == "true"
        assert page.input_value("#edit-subcategory") == "STATE AND PUBLIC ESTABLISHMENTS"
        assert page.input_value("#edit-section") == ""
        page.get_by_label("Statement section").select_option("assets")
        page.fill("#edit-note", "Selected in the test ledger.")
        page.get_by_role("button", name="Save mapping").click()
        wait_toast(page, "Mapping saved")

        assert page.locator("#nav-income").is_enabled()
        assert "accounting warning" in page.inner_text("#progress-message")
        page.click("#nav-balance")
        assert page.inner_text("#reconciliation .n") == "0.00"
        assert page.inner_text("#total-assets .n") == "25.00"
        page.goto("about:blank")


def test_both_statement_tabs_download_the_unsigned_excel_workbook(
    page: Any, upload_server: Any, tmp_path: Path
) -> None:
    path = tmp_path / "export-trial-balance.csv"
    path.write_text(
        "Code,Name,Debit,Credit,Currency\n"
        "51200001,Operating bank,125,0,USD\n"
        "10130001,Subscribed capital,0,100,USD\n"
        "701001,Sales,0,25,USD\n",
        encoding="utf-8",
    )
    with upload_server() as server:
        import_workbook(page, server, path, "excel-test")
        for tab in ("#nav-balance", "#nav-income"):
            page.click(tab)
            with page.expect_download() as event:
                page.get_by_role("button", name="Export to Excel", exact=True).click()
            download = event.value
            assert download.suggested_filename == "Financial statements - 2025-12-31.xlsx"
            downloaded = tmp_path / download.suggested_filename
            download.save_as(downloaded)
            workbook = load_workbook(downloaded, read_only=True)
            try:
                assert workbook.sheetnames == ["Balance Sheet", "Income Statement"]
                totals = {
                    row[1]: row[2]
                    for row in workbook["Income Statement"].values
                    if len(row) >= 3 and row[1] is not None
                }
                assert totals["Net profit"] == 25
            finally:
                workbook.close()
        page.goto("about:blank")
