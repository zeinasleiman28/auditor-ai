"""Excel export of released statements.

One workbook: a sheet per statement (title, line id, amount, the account codes
behind the line), a sheet for the computed figures, a sheet for the mappings
the statements were built from, and a sheet for the ingest notes. Every text
cell is written through ``safe_text``: a value that starts with ``=``, ``+``,
``-``, ``@``, a tab or a carriage return would otherwise be read by a
spreadsheet as a formula, so it is prefixed with an apostrophe and the
original text is kept verbatim after it (failure matrix row 22). Amounts are
written as numbers with the currency's decimal places; Excel stores them as
binary doubles, which is why the authoritative figures stay in the
``FinancialStatements`` object and this file is a presentation copy.
"""

import io
from collections.abc import Iterable, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from auditor_ai.domain import MappingDecision
from auditor_ai.domain.money import minor_unit
from auditor_ai.review.models import SignOff
from auditor_ai.statements import FinancialStatements
from auditor_ai.taxonomy import Taxonomy

FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")
"""Leading characters a spreadsheet may interpret as a formula or a command."""


def safe_text(value: str) -> str:
    """Neutralise a formula-looking text cell. Content is kept; only a prefix is added."""
    if value.startswith(FORMULA_TRIGGERS):
        return f"'{value}"
    return value


def _header(sheet: Worksheet, titles: Sequence[str]) -> None:
    sheet.append(list(titles))
    for cell in sheet[1]:
        cell.font = Font(bold=True)


def _amount_cell(sheet: Worksheet, row: int, column: int, value: Decimal, places: int) -> None:
    cell = sheet.cell(row=row, column=column, value=value)
    cell.number_format = "#,##0" + ("." + "0" * places if places else "")


def _next_row(sheet: Worksheet) -> int:
    """The first empty row. A new sheet reports ``max_row`` 1 although row 1 is empty."""
    if sheet.max_row == 1 and all(cell.value is None for cell in sheet[1]):
        return 1
    return sheet.max_row + 1


def _append(sheet: Worksheet, values: Iterable[Any], amounts: dict[int, int]) -> None:
    """Append a row; ``amounts`` maps 0-based column index to decimal places."""
    row = _next_row(sheet)
    for column, value in enumerate(values):
        if column in amounts:
            _amount_cell(sheet, row, column + 1, value, amounts[column])
        else:
            sheet.cell(row=row, column=column + 1, value=safe_text(str(value)))


def _status(signoff: SignOff | None) -> str:
    if signoff is None:
        return "DRAFT, ready for sign-off; not issued"
    return (
        f"Signed off by {signoff.signed_by} on {signoff.signed_at.isoformat()}; "
        f"mapping version {signoff.mapping_version}; statements {signoff.statements_sha256[:16]}"
    )


def _cover(book: Workbook, fs: FinancialStatements, signoff: SignOff | None) -> None:
    sheet = book.worksheets[0]
    sheet.title = "Cover"
    rows = [
        ("Entity", fs.entity),
        ("Period start", fs.period_start.isoformat()),
        ("Period end", fs.period_end.isoformat()),
        ("Currency", fs.currency),
        ("Framework", f"{fs.framework} {fs.taxonomy_version}"),
        ("Status", _status(signoff)),
    ]
    for key, value in rows:
        _append(sheet, (key, value), {})
    sheet.column_dimensions["A"].width = 16
    sheet.column_dimensions["B"].width = 48


