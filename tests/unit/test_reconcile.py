"""``auditor-ai reconcile``: the import equals the source file, or the kind of difference is
named. Every workbook is made up (``tests/workbooks.py``).

The check is given the truth of the made-up export as plain data (``FIRM_ACCOUNTS``), then
that truth with one fault at a time: a changed amount, a dropped row, a totals row counted as
an account. The command is run on whole files. The last tests prove the terminal never shows
a name, a code or an amount of the workbook, on the pass path, the fail path and the error
path.
"""

import ast
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from auditor_ai.cli import main
from auditor_ai.domain import TrialBalanceRow
from auditor_ai.ingest import IngestError
from auditor_ai.ingest.validate import summary_candidates as the_imports
from auditor_ai.reconcile import check as checking
from auditor_ai.reconcile import command
from auditor_ai.reconcile.check import Claim, Imported, Outcome, check
from auditor_ai.reconcile.source import SourceRow, amount_of, read_cells, text_of
from workbooks import (
    FIRM_ACCOUNTS,
    NOTES,
    Rows,
    firm_export,
    firm_rows,
    multi_sheet,
    save,
    signed_rows,
    tb_rows,
    workbook,
)

D = Decimal
SYNTHETIC = Path(__file__).parents[2] / "data" / "synthetic"
FILE = "Made-up Client 31DEC18.xlsx"
PERIOD = (date(2018, 1, 1), date(2018, 12, 31))
FIRM_COLUMNS = {"code": 0, "name": 1, "debit": 5, "credit": 6}
TRUTH = tuple(Imported(code, D(dr), D(cr), "LBP") for code, _, _, _, dr, cr in FIRM_ACCOUNTS)
"""What a correct import of the made-up export holds: the closing balances, in LBP."""
BANK, CAPITAL, SUMMARY_OF_BANKS = 5120000001, 1010000001, 5120
LARGE = D("900000000000000.55")
"""An invented amount of sixteen digits and two decimals: more than a float can hold."""


def firm_claim(rows: tuple[Imported, ...] = TRUTH, **changed: object) -> Claim:
    details: dict[str, object] = {
        "header_row": 3,
        "columns": FIRM_COLUMNS,
        "rows": rows,
        "period": PERIOD,
        "expected_period": PERIOD,
        "currency": "LBP",
        "summary_answer": "all",  # the reviewer said every candidate is a summary account
    }
    return Claim(**{**details, **changed})  # type: ignore[arg-type]


def source_of(rows: Rows) -> list[SourceRow]:
    return [SourceRow(number, tuple(cells)) for number, cells in enumerate(rows, start=1)]


def row_of(rows: Rows, code: int) -> list[object]:
    return next(row for row in rows if row and row[0] == code)


def with_row(rows: tuple[Imported, ...], changed: Imported) -> tuple[Imported, ...]:
    return tuple(changed if row.code == changed.code else row for row in rows)


def categories(outcome: Outcome) -> dict[str, int]:
    found: dict[str, int] = {}
    for finding in outcome.findings:
        found[finding.category] = found.get(finding.category, 0) + 1
    return found


CONFIRMED = ("--summary-accounts", "all")
"""The reviewer's answer about the rows that may be summary accounts (ADR 0019)."""


def run(
    path: Path,
    out_dir: Path,
    *extra: str,
    end: str = "2018-12-31",
    answer: tuple[str, ...] = CONFIRMED,
) -> tuple[int, str]:
    out = io.StringIO()
    argv = ["reconcile", str(path), "--period-end", end, "--out", str(out_dir), *answer, *extra]
    return main(argv, out=out), out.getvalue()


def report_of(text: str) -> str:
    line = next(line for line in text.splitlines() if line.startswith("Full report: "))
    return Path(line.removeprefix("Full report: ")).read_text(encoding="utf-8")


# --- the check, on the truth and on one fault at a time ------------------------------


def test_the_truth_of_the_made_up_export_reconciles() -> None:
    outcome = check(source_of(firm_rows()), firm_claim())
    assert outcome.passed
    assert (outcome.source_accounts, outcome.compared, outcome.summaries_read) == (8, 8, 0)
    assert outcome.reasons() == {checking.SUMMARY_BY_ANSWER: 26, checking.TOTALS_ROW: 1}
    assert outcome.titles == {
        "code": "",
        "name": "Account Name",
        "debit": "DB Bal LL",
        "credit": "CR Bal LL",
    }


