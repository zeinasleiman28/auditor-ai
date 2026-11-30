"""Exercise mapping through the normal upload and review routes."""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from auditor_ai import cli
from auditor_ai.domain import AccountRef, MappingDecision, MappingSource, MappingStatus
from auditor_ai.ingest import IngestOptions, load_trial_balance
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
        self, company: str, filename: str = "detail.csv", *, workbook: bytes = TRIAL_BALANCE
    ) -> None:
        self.client = TestClient(upload_app("upload-token"))
        reply = self.client.post(
            "/upload",
            params={
                "filename": filename,
                "company_id": company,
                "entity": "Same display name",
                "currency": "LBP",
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
    for row in review.get("queue")["rows"]:
        if row["mapping"]["state"] == "needs_review":
            assert row["line_id"]
            review.decide(row["code"], action="approve")

    view = review.get("statements")
    groups = {group["id"]: group for group in view["groups"]}
    assert set(groups) == {"fixed_assets", "equity", "revenues", "expenses"}
    assert {row["code"]: Decimal(row["amount"]) for row in groups["fixed_assets"]["accounts"]} == {
        "224001": Decimal("100"),
        "282001": Decimal("-20"),
    }
    assert sum(len(group["accounts"]) for group in groups.values()) == progress["required"]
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
def test_closed_result_is_shown_once_and_mixed_ledger_is_blocked(upload_settings: None) -> None:
    closed = b"""Code,Name,Debit,Credit
224001,Industrial machinery,100,0
101001,Share capital,0,75
138001,Results for the year - profits,0,25
701001,Sales,0,0
"""
    review = UploadedReview("closed", workbook=closed)
    review.decide("138001", action="correct", line_id="category.equity", note="Booked profit")
    view = review.get("statements")
    assert Decimal(view["total_equity"]["amount"]) == 100
    assert Decimal(view["profit"]["amount"]) == 0
    assert {group["id"] for group in view["groups"]} == {"fixed_assets", "equity"}
    assert Decimal(view["reconciliation"]["amount"]) == 0

    review.decide("138001", action="correct", line_id="category.other_liabilities", note="Test")
    progress = review.get("engagement")["mapping_progress"]
    assert "belongs in equity" in progress["blocker"]
    assert review.client.get(review.route + "api/statements").status_code == 409

    mixed = closed.replace(b"Share capital,0,75", b"Share capital,0,55").replace(
        b"Sales,0,0", b"Sales,0,20"
    )
    review = UploadedReview("mixed", workbook=mixed)
    review.decide("138001", action="correct", line_id="category.equity", note="Booked profit")
    progress = review.get("engagement")["mapping_progress"]
    assert progress["complete"] == progress["required"]
    assert "avoid counting profit twice" in progress["blocker"]
    assert review.client.get(review.route + "api/statements").status_code == 409


@pytest.mark.integration
def test_draft_balance_sheet_category_stays_in_review_and_class_six_maps(
    upload_settings: None,
) -> None:
    trial_balance = b"""Code,Name,Debit,Credit
499999,Unclassified current account,50,0
799999,Other revenue,0,60
699999,Other expense,10,0
"""
    review = UploadedReview("draft", workbook=trial_balance)
    rows = {row["code"]: row["mapping"] for row in review.get("queue")["rows"]}
    assert rows["499999"]["state"] == "needs_review"
    assert rows["499999"]["statement"] == "Balance Sheet"
    assert rows["499999"]["detailed_line"] is None
    for code in ("699999", "799999"):
        assert rows[code]["state"] == "automatic"
        assert rows[code]["statement"] == "Income Statement"
        assert rows[code]["detailed_line"] is None
    reply = review.decide(
        "499999", action="correct", line_id="category.other_assets", note="Confirmed debit asset"
    )
    assert reply["mapping_progress"]["complete"] == 3
    assert Decimal(review.get("statements")["profit"]["amount"]) == 50
    review.decide("499999", action="reset")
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
