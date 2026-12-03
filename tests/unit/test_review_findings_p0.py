"""Regression tests for the P0 findings of ``docs/engineering/REVIEW_FINDINGS.md``.

Each test states what must hold once its finding is fixed. Until then it is marked
``xfail(strict=True)``: the suite stays green, and the test fails loudly the day the
behaviour changes, so the mark is removed in the same commit as the fix. Every figure is
fabricated.
"""

import secrets
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_app import make_session, make_state
from test_web_upload import OCTETS, FakePipeline, open_engagement

from auditor_ai.domain import TrialBalance
from auditor_ai.ingest.content import Reading, read_by_content
from auditor_ai.ingest.loader import IngestError, IngestOptions, IngestResult, load_sheet
from auditor_ai.ingest.reader import RawRow, RawSheet
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, create_app
from auditor_ai.web.state import Workspace
from workbooks import ACCOUNTS as SHEET_ACCOUNTS
from workbooks import save, tb_rows, workbook

Rows = list[list[object]]

PADDED: Rows = [
    ["Account Code", "Account Name", "Debit", "Credit"],
    ["1000", "Current assets", 300, None],
    ["1100", "Cash", 100, None],
    ["1200", "Bank", 200, None],
    ["4000", "Liabilities", None, 120],
    ["4100", "Suppliers", None, 120],
    ["7000", "Income", None, 180],
    ["7100", "Sales", None, 180],
]
"""1000, 4000 and 7000 are summary accounts written with padding zeros: no code is the
start of another, so the prefix rule does not see them. The true total is 300 a side."""

ACCOUNTS = (
    # code, name, opening net, movement debit, movement credit
    ("1010", "Cash on hand", 100, 500, 450),
    ("1020", "Bank", 2000, 9000, 8500),
    ("4010", "Suppliers", -900, 3000, 3600),
    ("7010", "Sales", 0, 0, 5000),
    ("6010", "Purchases", 0, 4000, 0),
    ("1001", "Capital", -1200, 0, 0),
    ("6020", "Rent", 0, 1050, 0),
)


def closing(account: tuple[str, str, int, int, int]) -> int:
    return account[2] + account[3] - account[4]


def sides(net: int) -> tuple[int | None, int | None]:
    return (net, None) if net > 0 else (None, -net) if net < 0 else (None, None)


MOVEMENT_AND_BALANCE: Rows = [
    ["Code", "Description", "Debit", "Credit", "Balance"],
    *[[a[0], a[1], a[3] or None, a[4] or None, closing(a)] for a in ACCOUNTS],
]
"""Debit and Credit are the period's movement; Balance is the closing balance."""


def sheet_of(rows: Rows) -> RawSheet:
    return RawSheet(rows=tuple(RawRow(number=i, cells=tuple(r)) for i, r in enumerate(rows, 1)))


def load(rows: Rows) -> IngestResult:
    return load_sheet(
        sheet_of(rows),
        entity="Made-up Co",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    )


def read(rows: Rows) -> Reading:
    return read_by_content(sheet_of(rows))


def test_padded_summary_accounts_are_never_imported_without_an_answer() -> None:
    """ADR 0019, decision 1: equal balances raise the question and never answer it. With no
    person in front of the file and no other evidence, the file is refused: the candidates
    are neither counted beside their accounts nor left out."""
    with pytest.raises(IngestError) as refused:
        load(PADDED)
    said = " ".join(refused.value.errors)
    assert all(f"row {row}" in said for row in (2, 5, 7))  # the three candidates, by row


def test_padded_summary_accounts_are_asked_on_the_import_screen() -> None:
    reading = read(PADDED)
    assert not reading.proven
    assert reading.questions


def test_movement_columns_are_never_imported_as_the_closing_balance() -> None:
    """The path with no person in front of it (the command line, ``serve FILE``): either the
    closing balance is what is read, or the file is refused. Never the movement."""
    try:
        result = load(MOVEMENT_AND_BALANCE)
    except IngestError:
        return
    read_net = {row.account_code: row.debit - row.credit for row in result.trial_balance.rows}
    assert read_net == {a[0]: Decimal(closing(a)) for a in ACCOUNTS}


