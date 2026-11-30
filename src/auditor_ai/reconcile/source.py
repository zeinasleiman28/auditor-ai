"""The source file read a second time, for the reconciliation.

This module is the witness: it reads raw cells with its own few lines and imports nothing
from ``auditor_ai.ingest`` (a static test enforces it). A check that reused the import's
parsing would compare the import with itself and prove nothing.

It is only ever given a file the import has already read, so the import's safety checks
(size, type, zip bomb) have run before a cell is opened here. Formulas are never evaluated:
the value Excel stored is read.

Nothing here logs or prints: the cells are client data.
"""

import csv
import math
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import openpyxl
import xlrd

SIX_PLACES = Decimal("0.000001")
"""A number cell is compared to six decimal places: Excel stores 0.1 + 0.2 as
0.30000000000000004, and no amount in a trial balance is finer than that."""
ENGLISH, FRENCH_SPACE, FRENCH_POINT = "1,234.50", "1 234,50", "1.234,50"
_PLAIN_NUMBER = re.compile(r"-?\d+(\.\d+)?")
_DELIMITERS = (",", ";", "\t")
_NO_SPACES = dict.fromkeys((0x20, 0xA0, 0x202F))
"""A space, a no-break space and a narrow no-break space: removed from a typed amount."""


@dataclass(frozen=True)
class SourceRow:
    """One row of the source as stored: its number as Excel shows it, and its cells."""

    number: int
    cells: tuple[object, ...]

    def at(self, column: int) -> object:
        return self.cells[column] if column < len(self.cells) else None


def _excel(path: Path, sheet: str | None) -> list[tuple[object, ...]]:
    book = openpyxl.load_workbook(path, data_only=True)
    try:
        page = book[sheet] if sheet else book.worksheets[0]
        return [tuple(row) for row in page.iter_rows(values_only=True)]
    finally:
        book.close()


def _old_excel(path: Path, sheet: str | None) -> list[tuple[object, ...]]:
    book = xlrd.open_workbook(str(path))
    page = book.sheet_by_name(sheet) if sheet else book.sheet_by_index(0)
    return [tuple(page.row_values(r)) for r in range(page.nrows)]


def _csv(path: Path, encoding: str) -> list[tuple[object, ...]]:
    text = path.read_text(encoding="utf-8-sig" if encoding == "utf-8" else encoding)
    lines = [line for line in text.splitlines() if line.strip()]
    delimiter = max(_DELIMITERS, key=lambda d: sum(line.count(d) for line in lines[:20]))
    return [tuple(row) for row in csv.reader(text.splitlines(), delimiter=delimiter)]


def read_cells(path: Path, sheet: str | None, encoding: str = "utf-8") -> list[SourceRow]:
    """Every row of one worksheet (or of the CSV file), numbered from 1."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        rows = _csv(path, encoding)
    elif suffix == ".xls":
        rows = _old_excel(path, sheet)
    else:
        rows = _excel(path, sheet)
    return [SourceRow(number, cells) for number, cells in enumerate(rows, start=1)]


def is_blank(cell: object) -> bool:
    return cell is None or (isinstance(cell, str) and not cell.strip())


def text_of(cell: object) -> str:
    """The cell as text: an account code typed as the number 512 is "512"."""
    if cell is None or isinstance(cell, bool):
        return ""
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return str(cell).strip()


def _typed(text: str, number_format: str) -> Decimal | None:
    """An amount typed as text, in the file's number format; "(5)" is minus five."""
    text = text.strip()
    negative = text.startswith("(") and text.endswith(")")
    text = (text[1:-1] if negative else text).translate(_NO_SPACES)
    if number_format == ENGLISH:
        text = text.replace(",", "")
    elif number_format == FRENCH_SPACE:
        text = text.replace(",", ".")
    else:
        text = text.replace(".", "").replace(",", ".")
    if not _PLAIN_NUMBER.fullmatch(text):
        return None
    value = Decimal(text)
    return -value if negative else value


def amount_of(cell: object, number_format: str = ENGLISH) -> Decimal | None:
    """The cell as an exact decimal; a blank is zero; None when it is not a number."""
    if is_blank(cell):
        return Decimal(0)
    if isinstance(cell, str):
        return _typed(cell, number_format)
    if isinstance(cell, bool) or not isinstance(cell, int | float):
        return None
    if isinstance(cell, int):
        return Decimal(cell)
    return Decimal(repr(cell)).quantize(SIX_PLACES) if math.isfinite(cell) else None