def test_a_changed_amount_is_found_on_its_account_and_in_the_total() -> None:
    first = TRUTH[0]
    wrong = with_row(TRUTH, Imported(first.code, first.debit, first.credit + 1, "LBP"))
    outcome = check(source_of(firm_rows()), firm_claim(wrong))
    assert categories(outcome) == {checking.AMOUNT: 1, checking.TOTAL_CREDITS: 1}
    (finding,) = [f for f in outcome.findings if f.category == checking.AMOUNT]
    assert finding.row is not None
    assert firm_rows()[finding.row - 1][0] == CAPITAL  # the row of the account in the worksheet
    assert "500001" in finding.detail  # the detail is for the private report


def test_one_cent_on_a_large_amount_is_a_difference() -> None:
    """Exact decimals: as floats the two amounts would be equal."""
    assert float(LARGE) == float(LARGE + D("0.01"))
    rows = firm_rows()
    row_of(rows, BANK)[5] = str(LARGE)
    row_of(rows, CAPITAL)[6] = str(LARGE)
    truth = with_row(TRUTH, Imported(str(BANK), LARGE, D(0), "LBP"))
    truth = with_row(truth, Imported(str(CAPITAL), D(0), LARGE, "LBP"))
    exact = check(source_of(rows), firm_claim(truth))
    assert checking.AMOUNT not in categories(exact)
    off = with_row(truth, Imported(str(BANK), LARGE + D("0.01"), D(0), "LBP"))
    found = categories(check(source_of(rows), firm_claim(off)))
    assert (found[checking.AMOUNT], found[checking.TOTAL_DEBITS]) == (1, 1)


def test_a_dropped_row_is_an_account_left_out_with_no_reason() -> None:
    outcome = check(source_of(firm_rows()), firm_claim(TRUTH[:-1]))
    found = categories(outcome)
    assert found[checking.LEFT_OUT] == 1
    assert found[checking.ROW_COUNT] == 1
    assert found[checking.TOTAL_CREDITS] == 1  # the dropped account held a credit
    assert checking.TOTAL_DEBITS not in found


def test_an_account_that_is_not_in_the_file_is_found() -> None:
    extra = (*TRUTH, Imported("9990000001", D(0), D(0), "LBP"))
    found = categories(check(source_of(firm_rows()), firm_claim(extra)))
    assert found == {checking.NOT_IN_SOURCE: 1, checking.ROW_COUNT: 1}


def test_the_totals_row_counted_as_an_account_is_named() -> None:
    """A totals row with something in its code cell, read as one more account: the file
    still balances, so only this check sees it."""
    rows = firm_rows()
    rows[3][0], rows[3][1] = 8, "Count"
    doubled = (*TRUTH, Imported("8", D(900000), D(900000), "LBP"))
    found = categories(check(source_of(rows), firm_claim(doubled)))
    assert found[checking.TOTALS_COUNTED] == 1


def test_two_accounts_that_mirror_each_other_are_not_a_totals_row() -> None:
    rows: Rows = [["Code", "Name", "Debit", "Credit"], ["512", "Bank", 5, None]]
    rows.append(["101", "Capital", None, 5])
    claim = Claim(
        header_row=1,
        columns={"code": 0, "name": 1, "debit": 2, "credit": 3},
        rows=(Imported("512", D(5), D(0), "USD"), Imported("101", D(0), D(5), "USD")),
        period=PERIOD,
        expected_period=PERIOD,
        currency="USD",
    )
    assert check(source_of(rows), claim).passed


def test_a_summary_account_read_beside_its_accounts_is_counted_twice() -> None:
    summary = row_of(firm_rows(), SUMMARY_OF_BANKS)
    doubled = (*TRUTH, Imported(str(SUMMARY_OF_BANKS), D(str(summary[5])), D(0), "LBP"))
    outcome = check(source_of(firm_rows()), firm_claim(doubled))
    assert categories(outcome)[checking.SUMMARY_COUNTED] == 1
    assert outcome.summaries_read == 0  # set aside by the answer, so not an account read


def unequal_summary() -> Rows:
    rows = firm_rows()
    row_of(rows, SUMMARY_OF_BANKS)[5] = 1
    return rows


