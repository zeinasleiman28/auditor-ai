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
