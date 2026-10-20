"""A second period reuses the first period's final mappings (roadmap step 5).

The two-year fixture pair drives this. 2024 is released from its ground truth
and its final mappings are saved for the client. For 2025, the saved set alone
proposes every account that existed in 2024, and only the new bank loan (164)
is left for the next proposer. Under the firm's current triage policy an
unchanged account with a material balance still goes to review (an open
question for the firm, docs/roadmap.md); with materiality set aside, every
reused account auto-passes and 2025 releases with its recorded figures.
"""

from decimal import Decimal
from pathlib import Path

import pytest

from auditor_ai.config import get_settings
from auditor_ai.domain import MappingDecision, MappingSource, MappingStatus, TrialBalance
from auditor_ai.ingest import load_trial_balance
from auditor_ai.mapping import (
    Approval,
    ChartRules,
    MappingStore,
    PriorYearProposer,
    ReuseReport,
    TriagePolicy,
    save_final_mappings,
    unproposed_codes,
)
from auditor_ai.statements import FinancialStatements, PriorYear, triage_all, try_release
from auditor_ai.synthetic import TRUTH_SUFFIX, FixtureTruth, load_truth, mapping_decisions
from auditor_ai.taxonomy import Taxonomy

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
CLIENT = "two_years_sal"
APPROVAL = Approval.model_validate({"by": "Fixture Author", "at": "2025-03-01T10:00:00+02:00"})
LENIENT = TriagePolicy(auto_pass_confidence=0.90, material_share=Decimal("1.0"))
CONTRA = "balance is opposite to the line's normal side (contra account?)"
CONTRA_ACCOUNT = "2813"
"""Accumulated depreciation: a credit balance on a debit line, so triage flags it every
period even though last period's approval covered exactly that. Open question for the firm."""


def load(name: str) -> tuple[FixtureTruth, TrialBalance]:
    path = FIXTURES / f"{name}{TRUTH_SUFFIX}"
    truth = load_truth(path)
    result = load_trial_balance(
        path.parent / truth.file,
        entity=truth.entity,
        period_start=truth.period_start,
        period_end=truth.period_end,
        options=truth.ingest.options(),
    )
    return truth, result.trial_balance


@pytest.fixture(scope="module")
def rules(ifrs: Taxonomy) -> ChartRules:
    return ChartRules.for_taxonomy(ifrs)


@pytest.fixture(scope="module")
def released_2024(
    ifrs: Taxonomy, rules: ChartRules
) -> tuple[FixtureTruth, TrialBalance, list[MappingDecision], FinancialStatements]:
    truth, tb = load("tb_prior_year_2024")
    decisions = triage_all(tb, mapping_decisions(truth, tb), rules)
    released = try_release(tb, decisions, ifrs)
    assert released.statements is not None, released.report.failures
    return truth, tb, decisions, released.statements


@pytest.fixture
def store(
    tmp_path: Path,
    released_2024: tuple[FixtureTruth, TrialBalance, list[MappingDecision], FinancialStatements],
    ifrs: Taxonomy,
) -> MappingStore:
    _, tb, decisions, _ = released_2024
    store = MappingStore(root=tmp_path / "mappings")
    store.save(save_final_mappings(decisions, tb, CLIENT, ifrs, APPROVAL))
    return store


@pytest.fixture
def proposer(store: MappingStore, ifrs: Taxonomy) -> PriorYearProposer:
    saved = store.load_latest(CLIENT)
    assert saved is not None
    return PriorYearProposer(saved, ifrs)


def test_saved_set_records_the_2024_truth(
    store: MappingStore,
    released_2024: tuple[FixtureTruth, TrialBalance, list[MappingDecision], FinancialStatements],
) -> None:
    truth, tb, _, _ = released_2024
    saved = store.load_latest(CLIENT)
    assert saved is not None
    assert saved.period_end == tb.period_end
    assert {code: e.target_line_id for code, e in saved.by_code().items()} == truth.mappings
    assert {e.status_at_release for e in saved.entries} == {MappingStatus.APPROVED}
    assert {e.source_at_release for e in saved.entries} == {MappingSource.HUMAN}
    assert store.periods(CLIENT) == [tb.period_end]


def test_second_period_reuses_every_account_of_the_first(proposer: PriorYearProposer) -> None:
    truth_2025, tb_2025 = load("tb_current_year_2025")
    decisions, report = proposer.propose_with_report(tb_2025)
    assert {d.account.code for d in decisions} == set(proposer.saved.by_code())
    assert report == ReuseReport(reused=10, changed=0, new=1, dropped=0)
    assert unproposed_codes(tb_2025, decisions) == ["164"]
    for decision in decisions:
        assert decision.source is MappingSource.PRIOR_YEAR
        assert decision.status is MappingStatus.PROPOSED
        assert decision.flags == ()
        # Last year's approval agrees with this year's ground truth.
        assert decision.target_line_id == truth_2025.mappings[decision.account.code]