def test_a_summary_account_is_left_out_by_the_answer_alone() -> None:
    """ADR 0019, decision 1 (F-26): the reviewer's answer is the one reason a candidate is
    left out. One that does not add up is left out all the same, and said so; without the
    answer, every candidate left out is a finding, whatever the totals row says."""
    unequal = check(source_of(unequal_summary()), firm_claim())
    assert unequal.passed
    assert unequal.reasons()[checking.SUMMARY_BY_ANSWER_UNEQUAL] == 1
    assert unequal.reasons()[checking.SUMMARY_BY_ANSWER] == 25
    nobody = check(source_of(firm_rows()), firm_claim(summary_answer=None))
    assert categories(nobody)[checking.SUMMARY_LEFT_OUT] == 26
    some = check(source_of(firm_rows()), firm_claim(summary_answer=frozenset({"5120"})))
    assert categories(some)[checking.SUMMARY_LEFT_OUT] == 25
    assert some.reasons()[checking.SUMMARY_BY_ANSWER] == 1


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
"""Summary accounts written with padding zeros (F-01): no code is the start of another."""
PADDED_ACCOUNTS = tuple(
    Imported(code, D(dr or 0), D(cr or 0), "USD")
    for code, _, dr, cr in PADDED[1:]
    if code[1] != "0"
)
PADDED_ALL = tuple(Imported(code, D(dr or 0), D(cr or 0), "USD") for code, _, dr, cr in PADDED[1:])
PREFIX_BALANCED: Rows = [
    ["Account Code", "Account Name", "Debit", "Credit"],
    ["5", "Financial accounts", 300, None],
    ["512", "Bank", 200, None],
    ["53", "Cash", 100, None],
    ["101", "Capital", None, 600],
]
"""5 starts 512 and 53 and equals them, yet the file balances only with 5 as an account."""


def padded_claim(rows: tuple[Imported, ...], answer: object) -> Claim:
    return Claim(
        header_row=1,
        columns={"code": 0, "name": 1, "debit": 2, "credit": 3},
        rows=rows,
        period=PERIOD,
        expected_period=PERIOD,
        currency="USD",
        summary_answer=answer,  # type: ignore[arg-type]
    )


def test_padded_summary_accounts_follow_the_answer() -> None:
    """F-26: the check knows the padded case the import asks about. Set aside by the answer:
    4 accounts; read as accounts by the answer: 7, and said so; the answer missing: findings."""
    aside = check(source_of(PADDED), padded_claim(PADDED_ACCOUNTS, "all"))
    assert aside.passed, aside.findings
    assert (aside.source_accounts, aside.summaries_read) == (4, 0)
    assert aside.reasons() == {checking.SUMMARY_BY_ANSWER: 3}
    kept = check(source_of(PADDED), padded_claim(PADDED_ALL, frozenset()))
    assert kept.passed, kept.findings
    assert (kept.source_accounts, kept.summaries_read) == (7, 3)
    doubled = check(source_of(PADDED), padded_claim(PADDED_ALL, "all"))
    assert categories(doubled)[checking.SUMMARY_COUNTED] == 3
    nobody = check(source_of(PADDED), padded_claim(PADDED_ACCOUNTS, None))
    assert categories(nobody)[checking.SUMMARY_LEFT_OUT] == 3


def test_the_check_finds_the_same_candidates_as_the_import() -> None:
    """The rule is written twice on purpose (the check never runs the import's code); this
    keeps the two the same on the sheets that matter."""
    unequal: Rows = [PADDED[0], ["1000", "Assets", 250, None], *PADDED[2:]]  # not a candidate
    no_net: Rows = [PADDED[0], ["1000", "Assets", None, None], *PADDED[2:]]
    one_and_padded: Rows = [PADDED[0], ["1", "Class 1", 300, None], *PADDED[1:]]
    for rows in (PADDED, PREFIX_BALANCED, firm_rows(), unequal, no_net, one_and_padded):
        accounts = [
            r for r in rows[1:] if r and r[0] is not None and r[1] is not None and len(r) > 3
        ]
        debit, credit = (2, 3) if len(rows[0]) == 4 else (5, 6)
        tb_rows_ = [
            TrialBalanceRow(
                account_code=str(r[0]),
                account_name=str(r[1]),
                debit=D(str(r[debit] or 0)),
                credit=D(str(r[credit] or 0)),
                currency="USD",
            )
            for r in accounts
        ]
        theirs = {c.code for c in the_imports(tb_rows_)}
        nets = {r.account_code: r.debit - r.credit for r in tb_rows_}
        assert set(checking.summary_candidates(nets)) == theirs, rows[0]


