"""Unit tests for Lebanese chart rules and triage."""

import re
from decimal import Decimal
from typing import Any

import pytest

from auditor_ai.config import Settings
from auditor_ai.domain import MappingDecision, MappingSource, MappingStatus, TrialBalanceRow
from auditor_ai.mapping import RULE_PREFIX, ChartRules, ChartRulesError, TriagePolicy, triage
from auditor_ai.taxonomy import Taxonomy

BIG = Decimal("1000000")  # a total debit large enough that nothing is material
POLICY = TriagePolicy(auto_pass_confidence=0.90, material_share=Decimal("0.05"))


@pytest.fixture
def rules(ifrs: Taxonomy) -> ChartRules:
    return ChartRules.load(ifrs)


def row(code: str, debit: str = "0", credit: str = "0") -> TrialBalanceRow:
    return TrialBalanceRow(
        account_code=code, account_name="acct", debit=debit, credit=credit, currency="USD"
    )


def proposal(code: str, line_id: str, **overrides: Any) -> MappingDecision:
    data: dict[str, Any] = {
        "account": {"code": code, "name": "acct"},
        "target_line_id": line_id,
        "confidence": 0.95,
        "rationale": "r",
        "source": MappingSource.AGENT,
    }
    data.update(overrides)
    return MappingDecision(**data)


# --- Chart rules ------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "line_id"),
    [
        ("701", "sofp.cash_and_cash_equivalents"),  # revenue class -> asset
        ("641", "pl.revenue"),  # expense class -> income
        ("213", "sofp.inventories"),  # fixed asset -> current asset
        ("370", "sofp.cash_and_cash_equivalents"),  # inventory class -> cash
        ("512", "sofp.trade_and_other_current_receivables"),  # financial -> receivables
        ("101", "sofp.property_plant_and_equipment"),  # capital class -> asset
        ("411", "pl.revenue"),  # third-party class -> income
    ],
)
def test_rule_violations(rules: ChartRules, code: str, line_id: str) -> None:
    assert rules.violations(code, line_id)


@pytest.mark.parametrize(
    ("code", "line_id"),
    [
        ("701", "pl.revenue"),
        ("641", "pl.administrative_expense"),
        ("2813", "sofp.property_plant_and_equipment"),  # accumulated depreciation
        ("411", "sofp.trade_and_other_current_receivables"),
        ("401", "sofp.trade_and_other_current_payables"),
        ("512", "sofp.current_borrowings"),  # overdraft
        ("164", "sofp.noncurrent_borrowings"),
        ("101", "sofp.issued_capital"),
        ("370", "sofp.inventories"),
    ],
)
def test_valid_mappings_have_no_violations(rules: ChartRules, code: str, line_id: str) -> None:
    assert rules.violations(code, line_id) == []


def test_non_chart_code_has_no_violation(rules: ChartRules) -> None:
    assert rules.chart_class("A-17") is None
    assert rules.violations("A-17", "pl.revenue") == []


def test_rules_reject_unknown_section_ids(ifrs: Taxonomy) -> None:
    with pytest.raises(ChartRulesError, match=re.escape("sofp.made_up")):
        ChartRules.for_taxonomy(ifrs, {"1": frozenset({"sofp.made_up"})}, {})


def test_rules_reject_unknown_narrow_line_ids(ifrs: Taxonomy) -> None:
    with pytest.raises(ChartRulesError, match=re.escape("sofp.made_up")):
        ChartRules.for_taxonomy(
            ifrs, {"5": frozenset({"sofp.current_assets"})}, {"5": frozenset({"sofp.made_up"})}
        )


# --- Triage -----------------------------------------------------------------


def test_confident_clean_mapping_auto_passes(rules: ChartRules) -> None:
    result = triage(row("701", credit="100"), proposal("701", "pl.revenue"), BIG, rules, POLICY)
    assert result.status is MappingStatus.AUTO_PASSED
    assert result.flags == ()


