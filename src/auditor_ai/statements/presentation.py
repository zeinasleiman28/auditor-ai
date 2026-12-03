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
from auditor_ai.mapping.overrides import BalanceSheetSection, MappingOverride
from auditor_ai.mapping.reference import normalized_words
from auditor_ai.mapping.rules import ChartRules, longest_prefix
from auditor_ai.statements.categories import CATEGORIES, AccountClassification, default_category
from auditor_ai.statements.chart_placement import chart_placement, expected_chart_balance
from auditor_ai.statements.period_result import period_result_issue
from auditor_ai.taxonomy import Sign, Taxonomy

ZERO = Decimal(0)
MappingState = Literal["automatic", "manual", "needs_review", "unmapped"]
StatementSection = Literal["assets", "liabilities", "equity", "income", "expenses"]


@dataclass(frozen=True)
class Group:
    id: str
    section: StatementSection
    sign: Sign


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
_CATEGORY_ORDER = {category_id: index for index, category_id in enumerate(CATEGORIES)}
CATEGORY_SECTIONS: dict[str, tuple[BalanceSheetSection, ...]] = {
    "category.equity_liabilities": ("equity", "liabilities"),
    "category.receivables_payables": ("assets", "liabilities"),
    "category.financial_accounts": ("assets", "liabilities"),
}
_SECTION_GROUPS = {
    "assets": GROUP_BY_ID["other_assets"],
    "liabilities": GROUP_BY_ID["other_liabilities"],
    "equity": GROUP_BY_ID["equity"],
}
# These existing broad defaults can be presented without inferring a detailed line.
_SAFE_DEFAULTS = {"inventory", "expenses", "revenues"}


class MappingSummary(BaseModel):
    state: MappingState
    statement: str | None
    category: str
    detailed_line: str | None
    required: bool
    detail: str | None = None
    category_id: str | None = None
    subcategory: str | None = None
    warnings: tuple[str, ...] = ()
    chart_based: bool = False
    section: StatementSection | None = None
    placement_required: bool = False


class MappingProgress(BaseModel):
    required: int
    complete: int
    needs_review: int
    unmapped: int
    blocker: str | None = None
    accounting_warning: str | None = None
    warnings: int = 0
    warning_accounts: int = 0
    placement_pending: int = 0

    @property
    def ready(self) -> bool:
        return (
            self.complete == self.required and self.placement_pending == 0 and self.blocker is None
        )


class DisplayAmount(BaseModel):
    amount: Decimal

    @field_serializer("amount")
    def amount_text(self, amount: Decimal) -> str:
        return format(amount, "f")


class StatementAccount(DisplayAmount):
    code: str
    name: str
    line: str | None


class StatementSubcategory(DisplayAmount):
    title: str
    accounts: tuple[StatementAccount, ...]


class StatementGroup(DisplayAmount):
    id: str
    title: str
    section: str
    subcategories: tuple[StatementSubcategory, ...]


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
    accounting_warning: str | None = None


@dataclass(frozen=True)
class Assignment:
    summary: MappingSummary
    group: Group | None
    catalog_group: Group | None = None

    def section_choices(self, category_id: str, code: str) -> tuple[BalanceSheetSection, ...]:
        sections = CATEGORY_SECTIONS.get(category_id, ())
        if not sections:
            return sections
        current = self.summary.section if self.summary.category_id == category_id else None
        natural = self.default_section(category_id, code)
        for section in (natural, current):
            if section in ("assets", "liabilities", "equity") and section not in sections:
                sections = (*sections, section)
        return sections

    def default_section(self, category_id: str, code: str) -> BalanceSheetSection | None:
        if self.catalog_group is None or default_category(code).id != category_id:
            return None
        section = self.catalog_group.section
        return section if section in ("assets", "liabilities", "equity") else None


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


def _catalog_group(
    row: TrialBalanceRow,
    chart_code: str | None,
    rules: ChartRules,
    line_groups: Mapping[str, Group],
) -> Group | None:
    if chart_code is None or not row.account_code.isascii() or not row.account_code.isdecimal():
        return None
    if row.account_code[0] not in "1234567":
        return None
    placement = chart_placement(chart_code, row.debit - row.credit, row.account_name)
    if placement:
        return GROUP_BY_ID[placement]
    # A finer, existing code rule can supply the placement for a generic catalog
    # heading, for example accrued expenses (474) under regularization accounts (47).
    prefix = longest_prefix(row.account_code, rules.reference)
    if prefix is not None and len(prefix) > len(chart_code):
        return line_groups.get(rules.reference[prefix].line)
    return None