def test_a_row_with_amounts_that_is_no_account_and_no_total_has_no_reason() -> None:
    rows = firm_rows()
    rows.append([None, None, None, None, None, 7, 7])
    rows.append([None, "Prepared by the bookkeeper"])
    rows.append([])
    outcome = check(source_of(rows), firm_claim())
    assert categories(outcome) == {checking.AMOUNTS_LEFT_OUT: 1}
    assert outcome.reasons()[checking.HEADING] == 1
    assert outcome.reasons()[checking.BLANK] == 1


def test_a_source_that_does_not_balance_and_a_cell_that_is_no_number() -> None:
    rows = firm_rows()
    row_of(rows, BANK)[5] = "n/a"
    found = categories(check(source_of(rows), firm_claim()))
    assert found[checking.UNREADABLE] == 1
    assert found[checking.NOT_IN_BALANCE] == 1


def test_the_currency_of_the_titles_and_the_period_of_the_engagement() -> None:
    in_dollars = tuple(Imported(r.code, r.debit, r.credit, "USD") for r in TRUTH)
    wrong = firm_claim(in_dollars, currency="USD")
    assert categories(check(source_of(firm_rows()), wrong)) == {checking.CURRENCY: 1}
    late = firm_claim(period=(date(2019, 1, 1), date(2019, 12, 31)))
    assert categories(check(source_of(firm_rows()), late)) == {checking.PERIOD: 1}


def test_one_balance_column_in_either_sign_and_a_currency_column() -> None:
    truth = (Imported("512", D(100), D(0), "USD"), Imported("101", D(0), D(100), "USD"))
    for sign, factor in (("debit_positive", 1), ("credit_positive", -1)):
        rows: Rows = [["Code", "Name", "Balance", "Ccy"]]
        rows += [["512", "Bank", 100 * factor, "usd"], ["101", "Capital", -100 * factor, "usd"]]
        rows.append(["Total", None, 0, None])
        claim = Claim(
            header_row=1,
            columns={"code": 0, "name": 1, "balance": 2, "currency": 3},
            rows=truth,
            period=PERIOD,
            expected_period=PERIOD,
            balance_sign=sign,
        )
        outcome = check(source_of(rows), claim)
        assert outcome.passed, outcome.findings
        assert outcome.reasons() == {checking.TOTALS_ROW: 1}
    rows[1][2] = "x"
    assert checking.UNREADABLE in categories(check(source_of(rows), claim))


def test_a_code_and_a_name_in_one_cell_and_summary_detection_turned_off() -> None:
    rows: Rows = [["Account", "Debit", "Credit"], ["51 Banks", 5, None], ["512 Bank", 5, None]]
    rows += [["101 Capital", None, 10], ["Notes to the reader", None, None]]
    amounts = (("51", 5, 0), ("512", 5, 0), ("101", 0, 10))
    claim = Claim(
        header_row=1,
        columns={"code": 0, "name": 0, "debit": 1, "credit": 2},
        rows=tuple(Imported(code, D(dr), D(cr), "USD") for code, dr, cr in amounts),
        period=PERIOD,
        expected_period=PERIOD,
        currency="USD",
        detect_summary_accounts=False,
    )
    outcome = check(source_of(rows), claim)
    assert outcome.passed, outcome.findings
    assert outcome.reasons() == {checking.HEADING: 1}


# --- the second reading of the file -----------------------------------------------------


@pytest.mark.parametrize(
    ("cell", "number_format", "expected"),
    [
        (None, "1,234.50", D(0)),
        ("  ", "1,234.50", D(0)),
        (12, "1,234.50", D(12)),
        (0.1 + 0.2, "1,234.50", D("0.3")),  # Excel's binary noise
        (1234.5650000000001, "1,234.50", D("1234.565")),
        ("1,234.50", "1,234.50", D("1234.50")),
        ("(1,234.50)", "1,234.50", D("-1234.50")),
        ("1 234,50", "1 234,50", D("1234.50")),
        ("1.234,50", "1.234,50", D("1234.50")),
        (str(LARGE), "1,234.50", LARGE),  # exact, never through a float
        ("12O.00", "1,234.50", None),  # a letter O
        (True, "1,234.50", None),
        (float("nan"), "1,234.50", None),
        (date(2018, 12, 31), "1,234.50", None),
    ],
)
def test_a_cell_as_an_exact_amount(cell: object, number_format: str, expected: D | None) -> None:
    assert amount_of(cell, number_format) == expected


