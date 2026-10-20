"""Unit tests for reusing saved mappings as ``prior_year`` proposals."""

import re
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from auditor_ai.domain import MappingSource, MappingStatus, TrialBalance, TrialBalanceRow
from auditor_ai.mapping import (
    RULE_PREFIX,
    ChartRules,
    ClientMappings,
    PriorYearProposer,
    ReuseReport,
    SavedMapping,
    SavedMappingsError,
    TriagePolicy,
    triage,
    unproposed_codes,
)
from auditor_ai.taxonomy import Taxonomy, load_framework

D = Decimal
BIG = D("1000000")
POLICY = TriagePolicy(auto_pass_confidence=0.90, material_share=D("0.05"))
IFRS: Taxonomy = load_framework("ifrs_full")  # module level for the Hypothesis test
PRIOR_END = date(2024, 12, 31)


def entry(code: str, line: str, name: str = "", side: str = "debit") -> SavedMapping:
    return SavedMapping.model_validate(
        {
            "account_code": code,
            "account_name": name or f"account {code}",
            "target_line_id": line,
            "balance_side": side,
            "status_at_release": "approved",
            "source_at_release": "human",
            "approved_by": "Fixture Author",
            "approved_at": "2025-03-01T10:00:00+02:00",
        }
    )


def saved(*entries: SavedMapping, taxonomy: Taxonomy = IFRS) -> ClientMappings:
    return ClientMappings.create("demo_sal", taxonomy, PRIOR_END, entries)


def row(
    code: str, debit: str = "0", credit: str = "0", name: str = "", currency: str = "USD"
) -> Any:
    return TrialBalanceRow(
        account_code=code,
        account_name=name or f"account {code}",
        debit=D(debit),
        credit=D(credit),
        currency=currency,
    )


def tb(*rows: TrialBalanceRow) -> TrialBalance:
    """A balanced 2025 TB: a plug row per currency absorbs the difference."""
    plugs = []
    for currency in sorted({r.currency for r in rows}):
        diff = sum((r.debit - r.credit for r in rows if r.currency == currency), D(0))
        plugs.append(
            TrialBalanceRow(
                account_code="PLUG",
                account_name="plug",
                debit=max(-diff, D(0)),
                credit=max(diff, D(0)),
                currency=currency,
            )
        )
    return TrialBalance(
        entity="Demo SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=(*rows, *plugs),
    )


@pytest.fixture
def rules() -> ChartRules:
    return ChartRules.for_taxonomy(IFRS)


# --- Unchanged accounts -------------------------------------------------------------


def test_unchanged_account_is_proposed_from_prior_year() -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.cash_and_cash_equivalents")), IFRS)
    (decision,) = proposer.propose(tb(row("512", debit="100")))
    assert decision.source is MappingSource.PRIOR_YEAR
    assert decision.status is MappingStatus.PROPOSED
    assert decision.confidence == 1.0
    assert decision.target_line_id == "sofp.cash_and_cash_equivalents"
    assert decision.account.code == "512"
    assert decision.account.name == "account 512"
    assert decision.flags == ()
    assert decision.rationale == (
        "approved by Fixture Author on 2025-03-01 for the period ending 2024-12-31 "
        f"(mapping version {proposer.saved.version})"
    )


def test_unchanged_prior_year_proposal_auto_passes_in_triage(rules: ChartRules) -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.cash_and_cash_equivalents")), IFRS)
    r = row("512", debit="100")
    (decision,) = proposer.propose(tb(r))
    assert triage(r, decision, BIG, rules, POLICY).status is MappingStatus.AUTO_PASSED


def test_propose_matches_propose_with_report() -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.cash_and_cash_equivalents")), IFRS)
    trial_balance = tb(row("512", debit="100"))
    decisions, report = proposer.propose_with_report(trial_balance)
    assert list(proposer.propose(trial_balance)) == decisions
    assert report == ReuseReport(reused=1, changed=0, new=1, dropped=0)  # new: the plug


# --- Changed accounts ---------------------------------------------------------------


def test_renamed_account_is_flagged(rules: ChartRules) -> None:
    proposer = PriorYearProposer(
        saved(entry("512", "sofp.cash_and_cash_equivalents", "Bank")), IFRS
    )
    r = row("512", debit="100", name="Bank USD")
    (decision,) = proposer.propose(tb(r))
    assert decision.flags == ("account name changed since 2024-12-31: was 'Bank', now 'Bank USD'",)
    assert decision.account.name == "Bank USD"
    triaged = triage(r, decision, BIG, rules, POLICY)
    assert triaged.status is MappingStatus.NEEDS_REVIEW
    assert triaged.flags == decision.flags


def test_flipped_balance_side_is_flagged() -> None:
    proposer = PriorYearProposer(
        saved(entry("401", "sofp.trade_and_other_current_payables", side="credit")), IFRS
    )
    (decision,) = proposer.propose(tb(row("401", debit="100")))
    assert decision.flags == (
        "balance side changed since 2024-12-31: was credit, now debit (account repurposed?)",
    )


@pytest.mark.parametrize(
    ("saved_side", "current"),
    [
        ("zero", {"debit": "100"}),  # dormant last year: nothing to compare
        ("mixed", {"credit": "100"}),  # currencies disagreed last year
        ("debit", {}),  # dormant now
        ("debit", {"debit": "100"}),  # same side
    ],
)
def test_sides_without_a_signal_are_not_flagged(saved_side: str, current: dict[str, str]) -> None:
    proposer = PriorYearProposer(
        saved(entry("512", "sofp.cash_and_cash_equivalents", side=saved_side)), IFRS
    )
    (decision,) = proposer.propose(tb(row("512", **current)))
    assert decision.flags == ()