def _catalog_warnings(
    row: TrialBalanceRow, classification: AccountClassification, placement: Group | None
) -> tuple[str, ...]:
    warnings = []
    if classification.chart_name and normalized_words(row.account_name) != normalized_words(
        classification.chart_name
    ):
        warnings.append("Workbook account name differs from the chart description.")
    if placement is not None and classification.chart_code and row.debit != row.credit:
        expected = expected_chart_balance(classification.chart_code, placement.sign)
        if (row.debit > row.credit) != (expected is Sign.DEBIT):
            side = "credit" if row.credit > row.debit else "debit"
            warnings.append(
                f"Closing balance is {side}. "
                f"The chart account normally has a {expected.value} balance."
            )
    return tuple(warnings)


def _catalog_state(
    row: TrialBalanceRow, classification: AccountClassification
) -> tuple[MappingState, str | None]:
    code = row.account_code
    if not code.isascii() or not code.isdecimal():
        return "unmapped", "Account code is not numeric. Assign a statement category."
    if code[0] not in "1234567":
        return (
            "unmapped",
            "This chart class is outside the statements by default. Review the active balance.",
        )
    if classification.chart_code is None:
        return (
            "needs_review",
            "No meaningful Lebanese chart code matched. Choose a category and subcategory.",
        )
    return "automatic", None


def _assign_account(  # noqa: PLR0913 (account-specific inputs)
    row: TrialBalanceRow,
    classification: AccountClassification,
    decision: MappingDecision | None,
    override: MappingOverride | None,
    line_groups: Mapping[str, Group],
    *,
    line_title: str | None,
    catalog_rules: ChartRules | None,
    declined: bool,
) -> Assignment:
    category = classification.category
    natural = (
        _catalog_group(row, classification.chart_code, catalog_rules, line_groups)
        if catalog_rules is not None
        else None
    )
    warnings = _catalog_warnings(row, classification, natural) if catalog_rules is not None else ()
    default_id = default_category(row.account_code).id

    if override is not None and override.target in CATEGORIES:
        group, state, note = _choose_group(None, override, classification, line_groups)
        if category.id in CATEGORY_SECTIONS:
            group = natural if category.id == default_id else None
            if override.section is not None and (
                group is None or group.section != override.section
            ):
                group = _SECTION_GROUPS[override.section]
            state, note = "manual", None
        category_id = category.id
    elif catalog_rules is not None and classification.source == "automatic":
        group = natural
        state, note = _catalog_state(row, classification)
        category_id = category.id
    else:
        group, state, note = _choose_group(decision, override, classification, line_groups)
        if declined and decision is None and state == "automatic":
            group, state = None, "needs_review"
            note = "Check the disagreement between the account name, code or balance."
        category_id = f"category.{group.id}" if group else category.id

    placement_required = group is None and state in {"automatic", "manual"}
    if placement_required:
        note = "Choose a statement section in Edit mapping to include this account."

    # Use the catalog text whenever a match exists, including after a category-only edit.
    custom = override.subcategory if override is not None else None
    subcategory = custom or classification.chart_name or line_title
    if subcategory is None and state in {"automatic", "manual"}:
        subcategory = CATEGORIES[category_id].title
    return Assignment(
        MappingSummary(
            state=state,
            statement=_statement_name(group, classification),
            category=CATEGORIES[category_id].title,
            category_id=category_id,
            subcategory=subcategory,
            detailed_line=line_title,
            required=row.debit != row.credit,
            detail=note,
            warnings=warnings,
            chart_based=catalog_rules is not None,
            section=group.section if group else None,
            placement_required=placement_required,
        ),
        group,
        natural,
    )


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
        accounts: dict[tuple[str, str], dict[str, list[StatementAccount]]] = defaultdict(
            lambda: defaultdict(list)
        )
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
            summary = assignment.summary
            category_id = summary.category_id or f"category.{assignment.group.id}"
            title = summary.subcategory or summary.category
            accounts[assignment.group.section, category_id][title].append(
                StatementAccount(
                    code=row.account_code,
                    name=row.account_name,
                    line=assignment.summary.detailed_line,
                    amount=amount,
                )
            )
        return _build_view(
            currency, decimal_places, accounts, accounting_warning=self.progress.accounting_warning
        )


