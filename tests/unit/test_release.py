"""Unit tests for the release pipeline: triage, build, gates."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.mapping import ChartRules, MappingProposer, TriagePolicy
from auditor_ai.statements import PriorYear, build_statements, triage_all, try_release
from auditor_ai.taxonomy import Taxonomy

D = Decimal
POLICY = TriagePolicy(auto_pass_confidence=0.90, material_share=D("1.0"))  # isolate materiality


@pytest.fixture
def rules(ifrs: Taxonomy) -> ChartRules:
    return ChartRules.for_taxonomy(ifrs)


def _agent_proposals(truth: dict[str, str], confidence: float = 0.97) -> list[MappingDecision]:
    return [
        MappingDecision(
            account=AccountRef(code=code, name=f"account {code}"),
            target_line_id=line_id,
            confidence=confidence,
            rationale="proposed by a fake agent",
            source=MappingSource.AGENT,
        )
        for code, line_id in truth.items()
    ]


def _failed(result: Any) -> set[str]:
    return {r.gate for r in result.report.failures}


def test_approved_sample_is_ready_for_sign_off(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    result = try_release(sample_tb, sample_mappings, ifrs)
    assert result.ready_for_sign_off, result.report.failures
    assert result.statements is not None
    assert result.statements.profit == D("44000.00")


def test_untriaged_proposals_never_release(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy
) -> None:
    result = try_release(sample_tb, _agent_proposals(sample_truth), ifrs)
    assert not result.ready_for_sign_off
    assert result.statements is None
    assert _failed(result) == {"mappings_final"}


def test_one_bad_agent_mapping_blocks_release(
    sample_tb: TrialBalance, sample_truth: dict[str, str], rules: ChartRules, ifrs: Taxonomy
) -> None:
    sample_truth["701"] = "sofp.cash_and_cash_equivalents"  # revenue mapped to cash
    triaged = triage_all(sample_tb, _agent_proposals(sample_truth), rules, POLICY)
    bad = next(m for m in triaged if m.account.code == "701")
    assert bad.status is MappingStatus.NEEDS_REVIEW
    assert not try_release(sample_tb, triaged, ifrs).ready_for_sign_off


def test_contra_and_clean_accounts_are_triaged_separately(
    sample_tb: TrialBalance, sample_truth: dict[str, str], rules: ChartRules
) -> None:
    triaged = {
        m.account.code: m
        for m in triage_all(sample_tb, _agent_proposals(sample_truth), rules, POLICY)
    }
    assert triaged["2813"].status is MappingStatus.NEEDS_REVIEW  # accumulated depreciation
    assert triaged["701"].status is MappingStatus.AUTO_PASSED


def test_triage_uses_currency_total_as_materiality_base(
    sample_tb: TrialBalance, sample_truth: dict[str, str], rules: ChartRules
) -> None:
    policy = TriagePolicy(auto_pass_confidence=0.0, material_share=D("0.25"))
    triaged = {
        m.account.code: m
        for m in triage_all(sample_tb, _agent_proposals(sample_truth), rules, policy)
    }
    # Total debits are 228,500; 25% is 57,125. Only sales (125,000) and buildings
    # (60,000) reach it.
    material = {code for code, m in triaged.items() if "material balance" in m.flags}
    assert material == {"701", "213"}


def test_triage_defaults_to_settings_policy(
    sample_tb: TrialBalance, sample_truth: dict[str, str], rules: ChartRules
) -> None:
    triaged = triage_all(sample_tb, _agent_proposals(sample_truth), rules)
    assert all(m.status is not MappingStatus.PROPOSED for m in triaged)


def test_proposal_for_unknown_account_stays_untriaged(
    sample_tb: TrialBalance, rules: ChartRules
) -> None:
    ghost = _agent_proposals({"999": "pl.revenue"})
    assert triage_all(sample_tb, ghost, rules, POLICY) == ghost


def test_code_in_two_currencies_stays_untriaged(rules: ChartRules) -> None:
    rows = tuple(
        TrialBalanceRow(account_code=c, account_name="a", debit=d, credit=k, currency=cur)
        for c, d, k, cur in [
            ("512", "100", "0", "USD"),
            ("101", "0", "100", "USD"),
            ("512", "8950000", "0", "LBP"),
            ("101", "0", "8950000", "LBP"),
        ]
    )
    tb = TrialBalance(
        entity="Dual SAL", period_start="2025-01-01", period_end="2025-12-31", rows=rows
    )
    proposals = _agent_proposals({"512": "sofp.cash_and_cash_equivalents"})
    assert triage_all(tb, proposals, rules, POLICY) == proposals


def test_build_failure_is_reported_as_a_gate_with_its_reason(
    sample_tb: TrialBalance, sample_truth: dict[str, str], make_approved: Any, ifrs: Taxonomy
) -> None:
    mappings = make_approved({**sample_truth, "701": "pl.income"})  # a subtotal, not a leaf
    result = try_release(sample_tb, mappings, ifrs)
    assert not result.ready_for_sign_off
    assert "statements_built" in _failed(result)
    (gate,) = [r for r in result.report.failures if r.gate == "statements_built"]
    assert gate.details == ("account '701' is mapped to 'pl.income', which is not a leaf line",)


def test_two_currency_tb_blocks_with_the_adr_0004_reason(
    make_approved: Any, ifrs: Taxonomy
) -> None:
    rows = tuple(
        TrialBalanceRow(account_code=c, account_name="a", debit=d, credit=k, currency=cur)
        for c, d, k, cur in [
            ("512", "100", "0", "USD"),
            ("101", "0", "100", "USD"),
            ("512", "8950000", "0", "LBP"),
            ("101", "0", "8950000", "LBP"),
        ]
    )
    tb = TrialBalance(
        entity="Dual SAL", period_start="2025-01-01", period_end="2025-12-31", rows=rows
    )
    mappings = make_approved(
        {"512": "sofp.cash_and_cash_equivalents", "101": "sofp.issued_capital"}
    )
    result = try_release(tb, mappings, ifrs)
    assert _failed(result) == {"statements_built"}
    (gate,) = result.report.failures
    assert gate.details == (
        (
            "trial balance has more than one currency (LBP, USD); translation is not "
            "implemented yet and no default rate is assumed "
            "(docs/adr/0004-hyperinflation-and-fx-rates.md)"
        ),
    )


def test_unacknowledged_yoy_move_blocks_release(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> None:
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    sofp, pl = fs.statements
    smaller = tuple(
        line.model_copy(update={"amount": D("50000.00")}) if line.line_id == "pl.revenue" else line
        for line in pl.lines
    )
    prior_fs = fs.model_copy(
        update={"statements": (sofp, pl.model_copy(update={"lines": smaller}))}
    )

    blocked = try_release(sample_tb, sample_mappings, ifrs, PriorYear(prior_fs))
    assert _failed(blocked) == {"yoy_changes"}
    acknowledged = PriorYear(prior_fs, acknowledged=frozenset({"pl.revenue"}))
    assert try_release(sample_tb, sample_mappings, ifrs, acknowledged).ready_for_sign_off


def test_a_fake_proposer_satisfies_the_protocol(
    sample_tb: TrialBalance, sample_truth: dict[str, str]
) -> None:
    class FakeAgent:
        def propose(self, tb: TrialBalance) -> Sequence[MappingDecision]:
            return _agent_proposals(
                {row.account_code: sample_truth[row.account_code] for row in tb.rows}
            )

    proposer: MappingProposer = FakeAgent()
    proposals = proposer.propose(sample_tb)
    assert len(proposals) == 19
    assert all(p.status is MappingStatus.PROPOSED for p in proposals)