def test_a_cell_as_text() -> None:
    cells = (512, 512.0, " 512 ", None, True, 1.5)
    assert [text_of(cell) for cell in cells] == ["512", "512", "512", "", "", "1.5"]


def test_the_three_kinds_of_file_are_read_cell_by_cell(tmp_path: Path) -> None:
    book = read_cells(firm_export(tmp_path / FILE), "4 level")
    assert (book[2].number, book[2].at(5), book[2].at(99)) == (3, "DB Bal LL", None)
    first = read_cells(firm_export(tmp_path / FILE), None)  # no name: the first worksheet
    assert len(first) < len(book)
    old = read_cells(SYNTHETIC / "tb_xls_numeric_codes.xls", None)
    assert any(text_of(row.at(0)) == "512" for row in old)
    semicolons = read_cells(SYNTHETIC / "tb_fr_lbp.csv", None)
    assert max(len(row.cells) for row in semicolons) == len(("code", "name", "debit", "credit"))


def test_the_check_and_the_second_reading_never_use_the_imports_code() -> None:
    """A check that reused the import's parsing would compare the import with itself."""
    folder = Path(checking.__file__).parent
    for name in ("check.py", "source.py"):
        tree = ast.parse((folder / name).read_text(encoding="utf-8"))
        imported = [
            node.module if isinstance(node, ast.ImportFrom) else alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import | ast.ImportFrom)
            for alias in node.names
        ]
        ours = {module for module in imported if module and module.startswith("auditor_ai")}
        assert ours <= {"auditor_ai.reconcile.source"}, (name, ours)


# --- the command, on whole files ----------------------------------------------------------

EVERY_LINE = (
    "the import asked no question",
    "the import accepted the file",
    *(label for label, _ in checking.LINES),
)


def test_the_made_up_export_reconciles_and_the_report_is_written(tmp_path: Path) -> None:
    code, text = run(firm_export(tmp_path / FILE), tmp_path / "out" / "private")
    assert code == 0, text
    lines = text.splitlines()
    assert lines[0] == "Reconciliation: PASS"
    assert lines[1 : 1 + len(EVERY_LINE)] == [f"{label}: PASS" for label in EVERY_LINE]
    assert lines[-3] == (
        "accounts: import 8, source 8, compared 8; summary accounts read as accounts: 0"
    )
    assert lines[-2] == (
        "rows left out with a reason: 27 (summary account set aside by the reviewer's answer "
        "26, totals row equal to the accounts 1)"
    )
    report = report_of(text)
    assert "'debit': 'DB Bal LL'" in report  # the titles of the columns read, for a person
    assert "worksheet read: '4 level'" in report
    assert "set aside by the reviewer's answer | [5120," in report  # with its cells


def test_the_command_follows_the_answer_on_the_padded_and_the_prefix_files(
    tmp_path: Path,
) -> None:
    """F-26 on whole files: what the import does with the answer, the check accepts."""
    padded = save(workbook({"TB": PADDED}), tmp_path / "padded.xlsx")
    code, text = run(padded, tmp_path / "a", "--currency", "USD", end="2025-12-31")
    assert code == 0, text
    assert "accounts: import 4, source 4, compared 4; summary accounts read as accounts: 0" in text
    assert (
        "rows left out with a reason: 3 (summary account set aside by the reviewer's answer 3)"
        in text
    )
    code, text = run(
        padded,
        tmp_path / "b",
        "--currency",
        "USD",
        end="2025-12-31",
        answer=("--summary-accounts", "none"),
    )
    assert code == 0, text
    assert "accounts: import 7, source 7, compared 7; summary accounts read as accounts: 3" in text
    prefix = save(workbook({"TB": PREFIX_BALANCED}), tmp_path / "prefix.xlsx")
    code, text = run(
        prefix,
        tmp_path / "c",
        "--currency",
        "USD",
        end="2025-12-31",
        answer=("--summary-accounts", "none"),
    )
    assert code == 0, text
    assert "summary accounts read as accounts: 1" in text
    code, text = run(prefix, tmp_path / "d", "--currency", "USD", end="2025-12-31")
    assert code == 1  # set aside, the file does not balance: the import refuses, as it should
    assert "the import asked no question: FAIL (figures_not_proven 1)" in text
    code, text = run(padded, tmp_path / "e", "--currency", "USD", end="2025-12-31", answer=())
    assert code == 1  # nobody answered: the question, by its own name
    assert "the import asked no question: FAIL (asked_summary_rows 1)" in text
    firm = firm_export(tmp_path / FILE)
    code, text = run(firm, tmp_path / "f", answer=("--summary-accounts", "none"))
    assert code == 1  # the firm's totals row adds the 8 accounts, not the 34 rows read
    assert (
        "the file's totals row agrees with the answer about summary rows: FAIL "
        "(totals_row_disagrees_with_the_answer 1)"
    ) in text
    assert "every row left out has a reason: PASS" in text


