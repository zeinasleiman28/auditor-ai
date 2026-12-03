"""Deterministic statement categories and draft totals over posting accounts."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict

from auditor_ai.domain import MappingDecision, MappingSource, MappingStatus, TrialBalance
from auditor_ai.mapping.overrides import MappingOverride
from auditor_ai.mapping.rules import ChartRules
from auditor_ai.taxonomy import Sign, Taxonomy


class Category(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    statement: Literal["Balance Sheet", "Income Statement"] | None
    title: str


_DEFAULTS = {
    "1": Category(
        id="category.equity_liabilities",
        statement="Balance Sheet",
        title="Shareholders' equity and long-term liabilities",
    ),
    "2": Category(id="category.fixed_assets", statement="Balance Sheet", title="Fixed assets"),
    "3": Category(id="category.inventory", statement="Balance Sheet", title="Inventory"),
    "4": Category(
        id="category.receivables_payables",
        statement="Balance Sheet",
        title="Receivables and payables",
    ),
    "5": Category(
        id="category.financial_accounts",
        statement="Balance Sheet",
        title="Banks and cash",
    ),
    "6": Category(id="category.expenses", statement="Income Statement", title="Expenses"),
    "7": Category(id="category.revenues", statement="Income Statement", title="Revenues"),
    "8": Category(id="category.special", statement=None, title="Special accounts"),
    "9": Category(id="category.analytical", statement=None, title="Analytical accounts"),
}
_UNMAPPED = Category(id="category.unmapped", statement=None, title="Unmapped")
CATEGORIES = {category.id: category for category in (*_DEFAULTS.values(), _UNMAPPED)}
# Specific balance sheet groups can be selected when the general chart class is too broad.
CATEGORIES.update(
    {
        f"category.{key}": Category(id=f"category.{key}", statement="Balance Sheet", title=title)
        for key, title in (
            ("receivables", "Receivables"),
            ("banks_cash", "Cash and cash equivalents"),
            ("other_assets", "Other assets"),
            ("equity", "Shareholders' equity"),
            ("long_term_liabilities", "Long-term liabilities"),
            ("payables", "Payables"),
            ("other_liabilities", "Other liabilities"),
        )
    }
)
_FINANCIAL_LINES = frozenset(
    {
        "sofp.cash_and_cash_equivalents",
        "sofp.other_current_financial_assets",
        "sofp.other_noncurrent_financial_assets",
        "sofp.current_borrowings",
        "sofp.investments_accounted_for_using_equity_method",
    }
)
_FIXED_ASSET_LINES = frozenset(
    {
        "sofp.property_plant_and_equipment",
        "sofp.investment_property",
        "sofp.intangible_assets_and_goodwill",
        "sofp.other_noncurrent_nonfinancial_assets",
    }
)


def default_category(code: str) -> Category:
    return _DEFAULTS.get(code[:1], _UNMAPPED)


class AccountClassification(BaseModel):
    model_config = ConfigDict(frozen=True)

    chart_code: str | None
    chart_name: str | None
    category: Category
    source: Literal["automatic", "manual", "saved"]


class CategoryTotal(BaseModel):
    model_config = ConfigDict(frozen=True)

    category: Category
    currency: str
    debit: Decimal
    credit: Decimal
    net_debit: Decimal


class _Amounts(NamedTuple):
    debit: Decimal
    credit: Decimal


def _leaf_categories(taxonomy: Taxonomy) -> dict[str, Category]:
    equity: set[str] = set()
    lines = taxonomy.lines_by_id()
    for subtotal in ("sofp.equity_before_profit", "sofp.noncurrent_liabilities"):
        if subtotal in lines:
            equity.update(taxonomy.expand(subtotal))
    result = {}
    for statement in taxonomy.statements:
        for line in statement.lines:
            if line.sign is None:
                continue
            if statement.id == "pl":
                group = "6" if line.sign is Sign.DEBIT else "7"
            elif line.id in equity:
                group = "1"
            elif line.id in _FIXED_ASSET_LINES:
                group = "2"
            elif line.id == "sofp.inventories":
                group = "3"
            elif line.id in _FINANCIAL_LINES:
                group = "5"
            else:
                group = "4"
            result[line.id] = _DEFAULTS[group]
    return result


def classify_accounts(
    codes: Sequence[str],
    rules: ChartRules | None,
    taxonomy: Taxonomy,
    decisions: Sequence[MappingDecision],
    overrides: Mapping[str, MappingOverride],
) -> dict[str, AccountClassification]:
    """Apply defaults and reviewed choices without sending account data anywhere."""
    assignments = {}
    leaves = _leaf_categories(taxonomy)
    saved = {
        d.account.code: d.target_line_id
        for d in decisions
        if d.source in (MappingSource.HUMAN, MappingSource.PRIOR_YEAR)
        and d.status is not MappingStatus.REJECTED
    }
    for code in codes:
        match = rules.lookup_account(code) if rules is not None else None
        chart_code, labels = match or (None, ())
        category = default_category(code)
        override = overrides.get(code)
        source: Literal["automatic", "manual", "saved"] = "automatic"
        if override is not None and override.target is not None:
            category = CATEGORIES.get(override.target) or leaves[override.target]
            source = "manual"
        elif override is None and code in saved and saved[code] in leaves:
            category = leaves[saved[code]]
            source = "saved"
        assignments[code] = AccountClassification(
            chart_code=chart_code,
            chart_name=labels[0] if labels else None,
            category=category,
            source=source,
        )
    return assignments


def category_totals(
    tb: TrialBalance, classifications: Mapping[str, AccountClassification]
) -> tuple[CategoryTotal, ...]:
    """Keep currencies separate. Net is debit minus credit, including contra balances."""
    totals: dict[tuple[str, str], _Amounts] = {}
    zero = _Amounts(Decimal(0), Decimal(0))
    for row in tb.rows:
        category = classifications[row.account_code].category.id
        key = (category, row.currency)
        amounts = totals.get(key, zero)
        totals[key] = _Amounts(amounts.debit + row.debit, amounts.credit + row.credit)
    return tuple(
        CategoryTotal(
            category=CATEGORIES[key],
            currency=currency,
            debit=amounts.debit,
            credit=amounts.credit,
            net_debit=amounts.debit - amounts.credit,
        )
        for (key, currency), amounts in sorted(totals.items())
    )
