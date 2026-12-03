"""The import screen states what was read from the file and proven (plan of 29 Nov, step 1):
the worksheet, the currency and the columns, and asks only what could not be proven.
Made-up workbooks only (``tests/workbooks.py``)."""

import secrets
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_app import make_session, make_state
from test_web_continue import SMALL, wait_for
from test_web_engagement import create, engagement_file, program, sign_a_period
from test_web_import import RecordingPipeline
from test_web_period import NO_DATES, look, no_period, send
from test_web_static import js_function, run_node
from test_web_ui_words import forbidden_in

from auditor_ai.domain import TrialBalance
from auditor_ai.ingest import ENGLISH
from auditor_ai.ingest.content import SUMMARY_ROWS, Reading
from auditor_ai.ingest.layout import RememberedLayout, layout_key
from auditor_ai.ingest.preview import preview_file, raw_sheets
from auditor_ai.review import ReleaseStore
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, create_app
from auditor_ai.web.engagements import EngagementRefusedError, EngagementStore
from auditor_ai.web.period import BAD_CURRENCY, NO_CURRENCY, currency_for_import
from auditor_ai.web.reading import (
    CURRENCY_FROM_COLUMN,
    CURRENCY_FROM_TITLES,
    CURRENCY_NOT_FOUND,
    CURRENCY_OF_ENGAGEMENT,
    SAME_LAYOUT,
    CurrencyOut,
    currency_out,
    latest_currency,
    plain_problems,
    read_sheets,
    reading_out,
)
from auditor_ai.web.state import Workspace
from workbooks import FIRM_ACCOUNTS, firm_export, firm_rows, save, tb_rows, workbook

FIRM_FILE = "TB made-up 31DEC18.xlsx"
READ_AS = {"code": 0, "name": 1, "debit": 5, "credit": 6}
OCTETS = {"Content-Type": "application/octet-stream"}
NOT_IN_BALANCE = 'Worksheet "4 level": the debits do not equal the credits in LBP.'
"""The one thing that refuses a file (ADR 0018, decision 1)."""
SUMMARY_ROW_7 = (
    "Row 7: a summary account does not equal the sum of the accounts under it. Check those "
    "rows in the file; if they are accounts you post to, untick 'Skip summary accounts' "
    "where you choose the file."
)
LAST_PERIOD_USD = (
    "The file does not say its currency. This client's last signed period was in USD. Check it."
)
COLUMN = CurrencyOut(value=None, note=CURRENCY_FROM_COLUMN, ask=False, from_column=True)
TITLES_LBP = CurrencyOut(value="LBP", note=CURRENCY_FROM_TITLES, ask=False)
ENGAGEMENTS = CurrencyOut(value="USD", note=CURRENCY_OF_ENGAGEMENT, ask=False)
OFFERED = CurrencyOut(value="USD", note=LAST_PERIOD_USD, ask=True)
ASKED = CurrencyOut(value=None, note=CURRENCY_NOT_FOUND, ask=True)


def import_as_read(client: TestClient, path: Path, sent: dict[str, Any]) -> Any:
    """The import exactly as the screen sends it when nothing was changed on it."""
    chosen = sent["chosen"]["name"]
    i = [s["name"] for s in sent["sheets"]].index(chosen)
    reading, period, money = sent["readings"][i], sent["periods"][i], sent["currencies"][i]
    fields = {
        "sheet": chosen,
        "header_row": str(reading["header_row"]),
        **{f"col_{field}": str(column) for field, column in reading["columns"].items()},
        "period_from": period["start"],
        "period_to": period["end"],
        "confirmed_currency": money["value"],
    }
    asked = reading["summary"]
    if asked is not None:  # the accountant answered: they are summary rows
        fields["summary_accounts"] = "all"
    read = asked["set_aside"] if asked is not None else reading
    fields["approved_accounts"] = str(read["accounts"])
    fields["approved_total_debit"] = read["total_debit"]
    fields["approved_total_credit"] = read["total_credit"]
    return send(client, path, **fields)


def broken_firm_file(tmp_path: Path) -> Path:
    """The made-up export with one closing debit changed by one: nothing above it adds up."""
    rows = firm_rows()
    account = next(i for i, row in enumerate(rows) if row and row[0] == 5120000001)
    rows[account][5] = 300001
    return save(workbook({"4 level": rows}), tmp_path / FIRM_FILE)