def test_balancing_alone_never_marks_a_reading_checked() -> None:
    """The movement balances as well as the closing balance does. A balance column that
    disagrees with the debit and credit read beside it is said, row by row, and the reading
    is not checked."""
    reading = read(MOVEMENT_AND_BALANCE)
    assert not reading.proven
    assert reading.errors
    assert all("differs from debit minus credit" in error for error in reading.errors)


@pytest.mark.xfail(strict=True, reason="F-06 open: the row numbers are read as the account codes")
def test_a_row_number_column_is_not_the_account_code() -> None:
    rows: Rows = [
        ["#", "Ref", "Title", "Debit", "Credit"],
        *[[i, f"GL-{a[0]}", a[1], *sides(closing(a))] for i, a in enumerate(ACCOUNTS, 1)],
    ]
    reading = read(rows)
    columns = reading.columns or {}
    assert not (reading.proven and columns.get("code") == 0)


@pytest.mark.xfail(strict=True, reason="F-07 open: the Type column is read as the account name")
def test_two_text_columns_are_asked_not_chosen_between() -> None:
    rows: Rows = [
        ["Acc", "Type", "Label", "DB", "CR"],
        *[[a[0], "BS" if a[0] < "6" else "PL", a[1], *sides(closing(a))] for a in ACCOUNTS],
    ]
    reading = read(rows)
    columns = reading.columns or {}
    assert not (reading.proven and columns.get("name") == 1)


PREFIX: Rows = [
    ["Account Code", "Account Name", "Debit", "Credit"],
    ["5", "Financial accounts", 300, None],
    ["512", "Bank", 200, None],
    ["53", "Cash", 100, None],
    ["101", "Capital", None, 300],
]
"""5 is the start of 512 and 53 and equals them. Whether it is a summary row or an account
that is posted to, the file does not say."""


def test_a_code_that_starts_other_codes_is_a_candidate_not_set_aside() -> None:
    """ADR 0019, decision 1: a relationship between codes makes a candidate, never a proof.
    With no other evidence and no person in front of the file, it is refused by row."""
    with pytest.raises(IngestError) as refused:
        load(PREFIX)
    assert "row 2" in " ".join(refused.value.errors)


# --- F-04: the control totals, and an approval tied to them --------------------------------

TOTAL = sum(debit for _, _, debit, _ in SHEET_ACCOUNTS)
"""Total debits of the made-up worksheet (and its total credits: it balances)."""
CONFIRMED = {
    "header_row": "1",
    "col_code": "0",
    "col_name": "1",
    "col_debit": "2",
    "col_credit": "3",
}


@pytest.fixture
def client(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> TestClient:
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    workspace = Workspace(token=secrets.token_urlsafe(32), pipeline=FakePipeline(state))
    return TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})


def send(client: TestClient, route: str, path: Path, **fields: str) -> Any:
    open_engagement(client)
    params = {"file_name": path.name, **fields}
    return client.post(route, params=params, content=path.read_bytes(), headers=OCTETS)


def test_the_import_screen_is_given_the_control_totals(client: TestClient, tmp_path: Path) -> None:
    path = save(workbook({"TB": tb_rows()}), tmp_path / "made-up.xlsx")
    reading = send(client, "/api/upload/preview", path).json()["readings"][0]
    assert reading["accounts"] == len(SHEET_ACCOUNTS)
    assert Decimal(reading["total_debit"]) == Decimal(TOTAL)
    assert Decimal(reading["total_credit"]) == Decimal(TOTAL)


