"""Importing workbooks as accountants really send them: several worksheets, the trial balance
on any of them, titles above the table, column names the program does not know, one signed
balance column. Every workbook here is synthetic and built in a temporary folder."""

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import xlwt

from auditor_ai.ingest import IngestError, IngestOptions, IngestResult, load_trial_balance
from workbooks import ACCOUNTS, NOTES, multi_sheet, save, signed_rows, tb_rows, workbook

D = Decimal
COLUMNS = {"code": 0, "name": 1, "debit": 2, "credit": 3}
SYNTHETIC = Path(__file__).parents[2] / "data" / "synthetic"


def load(path: Path, **options: Any) -> IngestResult:
    options.setdefault("currency", "USD")
    return load_trial_balance(
        path,
        entity="Synthetic SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(**options),
    )


def refused(path: Path, **options: Any) -> IngestError:
    with pytest.raises(IngestError) as caught:
        load(path, **options)
    return caught.value


def messages(result: IngestResult) -> list[str]:
    return [note.message for note in result.notes]


def amounts(result: IngestResult) -> list[tuple[str, Decimal, Decimal]]:
    return [(r.account_code, r.debit, r.credit) for r in result.trial_balance.rows]


EXPECTED = [(code, D(debit), D(credit)) for code, _, debit, credit in ACCOUNTS]


# --- which worksheet ----------------------------------------------------------------------------


def test_the_trial_balance_on_the_first_sheet_is_read_beside_a_notes_sheet(tmp_path: Path) -> None:
    """The defect: a second worksheet holding anything at all made the whole file refused."""
    path = save(workbook({"TB": tb_rows(), "Notes": NOTES}), tmp_path / "tb.xlsx")
    result = load(path)
    assert amounts(result) == EXPECTED
    assert "sheet 'TB' read; sheets not read: 'Notes'" in messages(result)


def test_the_trial_balance_on_the_second_sheet_is_found_by_its_titles(tmp_path: Path) -> None:
    path = save(workbook({"Cover": NOTES, "TB": tb_rows()}), tmp_path / "tb.xlsx")
    result = load(path)
    assert amounts(result) == EXPECTED
    assert "sheet 'TB' read; sheets not read: 'Cover'" in messages(result)


def test_a_blank_sheet_and_a_hidden_notes_sheet_are_named_as_not_read(tmp_path: Path) -> None:
    sheets = {"Cover": NOTES, "TB": tb_rows(), "Blank": [], "Old": [["superseded"]]}
    path = save(workbook(sheets, hidden=("Old",)), tmp_path / "tb.xlsx")
    result = load(path)
    assert amounts(result) == EXPECTED
    note = "sheet 'TB' read; sheets not read: 'Cover', 'Blank' (empty), 'Old' (hidden)"
    assert note in messages(result)


def test_a_single_sheet_workbook_gets_no_note_about_sheets(tmp_path: Path) -> None:
    result = load(save(workbook({"TB": tb_rows()}), tmp_path / "tb.xlsx"))
    assert amounts(result) == EXPECTED
    assert not [m for m in messages(result) if m.startswith("sheet ")]


def test_a_hidden_trial_balance_that_is_the_only_candidate_is_read_and_said_to_be_hidden(
    tmp_path: Path,
) -> None:
    path = save(workbook({"Cover": NOTES, "TB": tb_rows()}, hidden=("TB",)), tmp_path / "tb.xlsx")
    result = load(path)
    assert amounts(result) == EXPECTED
    assert "sheet 'TB' is hidden in the workbook" in messages(result)


def test_two_sheets_that_look_like_a_trial_balance_are_never_chosen_between(tmp_path: Path) -> None:
    sheets = {"TB 2025": tb_rows(), "TB 2024": tb_rows(), "Notes": NOTES}
    path = save(workbook(sheets), tmp_path / "tb.xlsx")
    error = refused(path)
    assert error.errors == (
        (
            "workbook has 2 sheets that look like a trial balance (TB 2025, TB 2024); "
            "name the sheet to read"
        ),
    )
    assert error.sheet is None
    named = load(path, sheet="TB 2024")
    assert amounts(named) == EXPECTED
    assert "sheet 'TB 2024' read; sheets not read: 'TB 2025', 'Notes'" in messages(named)


