"""A worksheet read by what it holds, and the reading proven (``ingest/content.py``).

The made-up workbook has the layout of a firm's export seen on 29 Nov: no title over the
account codes, titles the word list has never seen ("DB LL", "CR Bal LL"), a totals row with
no label, summary accounts on four levels, and two worksheets that both balance. Every
figure is fabricated."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from auditor_ai.ingest import IngestError, IngestOptions, load_trial_balance
from auditor_ai.ingest.content import (
    NO_SIDES,
    NO_TITLES,
    SUMMARY_ROWS,
    TWO_CURRENCIES,
    Reading,
    read_by_content,
    title_parts,
)
from auditor_ai.ingest.preview import raw_sheets
from auditor_ai.ingest.reader import RawRow, RawSheet
from workbooks import FIRM_ACCOUNTS, SMALL_CSV, Rows, firm_export, firm_rows, save, workbook

SYNTHETIC = Path(__file__).parents[2] / "data" / "synthetic"
TRUTH = [
    (code, name, Decimal(debit), Decimal(credit))
    for code, name, _, _, debit, credit in FIRM_ACCOUNTS
]


def sheet_of(rows: Rows, name: str = "Sheet1") -> RawSheet:
    return RawSheet(
        rows=tuple(RawRow(number=i, cells=tuple(row)) for i, row in enumerate(rows, 1)), name=name
    )


def read(rows: Rows, **options: object) -> Reading:
    """The worksheet as read once the reviewer has confirmed its summary rows (ADR 0019).
    What is read before that answer is the first test's and ``test_review_findings_p0``'s."""
    options.setdefault("summary_accounts", "all")
    return read_by_content(sheet_of(rows), **options)  # type: ignore[arg-type]


def test_the_firms_layout_is_read_and_only_its_summary_rows_are_asked(tmp_path: Path) -> None:
    path = firm_export(tmp_path / "TB made-up 31DEC18.xlsx")
    _, sheets = raw_sheets(path)
    assert sheets[1].name == "4 level"
    # The columns are found with no choice made. The 26 codes that start other codes are a
    # question, never a decision (ADR 0019): the reading says what each answer imports to.
    asked = read_by_content(sheets[1])
    assert (asked.proven, asked.questions) == (False, (SUMMARY_ROWS,))
    assert asked.columns == {"code": 0, "name": 1, "debit": 5, "credit": 6}
    assert asked.summary is not None
    assert len(asked.summary.candidates) == 26
    left_out, kept = asked.summary.set_aside, asked.summary.kept
    assert (left_out.adds_up, left_out.accounts, left_out.total_debit) == (True, 8, 900000)
    assert (kept.adds_up, kept.accounts) == (True, 34)
    assert kept.total_debit != left_out.total_debit  # the summary rows counted as well
    # The file's totals row agrees only without the summary rows: it corroborates the
    # answer, and never gives it.
    assert (left_out.totals_checked, kept.totals_checked) == (True, False)
    reading = read_by_content(sheets[1], summary_accounts="all")
    assert reading == Reading(
        header_row=3,
        columns={"code": 0, "name": 1, "debit": 5, "credit": 6},  # the closing pair, F and G
        currency="LBP",
        proven=True,
        accounts=8,
        summary_accounts=26,
        totals_checked=True,
        detail=10,
        same_as=(3, 4),  # the movement pair gives the same balance on every row
    )
    # Imported with exactly what was read, the trial balance equals the truth.
    result = load_trial_balance(
        path,
        entity="Made-up SAL",
        period_start=date(2018, 1, 1),
        period_end=date(2018, 12, 31),
        options=IngestOptions(
            currency=reading.currency,
            sheet="4 level",
            header_row=reading.header_row,
            columns=reading.columns,
            summary_accounts="all",
        ),
    )
    rows = result.trial_balance.rows
    assert [(r.account_code, r.account_name, r.debit, r.credit) for r in rows] == TRUTH
    assert {r.currency for r in rows} == {"LBP"}
    assert any("totals row skipped" in note.message for note in result.notes)


def test_the_less_detailed_worksheet_also_balances_and_says_how_detailed_it_is(
    tmp_path: Path,
) -> None:
    _, sheets = raw_sheets(firm_export(tmp_path / "TB 31DEC18.xlsx"))
    first = read_by_content(sheets[0], summary_accounts="all")
    assert (first.proven, first.accounts, first.detail) == (True, 7, 4)


def test_a_credit_column_with_no_title_follows_its_debit_column() -> None:
    rows = firm_rows()
    rows[2][6] = None  # "probably CR Bal LL": no title at all
    reading = read(rows)
    assert reading.columns == {"code": 0, "name": 1, "debit": 5, "credit": 6}
    assert (reading.proven, reading.inferred_credit, reading.currency) == (True, 6, "LBP")


def test_a_file_in_which_nothing_balances_is_not_proven_and_says_so() -> None:
    rows = firm_rows()
    account = next(i for i, row in enumerate(rows) if row and row[0] == 5120000001)
    rows[account][5] = 300001
    reading = read(rows)
    assert reading.proven is False
    assert reading.columns == {"code": 0, "name": 1, "debit": 5, "credit": 6}  # still shown
    # Only debits that do not equal credits refuse a file (ADR 0018, decision 1).
    assert reading.errors == ("trial balance does not balance: LBP (debits and credits differ)",)
    assert not any("300001" in error for error in reading.errors)  # a row, never a value


def test_a_totals_row_that_does_not_match_refuses_nothing_and_is_not_said_checked() -> None:
    """ADR 0018, decision 4: it is never an account, and the accounts still balance."""
    rows = firm_rows()
    rows[3][5] = 900001
    reading = read(rows)
    assert (reading.proven, reading.errors) == (True, ())
    assert reading.totals_checked is False
    assert reading.accounts == read(firm_rows()).accounts


def test_two_columns_of_amounts_with_no_side_in_their_titles_are_asked() -> None:
    rows: Rows = [[None, "Account Name", "Amount 1", "Amount 2"]]
    rows += [[101, "Capital", None, 500], [512, "Bank", 500, None]]
    reading = read(rows)
    assert (reading.proven, reading.questions) == (False, (NO_SIDES,))
    assert reading.columns == {"code": 0, "name": 1}


def test_one_balance_column_is_read_and_its_sign_is_never_proven() -> None:
    rows: Rows = [[None, "Label", "Solde LL"], [101, "Capital", -500], [512, "Bank", 500]]
    reading = read(rows)
    assert reading.columns == {"code": 0, "name": 1, "balance": 2}
    assert (reading.proven, reading.questions) == (False, ())


def test_accounts_with_no_row_of_titles_above_them_are_asked() -> None:
    reading = read([[101, "Capital", None, 500], [512, "Bank", 500, None]])
    assert (reading.proven, reading.questions) == (False, (NO_TITLES,))


def test_a_labelled_totals_row_above_the_accounts_is_not_taken_for_the_titles() -> None:
    rows: Rows = [[None, "Account Name", "DB Bal", "CR Bal"], [None, "Total", 500, 500]]
    rows += [[101, "Capital", None, 500], [512, "Bank", 500, None]]
    reading = read(rows)
    assert (reading.header_row, reading.proven, reading.totals_checked) == (1, True, True)


def test_two_closing_pairs_are_never_chosen_between() -> None:
    titles = [None, "Name", "DB Bal LL", "CR Bal LL", "DB Bal USD", "CR Bal USD"]
    rows: Rows = [titles, [101, "Capital", None, 500, None, 5], [512, "Bank", 500, None, 5, None]]
    reading = read(rows)
    assert reading.proven is False
    assert reading.questions[0].startswith(
        "This worksheet has several pairs of debit and credit columns (C and D; E and F)"
    )


def test_untitled_kinds_the_pair_with_one_side_per_row_is_the_closing_one() -> None:
    """A movement pair and a closing pair with nothing in the titles to tell them apart:
    both balance, and the closing one is the pair in which no row has both sides filled.
    The same holds whether the word list knows the titles or not."""
    for titles in (
        [None, "Name", "DB LL", "CR LL", "Dr LL", "Cr LL"],
        ["Code", "Name", "Debit", "Credit", "Debit", "Credit"],
    ):
        rows: Rows = [titles]
        rows += [[101, "Capital", 100, 600, None, 500], [512, "Bank", 900, 400, 500, None]]
        reading = read(rows)
        assert reading.columns == {"code": 0, "name": 1, "debit": 4, "credit": 5}, titles
        assert (reading.proven, reading.same_as) == (True, (2, 3)), titles


def test_two_pairs_that_both_have_one_side_per_row_are_asked() -> None:
    rows: Rows = [[None, "Name", "DB LL", "CR LL", "Dr LL", "Cr LL"]]
    rows += [[101, "Capital", None, 500, None, 500], [512, "Bank", 500, None, 500, None]]
    reading = read(rows)
    assert reading.proven is False
    assert "several pairs of debit and credit columns (C and D; E and F)" in reading.questions[0]


def test_an_opening_pair_is_never_read_as_the_balance() -> None:
    rows: Rows = [[None, "Name", "Opening DB", "Opening CR"]]
    rows += [[101, "Capital", None, 500], [512, "Bank", 500, None]]
    assert read(rows).questions == (NO_SIDES,)


def test_a_debit_and_a_credit_title_naming_two_currencies_are_asked() -> None:
    rows: Rows = [[None, "Name", "DB Bal LL", "CR Bal USD"]]
    rows += [[101, "Capital", None, 500], [512, "Bank", 500, None]]
    assert read(rows).questions == (TWO_CURRENCIES,)


def test_a_code_and_a_name_in_one_cell_are_read_as_both() -> None:
    rows: Rows = [["Compte", "DB Bal", "CR Bal"]]
    rows += [["101 Capital", None, 500], ["512 Bank", 500, None]]
    reading = read(rows)
    assert reading.columns == {"code": 0, "name": 0, "debit": 1, "credit": 2}
    assert reading.proven is True


def test_names_to_the_left_of_the_codes_are_found() -> None:
    rows: Rows = [["CR Bal", "DB Bal", "Libellé", None]]
    rows += [[500, None, "Capital", 101], [None, 500, "Banque", 512]]
    reading = read(rows)
    assert reading.columns == {"code": 3, "name": 2, "debit": 1, "credit": 0}
    assert reading.proven is True


def test_known_titles_are_still_read_and_now_proven() -> None:
    _, sheets = raw_sheets(SMALL_CSV)
    reading = read_by_content(sheets[0], currency="USD")
    assert reading.columns == {"code": 0, "name": 1, "debit": 2, "credit": 3}
    assert (reading.header_row, reading.proven, reading.accounts) == (3, True, 19)
    assert reading.currency is None  # its titles name no currency: the screen asks


def test_a_layout_warning_is_kept_as_the_question_and_nothing_else_is_tried() -> None:
    _, sheets = raw_sheets(SYNTHETIC / "layouts" / "tb_two_row_header_bad_roll_forward.csv")
    reading = read_by_content(sheets[0])
    assert reading.proven is False
    assert "does not equal the closing balance on row 6" in reading.questions[0]
    assert "debit" not in (reading.columns or {})


def test_an_empty_or_unreadable_worksheet_is_read_as_nothing() -> None:
    assert read([]) == Reading()
    assert read([["Prepared by the bookkeeper"], ["Contact", "someone"]]) == Reading()
    assert read_by_content(RawSheet(rows=(), too_large="too many rows")) == Reading()


@pytest.mark.parametrize(
    ("title", "parts"),
    [
        ("DB LL", ("debit", None, "LBP")),
        ("CR LL", ("credit", None, "LBP")),
        ("DB Bal LL", ("debit", "closing", "LBP")),
        ("CR Bal L.L.", ("credit", "closing", "LBP")),
        ("Dr", ("debit", None, None)),
        ("Deb. USD", ("debit", None, "USD")),
        ("Solde débiteur", ("debit", "closing", None)),
        ("Solde créditeur ($)", ("credit", "closing", "USD")),
        ("Opening balance Dr", ("debit", "opening", None)),
        ("Mvt CR", ("credit", "movement", None)),
        ("رصيد مدين ل.ل", ("debit", "closing", "LBP")),
        ("الدائن", ("credit", None, None)),
        ("Bal LBP", (None, "closing", "LBP")),
        ("Debit / Credit", (None, None, None)),  # both sides: neither
        ("LL USD", (None, None, None)),  # two currencies: neither
        ("Account Name", (None, None, None)),
        (None, (None, None, None)),
    ],
)
def test_a_title_is_read_by_its_parts(title: object, parts: tuple[object, ...]) -> None:
    read_as = title_parts(title)
    assert (read_as.side, read_as.kind, read_as.currency) == parts


DEBIT_TITLES = ("DB Bal LL", "Dr Bal", "Solde débiteur", "DB bal. L.L.", "Debit balance")
CREDIT_TITLES = ("CR Bal LL", "Cr Bal", "Solde créditeur", "CR bal. L.L.", "Credit balance")


@given(
    order=st.permutations(["code", "name", "pair", "movement", "empty"]),
    debit_title=st.sampled_from(DEBIT_TITLES),
    credit_title=st.sampled_from(CREDIT_TITLES),
    blank_rows=st.integers(min_value=0, max_value=3),
    code_titled=st.booleans(),
    name_first=st.booleans(),
)
def test_shuffled_columns_and_abbreviated_titles_read_to_the_same_trial_balance(  # noqa: PLR0913, PLR0917
    order: list[str],
    debit_title: str,
    credit_title: str,
    blank_rows: int,
    code_titled: bool,
    name_first: bool,
) -> None:
    """The same accounts, whatever the order of the columns and the wording of the titles."""
    blocks = {
        "code": [["Code" if code_titled else None], *[[int(a[0])] for a in FIRM_ACCOUNTS]],
        "name": [["Account Name"], *[[a[1]] for a in FIRM_ACCOUNTS]],
        "pair": [
            [debit_title, credit_title],
            *[[a[4] or None, a[5] or None] for a in FIRM_ACCOUNTS],
        ],
        "movement": [["Mvt DB", "Mvt CR"], *[[a[2] or None, a[3] or None] for a in FIRM_ACCOUNTS]],
        "empty": [[None]] * (len(FIRM_ACCOUNTS) + 1),
    }
    order = [block for block in order if block != "name"]  # the names stay beside the codes
    order.insert(order.index("code") + (0 if name_first else 1), "name")
    rows: Rows = [[] for _ in range(blank_rows)]
    for line in range(len(FIRM_ACCOUNTS) + 1):
        rows.append([cell for block in order for cell in blocks[block][line]])
    sheet = sheet_of(rows)
    reading = read_by_content(sheet, currency="LBP")
    assert reading.proven is True, reading
    assert reading.accounts == len(FIRM_ACCOUNTS)
    columns = reading.columns or {}
    titles = rows[blank_rows]
    assert (titles[columns["debit"]], titles[columns["credit"]]) == (debit_title, credit_title)
    names = [row[columns["name"]] for row in rows[blank_rows + 1 :]]
    codes = [str(row[columns["code"]]) for row in rows[blank_rows + 1 :]]
    assert list(zip(codes, names, strict=True)) == [(a[0], a[1]) for a in FIRM_ACCOUNTS]


def test_the_firm_workbook_helper_is_what_the_plan_describes(tmp_path: Path) -> None:
    rows = firm_rows()
    assert rows[:2] == [[], []]  # blank rows, then the titles
    assert rows[2] == [None, "Account Name", None, "DB LL", "CR LL", "DB Bal LL", "CR Bal LL"]
    assert rows[3][:3] == [None, None, None]  # the first data row: totals with no label
    codes = [str(row[0]) for row in rows[4:]]
    for code in ("1", "13", "138", "1380", "1380000001"):
        assert code in codes
    path = save(workbook({"TB": firm_rows(accounts=False), "4 level": rows}), tmp_path / "x.xlsx")
    assert [sheet.name for sheet in raw_sheets(path)[1]] == ["TB", "4 level"]


# --- two rules from the firm's real file (29 Nov) ------------------------------------------


def test_a_row_with_a_code_and_no_name_whose_amounts_equal_the_accounts_is_the_totals_row() -> None:
    rows = firm_rows()
    rows[3][0] = 8  # some exports put a count or a level where the code goes
    reading = read(rows)
    assert (reading.proven, reading.totals_checked, reading.accounts) == (True, True, 8)


def test_a_row_with_a_code_and_no_name_that_does_not_add_up_is_never_an_account() -> None:
    """ADR 0018, decision 4: amounts and no name is not counted, whatever its code cell holds."""
    rows = firm_rows()
    rows[3][0] = 8
    rows[3][5] = 1
    reading = read(rows)
    assert (reading.proven, reading.errors) == (True, ())
    assert reading.totals_checked is False
    assert reading.accounts == read(firm_rows()).accounts


CURRENCY_TITLED = [
    ["Code", "Name", "Debit", "Credit", "Currency"],
    ["101", "Capital", None, 500, 500],
    ["512", "Bank", 500, None, 500],
]


def test_a_column_of_amounts_titled_as_the_currency_is_never_the_currency(tmp_path: Path) -> None:
    path = save(workbook({"TB": CURRENCY_TITLED}), tmp_path / "t.xlsx")
    day = date(2025, 12, 31)
    result = load_trial_balance(
        path,
        entity="X",
        period_start=date(2025, 1, 1),
        period_end=day,
        options=IngestOptions(currency="LBP"),
    )
    assert {r.currency for r in result.trial_balance.rows} == {"LBP"}
    assert any(
        n.message == "column E has a currency title but holds amounts; it is not read as the "
        "currency"
        for n in result.notes
    )
    reading = read_by_content(raw_sheets(path)[1][0], currency="LBP")
    assert "currency" not in (reading.columns or {})
    assert reading.proven is True  # set aside with a note, not asked
    set_aside = (
        "Column E has a currency title but does not hold currency codes, so it is not chosen; "
        "the engagement's currency is used."
    )
    assert reading.notes == (set_aside,)


def test_a_column_of_amounts_chosen_as_the_currency_is_refused(tmp_path: Path) -> None:
    path = save(workbook({"TB": CURRENCY_TITLED}), tmp_path / "t.xlsx")
    columns = {"code": 0, "name": 1, "debit": 2, "credit": 3, "currency": 4}
    with pytest.raises(IngestError) as refused:
        load_trial_balance(
            path,
            entity="X",
            period_start=date(2025, 1, 1),
            period_end=date(2025, 12, 31),
            options=IngestOptions(currency="LBP", header_row=1, columns=columns),
        )
    assert refused.value.errors == (
        "column E is chosen as the currency, but it holds amounts, not currency codes",
    )


def test_a_currency_column_of_codes_is_still_read(tmp_path: Path) -> None:
    rows = [["Code", "Name", "Debit", "Credit", "Currency"]]
    rows += [["101", "Capital", None, 500, "USD"], ["512", "Bank", 500, None, "USD"]]
    path = save(workbook({"TB": rows}), tmp_path / "t.xlsx")
    result = load_trial_balance(
        path, entity="X", period_start=date(2025, 1, 1), period_end=date(2025, 12, 31)
    )
    assert {r.currency for r in result.trial_balance.rows} == {"USD"}
