"""The statements as the page shows them, before and after sign-off (increment 7, step 4).

Pure Python over the builder's output. Every amount is the builder's ``Decimal`` as text, with
the same formatting as the review queue; every account's amount is the builder's
``presented_by_account``. Nothing here adds, rounds or converts, and the page does no arithmetic
either: it prints these strings. The same view is drawn for the draft and for the signed
statements, so the accountant signs exactly what was on screen.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.statements import FinancialStatements, presented_by_account
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.queue import amount_text

EQUITY_WITH_PROFIT = "Equity including profit for the period"


@dataclass(frozen=True)
class AccountAmount:
    """One trial balance account under a statement line, as that line presents it."""

    code: str
    name: str
    amount: str


@dataclass(frozen=True)
class StatementRow:
    title: str
    amount: str
    total: bool
    """A total of the lines above it (a subtotal of the framework), not a line of its own."""
    accounts: tuple[AccountAmount, ...]


@dataclass(frozen=True)
class FigureRow:
    """A figure computed from several lines (gross profit, profit for the period)."""

    title: str
    amount: str


@dataclass(frozen=True)
class StatementView:
    title: str
    rows: tuple[StatementRow, ...]
    figures: tuple[FigureRow, ...]


def statement_views(
    fs: FinancialStatements,
    tb: TrialBalance,
    mappings: Sequence[MappingDecision],
    taxonomy: Taxonomy,
) -> tuple[StatementView, ...]:
    """One view per built statement, in the framework's order. The statement that holds equity
    ends with the profit carried to it and the equity that includes it."""
    lines, figures = taxonomy.lines_by_id(), taxonomy.computed_by_id()
    statement_titles = {statement.id: statement.title for statement in taxonomy.statements}
    names = {row.account_code: row.account_name for row in tb.rows}
    presented = presented_by_account(tb, mappings, taxonomy)
    link = taxonomy.profit_to_equity
    views = []
    for built in fs.statements:
        rows = tuple(
            StatementRow(
                title=lines[line.line_id].title,
                amount=amount_text(line.amount),
                total=lines[line.line_id].sign is None,
                accounts=tuple(
                    AccountAmount(code, names[code], amount_text(presented[code]))
                    for code in line.account_codes
                ),
            )
            for line in built.lines
        )
        shown = [
            FigureRow(figures[f.figure_id].title, amount_text(f.amount)) for f in built.figures
        ]
        if link is not None and any(line.line_id == link.equity for line in built.lines):
            shown.append(FigureRow(figures[link.profit].title, amount_text(fs.profit)))
            shown.append(FigureRow(EQUITY_WITH_PROFIT, amount_text(fs.equity_including_profit)))
        views.append(StatementView(statement_titles[built.statement_id], rows, tuple(shown)))
    return tuple(views)