def test_a_hidden_second_candidate_still_makes_the_choice_unclear(tmp_path: Path) -> None:
    sheets = {"TB": tb_rows(), "TB before adjustments": tb_rows()}
    path = save(workbook(sheets, hidden=("TB before adjustments",)), tmp_path / "tb.xlsx")
    assert "2 sheets that look like a trial balance" in refused(path).errors[0]


def test_a_sheet_whose_titles_are_ambiguous_counts_as_a_candidate(tmp_path: Path) -> None:
    doubled = tb_rows(header=("Code", "Name", "Debit", "Credit", "Debit"))
    path = save(workbook({"TB": tb_rows(), "Movements": doubled}), tmp_path / "tb.xlsx")
    assert "(TB, Movements); name the sheet to read" in refused(path).errors[0]
    alone = save(workbook({"Movements": doubled, "Notes": NOTES}), tmp_path / "alone.xlsx")
    error = refused(alone)
    assert "has 2 columns for 'debit'" in error.errors[0]
    assert error.sheet == "Movements"


def test_several_sheets_and_no_recognisable_titles_names_them_all(tmp_path: Path) -> None:
    odd = tb_rows(header=("Ref", "Label", "In", "Out"))
    path = save(workbook({"Data": odd, "Notes": NOTES}), tmp_path / "tb.xlsx")
    error = refused(path)
    assert error.errors[0].startswith("workbook has 2 sheets with data (Data, Notes) and none has")
    assert error.errors[0].endswith("name the sheet to read")


def test_a_sheet_over_the_limit_beside_the_trial_balance_does_not_block_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auditor_ai.ingest import reader  # noqa: PLC0415 (patched here only)

    long_list: list[list[object]] = [[f"line {n}"] for n in range(40)]
    path = save(workbook({"TB": tb_rows(), "Ledger": long_list}), tmp_path / "tb.xlsx")
    monkeypatch.setattr(reader, "MAX_ROWS", 20)
    assert amounts(load(path)) == EXPECTED
    assert refused(path, sheet="Ledger").errors == ("sheet has 40 rows; the limit is 20",)


def test_an_old_xls_workbook_with_a_hidden_sheet_and_notes_is_read_the_same_way(
    tmp_path: Path,
) -> None:
    book = xlwt.Workbook()
    cover = book.add_sheet("Cover")
    cover.write(0, 0, "Prepared by the bookkeeper")
    tb = book.add_sheet("TB")
    for r, row in enumerate(tb_rows()):
        for c, value in enumerate(row):
            if value is not None:
                tb.write(r, c, value)
    old = book.add_sheet("Old")
    old.write(0, 0, "superseded")
    old.visibility = 1
    book.add_sheet("Blank")
    path = tmp_path / "tb.xls"
    book.save(str(path))
    result = load(path)
    assert amounts(result) == EXPECTED
    note = "sheet 'TB' read; sheets not read: 'Cover', 'Old' (hidden), 'Blank' (empty)"
    assert note in messages(result)


# --- where the table starts, and which columns --------------------------------------------------


def test_titles_several_rows_down_are_found_and_the_rows_above_are_noted(tmp_path: Path) -> None:
    above = [["Synthetic SAL"], ["Trial balance at 31/12/2025"], [], ["Printed 05/01/2026"], []]
    path = save(workbook({"Notes": NOTES, "TB": tb_rows(above=above)}), tmp_path / "tb.xlsx")
    result = load(path)
    assert amounts(result) == EXPECTED
    assert (6, "header found on row 6; the rows above it were skipped") in [
        (n.row, n.message) for n in result.notes
    ]


@pytest.mark.parametrize(
    "header",
    [
        ("GL Code", "Account Title", "Debit Balance", "Credit Balance"),
        ("N° de compte", "Intitulé du compte", "Solde débiteur", "Solde créditeur"),
        ("رمز الحساب", "وصف الحساب", "رصيد مدين", "رصيد دائن"),
    ],
)
def test_common_english_french_and_arabic_titles_are_recognised(
    tmp_path: Path, header: tuple[str, ...]
) -> None:
    path = save(workbook({"TB": tb_rows(header=header)}), tmp_path / "tb.xlsx")
    assert amounts(load(path)) == EXPECTED


def test_unknown_titles_are_refused_until_the_reviewer_chooses_the_columns(tmp_path: Path) -> None:
    odd = tb_rows(header=("Ref", "Label", "In", "Out"), above=[["Synthetic SAL"]])
    path = save(workbook({"Data": odd}), tmp_path / "tb.xlsx")
    error = refused(path)
    assert "no header row found" in error.errors[0]
    assert error.sheet == "Data"
    result = load(path, header_row=2, columns=COLUMNS)
    assert amounts(result) == EXPECTED
    chosen = "columns chosen by the reviewer: account code = A, account name = B, "
    assert (2, chosen + "debit = C, credit = D") in [(n.row, n.message) for n in result.notes]