def test_rule_violation_forces_review_even_at_full_confidence(rules: ChartRules) -> None:
    decision = proposal("701", "sofp.cash_and_cash_equivalents", confidence=1.0)
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.status is MappingStatus.NEEDS_REVIEW
    assert any(flag.startswith(RULE_PREFIX) for flag in result.flags)


def test_low_confidence_goes_to_review(rules: ChartRules) -> None:
    decision = proposal("701", "pl.revenue", confidence=0.6)
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.status is MappingStatus.NEEDS_REVIEW
    assert result.flags == ("low confidence (0.60)",)


def test_confidence_at_threshold_auto_passes(rules: ChartRules) -> None:
    decision = proposal("701", "pl.revenue", confidence=0.90)
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.status is MappingStatus.AUTO_PASSED


def test_contra_balance_flagged(rules: ChartRules) -> None:
    decision = proposal("2813", "sofp.property_plant_and_equipment")
    result = triage(row("2813", credit="100"), decision, BIG, rules, POLICY)
    assert result.status is MappingStatus.NEEDS_REVIEW
    assert result.flags == ("balance is opposite to the line's normal side (contra account?)",)


def test_debit_balance_on_credit_line_flagged(rules: ChartRules) -> None:
    result = triage(row("701", debit="100"), proposal("701", "pl.revenue"), BIG, rules, POLICY)
    assert any("opposite" in flag for flag in result.flags)


def test_zero_balance_is_not_a_contra(rules: ChartRules) -> None:
    result = triage(row("701"), proposal("701", "pl.revenue"), BIG, rules, POLICY)
    assert result.status is MappingStatus.AUTO_PASSED


def test_non_chart_code_flagged(rules: ChartRules) -> None:
    decision = proposal("A-17", "sofp.property_plant_and_equipment")
    result = triage(row("A-17", debit="100"), decision, BIG, rules, POLICY)
    assert result.flags == ("code not in Lebanese chart classes 1-7",)


def test_material_balance_flagged(rules: ChartRules) -> None:
    decision = proposal("701", "pl.revenue")
    result = triage(row("701", credit="50"), decision, Decimal("1000"), rules, POLICY)
    assert result.flags == ("material balance",)  # exactly 5%: at the threshold


def test_balance_just_below_materiality_auto_passes(rules: ChartRules) -> None:
    decision = proposal("701", "pl.revenue")
    result = triage(row("701", credit="49.99"), decision, Decimal("1000"), rules, POLICY)
    assert result.status is MappingStatus.AUTO_PASSED


def test_zero_total_debit_skips_materiality(rules: ChartRules) -> None:
    result = triage(row("701"), proposal("701", "pl.revenue"), Decimal(0), rules, POLICY)
    assert result.status is MappingStatus.AUTO_PASSED


def test_unknown_target_line_goes_to_review(rules: ChartRules) -> None:
    decision = proposal("701", "pl.made_up_line")
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.status is MappingStatus.NEEDS_REVIEW
    assert result.flags == ("RULE: 'pl.made_up_line' is not a line of taxonomy 'ifrs_full'",)


def test_subtotal_target_goes_to_review(rules: ChartRules) -> None:
    decision = proposal("701", "pl.income")
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.flags == ("RULE: 'pl.income' is a subtotal; map accounts to leaf lines only",)


@pytest.mark.parametrize(
    "overrides",
    [
        {"source": MappingSource.HUMAN, "confidence": 0.1},
        {"status": MappingStatus.APPROVED, "confidence": 0.1},
        {"status": MappingStatus.REJECTED},
    ],
)
def test_human_decisions_are_never_overridden(rules: ChartRules, overrides: dict[str, Any]) -> None:
    decision = proposal("701", "sofp.cash_and_cash_equivalents", **overrides)
    assert triage(row("701", credit="100"), decision, BIG, rules, POLICY) == decision


def test_mismatched_account_raises(rules: ChartRules) -> None:
    with pytest.raises(ValueError, match=re.escape("'702' given TB row '701'")):
        triage(row("701", credit="100"), proposal("702", "pl.revenue"), BIG, rules, POLICY)