# --- the firm's layout ---------------------------------------------------------------------------


def test_the_firms_workbook_is_read_and_only_its_summary_rows_are_asked(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client, currency=None)
    sent = look(client, firm_export(tmp_path / FIRM_FILE))
    assert sent["chosen"] == {
        "name": "4 level",
        "note": 'The worksheet "TB" also adds up, with fewer account levels; it is not read.',
    }
    tb, four = sent["readings"]
    assert (tb["readable"], tb["detail"], four["readable"], four["detail"]) == (True, 4, True, 10)
    assert four["columns"] == READ_AS
    # ADR 0019: the 26 codes that start other codes are asked about, never decided. The
    # screen is given what each answer imports to, with its control totals.
    assert (four["proven"], four["header_row"]) == (False, 3)
    assert four["questions"] == [SUMMARY_ROWS]
    asked = four["summary"]
    assert len(asked["candidates"]) == 26
    assert asked["set_aside"] == {
        "adds_up": True,
        "accounts": 8,
        "total_debit": "900000",
        "total_credit": "900000",
        "totals_checked": True,
    }
    assert (asked["kept"]["adds_up"], asked["kept"]["accounts"]) == (True, 34)
    assert asked["kept"]["totals_checked"] is False
    assert four["notes"] == [
        "Columns D and E give the same balance on every row as F and G; F and G are read."
    ]
    assert sent["currencies"][1] == TITLES_LBP.model_dump(mode="json")
    assert (sent["periods"][1]["start"], sent["periods"][1]["end"]) == ("2018-01-01", "2018-12-31")
    assert sent["periods"][1]["note"] == "Taken from the file name"
    assert "LBP" in sent["known_currencies"]


def test_imported_as_read_the_trial_balance_equals_its_truth(
    tmp_path: Path, sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy
) -> None:
    canned = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    pipeline = RecordingPipeline(canned)
    workspace = Workspace(
        token=secrets.token_urlsafe(32),
        pipeline=pipeline,
        engagements=EngagementStore(tmp_path / "private"),
    )
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    no_period(client, currency=None)
    path = firm_export(tmp_path / FIRM_FILE)
    reply = import_as_read(client, path, look(client, path))
    assert reply.status_code == 200, reply.text
    wait_for(client, "ready")
    (result,) = pipeline.results  # what the unchanged ingest read with what the screen sent
    tb = result.trial_balance
    assert [(r.account_code, r.account_name, r.debit, r.credit, r.currency) for r in tb.rows] == [
        (code, name, Decimal(debit), Decimal(credit), "LBP")
        for code, name, _, _, debit, credit in FIRM_ACCOUNTS
    ]
    assert (tb.period_start, tb.period_end) == (date(2018, 1, 1), date(2018, 12, 31))
    opened = client.get("/api/status").json()["engagement"]
    assert (opened["currency"], opened["period_end"]) == ("LBP", "2018-12-31")
    assert '"currency": "LBP"' in engagement_file(tmp_path).read_text(encoding="utf-8")


def test_a_file_that_is_not_in_balance_asks_and_says_so(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client, currency=None)
    sent = look(client, broken_firm_file(tmp_path))
    reading = sent["readings"][0]
    assert reading["proven"] is False
    assert reading["columns"] == READ_AS  # still shown, for the accountant to check
    assert reading["questions"] == [NOT_IN_BALANCE]
    assert "300001" not in str(sent["readings"])
    for question in reading["questions"]:
        assert forbidden_in(question) == []


def test_two_worksheets_that_add_up_equally_are_asked(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client, currency=None)
    sent = look(client, save(workbook({"A": firm_rows(), "B": firm_rows()}), tmp_path / "t.xlsx"))
    assert sent["chosen"] == {
        "name": None,
        "note": 'The worksheets "A", "B" each hold a trial balance that adds up. Choose the '
        "one to import.",
    }


def test_with_nothing_proven_the_rule_of_the_preview_stands(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client, currency=None)
    half = tb_rows(header=("Code", "Description", "In", "Out"))
    sent = look(client, save(workbook({"Notes": [["x"]], "Data": half}), tmp_path / "t.xlsx"))
    assert sent["chosen"] == {"name": None, "note": ""}
    assert [r["proven"] for r in sent["readings"]] == [False, False]


