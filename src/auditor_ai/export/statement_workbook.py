"""Excel presentation of the same draft statements shown in the browser."""

from datetime import date
from decimal import Decimal
from io import BytesIO
from math import ceil

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.properties import Outline, PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet

from auditor_ai.export.excel import safe_text
from auditor_ai.statements.presentation import StatementView

_NAVY = "183042"
_INK = "253746"
_MUTED = "526675"
_RULE = Side(style="thin", color="B8C6D0")

_STYLES = {
    "section": ("E8EFF3", _NAVY, True, 0),
    "category": (None, _INK, True, 0),
    "subcategory": (None, _INK, False, 1),
    "account": (None, _MUTED, False, 2),
    "subtotal": (None, _NAVY, True, 0),
    "total": ("EDF4F7", _NAVY, True, 0),
    "difference": (None, _NAVY, False, 0),
    "out_of_balance": ("FCE8E6", "9C2C28", True, 0),
}


class _StatementSheet:
    def __init__(self, sheet: Worksheet, entity: str, period: str, view: StatementView) -> None:
        self.sheet = sheet
        self.view = view
        magnitude = "#,##0" + ("." + "0" * view.decimal_places if view.decimal_places else "")
        self.amount_format = f"{magnitude};({magnitude});{magnitude}"
        self.next_row = 8
        sheet.sheet_view.showGridLines = False
        sheet.sheet_properties.outlinePr = Outline(summaryBelow=False)
        sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        sheet.sheet_properties.tabColor = _NAVY
        sheet.column_dimensions["A"].width = 3
        sheet.column_dimensions["B"].width = 72
        sheet.column_dimensions["C"].width = 24
        sheet.freeze_panes = "A8"
        sheet.page_setup.orientation = "portrait"
        sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.print_title_rows = "2:7"

        for index, text, size, color, bold in (
            (2, sheet.title, 16, _NAVY, True),
            (3, entity, 11, _INK, True),
            (4, period, 10, _MUTED, False),
            (5, "Draft statement", 10, _MUTED, False),
        ):
            cell = sheet.cell(index, 2, safe_text(text))
            cell.font = Font(name="Arial", size=size, color=color, bold=bold)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            sheet.row_dimensions[index].height = max(17, ceil(len(text) / 65) * 15)
        sheet.row_dimensions[2].height = 25
        for column, text in ((2, "Description"), (3, f"Amount ({view.currency})")):
            cell = sheet.cell(7, column, text)
            cell.fill = PatternFill("solid", fgColor=_NAVY)
            cell.font = Font(name="Arial", size=10, color="FFFFFF", bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        sheet.row_dimensions[7].height = 21

    def row(self, text: str, amount: Decimal | None = None, *, role: str) -> int:
        index = self.next_row
        self.next_row += 1
        fill, color, bold, indent = _STYLES[role]
        label = self.sheet.cell(index, 2, safe_text(text))
        value = self.sheet.cell(index, 3, amount)
        label.alignment = Alignment(indent=indent, vertical="center", wrap_text=True)
        value.alignment = Alignment(horizontal="right", vertical="center")
        value.number_format = self.amount_format
        for cell in (label, value):
            cell.font = Font(name="Arial", size=10, color=color, bold=bold)
            if fill:
                cell.fill = PatternFill("solid", fgColor=fill)
            if role in ("subtotal", "total"):
                cell.border = Border(top=_RULE)
        lines = max(1, ceil(len(text) / (65 - 4 * indent)))
        self.sheet.row_dimensions[index].height = max(19 if bold else 16, lines * 15)
        return index

    def section(self, section: str, title: str, *, show_empty: bool = True) -> bool:
        groups = [group for group in self.view.groups if group.section == section]
        if not groups and not show_empty:
            return False
        self.row(title, role="section")
        for group in groups:
            if len(groups) != 1 or group.title != title:
                self.row(group.title, group.amount, role="category")
            for subcategory in group.subcategories:
                summary = self.row(subcategory.title, subcategory.amount, role="subcategory")
                if subcategory.accounts:
                    for account in subcategory.accounts:
                        self.row(f"{account.code}  {account.name}", account.amount, role="account")
                    self.sheet.row_dimensions.group(summary + 1, self.next_row - 1, hidden=True)
                    self.sheet.row_dimensions[summary].collapsed = True
        return True

    def finish(self) -> None:
        self.sheet.print_area = f"B2:C{self.next_row - 1}"


def statement_workbook(
    view: StatementView, *, entity: str, period_start: date, period_end: date
) -> bytes:
    """Render both statements from one immutable-in-practice read of the review session."""
    book = Workbook()
    balance_sheet = book.worksheets[0]
    balance_sheet.title = "Balance Sheet"
    balance = _StatementSheet(balance_sheet, entity, f"As of {period_end.isoformat()}", view)
    balance.section("assets", "Assets")
    balance.row("Total assets", view.total_assets.amount, role="total")
    balance.section("liabilities", "Liabilities")
    balance.row("Total liabilities", view.total_liabilities.amount, role="subtotal")
    balance.section("equity", "Equity")
    if any(group.section in ("income", "expenses") for group in view.groups):
        balance.row("Current-year result", view.profit.amount, role="subcategory")
    balance.row("Total equity", view.total_equity.amount, role="subtotal")
    balance.row(
        "Total liabilities and equity", view.total_liabilities_and_equity.amount, role="total"
    )
    difference = view.reconciliation.amount
    balance.row(
        "Reconciliation difference",
        difference,
        role="out_of_balance" if difference else "difference",
    )
    balance.finish()

    income = _StatementSheet(
        book.create_sheet("Income Statement"),
        entity,
        f"{period_start.isoformat()} to {period_end.isoformat()}",
        view,
    )
    if income.section("income", "Revenues", show_empty=False):
        income.row("Total revenues", view.revenues.amount, role="subtotal")
    if income.section("expenses", "Expenses", show_empty=False):
        income.row("Total expenses", view.expenses.amount, role="subtotal")
    result = view.profit.amount
    income.row("Net loss" if result < 0 else "Net profit", result, role="total")
    income.finish()

    with BytesIO() as output:
        book.save(output)
        return output.getvalue()