def test_policy_reads_thresholds_from_settings() -> None:
    settings = Settings(_env_file=None, auto_pass_confidence=0.8, material_share=Decimal("0.1"))
    assert TriagePolicy.from_settings(settings) == TriagePolicy(0.8, Decimal("0.1"))


def test_policy_defaults_to_get_settings() -> None:
    assert TriagePolicy.from_settings().auto_pass_confidence == Settings().auto_pass_confidence


# --- Mutation-testing regressions -------------------------------------------


def test_zero_balance_on_a_debit_line_is_not_a_contra(rules: ChartRules) -> None:
    decision = proposal("213", "sofp.property_plant_and_equipment")
    assert triage(row("213"), decision, BIG, rules, POLICY).status is MappingStatus.AUTO_PASSED


def test_small_debit_on_a_credit_line_is_flagged(rules: ChartRules) -> None:
    result = triage(row("701", debit="0.50"), proposal("701", "pl.revenue"), BIG, rules, POLICY)
    assert result.flags == ("balance is opposite to the line's normal side (contra account?)",)


def test_small_credit_on_a_debit_line_is_flagged(rules: ChartRules) -> None:
    decision = proposal("213", "sofp.property_plant_and_equipment")
    result = triage(row("213", credit="0.50"), decision, BIG, rules, POLICY)
    assert result.flags == ("balance is opposite to the line's normal side (contra account?)",)


def test_materiality_applies_to_small_totals(rules: ChartRules) -> None:
    decision = proposal("701", "pl.revenue")
    result = triage(row("701", credit="1"), decision, Decimal("1"), rules, POLICY)
    assert result.flags == ("material balance",)


def test_violation_message_names_the_allowed_sections(rules: ChartRules) -> None:
    assert rules.violations("701", "sofp.cash_and_cash_equivalents") == [
        "class 7 account cannot map to 'sofp.cash_and_cash_equivalents' (allowed: pl.income)"
    ]
    expected = (
        "class 1 account cannot map to 'pl.revenue' (allowed: sofp.current_liabilities, "
        "sofp.equity_before_profit, sofp.noncurrent_liabilities)"
    )
    assert rules.violations("1", "pl.revenue") == [expected]


def test_narrow_violation_message(rules: ChartRules) -> None:
    assert rules.violations("370", "sofp.cash_and_cash_equivalents") == [
        "class 3 account cannot map to 'sofp.cash_and_cash_equivalents'"
    ]


def test_missing_rule_ids_are_all_listed(ifrs: Taxonomy) -> None:
    sections = {"1": frozenset({"sofp.made_up", "sofp.also_made_up"})}
    with pytest.raises(ChartRulesError) as exc_info:
        ChartRules.for_taxonomy(ifrs, sections, {})
    assert str(exc_info.value) == (
        "chart rules do not fit taxonomy 'ifrs_full': "
        "class 1: section 'sofp.also_made_up' is not a line; "
        "class 1: section 'sofp.made_up' is not a line"
    )


# --- Proposer flags are kept ------------------------------------------------


def test_proposer_flags_are_kept_and_force_review(rules: ChartRules) -> None:
    flag = "account name changed since 2024-12-31"
    decision = proposal("701", "pl.revenue", confidence=1.0, flags=(flag,))
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.status is MappingStatus.NEEDS_REVIEW
    assert result.flags == (flag,)


def test_proposer_flags_come_before_triage_flags(rules: ChartRules) -> None:
    decision = proposal("701", "pl.revenue", confidence=0.6, flags=("renamed",))
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.flags == ("renamed", "low confidence (0.60)")


def test_proposer_flags_are_kept_when_the_target_is_not_a_line(rules: ChartRules) -> None:
    decision = proposal("701", "pl.made_up_line", flags=("stale",))
    result = triage(row("701", credit="100"), decision, BIG, rules, POLICY)
    assert result.flags == (
        "stale",
        "RULE: 'pl.made_up_line' is not a line of taxonomy 'ifrs_full'",
    )
