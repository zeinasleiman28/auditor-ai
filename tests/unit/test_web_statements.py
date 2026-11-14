"""The statements on screen, before and after sign-off (increment 7, step 4).

Every amount the page shows is the builder's ``Decimal`` as text; the sums below are done here,
in Python, never in the page. Synthetic data only."""

import io
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_web_app import approve_everything, make_session, make_state

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.export import export_excel
from auditor_ai.statements import FinancialStatements, build_statements, presented_by_account
from auditor_ai.taxonomy import Sign, Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app


@pytest.fixture
def state(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> AppState:
    return make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)


@pytest.fixture
def client(state: AppState) -> TestClient:
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


def built(state: AppState) -> FinancialStatements:
    fs = state.session.release().statements
    assert fs is not None
    return fs


def text(amount: Decimal) -> str:
    return format(amount, "f")


# --- the builder: each account's amount as its line presents it ----------------------------------


def test_each_account_is_presented_in_its_lines_direction(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    presented = presented_by_account(sample_tb, sample_mappings, ifrs)
    assert set(presented) == {row.account_code for row in sample_tb.rows}
    assert presented["512"] == Decimal("14000.00")  # a debit balance on an asset line
    assert presented["101"] == Decimal("50000.00")  # a credit balance on an equity line
    assert presented["2813"] == Decimal("-12000.00")  # a credit balance on an asset line
    for row in sample_tb.rows:
        line = next(m.target_line_id for m in sample_mappings if m.account.code == row.account_code)
        net = row.debit - row.credit
        assert presented[row.account_code] == (net if ifrs.sign_of(line) is Sign.DEBIT else -net)


def test_every_line_is_the_sum_of_its_accounts(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    """Principle 2: a figure traces to the trial balance rows that compose it, subtotals too."""
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    presented = presented_by_account(sample_tb, sample_mappings, ifrs)
    lines = [line for statement in fs.statements for line in statement.lines]
    assert len(lines) > 20
    for line in lines:
        assert sum(presented[code] for code in line.account_codes) == line.amount, line.line_id


# --- the route ---------------------------------------------------------------------------------


def test_a_failing_check_gives_the_reason_and_no_table(client: TestClient) -> None:
    body = client.get("/api/statements").json()
    assert body["ready"] is False
    assert body["signed"] is False
    assert body["statements"] == []  # no partial totals
    assert body["currency"] is None
    blocked = {b["title"]: b["plain"] for b in body["blocked_by"]}
    assert set(blocked) == {
        "Every account has a line",
        "Every account is decided",
        "Assets equal liabilities plus equity",
    }
    assert blocked["Every account has a line"] == ["531 has no line yet"]  # which account
    assert "411 is not decided yet" in blocked["Every account is decided"]
    assert not any("sofp." in line or "pl." in line for lines in blocked.values() for line in lines)


def test_every_amount_on_the_screen_is_the_builders_value_as_text(
    client: TestClient, state: AppState, ifrs: Taxonomy
) -> None:
    approve_everything(client)
    fs = built(state)
    body = client.get("/api/statements").json()
    assert body["ready"] is True
    assert body["blocked_by"] == []
    assert body["currency"] == "USD"
    titles = {line.id: line.title for s in ifrs.statements for line in s.lines}
    figure_titles = {fig.id: fig.title for s in ifrs.statements for fig in s.computed}
    assert [s["title"] for s in body["statements"]] == [s.title for s in ifrs.statements]
    for shown, statement in zip(body["statements"], fs.statements, strict=True):
        assert [(r["title"], r["amount"]) for r in shown["rows"]] == [
            (titles[line.line_id], text(line.amount)) for line in statement.lines
        ]
        expected = [(figure_titles[f.figure_id], text(f.amount)) for f in statement.figures]
        assert [(f["title"], f["amount"]) for f in shown["figures"]][: len(expected)] == expected
    # The balance sheet ends with the profit carried to equity and the equity that includes it.
    position = body["statements"][0]
    assert [(f["title"], f["amount"]) for f in position["figures"]][-2:] == [
        ("Profit for the period", text(fs.profit)),
        ("Equity including profit for the period", text(fs.equity_including_profit)),
    ]
    assert text(fs.profit) == "44000.00"
    totals = {r["title"]: r["amount"] for r in position["rows"] if r["total"]}
    assert totals["Total assets"] == "135000.00"


def test_each_line_opens_onto_the_accounts_that_make_it_up(
    client: TestClient, state: AppState, sample_tb: TrialBalance
) -> None:
    approve_everything(client)
    fs = built(state)
    names = {row.account_code: row.account_name for row in sample_tb.rows}
    body = client.get("/api/statements").json()
    seen = 0
    for shown, statement in zip(body["statements"], fs.statements, strict=True):
        for row, line in zip(shown["rows"], statement.lines, strict=True):
            accounts = row["accounts"]
            assert [a["code"] for a in accounts] == list(line.account_codes)
            assert [a["name"] for a in accounts] == [names[c] for c in line.account_codes]
            assert sum(Decimal(a["amount"]) for a in accounts) == Decimal(row["amount"]), row
            seen += len(accounts)
    assert seen > 19  # every account, under its line and under that line's totals
    cash = next(r for r in body["statements"][0]["rows"] if r["title"].startswith("Cash"))
    assert cash["accounts"] == [
        {"code": "512", "name": "Bank - USD current account", "amount": "14000.00"},
        {"code": "531", "name": "Cash on hand", "amount": "40000.00"},
    ]
    assert cash["total"] is False


def test_the_draft_and_the_signed_view_show_identical_figures(client: TestClient) -> None:
    approve_everything(client)
    draft = client.get("/api/statements").json()
    assert draft["signed"] is False
    signed_off = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed_off.status_code == 200, signed_off.text
    after = client.get("/api/statements").json()
    assert after["signed"] is True
    assert {**after, "signed": False} == draft  # one view, the same figures


def numbers_in(node: Any) -> list[Any]:
    if isinstance(node, bool) or node is None or isinstance(node, str):
        return []
    if isinstance(node, dict):
        return [n for value in node.values() for n in numbers_in(value)]
    if isinstance(node, list):
        return [n for value in node for n in numbers_in(value)]
    return [node]


def test_no_amount_of_the_statements_is_a_json_number(client: TestClient) -> None:
    approve_everything(client)
    assert numbers_in(client.get("/api/statements").json()) == []


# --- the download ------------------------------------------------------------------------------


def cells(book: Any) -> dict[str, list[tuple[Any, ...]]]:
    return {sheet.title: list(sheet.iter_rows(values_only=True)) for sheet in book.worksheets}


def test_the_download_holds_the_same_cells_as_the_command_line_export(
    client: TestClient, state: AppState, ifrs: Taxonomy, tmp_path: Path
) -> None:
    approve_everything(client)
    assert client.get("/api/workbook").status_code == 409  # before the sign-off: nothing signed
    assert (
        client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True}).status_code == 200
    )
    reply = client.get("/api/workbook")
    assert reply.status_code == 200
    assert reply.headers["content-disposition"] == (
        'attachment; filename="statements-sample_sal-2025-12-31.xlsx"'
    )
    assert state.signed is not None
    exported = export_excel(
        built(state),
        ifrs,
        state.session.decisions,
        tmp_path / "cli.xlsx",
        notes=[(n.row, n.message) for n in state.notes],
        signoff=state.signed.signoff,
    )
    downloaded = cells(load_workbook(io.BytesIO(reply.content)))
    assert downloaded == cells(load_workbook(exported))
    assert len(downloaded) == 5  # cover, two statements, mappings, notes
