"""Exercise mapping through the normal upload and review routes."""

import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from auditor_ai import cli
from auditor_ai.domain import AccountRef, MappingDecision, MappingSource, MappingStatus
from auditor_ai.ingest import IngestOptions, load_trial_balance
from auditor_ai.mapping.overrides import MappingOverride, OverrideStore
from auditor_ai.mapping.saved import Approval, MappingStore, save_final_mappings
from auditor_ai.taxonomy import load_framework
from auditor_ai.web.app import TOKEN_HEADER
from auditor_ai.web.upload import upload_app

TRIAL_BALANCE = b"""Code,Name,Debit,Credit
2,Fixed assets rollup,80,0
224001,Industrial machinery,100,0
282001,Accumulated depreciation,0,20
101001,Share capital,0,70
701001,Sales,0,30
62615001,Office telephone,15,0
801001,Special account,10,0
901001,Analytical account,0,5
411123,Customer without a balance,0,0
"""


@pytest.fixture
def upload_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_PRIVATE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")

    def unexpected_agent(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("deterministic mapping tried to call the agent")

    monkeypatch.setattr(cli, "_agent_decisions", unexpected_agent)


class UploadedReview:
    def __init__(
        self,
        company: str,
        filename: str = "detail.csv",
        *,
        workbook: bytes = TRIAL_BALANCE,
        currency: str = "LBP",
    ) -> None:
        self.client = TestClient(upload_app("upload-token"))
        reply = self.client.post(
            "/upload",
            params={
                "filename": filename,
                "company_id": company,
                "entity": "Same display name",
                "currency": currency,
                "year": 2025,
                "reviewer": "Reviewer",
                "synthetic": True,
            },
            headers={TOKEN_HEADER: "upload-token", "Origin": "http://testserver"},
            content=workbook,
        )
        assert reply.status_code == 200, reply.text
        self.route, token = reply.json()["url"].split("#token=")
        self.client.headers[TOKEN_HEADER] = token

    def get(self, endpoint: str) -> Any:
        response = self.client.get(self.route + "api/" + endpoint)
        assert response.status_code == 200, response.text
        return response.json()

    def decide(self, code: str, **body: str) -> dict[str, Any]:
        reply = self.client.post(self.route + f"api/accounts/{code}/decision", json=body)
        assert reply.status_code == 200, reply.text
        return dict(reply.json())


def totals(snapshot: dict[str, Any]) -> dict[str, Decimal]:
    return {row["category"]["id"]: Decimal(row["net_debit"]) for row in snapshot["category_totals"]}


def draft_lines(snapshot: dict[str, Any]) -> dict[str, Decimal]:
    return {
        line["line_id"]: Decimal(line["amount"])
        for statement in snapshot["detailed_draft"]["statements"]
        for line in statement["lines"]
    }


@pytest.mark.integration
def test_longest_prefix_and_rollup_safe_signed_totals(upload_settings: None) -> None:
    review = UploadedReview("company-a")
    rows = {row["code"]: row for row in review.get("queue")["rows"]}
    assert "2" not in rows
    assert rows["62615001"]["classification"]["chart_code"] == "62615"
    assert rows["62615001"]["classification"]["category"]["statement"] == "Income Statement"
    assert rows["282001"]["classification"]["category"]["id"] == "category.fixed_assets"
    for code in ("801001", "901001"):
        assert rows[code]["status"] == "unproposed"
        assert rows[code]["classification"]["category"]["statement"] is None
    output = review.get("statement-totals")
    assert totals(output)["category.fixed_assets"] == 80
    assert totals(output)["category.revenues"] == -30
    assert draft_lines(output)["sofp.property_plant_and_equipment"] == 80


@pytest.mark.integration
def test_overrides_recalculate_persist_and_reset_in_company_scope(upload_settings: None) -> None:
    first = UploadedReview("company-a")
    updated = first.decide(
        "224001", action="correct", line_id="pl.administrative_expense", note="Expense this item"
    )
    assert updated["row"]["classification"]["source"] == "manual"
    assert updated["row"]["classification"]["category"]["statement"] == "Income Statement"
    assert totals(updated)["category.fixed_assets"] == -20
    assert totals(updated)["category.expenses"] == 115
    assert draft_lines(updated)["pl.administrative_expense"] == 115

    reopened = UploadedReview("company-a", "renamed.csv")
    assert reopened.get("accounts/224001")["row"]["line_id"] == "pl.administrative_expense"
    other = UploadedReview("company-b")
    assert totals(other.get("statement-totals"))["category.fixed_assets"] == 80

    restored = reopened.decide("224001", action="reset")
    assert restored["row"]["classification"]["source"] == "automatic"
    assert restored["row"]["line_id"] == "sofp.property_plant_and_equipment"
    assert totals(restored)["category.fixed_assets"] == 80
    assert (
        totals(UploadedReview("company-a").get("statement-totals"))["category.fixed_assets"] == 80
    )


@pytest.mark.integration
def test_category_only_override_and_zero_balance_account(upload_settings: None) -> None:
    first = UploadedReview("company-a")
    ids = {row["code"] for row in first.get("queue?include_dormant=true")["rows"]}
    assert "411123" in ids
    first.decide("411123", action="correct", line_id="category.inventory", note="Inventory account")
    updated = first.decide(
        "801001", action="correct", line_id="category.expenses", note="Operating expense"
    )
    assert updated["row"]["line_id"] is None
    assert totals(updated)["category.expenses"] == 25
    assert not first.get("release")["ready"]
    restored = UploadedReview("company-a")
    assert restored.get("accounts/411123")["row"]["classification"]["category"]["id"] == (
        "category.inventory"
    )
    assert restored.get("accounts/801001")["row"]["classification"]["category"]["id"] == (
        "category.expenses"
    )
    reset = restored.decide("801001", action="reset")
    assert reset["row"]["classification"]["category"]["statement"] is None
    assert totals(reset)["category.expenses"] == 15


@pytest.mark.integration
def test_reset_supersedes_an_older_signed_mapping(upload_settings: None, tmp_path: Path) -> None:
    company = UploadedReview("company-a").get("engagement")["client_id"]
    taxonomy = load_framework("ifrs_full")
    file = tmp_path / "source.csv"
    file.write_bytes(TRIAL_BALANCE)
    tb = load_trial_balance(
        file,
        entity="Same display name",
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        options=IngestOptions(currency="LBP"),
    ).trial_balance
    previous = MappingDecision(
        account=AccountRef(code="224001", name="Industrial machinery"),
        target_line_id="pl.administrative_expense",
        confidence=1.0,
        rationale="Auditor override",
        source=MappingSource.HUMAN,
        status=MappingStatus.APPROVED,
    )
    store = MappingStore.from_settings()
    approval = Approval(by="Reviewer", at=datetime(2025, 1, 1, tzinfo=UTC).isoformat())
    store.save(save_final_mappings([previous], tb, company, taxonomy, approval))
    review = UploadedReview("company-a")
    assert review.get("accounts/224001")["row"]["line_id"] == "pl.administrative_expense"
    review.decide("224001", action="reset")
    reopened = UploadedReview("company-a")
    assert reopened.get("accounts/224001")["row"]["line_id"] == "sofp.property_plant_and_equipment"


@pytest.mark.integration
def test_completed_statements_include_every_posting_and_recalculate(upload_settings: None) -> None:
    review = UploadedReview("display-company")
    progress = review.get("engagement")["mapping_progress"]
    assert progress["required"] == 7
    assert progress["unmapped"] == 2
    assert review.client.get(review.route + "api/statements").status_code == 409
    for code, category in (("801001", "expenses"), ("901001", "revenues")):
        result = review.decide(
            code, action="correct", line_id="category." + category, note="Verified workbook ledger"
        )
        assert result["row"]["mapping"]["state"] == "manual"
    assert review.get("accounts/62615001")["row"]["mapping"]["state"] == "automatic"

    view = review.get("statements")
    groups = {group["id"]: group for group in view["groups"]}
    assert set(groups) == {"fixed_assets", "equity_liabilities", "revenues", "expenses"}
    assets = {
        row["code"]: Decimal(row["amount"])
        for subcategory in groups["fixed_assets"]["subcategories"]
        for row in subcategory["accounts"]
    }
    assert assets == {"224001": Decimal("100"), "282001": Decimal("-20")}
    assert (
        sum(
            len(subcategory["accounts"])
            for group in groups.values()
            for subcategory in group["subcategories"]
        )
        == progress["required"]
    )
    assert Decimal(view["total_assets"]["amount"]) == 80
    assert Decimal(view["total_equity"]["amount"]) == 80
    assert Decimal(view["profit"]["amount"]) == 10
    assert Decimal(view["reconciliation"]["amount"]) == 0

    review.decide("224001", action="correct", line_id="category.expenses", note="Expense this item")
    updated = review.get("statements")
    assert Decimal(updated["total_assets"]["amount"]) == -20
    assert Decimal(updated["profit"]["amount"]) == -90
    assert Decimal(updated["reconciliation"]["amount"]) == 0
    assert UploadedReview("display-company").get("statements") == updated
    another = UploadedReview("other-display-company")
    assert another.client.get(another.route + "api/statements").status_code == 409


@pytest.mark.integration
def test_closed_result_is_shown_once_and_mixed_ledger_stays_visible_with_warning(
    upload_settings: None,
) -> None:
    closed = b"""Code,Name,Debit,Credit
224001,Industrial machinery,100,0
101001,Share capital,0,75
138001,Results for the year - profits,0,25
701001,Sales,0,0
"""
    review = UploadedReview("closed", workbook=closed)
    view = review.get("statements")
    assert Decimal(view["total_equity"]["amount"]) == 100
    assert Decimal(view["profit"]["amount"]) == 0
    assert {group["id"] for group in view["groups"]} == {"fixed_assets", "equity_liabilities"}
    assert Decimal(view["reconciliation"]["amount"]) == 0

    review.decide("138001", action="correct", line_id="category.other_liabilities", note="Test")
    progress = review.get("engagement")["mapping_progress"]
    assert "belongs in equity" in progress["accounting_warning"]
    assert review.client.get(review.route + "api/statements").status_code == 200

    mixed = closed.replace(b"Share capital,0,75", b"Share capital,0,55").replace(
        b"Sales,0,0", b"Sales,0,20"
    )
    review = UploadedReview("mixed", workbook=mixed)
    review.decide("138001", action="correct", line_id="category.equity", note="Booked profit")
    progress = review.get("engagement")["mapping_progress"]
    assert progress["complete"] == progress["required"]
    assert "avoid counting profit twice" in progress["accounting_warning"]
    statements = review.client.get(review.route + "api/statements")
    assert statements.status_code == 200
    assert "avoid counting profit twice" in statements.json()["accounting_warning"]


@pytest.mark.integration
def test_unmatched_supported_code_stays_in_review(
    upload_settings: None,
) -> None:
    trial_balance = b"""Code,Name,Debit,Credit
529999,Unclassified current account,50,0
701001,Other revenue,0,60
61121001,Other expense,10,0
"""
    review = UploadedReview("draft", workbook=trial_balance)
    rows = {row["code"]: row["mapping"] for row in review.get("queue")["rows"]}
    assert rows["529999"]["state"] == "needs_review"
    assert rows["529999"]["statement"] == "Balance Sheet"
    assert rows["529999"]["detailed_line"] is None
    for code in ("61121001", "701001"):
        assert rows[code]["state"] == "automatic"
        assert rows[code]["statement"] == "Income Statement"
        assert rows[code]["subcategory"]
    reply = review.decide(
        "529999", action="correct", line_id="category.other_assets", note="Confirmed debit asset"
    )
    assert reply["mapping_progress"]["complete"] == 3
    assert Decimal(review.get("statements")["profit"]["amount"]) == 50
    review.decide("529999", action="reset")
    assert review.client.get(review.route + "api/statements").status_code == 409


@pytest.mark.integration
def test_unique_chart_destination_populates_inventory_detail(upload_settings: None) -> None:
    inventory = b"""Code,Name,Debit,Credit
371001,Stock in transit,100,0
101001,Share capital,0,100
"""
    review = UploadedReview("inventory", workbook=inventory)
    mapping = review.get("accounts/371001")["row"]["mapping"]
    assert mapping["detailed_line"] == "Inventories"
    assert mapping["category"] == "Inventory"
    assert mapping["state"] == "automatic"
    view = review.get("statements")
    assert any(group["id"] == "inventory" for group in view["groups"])


@pytest.mark.integration
def test_catalog_subcategories_keep_equity_liabilities_and_contra_balances_separate(
    upload_settings: None,
) -> None:
    ledger = b"""Code,Name,Debit,Credit
51200001,Operating bank,100,0
51200002,Bank overdraft,0,10
15510001,PROVISION FOR EOS,0,25
10130001,Subscribed capital,0,40
4119099999,Customer discount,0,5
41100001,Unusual customer credit,0,5
40110001,Supplier bill,0,15
"""
    review = UploadedReview("catalog", workbook=ledger)
    accounts = {row["code"]: row for row in review.get("queue")["rows"]}
    assert all(row["mapping"]["state"] == "automatic" for row in accounts.values())
    eos = accounts["15510001"]
    assert eos["line_id"] is None
    assert eos["classification"]["chart_code"] == "1551"
    assert eos["mapping"]["subcategory"] == "Provisions for deferred charges"
    assert eos["mapping"]["category"] == "Shareholders' equity and long-term liabilities"
    assert accounts["51200001"]["mapping"]["subcategory"] == "Banks"
    assert accounts["51200001"]["mapping"]["category"] == "Banks and cash"
    assert accounts["41100001"]["mapping"]["warnings"] == [
        "Closing balance is credit. The chart account normally has a debit balance."
    ]
    assert not accounts["4119099999"]["mapping"]["warnings"]  # expected contra credit
    assert not accounts["51200001"]["mapping"]["warnings"]  # a different name alone is fine
    progress = review.get("engagement")["mapping_progress"]
    assert progress["warnings"] == sum(len(row["mapping"]["warnings"]) for row in accounts.values())
    assert progress["warning_accounts"] == sum(
        bool(row["mapping"]["warnings"]) for row in accounts.values()
    )

    view = review.get("statements")
    groups = {(g["id"], g["section"]): g for g in view["groups"]}
    assert Decimal(groups["equity_liabilities", "liabilities"]["amount"]) == 25
    assert Decimal(groups["equity_liabilities", "equity"]["amount"]) == 40
    assert Decimal(groups["financial_accounts", "assets"]["amount"]) == 100
    assert Decimal(groups["financial_accounts", "liabilities"]["amount"]) == 10
    ar = groups["receivables_payables", "assets"]
    assert {item["title"] for item in ar["subcategories"]} == {
        "Discount allowed",
        "Sales ledger (debtors from sales)",
    }
    assert Decimal(ar["amount"]) == -10
    assert Decimal(view["reconciliation"]["amount"]) == 0

    review.decide(
        "15510001",
        action="correct",
        line_id="category.equity_liabilities",
        subcategory="End-of-service provision",
        note="Use a company label",
    )
    reopened = UploadedReview("catalog", workbook=ledger)
    updated = reopened.get("accounts/15510001")["row"]["mapping"]
    assert updated["subcategory"] == "End-of-service provision"
    assert updated["section"] == "liabilities"
    reopened.decide("15510001", action="reset")
    assert reopened.get("accounts/15510001")["row"]["mapping"]["subcategory"] == (
        "Provisions for deferred charges"
    )


@pytest.mark.integration
@pytest.mark.parametrize(("section", "amount"), [("assets", "25"), ("liabilities", "-25")])
def test_valid_two_digit_vat_mapping_can_be_placed_without_changing_category(
    upload_settings: None, section: str, amount: str
) -> None:
    ledger = b"""Code,Name,Debit,Credit
4425100000,STATE TAX ACCOUNT,25,0
47410001,Electricity payable,0,5
10130001,Subscribed capital,0,20
"""
    category = "category.receivables_payables"
    subcategory = "STATE AND PUBLIC ESTABLISHMENTS"
    review = UploadedReview("vat", workbook=ledger)
    mapped = review.get("accounts/47410001")["row"]["mapping"]
    assert mapped["subcategory"] == "REGULARIZATION ACCOUNTS"
    assert mapped["section"] == "liabilities"
    vat = review.get("accounts/4425100000")["row"]
    assert vat["classification"]["chart_code"] == "44"
    assert vat["mapping"]["category_id"] == category
    assert vat["mapping"]["subcategory"] == subcategory
    assert vat["mapping"]["state"] == "automatic"
    assert vat["mapping"]["placement_required"]
    assert not vat["mapping"]["warnings"]
    progress = review.get("engagement")["mapping_progress"]
    assert progress["complete"] == progress["required"] == 3
    assert progress["needs_review"] == progress["unmapped"] == 0
    assert progress["placement_pending"] == 1
    blocked = review.client.get(review.route + "api/statements")
    assert blocked.status_code == 409
    assert "statement section" in blocked.json()["detail"]

    before_save = review.client.post(
        review.route + "api/accounts/4425100000/decision",
        json={"action": "correct", "line_id": category, "note": "Unplaced"},
    )
    assert before_save.status_code == 400

    updated = review.decide(
        "4425100000",
        action="correct",
        line_id=category,
        section=section,
        subcategory=subcategory,
        note="Auditor selected presentation",
    )
    assert updated["mapping_progress"]["placement_pending"] == 0
    assert updated["mapping_progress"]["warnings"] == progress["warnings"]
    assert updated["row"]["mapping"]["category_id"] == category

    reopened = UploadedReview("vat", workbook=ledger)
    statements = reopened.get("statements")
    group = next(
        g
        for g in statements["groups"]
        if g["id"] == "receivables_payables" and g["section"] == section
    )
    vat_subcategory = next(item for item in group["subcategories"] if item["title"] == subcategory)
    assert Decimal(vat_subcategory["amount"]) == Decimal(amount)
    assert vat_subcategory["accounts"][0]["code"] == "4425100000"
    assert Decimal(statements["reconciliation"]["amount"]) == 0
    reset = reopened.decide("4425100000", action="reset")
    assert reset["row"]["mapping"]["state"] == "automatic"
    assert reset["mapping_progress"]["placement_pending"] == 1


@pytest.mark.integration
def test_explicit_vat_payable_name_is_automatically_placed_as_liability(
    upload_settings: None,
) -> None:
    ledger = b"""Code,Name,Debit,Credit
4425100000,VAT PAYABLE,0,25
51200001,Bank account,50,0
10130001,Subscribed capital,0,25
"""
    review = UploadedReview("vat-payable", workbook=ledger)
    vat = review.get("accounts/4425100000")["row"]
    assert vat["classification"]["chart_code"] == "44"
    assert vat["mapping"]["state"] == "automatic"
    assert vat["mapping"]["section"] == "liabilities"
    assert vat["mapping"]["placement_required"] is False
    assert vat["mapping"]["subcategory"] == "STATE AND PUBLIC ESTABLISHMENTS"
    assert not vat["mapping"]["warnings"]
    assert review.get("engagement")["mapping_progress"]["placement_pending"] == 0

    statements = review.get("statements")
    liabilities = next(
        group
        for group in statements["groups"]
        if group["id"] == "receivables_payables" and group["section"] == "liabilities"
    )
    assert Decimal(liabilities["amount"]) == 25
    assert Decimal(statements["reconciliation"]["amount"]) == 0


def test_existing_override_database_preserves_rows_when_adding_subcategories_and_sections(
    tmp_path: Path,
) -> None:
    path = tmp_path / "statement-overrides.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE mapping_overrides (
            company TEXT, code TEXT, target TEXT, reviewer TEXT, note TEXT,
            PRIMARY KEY(company, code)
        )""")
        db.execute(
            "INSERT INTO mapping_overrides VALUES (?, ?, ?, ?, ?)",
            ("client", "512", "category.banks_cash", "R", "Old"),
        )
    store = OverrideStore(path)
    old = MappingOverride("category.banks_cash", "R", "Old")
    assert store.load("client") == {"512": old}
    changed = MappingOverride(
        "category.financial_accounts", "R", "Updated", "Operating bank", "assets"
    )
    store.save("client", "512", changed)
    assert OverrideStore(path).load("client") == {"512": changed}
    assert store.load("different company") == {}


@pytest.mark.integration
def test_excel_export_uses_the_visible_unsigned_statement_totals(upload_settings: None) -> None:
    ledger = b"""Code,Name,Debit,Credit