def test_the_reviewers_columns_win_over_the_titles(tmp_path: Path) -> None:
    """Opening balances sit under "Debit" and "Credit"; the closing ones are what is wanted."""
    header = ("Code", "Name", "Debit", "Credit", "Closing Dr", "Closing Cr")
    rows: list[list[object]] = [list(header)]
    rows += [[c, n, 1, 1, d or None, cr or None] for c, n, d, cr in ACCOUNTS]
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    assert {(r.debit, r.credit) for r in load(path).trial_balance.rows} == {(D(1), D(1))}
    closing = load(path, header_row=1, columns={"code": 0, "name": 1, "debit": 4, "credit": 5})
    assert amounts(closing) == EXPECTED


@pytest.mark.parametrize(
    ("options", "problem"),
    [
        ({"columns": COLUMNS}, "the header row and the columns are chosen together: give both"),
        ({"header_row": 1}, "the header row and the columns are chosen together: give both"),
        ({"header_row": 99, "columns": COLUMNS}, "header row 99 is not in the file"),
        (
            {"header_row": 1, "columns": {**COLUMNS, "opening": 4}},
            "unknown column field(s): opening",
        ),
        (
            {"header_row": 1, "columns": {"debit": 2, "credit": 3}},
            "no column is chosen for: account code, account name",
        ),
        (
            {"header_row": 1, "columns": {"code": 0, "name": 1, "debit": 2}},
            "choose a debit and a credit column, or one balance column",
        ),
        (
            {"header_row": 1, "columns": {**COLUMNS, "balance": 3}},
            "choose debit and credit columns, or one balance column, not both",
        ),
        (
            {"header_row": 1, "columns": {**COLUMNS, "credit": 2}},
            "the same column is chosen for two fields",
        ),
        (
            {"header_row": 1, "columns": {**COLUMNS, "credit": 9}},
            "the column chosen is outside the file for: credit",
        ),
        (
            {"header_row": 1, "columns": {**COLUMNS, "code": -1}},
            "the column chosen is outside the file for: account code",
        ),
    ],
)
def test_a_wrong_choice_of_columns_is_refused_in_words(
    tmp_path: Path, options: dict[str, Any], problem: str
) -> None:
    path = save(workbook({"TB": tb_rows()}), tmp_path / "tb.xlsx")
    error = refused(path, **options)
    assert error.errors == (problem,)
    assert error.sheet == "TB"


def test_the_reviewers_columns_also_apply_to_a_csv(tmp_path: Path) -> None:
    path = tmp_path / "tb.csv"
    path.write_text("code,name,debit,credit,cr2\n512,Bank,5,,\n101,Capital,,9,5\n", "utf-8")
    assert "does not balance" in refused(path).errors[0]
    result = load(path, header_row=1, columns={"code": 0, "name": 1, "debit": 2, "credit": 4})
    assert [(r.debit, r.credit) for r in result.trial_balance.rows] == [(D(5), D(0)), (D(0), D(5))]


# --- one signed balance column ------------------------------------------------------------------


def test_one_balance_column_needs_the_sign_to_be_said(tmp_path: Path) -> None:
    path = save(workbook({"TB": signed_rows()}), tmp_path / "tb.xlsx")
    error = refused(path)
    assert error.errors == (
        "amounts are in one balance column: say whether a positive amount is a debit or a credit",
    )
    assert error.sheet == "TB"


def test_signed_balances_with_debits_positive(tmp_path: Path) -> None:
    path = save(workbook({"Notes": NOTES, "TB": signed_rows()}), tmp_path / "tb.xlsx")
    result = load(path, balance_sign="debit_positive")
    assert amounts(result) == EXPECTED
    note = (
        "amounts read from one balance column (C): a positive amount is a debit, a negative "
        "amount a credit"
    )
    assert note in messages(result)


def test_signed_balances_with_credits_positive(tmp_path: Path) -> None:
    rows = signed_rows(header=("Compte", "Libellé", "Solde"), credit_positive=True)
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    result = load(path, balance_sign="credit_positive")
    assert amounts(result) == EXPECTED
    assert any(
        "a positive amount is a credit, a negative amount a debit" in m for m in messages(result)
    )


