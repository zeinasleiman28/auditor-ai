"""Unit tests for the Excel export: structure, amounts, and formula-injection defence."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.export import FORMULA_TRIGGERS, export_excel, safe_text
from auditor_ai.statements import build_statements
from auditor_ai.taxonomy import Taxonomy

MALICIOUS = (
    '=HYPERLINK("http://example.invalid","Salaries")',
    "+1+1",
    "-2",
    "@SUM(A1)",
    "\tcmd",
    "\rcmd",
)


@pytest.mark.parametrize("text", MALICIOUS)
def test_formula_looking_text_is_prefixed_and_kept(text: str) -> None:
    assert safe_text(text) == f"'{text}"


@pytest.mark.parametrize("text", ["Salaries", "Sales <script>", "بنك", "1,234.50", " =not first"])
def test_plain_text_is_untouched(text: str) -> None:
    assert safe_text(text) == text


def test_every_trigger_is_covered() -> None:
    assert set(FORMULA_TRIGGERS) == {"=", "+", "-", "@", "\t", "\r"}


def test_export_writes_statements_mappings_and_notes(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy, tmp_path: Path
) -> None:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    path = export_excel(
        fs,
        ifrs,
        sample_mappings,
        tmp_path / "out.xlsx",
        notes=[(None, "a file note"), (3, "a row note")],
    )
    book = load_workbook(path)
    assert book.sheetnames[:1] == ["Cover"]
    assert "Mappings" in book.sheetnames
    assert "Ingest notes" in book.sheetnames
    statements = [
        name for name in book.sheetnames if name not in ("Cover", "Mappings", "Ingest notes")
    ]
    assert len(statements) == len(fs.statements)

    cover = {row[0]: row[1] for row in book["Cover"].iter_rows(values_only=True)}
    assert cover["Entity"] == sample_tb.entity
    assert cover["Currency"] == "USD"
    assert "DRAFT" in str(cover["Status"])

    sofp = book[statements[0]]
    rows = list(sofp.iter_rows(values_only=True))
    assert rows[0] == ("Line", "Line id", "Amount", "Account codes")
    by_id = {row[1]: row for row in rows[1:] if row[1]}
    assets = by_id["sofp.assets"]
    assert Decimal(str(assets[2])) == fs.lines_by_id()["sofp.assets"].amount
    cash = by_id["sofp.cash_and_cash_equivalents"]
    assert cash[3] == "512, 531"
    assert sofp["C2"].number_format == "#,##0.00"

    # The balance sheet must carry this year's profit into equity, as the browser does.
    assert Decimal(str(by_id["sofp.profit_for_period"][2])) == Decimal("44000.00")
    equity = Decimal(str(by_id["sofp.equity_including_profit"][2]))
    assert equity == Decimal("104000.00")
    assert Decimal(str(assets[2])) == Decimal(str(by_id["sofp.liabilities"][2])) + equity

    mappings = list(book["Mappings"].iter_rows(values_only=True))
    assert mappings[0][:3] == ("Code", "Account name", "Line id")
    assert len(mappings) == 1 + len(sample_mappings)
    assert mappings[1][3] == "approved"

    notes = list(book["Ingest notes"].iter_rows(values_only=True))
    assert notes[1:] == [(None, "a file note"), ("3", "a row note")]  # an empty cell reads as None


def test_malicious_account_name_and_rationale_are_neutralised(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy, tmp_path: Path
) -> None:
    evil_name = '=HYPERLINK("http://example.invalid","Salaries")'
    evil_rationale = "-2+3"
    mappings = [
        MappingDecision(
            account=AccountRef(
                code=m.account.code, name=evil_name if m.account.code == "641" else m.account.name
            ),
            target_line_id=m.target_line_id,
            confidence=m.confidence,
            rationale=evil_rationale,
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        for m in sample_mappings
    ]
    fs = build_statements(sample_tb, mappings, ifrs)
    path = export_excel(
        fs, ifrs, mappings, tmp_path / "evil.xlsx", notes=[(1, "=cmd|' /C calc'!A0")]
    )
    book = load_workbook(path)
    sheet = book["Mappings"]
    salaries = next(row for row in sheet.iter_rows(values_only=True) if row[0] == "641")
    assert salaries[1] == f"'{evil_name}"
    assert salaries[7] == f"'{evil_rationale}"
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            assert cell.data_type != "f", "a formula cell was written"
    note = list(book["Ingest notes"].iter_rows(values_only=True))[1]
    assert note[1] == "'=cmd|' /C calc'!A0"


def test_export_overwrites_and_returns_the_path(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy, tmp_path: Path
) -> None:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    target = tmp_path / "twice.xlsx"
    assert export_excel(fs, ifrs, sample_mappings, target) == target
    assert export_excel(fs, ifrs, sample_mappings, target) == target
    assert load_workbook(target)["Cover"]["A1"].value == "Entity"


def test_three_decimal_currency_gets_three_places(ifrs: Taxonomy, tmp_path: Path) -> None:
    rows = (
        TrialBalanceRow(
            account_code="512", account_name="Bank", debit="10.005", credit="0", currency="KWD"
        ),
        TrialBalanceRow(
            account_code="101", account_name="Capital", debit="0", credit="10.005", currency="KWD"
        ),
    )
    tb = TrialBalance(
        entity="Kuwait SAL", period_start=date(2025, 1, 1), period_end=date(2025, 12, 31), rows=rows
    )
    mappings = [
        MappingDecision(
            account=AccountRef(code=r.account_code, name=r.account_name),
            target_line_id="sofp.cash_and_cash_equivalents"
            if r.account_code == "512"
            else "sofp.issued_capital",
            confidence=1.0,
            rationale="t",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        for r in rows
    ]
    fs = build_statements(tb, mappings, ifrs)
    path = export_excel(fs, ifrs, mappings, tmp_path / "kwd.xlsx")
    sheet = load_workbook(path).worksheets[1]
    assert sheet["C2"].number_format == "#,##0.000"