def test_a_csv_file_is_one_unnamed_sheet(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client)
    sent = look(client, SMALL)
    assert sent["chosen"] == {"name": "", "note": ""}
    assert sent["readings"][0]["proven"] is True
    assert sent["currencies"][0]["value"] == "USD"  # the engagement's: the titles name none
    assert sent["currencies"][0]["note"] == CURRENCY_OF_ENGAGEMENT


def test_the_amounts_are_read_with_the_number_format_of_more_options(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client)
    rows = [["Code", "Name", "DB Bal", "CR Bal"], ["101", "Capital", None, "1 234,50"]]
    rows += [["512", "Bank", "1 234,50", None]]
    path = save(workbook({"TB": rows}), tmp_path / "fr.xlsx")
    english = look(client, path)["readings"][0]
    params = {"file_name": path.name, "number_format": "1 234,50"}
    data = path.read_bytes()
    reply = client.post("/api/upload/preview", params=params, content=data, headers=OCTETS)
    assert (english["proven"], reply.json()["readings"][0]["proven"]) == (False, True)
    params["number_format"] = "1;234"
    refused = client.post("/api/upload/preview", params=params, content=data, headers=OCTETS)
    assert refused.status_code == 422


# --- the currency ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("named", "from_column", "expected", "last", "out"),
    [
        (None, True, "USD", None, COLUMN),
        ("LBP", False, None, "USD", TITLES_LBP),
        ("LBP", False, "LBP", None, TITLES_LBP),
        (None, False, "USD", "LBP", ENGAGEMENTS),
        (None, False, None, "USD", OFFERED),
        (None, False, None, None, ASKED),
    ],
)
def test_the_currency_is_proposed_by_its_rules(
    named: str | None, from_column: bool, expected: str | None, last: str | None, out: CurrencyOut
) -> None:
    assert currency_out(named, from_column=from_column, expected=expected, last_period=last) == out


def test_titles_that_name_another_currency_than_the_engagements_are_asked() -> None:
    out = currency_out("LBP", from_column=False, expected="USD", last_period=None)
    assert out == CurrencyOut(
        value=None,
        note="This engagement is in USD, but the column titles say LBP. Choose the currency of "
        "this file.",
        ask=True,
        choices=("USD", "LBP"),
    )
    assert forbidden_in(out.note) == []


def test_a_titled_file_is_never_read_in_the_engagements_default(tmp_path: Path) -> None:
    """The failure seen on 29 Nov: Lebanese pounds about to be labelled USD."""
    _, client = program(tmp_path)
    no_period(client)  # the earlier dialog's engagement: USD
    money = look(client, firm_export(tmp_path / FIRM_FILE))["currencies"][1]
    assert (money["value"], money["choices"]) == (None, ["USD", "LBP"])


def test_a_known_clients_last_currency_is_offered(tmp_path: Path) -> None:
    sign_a_period(tmp_path)  # the sample client, in USD
    _, client = program(tmp_path)
    no_period(client, known_client="sample_sal", client_code="", currency=None)
    path = save(workbook({"TB": tb_rows(above=[["As at 31/12/2026"]])}), tmp_path / "next.xlsx")
    money = look(client, path)["currencies"][0]
    assert (money["value"], money["ask"]) == ("USD", True)


def test_the_last_currency_of_a_client(tmp_path: Path) -> None:
    store = ReleaseStore(tmp_path / "private" / "releases")
    assert latest_currency(store, "nobody") is None
    sign_a_period(tmp_path)
    assert latest_currency(store, "sample_sal") == "USD"
    statements = store.paths("sample_sal", store.periods("sample_sal")[-1])[0]
    statements.write_text("{", encoding="utf-8")
    assert latest_currency(store, "sample_sal") is None


@pytest.mark.parametrize(
    ("confirmed", "expected", "from_column", "result"),
    [
        (" lbp ", None, False, "LBP"),
        ("EUR", "USD", False, "EUR"),
        (None, "USD", False, "USD"),
        ("", "USD", False, "USD"),
        (None, None, True, None),
    ],
)
def test_the_server_reads_the_confirmed_currency_again(
    confirmed: str | None, expected: str | None, from_column: bool, result: str | None
) -> None:
    assert currency_for_import(confirmed, expected=expected, from_column=from_column) == result