def fixtures_that_import() -> list[tuple[str, str, tuple[str, ...]]]:
    """Every made-up fixture whose import succeeds, with the options and the answer of its
    own truth file: the file, its period end and the command's options."""
    found = []
    for truth_file in sorted(SYNTHETIC.glob("*.truth.yaml")):
        truth = yaml.safe_load(truth_file.read_text(encoding="utf-8"))
        if truth["outcome"] not in ("ready", "blocked"):
            continue  # the import itself refuses the file
        ingest = truth.get("ingest") or {}
        options: list[str] = []
        for key, flag in (("currency", "--currency"), ("number_format", "--number-format")):
            if key in ingest:
                options += [flag, str(ingest[key])]
        options += ["--summary-accounts", str(ingest.get("summary_accounts", "all"))]
        found.append((str(truth["file"]), str(truth["period_end"]), tuple(options)))
    found.append(("tb_xls_numeric_codes.xls", "2025-12-31", ("--currency", "USD")))
    return found


@pytest.mark.parametrize(("name", "end", "options"), fixtures_that_import())
def test_the_synthetic_fixtures_reconcile(
    tmp_path: Path, name: str, end: str, options: tuple[str, ...]
) -> None:
    """Every fixture that imports reconciles, read with its own truth file's options and
    answer (F-26's done-criterion)."""
    code, text = run(SYNTHETIC / name, tmp_path, *options, end=end, answer=())
    assert code == 0, text
    assert "FAIL" not in text


def test_every_fixture_that_imports_is_in_the_list() -> None:
    names = {name for name, _, _ in fixtures_that_import()}
    assert {"tb_subtotal_rows.csv", "tb_parent_accounts.csv", "tb_fr_lbp.csv"} <= names
    assert len(names) >= 11


def test_a_subtotal_row_is_left_out_as_one() -> None:
    """A row labelled "Total classe 5" is never an account; the check has that reason too."""
    rows: Rows = [["Compte", "Libellé", "Débit", "Crédit"], ["101", "Capital", None, 50]]
    rows += [["Total classe 1", None, None, 50], ["512", "Banque", 50, None]]
    rows += [["Sous-total classe 5", None, 50, None]]
    claim = padded_claim(
        (Imported("101", D(0), D(50), "USD"), Imported("512", D(50), D(0), "USD")), None
    )
    outcome = check(source_of(rows), claim)
    assert outcome.passed, outcome.findings
    assert outcome.reasons() == {checking.SUBTOTAL_ROW: 2}
    # A direction mark or full-width letters in the label: read as the import reads it (F-49).
    rows[2][0], rows[4][0] = "Total\u200f classe 1", "\uff34\uff2f\uff34\uff21\uff2c classe 5"
    assert check(source_of(rows), claim).reasons() == {checking.SUBTOTAL_ROW: 2}


def test_a_totals_row_that_disagrees_with_the_answer_is_said() -> None:
    """The file's totals row adds the lowest-level accounts only; the reviewer said the padded
    rows are accounts. The import follows the answer, and the check names the disagreement:
    it is not a row left out for no reason."""
    rows = [*PADDED, [None, None, 300, 300]]
    kept = check(source_of(rows), padded_claim(PADDED_ALL, frozenset()))
    assert categories(kept) == {checking.TOTALS_DISAGREES: 1}
    assert kept.reasons() == {checking.TOTALS_OF_LOWEST: 1}
    aside = check(source_of(rows), padded_claim(PADDED_ACCOUNTS, "all"))
    assert aside.passed, aside.findings
    assert aside.reasons() == {checking.SUMMARY_BY_ANSWER: 3, checking.TOTALS_ROW: 1}
    # A label on the totals row does not make it a subtotal row (review of 2 Dec, N1).
    for label in ("Total général", "Total general", "المجموع العام"):
        labelled = [*PADDED, [None, label, 300, 300]]
        said = check(source_of(labelled), padded_claim(PADDED_ALL, frozenset()))
        assert categories(said) == {checking.TOTALS_DISAGREES: 1}, label
        in_code = [*PADDED, [label, None, 300, 300]]
        said = check(source_of(in_code), padded_claim(PADDED_ALL, frozenset()))
        assert categories(said) == {checking.TOTALS_DISAGREES: 1}, label


