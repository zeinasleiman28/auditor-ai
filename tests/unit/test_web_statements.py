"""The statements on screen, before and after sign-off (increment 7, step 4).

Every amount the page shows is the builder's ``Decimal`` as text; the sums below are done here,
in Python, never in the page. Synthetic data only."""

import io
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_web_app import approve_everything, make_session, make_state

from auditor_ai.domain import MappingDecision, TrialBalance, TrialBalanceRow
from auditor_ai.export import export_excel
from auditor_ai.statements import (
    FinancialStatements,
    PriorYear,
    build_statements,
    presented_by_account,
)
from auditor_ai.taxonomy import Sign, Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.statements import (
    EQUITY_WITH_PROFIT,
    NOT_COMPARABLE,
    comparison_note,
    comparison_period,
    statement_views,
)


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


# --- last period's signed figures beside this period's -------------------------------------------


def folded(tb: TrialBalance, code: str, *, factor: int = 1, **changes: Any) -> TrialBalance:
    """The trial balance without account ``code``: its balance sits in the bank account (512)
    instead, so the books still balance. ``factor`` multiplies every balance."""
    gone = next(r for r in tb.rows if r.account_code == code)
    rows = tuple(
        TrialBalanceRow(
            account_code=r.account_code,
            account_name=r.account_name,
            debit=(r.debit + (gone.debit if r.account_code == "512" else 0)) * factor,
            credit=(r.credit + (gone.credit if r.account_code == "512" else 0)) * factor,
            currency=r.currency,
        )
        for r in tb.rows
        if r.account_code != code
    )
    return TrialBalance.model_validate(
        {"entity": tb.entity, "period_start": tb.period_start, "period_end": tb.period_end}
        | changes
        | {"rows": rows}
    )


def prior_period(
    tb: TrialBalance,
    mappings: list[MappingDecision],
    ifrs: Taxonomy,
    *,
    drop: str | None = None,
    currency: str | None = None,
) -> FinancialStatements:
    """The same accounts a year earlier at twice the balance: what a signed 2024 would hold.
    ``drop`` leaves one account out; ``currency`` books the year in another currency."""
    year = {"period_start": date(2024, 1, 1), "period_end": date(2024, 12, 31)}
    if drop is not None:
        earlier = folded(tb, drop, factor=2, **year)
        return build_statements(earlier, [m for m in mappings if m.account.code != drop], ifrs)
    rows = tuple(
        TrialBalanceRow(
            account_code=r.account_code,
            account_name=r.account_name,
            debit=r.debit * 2,
            credit=r.credit * 2,
            currency=currency or r.currency,
        )
        for r in tb.rows
    )
    earlier = TrialBalance(entity=tb.entity, rows=rows, **year)
    return build_statements(earlier, mappings, ifrs)


def test_without_a_signed_earlier_period_no_row_carries_a_comparative(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    views = statement_views(fs, sample_tb, sample_mappings, ifrs)
    assert all(row.prior is None for view in views for row in view.rows)
    assert all(figure.prior is None for view in views for figure in view.figures)
    assert comparison_period(fs, None) is None
    assert comparison_note(fs, None) == ""


def test_every_comparative_is_the_stored_amount_of_the_same_line(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    before = prior_period(sample_tb, sample_mappings, ifrs)
    views = statement_views(fs, sample_tb, sample_mappings, ifrs, before)
    titles = {line.id: line.title for line in ifrs.lines_by_id().values()}
    stored = {titles[i]: text(line.amount) for i, line in before.lines_by_id().items()}
    rows = [row for view in views for row in view.rows]
    assert len(rows) > 20
    for row in rows:
        assert row.prior == stored[row.title]
        assert row.prior == text(Decimal(row.amount) * 2)  # the fixture: twice this period
    figures = {f.title: f for view in views for f in view.figures}
    names = ifrs.computed_by_id()
    for figure_id, figure in before.figures_by_id().items():
        assert figures[names[figure_id].title].prior == text(figure.amount)
    assert figures[EQUITY_WITH_PROFIT].prior == text(before.equity_including_profit)
    assert comparison_period(fs, before) == date(2024, 12, 31)
    assert comparison_note(fs, before) == ""


def test_a_line_only_one_of_the_two_periods_has_is_listed_with_an_empty_amount(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    """Inventories (account 370) exist only this period in the first case and only last period
    in the second: the line is on the page both times, and the missing side is empty, not 0."""
    inventories = ifrs.lines_by_id()["sofp.inventories"].title
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    new_this_year = prior_period(sample_tb, sample_mappings, ifrs, drop="370")
    row = next(
        r
        for view in statement_views(fs, sample_tb, sample_mappings, ifrs, new_this_year)
        for r in view.rows
        if r.title == inventories
    )
    assert (row.amount, row.prior) == ("15000.00", "")

    without = [m for m in sample_mappings if m.account.code != "370"]
    tb_now = folded(sample_tb, "370")
    fs_now = build_statements(tb_now, without, ifrs)
    gone_this_year = prior_period(sample_tb, sample_mappings, ifrs)
    row = next(
        r
        for view in statement_views(fs_now, tb_now, without, ifrs, gone_this_year)
        for r in view.rows
        if r.title == inventories
    )
    assert (row.amount, row.prior, row.accounts) == ("", "30000.00", ())


def test_a_period_in_another_currency_or_layout_is_not_put_beside_this_one(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    in_lbp = prior_period(sample_tb, sample_mappings, ifrs, currency="LBP")
    other_layout = prior_period(sample_tb, sample_mappings, ifrs).model_copy(
        update={"taxonomy_version": "0.0.0-older"}
    )
    for before in (in_lbp, other_layout):
        views = statement_views(fs, sample_tb, sample_mappings, ifrs, before)
        assert all(row.prior is None for view in views for row in view.rows)
        assert all(figure.prior is None for view in views for figure in view.figures)
        assert comparison_period(fs, before) is None
        assert comparison_note(fs, before) == NOT_COMPARABLE


def test_the_page_is_sent_both_period_ends_and_the_stored_comparatives(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
    tmp_path: Path,
) -> None:
    before = prior_period(sample_tb, sample_mappings, ifrs)
    session = make_session(sample_tb, sample_truth, ifrs, PriorYear(before))
    state = make_state(session, ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    approve_everything(client)
    for move in client.get("/api/release").json()["moves"]:
        client.post("/api/release/acknowledge", json={"line_id": move["line_id"]})
    sent = client.get("/api/statements").json()
    assert sent["ready"] is True
    assert (sent["period_end"], sent["prior_period_end"]) == ("2025-12-31", "2024-12-31")
    assert sent["comparison_note"] == ""
    stored = {line.line_id: text(line.amount) for line in before.lines_by_id().values()}
    titles = {line.id: line.title for line in ifrs.lines_by_id().values()}
    by_title = {titles[i]: amount for i, amount in stored.items()}
    rows = [row for statement in sent["statements"] for row in statement["rows"]]
    assert rows
    assert all(row["prior"] == by_title[row["title"]] for row in rows)
    assert numbers_in(sent) == []  # the comparatives are text too, never a JSON number


def test_with_no_earlier_period_the_page_is_told_there_is_none(client: TestClient) -> None:
    approve_everything(client)
    sent = client.get("/api/statements").json()
    assert sent["period_end"] == "2025-12-31"
    assert sent["prior_period_end"] is None
    assert all(row["prior"] is None for s in sent["statements"] for row in s["rows"])