@pytest.mark.parametrize(
    ("confirmed", "message"), [("XYZ", BAD_CURRENCY), ("US", BAD_CURRENCY), (None, NO_CURRENCY)]
)
def test_a_currency_the_server_cannot_use_is_refused(confirmed: str | None, message: str) -> None:
    with pytest.raises(EngagementRefusedError) as refused:
        currency_for_import(confirmed, expected=None, from_column=False)
    assert refused.value.message == message
    assert forbidden_in(message) == []


def test_an_import_with_no_currency_anywhere_is_refused_before_the_file_is_read(
    tmp_path: Path,
) -> None:
    workspace, client = program(tmp_path)
    no_period(client, currency=None)
    reply = send(client, period_from="2025", period_to="2025")
    assert reply.status_code == 422
    assert reply.json()["detail"] == "the currency is not set"
    assert reply.json()["message"] == NO_CURRENCY
    reply = send(client, period_from="2025", period_to="2025", confirmed_currency="XYZ")
    assert (reply.status_code, reply.json()["message"]) == (422, BAD_CURRENCY)
    assert workspace.state is None


def test_an_engagement_is_created_without_a_currency(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    reply = create(client, **NO_DATES, currency=None)
    assert reply.status_code == 200, reply.text
    assert reply.json()["engagement"]["currency"] is None


# --- this client's layout of last time ---------------------------------------------------------


def remembered_preview(path: Path, layout: RememberedLayout) -> Any:
    _, raw = raw_sheets(path)
    cells = [r.cells for r in raw[0].rows]
    key = layout_key(cells, layout.header_row - 1)
    described = preview_file(path, remembered={key: layout})
    return read_sheets(
        raw,
        described,
        number_format=ENGLISH,
        detect_parent_accounts=True,
        expected_currency="LBP",
        last_currency=None,
        summary_accounts="all",  # the summary rows confirmed (ADR 0019)
    )


def test_this_clients_layout_of_last_time_is_used_when_the_figures_prove_it(
    tmp_path: Path,
) -> None:
    path = save(workbook({"4 level": firm_rows()}), tmp_path / "t.xlsx")
    kept = RememberedLayout(header_row=3, columns=READ_AS)
    (reading,), _, _ = remembered_preview(path, kept)
    assert (reading.proven, reading.remembered, reading.columns) == (True, True, READ_AS)
    assert reading.notes[0] == SAME_LAYOUT


def test_a_layout_of_last_time_that_no_longer_adds_up_gives_way(tmp_path: Path) -> None:
    path = save(workbook({"4 level": firm_rows()}), tmp_path / "t.xlsx")
    columns = {"code": 0, "name": 1, "debit": 3, "credit": 6}  # a debit from the movement
    (reading,), _, _ = remembered_preview(path, RememberedLayout(header_row=3, columns=columns))
    assert (reading.remembered, reading.columns) == (False, READ_AS)


# --- the sentences -------------------------------------------------------------------------------


def test_one_summary_account_and_other_problems_keep_their_own_words() -> None:
    errors = (
        "row 7: a parent account with 2 sub-account(s) whose net balance differs from their sum",
        "row 9: account name is missing",
    )
    assert plain_problems(errors, None) == (SUMMARY_ROW_7, "Row 9: the account name is missing.")


def test_a_credit_with_no_title_is_said() -> None:
    reading = Reading(
        header_row=1,
        columns={"code": 0, "name": 1, "debit": 2, "credit": 3},
        proven=True,
        inferred_credit=3,
    )
    assert reading_out(reading, "TB").notes == (
        "Column D has no title; it is read as the credit beside the debit in column C.",
    )


def test_a_new_clients_code_is_suggested_from_its_name(tmp_path: Path) -> None:
    names = ["Made-up Trading S.A.R.L.", "  Café Élise  ", "شركة الأرز", "A" * 80 + " b"]
    script = f"""
{js_function("codeFrom")}
console.log(JSON.stringify({names!r}.map(codeFrom)));
"""
    assert run_node(tmp_path, script) == [
        "made-up-trading-s-a-r-l",
        "cafe-elise",
        "",  # an Arabic name: the accountant types the code
        "a" * 64,
    ]