def test_a_heading_set_aside_is_said_to_have_no_balance() -> None:
    rows = [*PADDED[:1], ["1", "Assets", None, None], *PADDED[1:]]
    aside = check(source_of(rows), padded_claim(PADDED_ACCOUNTS, "all"))
    assert aside.passed, aside.findings
    assert aside.reasons()[checking.SUMMARY_BY_ANSWER_NO_BALANCE] == 1


def test_summary_rows_nobody_answered_about_are_a_question_and_so_a_fail(
    tmp_path: Path,
) -> None:
    """ADR 0019: a code that starts other codes is never left out without the answer."""
    code, text = run(firm_export(tmp_path / FILE), tmp_path / "out", answer=())
    assert code == 1
    assert text.splitlines()[:2] == [
        "Reconciliation: FAIL",
        "the import asked no question: FAIL (asked_summary_rows 1)",
    ]


def nameless_rows_file(folder: Path) -> Path:
    """The made-up export with two rows that hold amounts and no name. They balance each
    other, so the import accepts the file and does not count them (ADR 0018)."""
    rows = firm_rows()
    rows.append([9990000001, None, None, None, None, 77777, None])
    rows.append([9990000002, None, None, None, None, None, 77777])
    return save(workbook({"4 level": rows}), folder / FILE)


def test_a_row_left_out_for_no_reason_fails_and_names_its_kind(tmp_path: Path) -> None:
    code, text = run(nameless_rows_file(tmp_path), tmp_path / "out")
    assert code == 1
    assert text.splitlines()[0] == "Reconciliation: FAIL"
    assert "the import accepted the file: PASS" in text
    assert "every row left out has a reason: FAIL (row_with_amounts_left_out_no_reason 2)" in text
    assert "closing balance of every account: PASS" in text
    last = len(firm_rows()) + 2
    assert f"row_with_amounts_left_out_no_reason | row {last} |" in report_of(text)


def test_a_question_of_the_import_is_a_fail_by_its_kind(tmp_path: Path) -> None:
    def asked(path: Path, *extra: str) -> str:
        code, text = run(path, tmp_path / "out", *extra, end="2025-12-31")
        assert code == 1
        return text.splitlines()[1]

    start = "the import asked no question: FAIL "
    assert asked(multi_sheet(tmp_path / "a.xlsx")) == start + "(asked_the_currency 1)"
    signed = save(workbook({"TB": signed_rows()}), tmp_path / "b.xlsx")
    assert asked(signed, "--currency", "USD") == (
        start + "(asked_the_sign_of_the_balance_column 1)"
    )
    twice = save(workbook({"A": firm_rows(), "B": firm_rows()}), tmp_path / "c.xlsx")
    assert asked(twice) == start + "(asked_which_worksheet 1)"
    notes = save(workbook({"Notes": NOTES}), tmp_path / "d.xlsx")
    assert asked(notes, "--currency", "USD") == start + "(asked_which_columns 1)"
    unbalanced = tb_rows()
    unbalanced[1][3] = 49999
    off = save(workbook({"TB": unbalanced}), tmp_path / "e.xlsx")
    assert asked(off, "--currency", "USD") == start + "(figures_not_proven 1)"


def test_a_file_that_cannot_be_read_and_a_report_that_cannot_be_written(tmp_path: Path) -> None:
    broken = tmp_path / FILE
    broken.write_bytes(b"this is not a workbook")
    code, text = run(broken, tmp_path / "out")
    assert code == 1
    assert text.splitlines()[:2] == [
        "Reconciliation: FAIL",
        "the file could be read: FAIL (refused_other 1)",
    ]
    in_the_way = tmp_path / "taken"
    in_the_way.write_text("a file where the folder should be", encoding="utf-8")
    code, text = run(firm_export(tmp_path / "ok.xlsx"), in_the_way)
    assert code == 1
    assert text.splitlines()[0] == "Reconciliation: FAIL"
    assert text.splitlines()[-1].startswith("the report could not be written: ")