def test_the_import_is_refused_when_the_totals_differ_from_those_approved(
    client: TestClient, tmp_path: Path
) -> None:
    """What the accountant approved is sent with the import, and the import is refused when
    what it reads is anything else. The same file with the totals it does hold is accepted."""
    path = save(workbook({"TB": tb_rows()}), tmp_path / "made-up.xlsx")
    approved = {"approved_accounts": str(len(SHEET_ACCOUNTS)), "approved_total_credit": str(TOTAL)}
    differs = send(
        client, "/api/upload", path, **CONFIRMED, **approved, approved_total_debit=str(TOTAL + 1)
    )
    assert differs.status_code != 200
    assert "total" in differs.text.lower()
    fewer = {**approved, "approved_accounts": str(len(SHEET_ACCOUNTS) - 1)}
    counted = send(
        client, "/api/upload", path, **CONFIRMED, **fewer, approved_total_debit=str(TOTAL)
    )
    assert counted.status_code != 200
    assert "number of accounts" in counted.text
    same = send(
        client, "/api/upload", path, **CONFIRMED, **approved, approved_total_debit=str(TOTAL)
    )
    assert same.status_code == 200, same.text


# --- F-04: columns chosen by hand are checked before the import ----------------------------

ODD_TITLES = ("Ref", "Label", "In", "Out")
"""Titles no list knows: the screen cannot read them, and the accountant chooses the columns."""


def test_columns_chosen_by_hand_are_given_their_control_totals(
    client: TestClient, tmp_path: Path
) -> None:
    """The control totals are shown for columns the accountant chose, before the import, so
    that this import too is tied to what was approved."""
    path = save(workbook({"TB": tb_rows(header=ODD_TITLES)}), tmp_path / "made-up.xlsx")
    shown = send(client, "/api/upload/preview", path).json()["readings"][0]
    assert not shown["readable"]  # nothing read by itself: the columns are chosen by hand
    checked = send(client, "/api/upload/columns", path, **CONFIRMED)
    assert checked.status_code == 200, checked.text
    reading = checked.json()
    assert reading["proven"] is True
    assert reading["accounts"] == len(SHEET_ACCOUNTS)
    assert Decimal(reading["total_debit"]) == Decimal(reading["total_credit"]) == Decimal(TOTAL)
    approved = {
        "approved_accounts": str(reading["accounts"]),
        "approved_total_debit": reading["total_debit"],
        "approved_total_credit": reading["total_credit"],
    }
    imported = send(client, "/api/upload", path, **CONFIRMED, **approved)
    assert imported.status_code == 200, imported.text


def test_columns_chosen_by_hand_list_the_rows_that_may_be_summary_accounts(
    client: TestClient, tmp_path: Path
) -> None:
    """The rows are listed before the answer, with what each answer imports to."""
    titled = [["Ref", "Label", "In", "Out"], *PADDED[1:]]
    path = save(workbook({"TB": titled}), tmp_path / "made-up.xlsx")
    reading = send(client, "/api/upload/columns", path, **CONFIRMED).json()
    summary = reading["summary"]
    assert [c["row"] for c in summary["candidates"]] == [2, 5, 7]
    assert all(c["equals"] for c in summary["candidates"])
    aside, kept = summary["set_aside"], summary["kept"]
    assert (aside["accounts"], Decimal(aside["total_debit"])) == (4, Decimal(300))
    assert (kept["accounts"], Decimal(kept["total_debit"])) == (7, Decimal(600))
    assert reading["proven"] is False  # nothing is checked until the accountant answers


def test_the_check_of_chosen_columns_says_what_does_not_add_up(
    client: TestClient, tmp_path: Path
) -> None:
    path = save(workbook({"TB": tb_rows(header=ODD_TITLES)}), tmp_path / "made-up.xlsx")
    swapped = {**CONFIRMED, "col_debit": "1", "col_name": "2"}  # the name column as amounts
    reading = send(client, "/api/upload/columns", path, **swapped).json()
    assert reading["proven"] is False
    assert reading["questions"]
    elsewhere = send(client, "/api/upload/columns", path, **CONFIRMED, sheet="Missing").json()
    assert elsewhere["questions"] == [
        "The worksheet chosen is not in this file. Choose the file again."
    ]