def _statements(book: Workbook, fs: FinancialStatements, taxonomy: Taxonomy) -> None:
    titles = {line.id: line.title for s in taxonomy.statements for line in s.lines}
    titles |= {fig.id: fig.title for s in taxonomy.statements for fig in s.computed}
    statement_titles = {s.id: s.title for s in taxonomy.statements}
    places = minor_unit(fs.currency)
    for built in fs.statements:
        sheet = book.create_sheet(
            _sheet_name(statement_titles.get(built.statement_id, built.statement_id))
        )
        _header(sheet, ("Line", "Line id", "Amount", "Account codes"))
        for line in built.lines:
            _append(
                sheet,
                (
                    titles.get(line.line_id, line.line_id),
                    line.line_id,
                    line.amount,
                    ", ".join(line.account_codes),
                ),
                {2: places},
            )
        if built.figures:
            _append(sheet, ("", "", "", ""), {})
            _header_row(sheet, ("Computed figure", "Figure id", "Amount", ""))
            for figure in built.figures:
                _append(
                    sheet,
                    (
                        titles.get(figure.figure_id, figure.figure_id),
                        figure.figure_id,
                        figure.amount,
                        "",
                    ),
                    {2: places},
                )
        link = taxonomy.profit_to_equity
        if link is not None and any(line.line_id == link.equity for line in built.lines):
            _append(
                sheet,
                (titles[link.profit], "sofp.profit_for_period", fs.profit, ""),
                {2: places},
            )
            _append(
                sheet,
                (
                    "Equity including profit for the period",
                    "sofp.equity_including_profit",
                    fs.equity_including_profit,
                    "",
                ),
                {2: places},
            )
        sheet.column_dimensions["A"].width = 48
        sheet.column_dimensions["B"].width = 44
        sheet.column_dimensions["C"].width = 18
        sheet.column_dimensions["D"].width = 40


def _header_row(sheet: Worksheet, titles: Sequence[str]) -> None:
    sheet.append(list(titles))
    for cell in sheet[sheet.max_row]:
        cell.font = Font(bold=True)


def _sheet_name(title: str) -> str:
    cleaned = "".join(c for c in title if c not in "[]:*?/\\")
    return safe_text(cleaned[:31]) or "Statement"


def _mappings(book: Workbook, mappings: Sequence[MappingDecision]) -> None:
    sheet = book.create_sheet("Mappings")
    _header(
        sheet,
        ("Code", "Account name", "Line id", "Status", "Source", "Confidence", "Flags", "Rationale"),
    )
    for m in sorted(mappings, key=lambda m: m.account.code):
        _append(
            sheet,
            (
                m.account.code,
                m.account.name,
                m.target_line_id,
                m.status.value,
                m.source.value,
                f"{m.confidence:.2f}",
                "; ".join(m.flags),
                m.rationale,
            ),
            {},
        )
    for column, width in zip("ABCDEFGH", (12, 44, 44, 14, 12, 11, 48, 60), strict=True):
        sheet.column_dimensions[column].width = width


def _notes(book: Workbook, notes: Sequence[tuple[int | None, str]]) -> None:
    sheet = book.create_sheet("Ingest notes")
    _header(sheet, ("Row", "Note"))
    for row, message in notes:
        _append(sheet, ("" if row is None else str(row), message), {})
    sheet.column_dimensions["B"].width = 100


def export_excel(  # noqa: PLR0913 (two optional extras, keyword-only)
    fs: FinancialStatements,
    taxonomy: Taxonomy,
    mappings: Sequence[MappingDecision],
    path: Path,
    *,
    notes: Sequence[tuple[int | None, str]] = (),
    signoff: SignOff | None = None,
) -> Path:
    """Write the workbook to ``path`` and return it. Overwrites an existing file."""
    _build(fs, taxonomy, mappings, notes=notes, signoff=signoff).save(path)
    return path


def workbook_bytes(
    fs: FinancialStatements,
    taxonomy: Taxonomy,
    mappings: Sequence[MappingDecision],
    *,
    notes: Sequence[tuple[int | None, str]] = (),
    signoff: SignOff | None = None,
) -> bytes:
    """The same workbook as bytes, for the browser's download (increment 6): nothing is
    written to disk, so the project folder never holds a client's statements by accident."""
    buffer = io.BytesIO()
    _build(fs, taxonomy, mappings, notes=notes, signoff=signoff).save(buffer)
    return buffer.getvalue()


def _build(
    fs: FinancialStatements,
    taxonomy: Taxonomy,
    mappings: Sequence[MappingDecision],
    *,
    notes: Sequence[tuple[int | None, str]],
    signoff: SignOff | None,
) -> Workbook:
    book = Workbook()
    _cover(book, fs, signoff)
    _statements(book, fs, taxonomy)
    _mappings(book, mappings)
    _notes(book, notes)
    return book