def test_the_wrong_sign_still_balances_but_puts_every_amount_on_the_other_side(
    tmp_path: Path,
) -> None:
    """Why the sign is the reviewer's explicit choice: no check on the file can tell."""
    path = save(workbook({"TB": signed_rows()}), tmp_path / "tb.xlsx")
    flipped = load(path, balance_sign="credit_positive")
    assert amounts(flipped) == [(code, credit, debit) for code, debit, credit in EXPECTED]


def test_signed_text_amounts_in_brackets_and_a_net_total_row(tmp_path: Path) -> None:
    rows: list[list[object]] = [
        ["Code", "Name", "Balance"],
        ["512", "Bank", "1,500.00"],
        ["101", "Capital", "(1,500.00)"],
        ["531", "Cash", None],
        ["Total", None, 0],
    ]
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    result = load(path, balance_sign="debit_positive")
    assert amounts(result) == [
        ("512", D("1500.00"), D(0)),
        ("101", D(0), D("1500.00")),
        ("531", D(0), D(0)),
    ]
    assert "rows with no amount, read as zero: 4" in messages(result)
    assert "totals row skipped; it matches the sum of the account rows" in messages(result)
    assert all(
        not r.debit.is_signed() and not r.credit.is_signed() for r in result.trial_balance.rows
    )


def test_a_net_total_that_is_not_the_net_of_the_rows_is_refused(tmp_path: Path) -> None:
    rows: list[list[object]] = [
        ["Code", "Name", "Balance"],
        ["512", "Bank", 100],
        ["101", "Capital", -100],
        ["Total", None, 40],
    ]
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    for sign in ("debit_positive", "credit_positive"):
        assert "totals row does not equal the sum" in refused(path, balance_sign=sign).errors[0]


def test_signed_balances_that_do_not_net_to_zero_are_unbalanced(tmp_path: Path) -> None:
    rows: list[list[object]] = [
        ["Code", "Name", "Balance"],
        ["512", "Bank", 100],
        ["101", "Cap", -90],
    ]
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    error = refused(path, balance_sign="debit_positive")
    assert error.errors == ("trial balance does not balance: USD (debits and credits differ)",)


def test_a_sign_given_for_debit_and_credit_columns_is_refused(tmp_path: Path) -> None:
    path = save(workbook({"TB": tb_rows()}), tmp_path / "tb.xlsx")
    assert refused(path, balance_sign="debit_positive").errors == (
        "a sign for a balance column was given, but the amounts are in debit and credit columns",
    )


def test_a_balance_title_beside_a_debit_title_is_not_read_as_a_layout(tmp_path: Path) -> None:
    """Debit with Balance and no Credit: which amounts to read is not clear, so nothing is."""
    rows: list[list[object]] = [["Code", "Name", "Debit", "Balance"], ["512", "Bank", 1, 1]]
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    assert "no header row found" in refused(path, balance_sign="debit_positive").errors[0]


def test_two_balance_columns_are_ambiguous(tmp_path: Path) -> None:
    rows: list[list[object]] = [["Code", "Name", "Balance", "Solde"], ["512", "Bank", 1, 1]]
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    error = refused(path, balance_sign="debit_positive")
    assert "has 2 columns for 'balance'; which one to use is ambiguous" in error.errors[0]


def test_debit_and_credit_are_read_when_a_balance_column_sits_beside_them(tmp_path: Path) -> None:
    rows: list[list[object]] = [["Code", "Name", "Debit", "Credit", "Balance"]]
    rows += [[c, n, d or None, cr or None, d - cr] for c, n, d, cr in ACCOUNTS]
    path = save(workbook({"TB": rows}), tmp_path / "tb.xlsx")
    assert amounts(load(path)) == EXPECTED


# --- what is wrong in the rows, with the worksheet and the row ----------------------------------


def test_leading_zeros_of_a_code_stored_as_text_are_kept(tmp_path: Path) -> None:
    accounts = (("0401", "Suppliers", 0, 700), ("00512", "Bank", 700, 0))
    path = save(workbook({"Notes": NOTES, "TB": tb_rows(accounts=accounts)}), tmp_path / "tb.xlsx")
    assert [r.account_code for r in load(path).trial_balance.rows] == ["0401", "00512"]


