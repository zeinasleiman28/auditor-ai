"""Trial balance contracts: the validated boundary between ingest and everything else."""

from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from auditor_ai.domain.money import ColumnAmount, Currency
from auditor_ai.domain.text import AccountCode, Label


class TrialBalanceRow(BaseModel):
    """One account line of a trial balance, in a single currency.

    A dual-currency TB is represented as two rows for the same account, one
    per currency. Both ``debit`` and ``credit`` may be zero (dormant account).
    The account code is required: mappings, chart rules and release gates all
    key on it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    account_code: AccountCode
    account_name: Label
    debit: ColumnAmount
    credit: ColumnAmount
    currency: Currency


class CurrencyTotals(BaseModel):
    """Column totals for one currency."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: Currency
    debit: Decimal
    credit: Decimal

    @property
    def difference(self) -> Decimal:
        """Debits minus credits; zero when the currency balances."""
        return self.debit - self.credit


class TrialBalance(BaseModel):
    """A complete trial balance for one entity and period.

    Invariants enforced at construction:

    * at least one row;
    * ``period_start <= period_end``;
    * no two rows share the same (account code, currency);
    * total debits equal total credits, exactly, for every currency.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    entity: Label
    period_start: date
    period_end: date
    rows: tuple[TrialBalanceRow, ...] = Field(min_length=1)

    def totals_by_currency(self) -> dict[str, CurrencyTotals]:
        """Sum debit and credit columns per currency."""
        debits: dict[str, Decimal] = {}
        credits: dict[str, Decimal] = {}
        for row in self.rows:
            debits[row.currency] = debits.get(row.currency, Decimal(0)) + row.debit
            credits[row.currency] = credits.get(row.currency, Decimal(0)) + row.credit
        return {
            currency: CurrencyTotals(
                currency=currency, debit=debits[currency], credit=credits[currency]
            )
            for currency in debits
        }

    @model_validator(mode="after")
    def _check_period(self) -> Self:
        if self.period_start > self.period_end:
            raise ValueError(
                f"period_start {self.period_start} is after period_end {self.period_end}"
            )
        return self

    @model_validator(mode="after")
    def _check_unique_codes(self) -> Self:
        keys = Counter((row.account_code, row.currency) for row in self.rows)
        duplicates = sorted(f"{code} ({currency})" for (code, currency), n in keys.items() if n > 1)
        if duplicates:
            raise ValueError(f"duplicate account code within a currency: {', '.join(duplicates)}")
        return self

    @model_validator(mode="after")
    def _check_balanced(self) -> Self:
        unbalanced = [t for t in self.totals_by_currency().values() if t.difference != 0]
        if unbalanced:
            details = "; ".join(
                f"{t.currency}: debit {t.debit} != credit {t.credit} (difference {t.difference})"
                for t in sorted(unbalanced, key=lambda t: t.currency)
            )
            raise ValueError(f"trial balance does not balance: {details}")
        return self