def test_under_the_firm_policy_only_material_reused_accounts_need_review(
    proposer: PriorYearProposer, rules: ChartRules
) -> None:
    _, tb_2025 = load("tb_current_year_2025")
    decisions = triage_all(tb_2025, proposer.propose(tb_2025), rules)
    total_debit = sum((r.debit for r in tb_2025.rows), Decimal(0))
    net = {r.account_code: r.debit - r.credit for r in tb_2025.rows}
    material = {
        code for code, n in net.items() if abs(n) / total_debit >= get_settings().material_share
    }
    reviewed = {d.account.code for d in decisions if d.status is MappingStatus.NEEDS_REVIEW}
    assert reviewed == (material | {CONTRA_ACCOUNT}) - {"164"}
    for decision in decisions:
        expected = []
        if decision.account.code == CONTRA_ACCOUNT:
            expected.append(CONTRA)
        if decision.account.code in material:
            expected.append("material balance")
        assert list(decision.flags) == expected, decision.account.code
        if not expected:
            assert decision.status is MappingStatus.AUTO_PASSED


def test_reviewed_accounts_block_release_until_the_accountant_decides(
    proposer: PriorYearProposer,
    rules: ChartRules,
    ifrs: Taxonomy,
    released_2024: tuple[FixtureTruth, TrialBalance, list[MappingDecision], FinancialStatements],
) -> None:
    truth_2025, tb_2025 = load("tb_current_year_2025")
    prior = PriorYear(statements=released_2024[3], acknowledged=frozenset(truth_2025.acknowledged))
    reused = triage_all(tb_2025, proposer.propose(tb_2025), rules)
    new_loan = [d for d in mapping_decisions(truth_2025, tb_2025) if d.account.code == "164"]
    released = try_release(tb_2025, [*reused, *new_loan], ifrs, prior)
    assert {f.gate for f in released.report.failures} == {"mappings_final"}
    assert released.statements is None


def test_with_materiality_aside_reuse_releases_the_recorded_figures(
    proposer: PriorYearProposer,
    rules: ChartRules,
    ifrs: Taxonomy,
    released_2024: tuple[FixtureTruth, TrialBalance, list[MappingDecision], FinancialStatements],
) -> None:
    truth_2025, tb_2025 = load("tb_current_year_2025")
    reused = triage_all(tb_2025, proposer.propose(tb_2025), rules, LENIENT)
    by_code = {d.account.code: d for d in reused}
    assert by_code[CONTRA_ACCOUNT].status is MappingStatus.NEEDS_REVIEW
    assert by_code[CONTRA_ACCOUNT].flags == (CONTRA,)
    assert {d.status for c, d in by_code.items() if c != CONTRA_ACCOUNT} == {
        MappingStatus.AUTO_PASSED
    }
    # The accountant confirms the contra account and maps the new bank loan by hand.
    by_hand = [
        d
        for d in mapping_decisions(truth_2025, tb_2025)
        if d.account.code in ("164", CONTRA_ACCOUNT)
    ]
    final = [d for c, d in by_code.items() if c != CONTRA_ACCOUNT] + by_hand
    prior = PriorYear(statements=released_2024[3], acknowledged=frozenset(truth_2025.acknowledged))
    released = try_release(tb_2025, final, ifrs, prior)
    assert released.ready_for_sign_off, released.report.failures
    assert released.statements is not None
    assert truth_2025.figures is not None
    lines = released.statements.lines_by_id()
    assert lines["sofp.assets"].amount == truth_2025.figures.assets
    assert lines["sofp.liabilities"].amount == truth_2025.figures.liabilities
    assert released.statements.profit == truth_2025.figures.profit
    assert released.statements.equity_including_profit == truth_2025.figures.equity_including_profit


def test_a_renamed_account_reaches_review_even_with_materiality_aside(
    proposer: PriorYearProposer, rules: ChartRules
) -> None:
    _, tb_2025 = load("tb_current_year_2025")
    rows = tuple(
        r.model_copy(update={"account_name": "Petty cash"}) if r.account_code == "512" else r
        for r in tb_2025.rows
    )
    renamed = tb_2025.model_copy(update={"rows": rows})
    decisions, report = proposer.propose_with_report(renamed)
    assert report.changed == 1
    (bank,) = [d for d in triage_all(renamed, decisions, rules, LENIENT) if d.account.code == "512"]
    assert bank.status is MappingStatus.NEEDS_REVIEW
    assert bank.flags == ("account name changed since 2024-12-31: was 'Bank', now 'Petty cash'",)
    others = [
        d
        for d in triage_all(renamed, decisions, rules, LENIENT)
        if d.account.code not in ("512", CONTRA_ACCOUNT)
    ]
    assert {d.status for d in others} == {MappingStatus.AUTO_PASSED}
