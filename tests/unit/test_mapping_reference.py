"""Regression tests for the Lebanese reference rather than AI suggestions."""

from datetime import date
from decimal import Decimal

from auditor_ai.domain import TrialBalance, TrialBalanceRow
from auditor_ai.mapping.reference import propose_reference
from auditor_ai.mapping.rules import ChartRules
from auditor_ai.taxonomy import load_framework


def trial_balance() -> TrialBalance:
    rows = [
        ("411001", "Sample customer", "10", "0"),
        ("411002", "Customer advance", "0", "2"),
        ("125001", "Losses brought forward", "3", "0"),
        ("111001", "Legal reserve", "0", "1"),
        ("111002", "Other reserves", "0", "1"),
        ("10130001", "Subscribed capital", "0", "9"),
    ]
    return TrialBalance(
        entity="Example",
        period_start=date(2022, 1, 1),
        period_end=date(2022, 12, 31),
        rows=tuple(
            TrialBalanceRow(
                account_code=code,
                account_name=name,
                currency="LBP",
                debit=Decimal(debit),
                credit=Decimal(credit),
            )
            for code, name, debit, credit in rows
        ),
    )


def test_reference_matches_prefix_and_name_and_defers_conflicts() -> None:
    tb = trial_balance()
    rules = ChartRules.load(load_framework("ifrs_full"), "lebanese")
    proposals, unresolved = propose_reference(tb, rules, {row.account_code for row in tb.rows})
    matches = {decision.account.code: decision for decision in proposals}
    assert matches["10130001"].target_line_id == "sofp.issued_capital"
    assert matches["111001"].target_line_id == "sofp.other_reserves"
    assert matches["125001"].target_line_id == "sofp.retained_earnings"
    assert matches["411001"].target_line_id == "sofp.trade_and_other_current_receivables"
    assert matches["111002"].target_line_id == "sofp.other_reserves"
    assert matches["111002"].flags == (
        "Confirm the account description differs from the chart entry.",
    )
    assert "111002" not in unresolved
    assert "411002" in unresolved


def test_reference_limits_suggestions_to_accounts_left_by_saved_mappings() -> None:
    tb = trial_balance()
    rules = ChartRules.load(load_framework("ifrs_full"), "lebanese")
    proposals, _ = propose_reference(tb, rules, {"111001"})
    assert [decision.account.code for decision in proposals] == ["111001"]


def test_debit_customer_name_without_matching_words_requires_review() -> None:
    tb = trial_balance()
    tb = tb.model_copy(
        update={
            "rows": (
                tb.rows[0].model_copy(update={"account_name": "Example Trading"}),
                *tb.rows[1:],
            )
        }
    )
    rules = ChartRules.load(load_framework("ifrs_full"), "lebanese")
    (decision,), _ = propose_reference(tb, rules, {"411001"})
    assert decision.flags == ("Code-only suggestion; confirm account classification.",)


def test_postage_and_telecom_suggestion_requires_function_review() -> None:
    tb = trial_balance()
    row = tb.rows[0].model_copy(
        update={"account_code": "62615001", "account_name": "Office telephone"}
    )
    tb = tb.model_copy(update={"rows": (row, *tb.rows[1:])})
    rules = ChartRules.load(load_framework("ifrs_full"), "lebanese")
    (decision,), _ = propose_reference(tb, rules, {"62615001"})
    assert decision.target_line_id == "pl.administrative_expense"
    assert decision.flags == ("Confirm these external services support administration.",)


def test_chart_names_explain_recognized_codes_without_an_approved_destination() -> None:
    tb = trial_balance()
    row = tb.rows[0].model_copy(update={"account_code": "62611001", "account_name": "Freight"})
    tb = tb.model_copy(update={"rows": (row, *tb.rows[1:])})
    rules = ChartRules.load(load_framework("ifrs_full"), "lebanese")
    decisions, reasons = propose_reference(tb, rules, {"62611001"})
    assert decisions == []
    assert reasons["62611001"] == "Chart code 62611: Property transport. Choose a statement line."
    assert rules.account_names["111"] == ("Legal reserves", "Réserves légale", "احتياطي قانوني")


def test_specific_standard_name_can_flag_conflict_with_a_parent_rule() -> None:
    tb = trial_balance()
    row = tb.rows[-1].model_copy(update={"account_code": "10120001"})
    tb = tb.model_copy(update={"rows": (*tb.rows[:-1], row)})
    rules = ChartRules.load(load_framework("ifrs_full"), "lebanese")
    decisions, reasons = propose_reference(tb, rules, {"10120001"})
    assert decisions == []
    assert "10120001" in reasons
