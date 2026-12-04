"""Browser checks for account mapping and financial statement downloads."""

import re
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from auditor_ai.synthetic import load_truth

playwright_errors = pytest.importorskip("playwright._impl._errors")

pytestmark = pytest.mark.browser

Served = Any  # tests/browser/conftest.py::Served (url, token, port, state)
REPO = Path(__file__).parents[2]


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
        "AI Review",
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


def test_07_statement_views_unlock_with_direct_export(page: Any, seeded_server: Served) -> None:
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
    assert page.locator("#release-view").count() == 0
    assert page.locator("#statement-view button").all_text_contents() == ["Export to Excel"]
    page.click("#nav-income")
    page.wait_for_selector("#net-result")
    assert page.locator("#statement-view button").all_text_contents() == ["Export to Excel"]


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


def test_workbook_upload_uses_local_defaults(
    page: Any, upload_server: Any, statement_workbook: Path
) -> None:
    with upload_server() as server:
        page.goto(server.url)
        page.get_by_text("Workbook settings", exact=True).click()
        field_ids = page.locator("main > details input").evaluate_all(
            "inputs => inputs.map(input => input.id)"
        )
        assert field_ids == ["currency", "year", "entity", "company_id"]

        page.locator("#file").set_input_files(statement_workbook)
        page.get_by_role("button", name="Import selected sheets").click()
        page.get_by_role("link", name="Open review").click()
        page.wait_for_selector("#rows .row")
        assert page.locator("#reviewer").inner_text() == "Local reviewer"
        assert (
            page.locator('#rows [data-code="224001"] .chip').inner_text() == "Automatically mapped"
        )
        page.goto("about:blank")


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
        "4425100000,STATE TAX ACCOUNT,25,0,USD\n"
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
        assert page.inner_text("#progress-message") == "Both statements are ready to view."
        page.click("#nav-balance")
        assert page.inner_text("#reconciliation .n") == "0.00"
        assert page.inner_text("#total-assets .n") == "25.00"
        page.goto("about:blank")


def test_explicit_vat_payable_is_automatically_placed_in_liabilities(
    page: Any, upload_server: Any, tmp_path: Path
) -> None:
    path = tmp_path / "vat-payable-trial-balance.csv"
    path.write_text(
        "Code,Name,Debit,Credit,Currency\n"
        "4425100000,VAT PAYABLE,0,25,USD\n"
        "51200001,Bank account,50,0,USD\n"
        "10130001,Subscribed capital,0,25,USD\n",
        encoding="utf-8",
    )
    with upload_server() as server:
        import_workbook(page, server, path, "vat-payable-test")
        assert page.inner_text("#progress-count") == "3 of 3 required accounts mapped"
        assert page.locator("#nav-balance").is_enabled()
        assert page.get_by_role("button", name="Review statement placement").count() == 0
        vat = page.locator('#rows [data-code="4425100000"]')
        assert vat.get_by_text("Automatically mapped").is_visible()
        page.click("#nav-balance")
        assert page.inner_text("#total-liabilities .n") == "25.00"
        assert page.inner_text("#reconciliation .n") == "0.00"
        page.goto("about:blank")


def test_ai_review_discloses_cloud_data_before_starting(
    page: Any, upload_server: Any, tmp_path: Path
) -> None:
    path = tmp_path / "ai-review-disclosure.csv"
    path.write_text(
        "Code,Name,Debit,Credit,Currency\n"
        "51200001,Bank account,25,0,USD\n"
        "10130001,Subscribed capital,0,25,USD\n",
        encoding="utf-8",
    )
    with upload_server() as server:
        import_workbook(page, server, path, "ai-review-test")
        page.click("#nav-ai")
        assert page.get_by_role("heading", name="AI Review").is_visible()
        page.get_by_text(
            "No workbook details are sent just by opening this tab.", exact=False
        ).wait_for()
        assert page.get_by_text("up to 200 active account codes, names", exact=False).is_visible()
        consent_label = (
            "I understand that starting AI Review sends the listed review data "
            "and my messages to Anthropic."
        )
        assert page.get_by_label(consent_label).is_disabled()
        assert page.get_by_role("button", name="Start AI Review").is_disabled()
        page.goto("about:blank")