51200001,Operating bank,1000.125,0
224001,Production equipment,400,0
282001,Accumulated depreciation,0,200.125
10130001,Subscribed capital,0,1000.333
701001,Sales,0,300
61121001,Fuel expense,100.333,0
"""
    review = UploadedReview("xlsx", workbook=ledger, currency="KWD")
    review.decide(
        "51200001",
        action="correct",
        line_id="category.financial_accounts",
        subcategory="=1+1",
        note="Check literal spreadsheet text",
    )
    assert not review.get("engagement")["signed"]
    view = review.get("statements")
    response = review.client.get(review.route + "api/statements/export")
    assert response.status_code == 200
    assert response.headers["Content-Disposition"].endswith('2025-12-31.xlsx"')
    assert response.headers["Cache-Control"] == "no-store"
    with BytesIO(response.content) as data:
        workbook = load_workbook(data)
        assert workbook.sheetnames == ["Balance Sheet", "Income Statement"]
        balance, income = workbook.worksheets
        assert balance["B3"].value == "Same display name"
        assert balance["B4"].value == "As of 2025-12-31"
        assert income["B4"].value == "2025-01-01 to 2025-12-31"
        assert balance["C7"].value == "Amount (KWD)"
        balance_cells = {
            label.value: amount
            for label, amount in balance.iter_rows(min_row=8, min_col=2, max_col=3)
        }
        income_cells = {row[1]: row[2] for row in income.iter_rows(min_row=8, values_only=True)}
        for label, key in (
            ("Total assets", "total_assets"),
            ("Total liabilities and equity", "total_liabilities_and_equity"),
            ("Reconciliation difference", "reconciliation"),
        ):
            assert Decimal(str(balance_cells[label].value)) == Decimal(view[key]["amount"])
        assert Decimal(str(income_cells["Net profit"])) == Decimal(view["profit"]["amount"])
        assert income_cells["Net profit"] == 199.667
        assert balance_cells["Total assets"].number_format == "#,##0.000;(#,##0.000);#,##0.000"
        account = balance_cells["282001  Accumulated depreciation"]
        assert account.value == -200.125
        assert balance.row_dimensions[account.row].hidden
        assert balance.row_dimensions[account.row].outlineLevel == 1
        assert balance_cells["'=1+1"].offset(column=-1).data_type == "s"
        workbook.close()