def test_mixed_sides_across_currencies_now_are_not_flagged() -> None:
    proposer = PriorYearProposer(
        saved(entry("512", "sofp.cash_and_cash_equivalents", side="debit")), IFRS
    )
    trial_balance = tb(row("512", debit="100"), row("512", credit="5", currency="LBP"))
    (decision,) = proposer.propose(trial_balance)
    assert decision.flags == ()


def test_dual_currency_account_gets_one_proposal() -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.cash_and_cash_equivalents")), IFRS)
    trial_balance = tb(row("512", debit="100"), row("512", debit="5", currency="LBP"))
    decisions, report = proposer.propose_with_report(trial_balance)
    assert [d.account.code for d in decisions] == ["512"]
    assert report.reused == 1


def test_stale_target_line_is_flagged_and_triage_sends_it_to_review(rules: ChartRules) -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.line_removed_in_v2")), IFRS)
    r = row("512", debit="100")
    (decision,) = proposer.propose(tb(r))
    expected = (
        "saved target line 'sofp.line_removed_in_v2' is no longer a leaf line of taxonomy "
        f"'ifrs_full' version {IFRS.version}"
    )
    assert decision.flags == (expected,)
    triaged = triage(r, decision, BIG, rules, POLICY)
    assert triaged.status is MappingStatus.NEEDS_REVIEW
    assert triaged.flags[0] == decision.flags[0]
    assert triaged.flags[1].startswith(RULE_PREFIX)


def test_saved_line_that_became_a_subtotal_is_flagged() -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.current_assets")), IFRS)
    (decision,) = proposer.propose(tb(row("512", debit="100")))
    assert len(decision.flags) == 1
    assert "no longer a leaf line" in decision.flags[0]


def test_several_changes_give_several_flags() -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.gone", "Bank", side="credit")), IFRS)
    (decision,) = proposer.propose(tb(row("512", debit="100", name="Petty cash")))
    assert len(decision.flags) == 3
    assert [f.split(" ")[0:2] for f in decision.flags] == [
        ["account", "name"],
        ["balance", "side"],
        ["saved", "target"],
    ]


def test_report_counts_changed_accounts() -> None:
    proposer = PriorYearProposer(
        saved(
            entry("512", "sofp.cash_and_cash_equivalents", "Bank"),
            entry("701", "pl.revenue", side="credit"),
        ),
        IFRS,
    )
    _, report = proposer.propose_with_report(
        tb(row("512", debit="1", name="Other"), row("701", credit="1"))
    )
    assert report == ReuseReport(reused=2, changed=1, new=1, dropped=0)


# --- New and dropped accounts -------------------------------------------------------


def test_new_account_gets_no_proposal_and_is_left_for_the_next_proposer() -> None:
    proposer = PriorYearProposer(saved(entry("512", "sofp.cash_and_cash_equivalents")), IFRS)
    trial_balance = tb(row("512", debit="100"), row("164", credit="20"))
    decisions, report = proposer.propose_with_report(trial_balance)
    assert [d.account.code for d in decisions] == ["512"]
    assert report.new == 2  # 164 and the plug
    assert unproposed_codes(trial_balance, decisions) == ["164", "PLUG"]


def test_dropped_account_is_counted_not_proposed() -> None:
    proposer = PriorYearProposer(
        saved(
            entry("512", "sofp.cash_and_cash_equivalents"),
            entry("531", "sofp.cash_and_cash_equivalents"),
        ),
        IFRS,
    )
    decisions, report = proposer.propose_with_report(tb(row("512", debit="100")))
    assert [d.account.code for d in decisions] == ["512"]
    assert report.dropped == 1


def test_unproposed_codes_lists_each_code_once_in_tb_order() -> None:
    trial_balance = tb(
        row("512", debit="100"), row("512", debit="5", currency="LBP"), row("164", credit="1")
    )
    assert unproposed_codes(trial_balance, []) == ["512", "164", "PLUG"]


# --- Guards -------------------------------------------------------------------------


def test_other_framework_is_refused(taxonomy_data: dict[str, Any]) -> None:
    other = Taxonomy.model_validate(taxonomy_data)
    with pytest.raises(
        SavedMappingsError, match=re.escape("'test_framework'; the loaded taxonomy is 'ifrs_full'")
    ):
        PriorYearProposer(saved(entry("512", "sofp.cash"), taxonomy=other), IFRS)


# --- Property: proposals are exactly the intersection of TB codes and saved codes ----


codes = st.sets(st.sampled_from([f"{n}" for n in range(100, 130)]), min_size=1, max_size=12)


@given(codes, codes)
def test_proposals_cover_exactly_the_saved_tb_accounts(
    tb_codes: set[str], saved_codes: set[str]
) -> None:
    proposer = PriorYearProposer(
        saved(*(entry(c, "sofp.cash_and_cash_equivalents") for c in sorted(saved_codes))), IFRS
    )
    trial_balance = tb(*(row(c, debit="1") for c in sorted(tb_codes)))
    decisions, report = proposer.propose_with_report(trial_balance)
    proposed = {d.account.code for d in decisions}
    assert proposed == tb_codes & saved_codes
    assert all(d.source is MappingSource.PRIOR_YEAR for d in decisions)
    assert report.reused == len(proposed)
    assert report.new == len(tb_codes) + 1 - len(proposed)  # +1: the plug row
    assert report.dropped == len(saved_codes) - len(proposed)
    assert set(unproposed_codes(trial_balance, decisions)) == (tb_codes - saved_codes) | {"PLUG"}