def test_ai_review_starts_after_consent(
    page: Any, upload_server: Any, statement_workbook: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_CLOUD_LLM_ENABLED", "true")
    monkeypatch.setenv("AUDITOR_AI_LLM_API_KEY", "test-key")
    requests: list[Any] = []

    def hold_reply(route: Any) -> None:
        requests.append(route)

    page.route("**/api/ai-review/chat", hold_reply)
    with upload_server() as server:
        with page.expect_response(re.compile(r"/reviews/[^/]+/static/app\.js$")) as script:
            import_workbook(page, server, statement_workbook, "ai-review-consent")
        assert script.value.headers["cache-control"] == "no-cache"

        page.get_by_role("button", name="AI Review", exact=True).click()
        start = page.get_by_role("button", name="Start AI Review")
        consent = page.get_by_role("checkbox", name="I understand", exact=False)
        assert start.is_disabled()
        consent.click()
        assert consent.is_checked()
        assert start.is_enabled()
        assert requests == []
        with page.expect_request("**/api/ai-review/chat"):
            start.click()
        thinking = page.get_by_text("Thinking…", exact=True)
        thinking.wait_for()
        assert page.get_by_role("button", name="Send", exact=True).is_disabled()
        assert len(requests) == 1
        assert requests[0].request.post_data_json["consent"] is True
        requests[0].fulfill(json={"answer": "Sample review complete."})
        page.get_by_text("Sample review complete.").wait_for()
        thinking.wait_for(state="hidden")

        page.set_viewport_size({"width": 480, "height": 720})
        message = "Please explain this account mapping. " * 40
        page.get_by_role("textbox", name="Ask AI Review").fill(message)
        send = page.get_by_role("button", name="Send", exact=True)
        with page.expect_request("**/api/ai-review/chat"):
            send.click()
        thinking.wait_for()
        assert len(requests) == 2
        requests[1].fulfill(
            json={"answer": "Review the chart match and the statement section. " * 32}
        )
        thinking.wait_for(state="hidden")
        assert send.is_enabled()

        user_turn = page.locator(".ai-turn--user").last
        text = user_turn.locator(".ai-turn-text").bounding_box()
        bubble = user_turn.bounding_box()
        reply = page.locator(".ai-turn").last.bounding_box()
        assert text
        assert bubble
        assert reply
        assert bubble["height"] > 100
        assert text["y"] + text["height"] <= bubble["y"] + bubble["height"]
        assert bubble["y"] + bubble["height"] <= reply["y"]
        page.goto("about:blank")


def test_ai_review_preset_sends_prompt_after_consent(
    page: Any, upload_server: Any, statement_workbook: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_CLOUD_LLM_ENABLED", "true")
    monkeypatch.setenv("AUDITOR_AI_LLM_API_KEY", "test-key")
    page.route(
        "**/api/ai-review/chat",
        lambda route: route.fulfill(json={"answer": "Check the statement placement."}),
    )
    with upload_server() as server:
        import_workbook(page, server, statement_workbook, "ai-review-preset")
        page.get_by_role("button", name="AI Review", exact=True).click()
        preset = page.get_by_role("button", name="Check for possible issues")
        assert preset.is_hidden()

        page.get_by_role("checkbox", name="I understand", exact=False).check()
        page.get_by_role("button", name="Start AI Review").click()
        preset.wait_for()
        input_box = page.get_by_role("textbox", name="Ask AI Review")
        input_box.fill("Keep this draft question.")
        with page.expect_response("**/api/ai-review/chat") as response:
            preset.click()
        request_body = response.value.request.post_data_json
        assert request_body["consent"] is True
        assert "unusual balances" in request_body["message"]
        assert "confirmed issues from possibilities" in request_body["message"]
        assert input_box.input_value() == "Keep this draft question."
        page.goto("about:blank")


def test_statement_issue_opens_ai_review_with_the_issue_context_available(
    page: Any, upload_server: Any, tmp_path: Path
) -> None:
    path = tmp_path / "statement-placement.csv"
    path.write_text(
        "Code,Name,Debit,Credit,Currency\n"
        "44250001,State and public establishments,0,10,USD\n"
        "51200001,Bank,10,0,USD\n",
        encoding="utf-8",
    )
    with upload_server() as server:
        import_workbook(page, server, path, "ai-issue-test")
        button = page.get_by_role("button", name="Ask AI Review about this")
        button.wait_for()
        button.click()
        assert page.get_by_role("heading", name="AI Review").is_visible()
        assert page.locator("#ai-disclosure").is_visible()
        assert page.get_by_role("button", name="Start AI Review").is_disabled()
        page.goto("about:blank")


def test_current_year_result_warning_does_not_hide_statement_or_reconciliation(
    page: Any, upload_server: Any, tmp_path: Path
) -> None:
    path = tmp_path / "current-year-result.csv"
    path.write_text(
        "Code,Name,Debit,Credit,Currency\n"
        "51200001,Bank,30,0,USD\n"
        "10130001,Capital,0,10,USD\n"
        "138001,Results for the year - profits,0,10,USD\n"
        "701001,Sales,0,10,USD\n",
        encoding="utf-8",
    )
    with upload_server() as server:
        import_workbook(page, server, path, "result-warning-test")
        assert page.locator("#nav-balance").is_enabled()
        page.click("#nav-balance")
        warning = page.locator(".statement-accounting-warning")
        warning.wait_for()
        assert "counting profit twice" in warning.inner_text()
        assert page.locator("#reconciliation").is_visible()
        assert page.get_by_role("button", name="Ask AI Review").is_visible()
        page.goto("about:blank")


def test_both_statement_tabs_download_the_draft_excel_workbook(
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
        page.click("#nav-queue")
        page.locator('#panel button[data-act="edit"]:enabled').wait_for()
        page.goto("about:blank")
