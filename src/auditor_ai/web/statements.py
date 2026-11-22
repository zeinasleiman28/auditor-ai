"""The statements as the page shows them, before and after sign-off (increment 7, step 4).

Pure Python over the builder's output. Every amount is the builder's ``Decimal`` as text, with
the same formatting as the review queue; every account's amount is the builder's
``presented_by_account``. Nothing here adds, rounds or converts, and the page does no arithmetic
either: it prints these strings. The same view is drawn for the draft and for the signed
statements, so the accountant signs exactly what was on screen.

Last period's figures stand beside this period's when the client has a signed earlier period
that can be compared line for line: same currency, same framework and same version of it. They
are that period's stored, signed amounts as text. When the two cannot be compared the column is
left out and ``comparison_note`` says why; a figure is never restated to make it fit.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.statements import FinancialStatements, presented_by_account
from auditor_ai.statements.models import StatementLine
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.queue import amount_text

EQUITY_WITH_PROFIT = "Equity including profit for the period"
NOT_COMPARABLE = (
    "Last period's signed statements are not shown beside these: they were prepared in "
    "another currency or with another version of the statement layout."
)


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
    """This period's amount; empty when the line had no account this period."""
    total: bool
    """A total of the lines above it (a subtotal of the framework), not a line of its own."""
    accounts: tuple[AccountAmount, ...]
    prior: str | None = None
    """The same line in the last signed period: its amount, empty when it had none, or None
    when there is no period to compare with."""


@dataclass(frozen=True)
class FigureRow:
    """A figure computed from several lines (gross profit, profit for the period)."""

    title: str
    amount: str
    prior: str | None = None


@dataclass(frozen=True)
class StatementView:
    title: str
    rows: tuple[StatementRow, ...]
    figures: tuple[FigureRow, ...]


def comparison_period(fs: FinancialStatements, prior: FinancialStatements | None) -> date | None:
    """The period end of the comparative column, or None when there is none."""
    return prior.period_end if prior is not None and fs.comparable_with(prior) else None


def comparison_note(fs: FinancialStatements, prior: FinancialStatements | None) -> str:
    """Why a signed earlier period is not shown beside this one; empty when it is, or when the
    client has none."""
    return NOT_COMPARABLE if prior is not None and not fs.comparable_with(prior) else ""


AccountsOf = Callable[[StatementLine], tuple[AccountAmount, ...]]


def statement_views(
    fs: FinancialStatements,
    tb: TrialBalance,
    mappings: Sequence[MappingDecision],
    taxonomy: Taxonomy,
    prior: FinancialStatements | None = None,
) -> tuple[StatementView, ...]:
    """One view per built statement, in the framework's order. The statement that holds equity
    ends with the profit carried to it and the equity that includes it. With a comparable
    ``prior``, every row also carries last period's amount, and a line that only last period
    had is listed too, with no amount for this period."""
    names = {row.account_code: row.account_name for row in tb.rows}
    presented = presented_by_account(tb, mappings, taxonomy)

    def accounts(line: StatementLine) -> tuple[AccountAmount, ...]:
        return tuple(
            AccountAmount(code, names[code], amount_text(presented[code]))
            for code in line.account_codes
        )

    return _views(fs, taxonomy, prior, accounts)


def archived_views(
    fs: FinancialStatements, taxonomy: Taxonomy, prior: FinancialStatements | None = None
) -> tuple[StatementView, ...]:
    """A signed period read back from the store, drawn like the open one. The stored file
    keeps each line's amount and the codes of its accounts, not the accounts' own names and
    amounts, so a line opens onto its account codes only. Only for statements built with
    ``taxonomy`` as it is now (``same_layout``): every stored line then has its place."""

    def codes(line: StatementLine) -> tuple[AccountAmount, ...]:
        return tuple(AccountAmount(code, "", "") for code in line.account_codes)

    return _views(fs, taxonomy, prior, codes)


def same_layout(fs: FinancialStatements, taxonomy: Taxonomy) -> bool:
    """Whether stored statements were built with this framework at this version, so each of
    their lines can be shown under the title and in the place the framework gives it."""
    return (fs.framework, fs.taxonomy_version) == (taxonomy.framework, taxonomy.version)


def _views(
    fs: FinancialStatements,
    taxonomy: Taxonomy,
    prior: FinancialStatements | None,
    accounts_of: AccountsOf,
) -> tuple[StatementView, ...]:
    lines, figures = taxonomy.lines_by_id(), taxonomy.computed_by_id()
    layout = {statement.id: statement for statement in taxonomy.statements}
    link = taxonomy.profit_to_equity
    before = prior if fs.comparable_with(prior) else None
    old_lines = before.lines_by_id() if before is not None else {}
    old_figures = before.figures_by_id() if before is not None else {}

    def was(found: dict[str, Any], item_id: str) -> str | None:
        if before is None:
            return None
        return amount_text(found[item_id].amount) if item_id in found else ""

    views = []
    for built in fs.statements:
        now = {line.line_id: line for line in built.lines}
        rows = tuple(
            StatementRow(
                title=lines[line.id].title,
                amount=amount_text(now[line.id].amount) if line.id in now else "",
                total=lines[line.id].sign is None,
                accounts=accounts_of(now[line.id]) if line.id in now else (),
                prior=was(old_lines, line.id),
            )
            for line in layout[built.statement_id].lines
            if line.id in now or line.id in old_lines
        )
        shown = [
            FigureRow(
                figures[f.figure_id].title, amount_text(f.amount), was(old_figures, f.figure_id)
            )
            for f in built.figures
        ]
        if link is not None and any(line.line_id == link.equity for line in built.lines):
            shown.append(
                FigureRow(
                    figures[link.profit].title,
                    amount_text(fs.profit),
                    None if before is None else amount_text(before.profit),
                )
            )
            shown.append(
                FigureRow(
                    EQUITY_WITH_PROFIT,
                    amount_text(fs.equity_including_profit),
                    None if before is None else amount_text(before.equity_including_profit),
                )
            )
        views.append(StatementView(layout[built.statement_id].title, rows, tuple(shown)))
    return tuple(views)