def test_row_problems_name_the_worksheet_and_every_row(tmp_path: Path) -> None:
    rows = tb_rows()
    rows.append(["512", "Bank again", 5, None])  # row 8: a duplicate code
    rows.append([None, "No code", 5, None])  # row 9
    rows.append(["630", None, 5, None])  # row 10: no name
    rows.append(["640", "Not a number", "12O.00", None])  # row 11: a letter O
    rows.append(["Total class 6", None, 5, None])  # row 12: a subtotal
    path = save(workbook({"Cover": NOTES, "TB 2025": rows}), tmp_path / "tb.xlsx")
    error = refused(path)
    assert error.sheet == "TB 2025"
    assert error.errors == (
        "row 8: duplicate account code in USD (first on row 5)",
        "row 9: account code is missing",
        "row 10: account name is missing",
        "row 11: debit: not an amount in format 1,234.50",
        (
            "row 12: looks like a subtotal row; subtotal rows are not supported yet: export "
            "without them or remove them"
        ),
    )
    assert str(error).startswith("5 problem(s) in the trial balance file (sheet 'TB 2025'):")


def test_an_account_with_no_amount_is_read_as_zero_and_listed(tmp_path: Path) -> None:
    rows = tb_rows()
    rows.append(["531", "Cash on hand", None, None])  # row 8
    rows.append(["532", "Petty cash", "", " "])  # row 9
    result = load(save(workbook({"TB": rows}), tmp_path / "tb.xlsx"))
    assert amounts(result)[-2:] == [("531", D(0), D(0)), ("532", D(0), D(0))]
    assert "rows with no amount, read as zero: 8, 9" in messages(result)


def test_an_unbalanced_trial_balance_names_the_worksheet_and_the_currency(tmp_path: Path) -> None:
    accounts = (*ACCOUNTS[:-1], ("701", "Sales of goods", 0, 19000))
    path = save(workbook({"Cover": NOTES, "TB": tb_rows(accounts=accounts)}), tmp_path / "tb.xlsx")
    error = refused(path)
    assert error.errors == ("trial balance does not balance: USD (debits and credits differ)",)
    assert error.sheet == "TB"


def test_each_currency_must_balance_on_its_own(tmp_path: Path) -> None:
    rows: list[list[object]] = [
        ["Code", "Name", "Debit", "Credit", "Currency"],
        ["512", "Bank", 100, None, "USD"],
        ["101", "Capital", None, 100, "USD"],
        ["513", "Bank LBP", 900, None, "LBP"],
        ["102", "Capital LBP", None, 800, "LBP"],
    ]
    path = save(workbook({"Notes": NOTES, "TB": rows}), tmp_path / "tb.xlsx")
    error = refused(path, currency=None)
    assert error.errors == ("trial balance does not balance: LBP (debits and credits differ)",)


def test_a_csv_problem_names_no_worksheet(tmp_path: Path) -> None:
    path = tmp_path / "tb.csv"
    path.write_text("code,name,debit,credit\n512,Bank,x,\n", "utf-8")
    error = refused(path)
    assert error.sheet is None
    assert str(error).startswith("1 problem(s) in the trial balance file:\n")


# --- the file itself, and what comes after ------------------------------------------------------


def test_the_original_file_is_never_changed(tmp_path: Path) -> None:
    path = multi_sheet(tmp_path / "client.xlsx")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    stamp = path.stat().st_mtime_ns
    load(path)
    refused(path, sheet="Cover")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert path.stat().st_mtime_ns == stamp
    assert sorted(p.name for p in tmp_path.iterdir()) == ["client.xlsx"]


def test_the_multi_sheet_workbook_gives_exactly_the_trial_balance_of_the_csv(
    tmp_path: Path,
) -> None:
    """The same accounts in a workbook with a cover, an empty and a hidden sheet: the same
    ``TrialBalance``, so everything computed from it afterwards is the same."""

    def sample(path: Path) -> IngestResult:
        return load_trial_balance(
            path,
            entity="Sample Trading SAL",
            period_start=date(2025, 1, 1),
            period_end=date(2025, 12, 31),
            options=IngestOptions(currency="USD"),
        )

    from_workbook = sample(multi_sheet(tmp_path / "client.xlsx"))
    from_csv = sample(SYNTHETIC / "tb_small_usd.csv")
    assert from_workbook.trial_balance == from_csv.trial_balance
    note = "sheet 'TB 2025' read; sheets not read: 'Cover', 'Empty' (empty), 'Old notes' (hidden)"
    assert note in messages(from_workbook)
