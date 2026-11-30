"""Synthetic workbooks for the import tests. Every account is fabricated; every file is
built in the test's temporary folder (nothing here is a client's)."""

import csv
from collections.abc import Mapping, Sequence
from pathlib import Path

from openpyxl import Workbook

Rows = list[list[object]]

HEADER = ("Account Code", "Account Name", "Debit", "Credit")
ACCOUNTS: tuple[tuple[str, str, int, int], ...] = (
    ("101", "Share capital", 0, 50000),
    ("213", "Buildings", 30000, 0),
    ("411", "Customers", 8000, 0),
    ("512", "Bank", 12000, 0),
    ("601", "Purchases of goods", 20000, 0),
    ("701", "Sales of goods", 0, 20000),
)
"""A balanced trial balance: debits 70,000, credits 70,000."""
NOTES: Rows = [
    ["Prepared by the client's bookkeeper"],
    ["Figures are before the year-end adjustments"],
    ["Contact", "accounts@example.invalid"],
]
SMALL_CSV = Path(__file__).parents[1] / "data" / "synthetic" / "tb_small_usd.csv"


def tb_rows(
    header: Sequence[object] = HEADER,
    accounts: Sequence[tuple[str, str, int, int]] = ACCOUNTS,
    above: Sequence[Sequence[object]] = (),
) -> Rows:
    """Debit and credit columns; ``above`` is what sits over the titles (a report title...)."""
    rows: Rows = [list(row) for row in above]
    rows.append(list(header))
    rows += [[code, name, debit or None, credit or None] for code, name, debit, credit in accounts]
    return rows


def signed_rows(
    header: Sequence[object] = ("Code", "Name", "Balance"),
    accounts: Sequence[tuple[str, str, int, int]] = ACCOUNTS,
    *,
    credit_positive: bool = False,
) -> Rows:
    """One net balance per account: debit minus credit, or the reverse."""
    sign = -1 if credit_positive else 1
    rows: Rows = [list(header)]
    rows += [[code, name, sign * (debit - credit)] for code, name, debit, credit in accounts]
    return rows


def small_usd_rows() -> Rows:
    """The committed sample (``tb_small_usd.csv``) as worksheet rows, amounts kept as text."""
    with SMALL_CSV.open(encoding="utf-8", newline="") as handle:
        return [[cell or None for cell in row] for row in csv.reader(handle)]


def workbook(sheets: Mapping[str, Rows], hidden: Sequence[str] = ()) -> Workbook:
    """One worksheet per entry, in order; the names in ``hidden`` are hidden in the workbook."""
    wb = Workbook()
    first = wb.active
    assert first is not None
    wb.remove(first)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
        if name in hidden:
            ws.sheet_state = "hidden"
    return wb


def save(wb: Workbook, path: Path) -> Path:
    wb.save(path)
    return path


def multi_sheet(path: Path) -> Path:
    """The workbook an accountant really sends: a cover sheet first, the trial balance second
    under a title, an empty sheet and a hidden sheet of old notes."""
    sheets = {
        "Cover": NOTES,
        "TB 2025": small_usd_rows(),
        "Empty": [],
        "Old notes": [["Superseded, do not use"], ["Draft of 2024"]],
    }
    return save(workbook(sheets, hidden=("Old notes",)), path)


# --- The layout of a firm's export seen on 29 Nov (made up here; no client figure) -------------

FIRM_TITLES = (None, "Account Name", None, "DB LL", "CR LL", "DB Bal LL", "CR Bal LL")
"""Column A (the account codes) has no title; column C is empty."""
FIRM_ACCOUNTS: tuple[tuple[str, str, int, int, int, int], ...] = (
    ("1010000001", "Subscribed capital", 0, 500000, 0, 500000),
    ("1380000001", "Other reserves", 0, 20000, 0, 20000),
    ("4010000001", "Supplier Alpha", 120000, 200000, 0, 80000),
    ("4110000001", "Customer Beta", 400000, 250000, 150000, 0),
    ("5120000001", "Bank current account", 900000, 600000, 300000, 0),
    ("5120000002", "Bank deposit account", 50000, 0, 50000, 0),
    ("6010000001", "Purchases of goods", 400000, 0, 400000, 0),
    ("7010000001", "Sales of goods", 0, 300000, 0, 300000),
)
"""The lowest-level accounts: code, name, movement debit and credit, closing debit and
credit. The closing balances are the truth of the file: debits 900,000, credits 900,000."""
FIRM_LEVELS = (1, 2, 3, 4)
"""Lengths of the summary codes above each account: 1, 13, 138, 1380 over 1380000001."""


def firm_rows(levels: Sequence[int] = FIRM_LEVELS, *, accounts: bool = True) -> Rows:
    """Blank rows, the titles, a totals row with no label, then every summary account and
    (``accounts``) every account, in code order. A summary account's movement is the sum of
    its accounts'; its closing balance is their net, on one side."""
    lines: dict[str, list[int]] = {}
    names: dict[str, str] = {}
    for code, _, *amounts in FIRM_ACCOUNTS:
        for level in levels:
            sums = lines.setdefault(code[:level], [0, 0])
            sums[0] += amounts[0]
            sums[1] += amounts[1]
            names.setdefault(code[:level], f"Summary {code[:level]}")
    table: dict[str, list[object]] = {}
    for code, (debit, credit) in lines.items():
        net = debit - credit
        table[code] = [names[code], debit, credit, max(net, 0), max(-net, 0)]
    if accounts:
        for code, name, *amounts in FIRM_ACCOUNTS:
            table[code] = [name, *amounts]
    lowest = [row for code, row in table.items() if len(code) == max(map(len, table))]
    totals = [sum(int(str(row[i])) for row in lowest) for i in range(1, 5)]
    rows: Rows = [[], [], list(FIRM_TITLES), [None, None, None, *totals]]
    for code in sorted(table):
        name, *amounts = table[code]
        rows.append([int(code), name, None, *[amount or None for amount in amounts]])
    return rows


def firm_export(path: Path) -> Path:
    """Two worksheets that both hold the trial balance: the first down to four-digit codes,
    the second, "4 level", down to the accounts. Save under a name ending 31DEC18."""
    sheets = {"TB": firm_rows(accounts=False), "4 level": firm_rows()}
    return save(workbook(sheets), path)