def _build_view(
    currency: str,
    decimal_places: int,
    accounts: Mapping[tuple[str, str], Mapping[str, list[StatementAccount]]],
    *,
    accounting_warning: str | None = None,
) -> StatementView:
    groups = []
    totals = dict.fromkeys(("assets", "liabilities", "equity", "income", "expenses"), ZERO)
    for section, category_id in sorted(accounts, key=lambda key: (key[0], _CATEGORY_ORDER[key[1]])):
        categories = accounts[section, category_id]
        subcategories = tuple(
            StatementSubcategory(
                title=title,
                accounts=tuple(members),
                amount=sum((member.amount for member in members), ZERO),
            )
            for title, members in sorted(categories.items(), key=lambda entry: entry[0].casefold())
        )
        amount = sum((subcategory.amount for subcategory in subcategories), ZERO)
        totals[section] += amount
        groups.append(
            StatementGroup(
                id=category_id.removeprefix("category."),
                title=CATEGORIES[category_id].title,
                section=section,
                amount=amount,
                subcategories=subcategories,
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
        accounting_warning=accounting_warning,
    )


def statement_review(  # noqa: PLR0913 (explicit independent review inputs)
    tb: TrialBalance,
    taxonomy: Taxonomy,
    decisions: Sequence[MappingDecision],
    *,
    classifications: Mapping[str, AccountClassification],
    overrides: Mapping[str, MappingOverride],
    declined_codes: set[str],
    catalog_rules: ChartRules | None = None,
) -> StatementReview:
    line_groups = _line_groups(taxonomy)
    lines = taxonomy.lines_by_id()
    decisions_by_code = {decision.account.code: decision for decision in decisions}
    representative = {row.account_code: row for row in tb.rows}
    active_rows = {row.account_code: row for row in tb.rows if row.debit != row.credit}
    representative.update(active_rows)
    active = set(active_rows)
    assignments = {}
    for code, classification in classifications.items():
        decision = decisions_by_code.get(code)
        line = lines.get(decision.target_line_id) if decision is not None else None
        assignments[code] = _assign_account(
            representative[code],
            classification,
            decision,
            overrides.get(code),
            line_groups,
            line_title=line.title if line is not None else None,
            catalog_rules=catalog_rules,
            declined=code in declined_codes,
        )

    needs_review = sum(assignments[code].summary.state == "needs_review" for code in active)
    unmapped = sum(assignments[code].summary.state == "unmapped" for code in active)
    warning_counts = [len(assignments[code].summary.warnings) for code in active]
    blocker = _blocker(tb, decisions)
    accounting_warning = _period_result_warning(tb, assignments)
    progress = MappingProgress(
        required=len(active),
        complete=len(active) - needs_review - unmapped,
        needs_review=needs_review,
        unmapped=unmapped,
        blocker=blocker,
        accounting_warning=accounting_warning,
        warnings=sum(warning_counts),
        warning_accounts=sum(count > 0 for count in warning_counts),
        placement_pending=sum(assignments[code].summary.placement_required for code in active),
    )
    return StatementReview(tb, assignments, progress)


def _blocker(
    tb: TrialBalance,
    decisions: Sequence[MappingDecision],
) -> str | None:
    if len(tb.totals_by_currency()) != 1:
        return "These statements require a single reporting currency."
    if len({decision.account.code for decision in decisions}) != len(decisions):
        return (
            "An account has more than one mapping. Resolve the duplicate before viewing statements."
        )
    return None


def _period_result_warning(tb: TrialBalance, assignments: Mapping[str, Assignment]) -> str | None:
    active = [row for row in tb.rows if row.debit != row.credit]
    income_codes = {
        row.account_code
        for row in active
        if (group := assignments[row.account_code].group)
        and group.section in {"income", "expenses"}
    }
    equity_codes = {
        row.account_code
        for row in active
        if (group := assignments[row.account_code].group) and group.section == "equity"
    }
    return period_result_issue(active, income_codes, equity_codes)