def test_the_check_of_chosen_columns_needs_the_columns_and_keeps_nothing(
    client: TestClient, tmp_path: Path
) -> None:
    path = save(workbook({"TB": tb_rows()}), tmp_path / "made-up.xlsx")
    assert send(client, "/api/upload/columns", path).status_code == 422  # no columns chosen
    text = tmp_path / "made-up.txt"
    text.write_bytes(b"x")
    assert send(client, "/api/upload/columns", text, **CONFIRMED).status_code != 200
    status = client.get("/api/status").json()
    assert (status["phase"], status["file_name"]) == ("empty", "")


def test_the_check_of_chosen_columns_never_hides_a_balance_column_that_differs(
    client: TestClient, tmp_path: Path
) -> None:
    """ADR 0019, decisions 2 and 6 (review of 1 Dec): a balance column beside the columns the
    accountant chose that differs from them is said row by row, and nothing is called checked.
    The import with the same columns is refused the same way: the page never accepts the
    difference on its own."""
    rows: Rows = [
        ["Ref", "Label", "In", "Out", "Bal"],
        *[[a[0], a[1], a[3] or None, a[4] or None, closing(a)] for a in ACCOUNTS],
    ]
    path = save(workbook({"TB": rows}), tmp_path / "made-up.xlsx")
    reading = send(client, "/api/upload/columns", path, **CONFIRMED).json()
    assert reading["proven"] is False
    assert reading["total_debit"] is None  # no control totals to approve
    assert reading["questions"]
    assert all("is not the debit less the credit" in q for q in reading["questions"])
    assert send(client, "/api/upload", path, **CONFIRMED).status_code == 422


def test_the_check_of_chosen_columns_reads_the_currency_as_the_import_does(
    client: TestClient, tmp_path: Path
) -> None:
    """The same rule as the import (``currency_for_import``): a typed currency the program
    does not know is refused before the file is read, and a currency column that holds another
    currency than the engagement's refuses the rows as the import would."""
    path = save(workbook({"TB": tb_rows()}), tmp_path / "made-up.xlsx")
    unknown = send(client, "/api/upload/columns", path, **CONFIRMED, confirmed_currency="LBX")
    assert unknown.status_code == 422
    assert "LBX" not in unknown.text  # the sentence names no value typed
    with_column = [[*row, "LBP"] for row in tb_rows()]
    with_column[0][4] = "Cur"
    path = save(workbook({"TB": with_column}), tmp_path / "made-up-lbp.xlsx")
    reading = send(client, "/api/upload/columns", path, **CONFIRMED, col_currency="4").json()
    assert reading["proven"] is False  # the engagement is in USD: the import refuses too
    assert reading["questions"]
    assert send(client, "/api/upload", path, **CONFIRMED, col_currency="4").status_code == 422


def test_the_preview_reads_a_currency_column_as_the_import_does(
    client: TestClient, tmp_path: Path
) -> None:
    """Review of 1 Dec (A): the preview proved a file whose currency column holds LBP while
    the engagement is in USD, and the import then refused it. Every path runs the same checks
    (ADR 0019, decision 5): the preview now says it does not add up, as the import does."""
    with_column = [[*row, "LBP"] for row in tb_rows()]
    with_column[0][4] = "Cur"
    path = save(workbook({"TB": with_column}), tmp_path / "made-up-lbp.xlsx")
    shown = send(client, "/api/upload/preview", path).json()["readings"][0]
    assert shown["proven"] is False
    assert shown["questions"]
    fields = {**CONFIRMED, "col_currency": "4"}
    assert send(client, "/api/upload", path, **fields).status_code == 422


def test_the_import_takes_no_option_to_accept_a_balance_column_that_differs(
    client: TestClient, tmp_path: Path
) -> None:
    """Review of 1 Dec (F): no screen sends it, so a request that does is refused as an
    unknown field; the loader's option stays for its own tests."""
    path = save(workbook({"TB": tb_rows()}), tmp_path / "made-up.xlsx")
    sent = send(client, "/api/upload", path, **CONFIRMED, accept_balance_difference="true")
    assert sent.status_code == 422