def test_a_file_the_import_refuses_after_reading_it_is_a_fail_by_its_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuses(*_: object, **__: object) -> None:
        raise IngestError(["row 9: duplicate account code in LBP (first on row 8)"], "4 level")

    monkeypatch.setattr(command, "load_trial_balance", refuses)
    code, text = run(firm_export(tmp_path / FILE), tmp_path / "out")
    assert code == 1
    assert text.splitlines()[:3] == [
        "Reconciliation: FAIL",
        "the import asked no question: PASS",
        "the import accepted the file: FAIL (refused_repeated_code 1)",
    ]
    assert "4 level" not in shown(text)  # the refusal's own words stay in the report
    assert "row 9: duplicate account code" in report_of(text)


def test_a_refusal_of_the_loader_is_named_by_its_kind() -> None:
    messages = (
        "trial balance does not balance: LBP (debits and credits differ)",
        "row 3: duplicate account code in USD (first on row 2)",
        "row 5: account code is missing",
        "row 6: debit: not an amount in format 1,234.50",
        "row 4: debit: more than 6 decimal place(s), the currency's minor unit",
        "no account rows found below the header",
        "column D is chosen as the currency, but it holds amounts",
    )
    assert [command.refusal(message) for message in messages] == [
        "refused_not_in_balance",
        "refused_repeated_code",
        "refused_code_missing",
        "refused_cell_not_an_amount",
        "refused_too_many_decimals",
        "refused_no_account_rows",
        "refused_other",
    ]


# --- the terminal never shows what the workbook holds ----------------------------------

SHORTEST = 4
"""A value of fewer characters is not searched for: the summary prints counts."""


def what_the_workbook_holds(rows: Rows) -> set[str]:
    """Every name, code, amount and title of the made-up export, the worksheet names and the
    file's name: nothing of this may reach the terminal."""
    held = {str(cell) for row in rows for cell in row if cell is not None}
    held |= {"4 level", Path(FILE).stem, "Made-up", "31DEC18"}
    return {value for value in held if len(value) >= SHORTEST} | {"TB", "LBP", "LL"}


def shown(text: str) -> str:
    """The summary without the path of the report, which the operator chose."""
    return "\n".join(line for line in text.splitlines() if not line.startswith("Full report: "))


def test_the_terminal_holds_nothing_of_the_workbook_on_the_pass_path(tmp_path: Path) -> None:
    _, text = run(firm_export(tmp_path / FILE), tmp_path / "out")
    assert text.startswith("Reconciliation: PASS")
    for value in what_the_workbook_holds(firm_rows()):
        assert value not in shown(text), value


def test_the_terminal_holds_nothing_of_the_workbook_on_the_fail_paths(tmp_path: Path) -> None:
    held = what_the_workbook_holds(firm_rows()) | {"77777", "9990000001", "9990000002", "300001"}
    rows = firm_rows()
    row_of(rows, BANK)[5] = 300001
    unbalanced = save(workbook({"4 level": rows}), tmp_path / "Made-up Client 31DEC18 b.xlsx")
    for path in (nameless_rows_file(tmp_path), unbalanced):
        code, text = run(path, tmp_path / "out")
        assert code == 1
        for value in held:
            assert value not in shown(text), value


def test_the_terminal_holds_nothing_of_the_workbook_on_the_error_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error is printed by its type and a count; its text, which can quote a cell, goes
    to the report."""

    def fails(*_: object) -> Outcome:
        raise RuntimeError("cell F9 of worksheet '4 level' holds 5120000001 Bank current account")

    monkeypatch.setattr(command, "check", fails)
    code, text = run(firm_export(tmp_path / FILE), tmp_path / "out")
    assert code == 1
    assert text.splitlines()[0] == "Reconciliation: FAIL"
    assert "error: RuntimeError, 1" in text
    for value in what_the_workbook_holds(firm_rows()) | {"Traceback", "cell F9"}:
        assert value not in shown(text), value
    report = report_of(text)
    assert "Traceback" in report
    assert "5120000001 Bank current account" in report
