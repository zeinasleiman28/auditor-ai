"""Statement contracts: what the builder produces and the release gates check."""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from auditor_ai.domain.mapping import LineId
from auditor_ai.domain.money import Currency
from auditor_ai.domain.text import AccountCode, Label

Amount = Annotated[Decimal, Field(strict=True, allow_inf_nan=False)]
"""A presented amount: exact ``Decimal`` only, may be negative (e.g. a net contra line)."""


class StatementLine(BaseModel):
    """One presented line, traceable to the TB accounts that compose it (principle 2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    line_id: LineId
    amount: Amount
    account_codes: tuple[AccountCode, ...]


class StatementFigure(BaseModel):
    """A computed, mixed-sign figure such as gross profit."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    figure_id: LineId
    amount: Amount


class BuiltStatement(BaseModel):
    """One statement's lines (taxonomy order, only those with accounts) and figures."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    statement_id: str
    lines: tuple[StatementLine, ...]
    figures: tuple[StatementFigure, ...]


class FinancialStatements(BaseModel):
    """A complete set of statements in one currency, built from one TB."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entity: Label
    period_start: date
    period_end: date
    currency: Currency
    framework: str
    taxonomy_version: str
    statements: tuple[BuiltStatement, ...]
    profit: Amount
    """The profit carried to equity (``Taxonomy.profit_to_equity.profit``)."""
    equity_including_profit: Amount

    def lines_by_id(self) -> dict[str, StatementLine]:
        """Every presented line, keyed by line id."""
        return {line.line_id: line for s in self.statements for line in s.lines}

    def figures_by_id(self) -> dict[str, StatementFigure]:
        """Every computed figure, keyed by figure id."""
        return {fig.figure_id: fig for s in self.statements for fig in s.figures}

    def comparable_with(self, other: "FinancialStatements | None") -> bool:
        """Whether ``other``'s lines mean the same as these, so the two periods can stand
        side by side: one currency, one framework, one version of its line list."""
        return other is not None and (
            other.currency,
            other.framework,
            other.taxonomy_version,
        ) == (self.currency, self.framework, self.taxonomy_version)
