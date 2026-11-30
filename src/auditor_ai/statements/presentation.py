"""Read-only statements over the current reviewed posting-account mappings."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, field_serializer

from auditor_ai.domain import MappingDecision, MappingStatus, TrialBalance, TrialBalanceRow
from auditor_ai.domain.mapping import FINAL_STATUSES
from auditor_ai.domain.money import minor_unit
from auditor_ai.mapping.overrides import MappingOverride
from auditor_ai.statements.categories import CATEGORIES, AccountClassification
from auditor_ai.statements.period_result import period_result_issue
from auditor_ai.taxonomy import Sign, Taxonomy

ZERO = Decimal(0)
MappingState = Literal["automatic", "manual", "needs_review", "unmapped"]


@dataclass(frozen=True)
class Group:
    id: str
    section: Literal["assets", "liabilities", "equity", "income", "expenses"]
    sign: Sign

    @property
    def title(self) -> str:
        return CATEGORIES[f"category.{self.id}"].title


GROUPS = (
    Group("fixed_assets", "assets", Sign.DEBIT),
    Group("inventory", "assets", Sign.DEBIT),
    Group("receivables", "assets", Sign.DEBIT),
    Group("banks_cash", "assets", Sign.DEBIT),
    Group("other_assets", "assets", Sign.DEBIT),
    Group("equity", "equity", Sign.CREDIT),
    Group("long_term_liabilities", "liabilities", Sign.CREDIT),
    Group("payables", "liabilities", Sign.CREDIT),
    Group("other_liabilities", "liabilities", Sign.CREDIT),
    Group("revenues", "income", Sign.CREDIT),
    Group("expenses", "expenses", Sign.DEBIT),
)
GROUP_BY_ID = {group.id: group for group in GROUPS}
# These existing broad defaults can be presented without inferring a detailed line.
_SAFE_DEFAULTS = {"inventory", "expenses", "revenues"}


class MappingSummary(BaseModel):
    state: MappingState
    statement: str | None
    category: str
    detailed_line: str | None
    required: bool
    detail: str | None = None


class MappingProgress(BaseModel):
    required: int
    complete: int
    needs_review: int
    unmapped: int
    blocker: str | None = None

    @property
    def ready(self) -> bool:
        return self.complete == self.required and self.blocker is None


class DisplayAmount(BaseModel):
    amount: Decimal

    @field_serializer("amount")
    def amount_text(self, amount: Decimal) -> str:
        return format(amount, "f")


class StatementAccount(DisplayAmount):
    code: str
    name: str
    line: str | None


class StatementGroup(DisplayAmount):
    id: str
    title: str
    section: str
    accounts: tuple[StatementAccount, ...]


class StatementView(BaseModel):
    currency: str
    decimal_places: int
    groups: tuple[StatementGroup, ...]
    total_assets: DisplayAmount
    total_liabilities: DisplayAmount
    total_equity: DisplayAmount
    total_liabilities_and_equity: DisplayAmount
    reconciliation: DisplayAmount
    revenues: DisplayAmount
    expenses: DisplayAmount
    profit: DisplayAmount


@dataclass(frozen=True)
class Assignment:
    summary: MappingSummary
    group: Group | None


def _line_groups(taxonomy: Taxonomy) -> dict[str, Group]:
    known = taxonomy.lines_by_id()
    leaf_groups = {}
    for subtotal, group in (
        ("sofp.assets", "other_assets"),
        ("sofp.liabilities", "other_liabilities"),
        ("sofp.equity_before_profit", "equity"),
        ("sofp.noncurrent_liabilities", "long_term_liabilities"),
        ("pl.income", "revenues"),
        ("pl.expenses", "expenses"),
        ("sofp.property_plant_and_equipment", "fixed_assets"),
        ("sofp.investment_property", "fixed_assets"),
        ("sofp.intangible_assets_and_goodwill", "fixed_assets"),
        ("sofp.inventories", "inventory"),
        ("sofp.trade_and_other_current_receivables", "receivables"),
        ("sofp.cash_and_cash_equivalents", "banks_cash"),
        ("sofp.trade_and_other_current_payables", "payables"),
    ):
        if subtotal in known:
            for leaf in taxonomy.expand(subtotal):
                leaf_groups[leaf] = GROUP_BY_ID[group]
    return leaf_groups


def _statement_name(group: Group | None, classification: AccountClassification) -> str | None:
    if group is None:
        return classification.category.statement
    return "Income Statement" if group.section in {"income", "expenses"} else "Balance Sheet"


def _choose_group(
    decision: MappingDecision | None,
    override: MappingOverride | None,
    classification: AccountClassification,
    line_groups: Mapping[str, Group],
) -> tuple[Group | None, MappingState, str | None]:
    category = classification.category
    if decision is not None:
        group = line_groups.get(decision.target_line_id)
        if group and decision.status in FINAL_STATUSES:
            state: MappingState = (
                "manual" if decision.status is MappingStatus.APPROVED else "automatic"
            )
            return group, state, None
        return group, "needs_review", "Confirm or change the detailed mapping."

    if override is not None and override.target in CATEGORIES:
        group = GROUP_BY_ID.get(category.id.removeprefix("category."))
        if group is not None:
            return group, "manual", None
    if category.statement is None:
        return None, "unmapped", "Assign a financial statement category."
    if category.id.removeprefix("category.") in _SAFE_DEFAULTS:
        return GROUP_BY_ID[category.id.removeprefix("category.")], "automatic", None
    return None, "needs_review", "A draft category is assigned. Choose a specific category or line."


@dataclass(frozen=True)
class StatementReview:
    """One snapshot of mapping readiness and the statement assignments."""

    tb: TrialBalance
    assignments: Mapping[str, Assignment]
    progress: MappingProgress

    def view(self) -> StatementView | None:
        if not self.progress.ready:
            return None
        currency = self.tb.rows[0].currency
        accounts: dict[str, list[StatementAccount]] = defaultdict(list)
        decimal_places = minor_unit(currency)
        for row in self.tb.rows:
            amount = row.debit - row.credit
            if amount == ZERO:
                continue
            assignment = self.assignments[row.account_code]
            if assignment.group is None:
                raise RuntimeError(f"Statement assignment is missing for {row.account_code}")
            decimal_places = max(decimal_places, len(format(amount, "f").partition(".")[2]))
            if assignment.group.sign is Sign.CREDIT:
                amount = -amount
            accounts[assignment.group.id].append(
                StatementAccount(
                    code=row.account_code,
                    name=row.account_name,
                    line=assignment.summary.detailed_line,
                    amount=amount,
                )
            )
        return _build_view(currency, decimal_places, accounts)


def _build_view(
    currency: str, decimal_places: int, accounts: Mapping[str, list[StatementAccount]]
) -> StatementView:
    groups = []
    totals = dict.fromkeys(("assets", "liabilities", "equity", "income", "expenses"), ZERO)
    for group in GROUPS:
        members = accounts.get(group.id)
        if not members:
            continue
        amount = sum((member.amount for member in members), ZERO)
        totals[group.section] += amount
        groups.append(
            StatementGroup(
                id=group.id,
                title=group.title,
                section=group.section,
                amount=amount,
                accounts=tuple(members),
            )
        )
    profit = totals["income"] - totals["expenses"]
    equity = totals["equity"] + profit
    claims = totals["liabilities"] + equity
    return StatementView(
        currency=currency,
        decimal_places=decimal_places,
        groups=tuple(groups),
        total_assets=DisplayAmount(amount=totals["assets"]),
        total_liabilities=DisplayAmount(amount=totals["liabilities"]),
        total_equity=DisplayAmount(amount=equity),
        total_liabilities_and_equity=DisplayAmount(amount=claims),
        reconciliation=DisplayAmount(amount=totals["assets"] - claims),
        revenues=DisplayAmount(amount=totals["income"]),
        expenses=DisplayAmount(amount=totals["expenses"]),
        profit=DisplayAmount(amount=profit),
    )


def statement_review(  # noqa: PLR0913 (explicit independent review inputs)
    tb: TrialBalance,
    taxonomy: Taxonomy,
    decisions: Sequence[MappingDecision],
    *,
    classifications: Mapping[str, AccountClassification],
    overrides: Mapping[str, MappingOverride],
    declined_codes: set[str],
) -> StatementReview:
    line_groups = _line_groups(taxonomy)
    lines = taxonomy.lines_by_id()
    decisions_by_code = {decision.account.code: decision for decision in decisions}
    active = {row.account_code for row in tb.rows if row.debit != row.credit}
    assignments = {}
    for code, classification in classifications.items():
        decision = decisions_by_code.get(code)
        group, state, detail = _choose_group(
            decision, overrides.get(code), classification, line_groups
        )
        if code in declined_codes and decision is None and state == "automatic":
            group, state = None, "needs_review"
            detail = "Check the disagreement between the account name, code or balance."
        line = lines.get(decision.target_line_id) if decision is not None else None
        assignments[code] = Assignment(
            MappingSummary(
                state=state,
                statement=_statement_name(group, classification),
                category=group.title if group else classification.category.title,
                detailed_line=line.title if line is not None else None,
                required=code in active,
                detail=detail,
            ),
            group,
        )

    needs_review = sum(assignments[code].summary.state == "needs_review" for code in active)
    unmapped = sum(assignments[code].summary.state == "unmapped" for code in active)
    blocker = _blocker(tb, assignments, decisions)
    progress = MappingProgress(
        required=len(active),
        complete=len(active) - needs_review - unmapped,
        needs_review=needs_review,
        unmapped=unmapped,
        blocker=blocker,
    )
    return StatementReview(tb, assignments, progress)


def _blocker(
    tb: TrialBalance,
    assignments: Mapping[str, Assignment],
    decisions: Sequence[MappingDecision],
) -> str | None:
    if len(tb.totals_by_currency()) != 1:
        return "These statements require a single reporting currency."
    if len({decision.account.code for decision in decisions}) != len(decisions):
        return (
            "An account has more than one mapping. Resolve the duplicate before viewing statements."
        )
    active: list[TrialBalanceRow] = [row for row in tb.rows if row.debit != row.credit]
    income_codes = {
        row.account_code
        for row in active
        if (group := assignments[row.account_code].group)
        and group.section in {"income", "expenses"}
    }
    if any(
        assignments[row.account_code].summary.state in {"needs_review", "unmapped"}
        for row in active
    ):
        return None
    equity_codes = {
        row.account_code
        for row in active
        if (group := assignments[row.account_code].group) and group.section == "equity"
    }
    return period_result_issue(active, income_codes, equity_codes)
