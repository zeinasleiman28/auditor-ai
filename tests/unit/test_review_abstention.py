"""The review screen shows the model's reason for an account it abstained on."""

import io

import pytest

from auditor_ai.domain import AccountRef, MappingDecision, MappingSource, TrialBalance
from auditor_ai.mapping import FIRST_SIGHT_FLAG, ChartRules
from auditor_ai.review import ReviewSession, TerminalReview
from auditor_ai.statements import triage_all
from auditor_ai.taxonomy import Taxonomy

REASON = "The name is generic."


def agent(code: str, name: str, line: str) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=name),
        target_line_id=line,
        confidence=0.8,
        rationale="agent guess",
        source=MappingSource.AGENT,
        flags=(FIRST_SIGHT_FLAG,),
    )


def make_session(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    ifrs: Taxonomy,
    abstained: dict[str, str],
) -> ReviewSession:
    """Every account proposed except the abstained ones, which get no decision."""
    names = {r.account_code: r.account_name for r in sample_tb.rows}
    proposals = [
        agent(code, names[code], line)
        for code, line in sample_truth.items()
        if code not in abstained
    ]
    triaged = triage_all(sample_tb, proposals, ChartRules.load(ifrs))
    return ReviewSession(
        sample_tb,
        triaged,
        ifrs,
        reviewer="Zeina",
        client_id="sample_sal",
        abstained=abstained,
    )


@pytest.fixture
def abstaining(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy
) -> ReviewSession:
    return make_session(sample_tb, sample_truth, ifrs, {"531": REASON})


def test_the_abstained_account_is_an_item_with_the_models_reason(
    abstaining: ReviewSession,
) -> None:
    item = next(i for i in abstaining.items() if i.code == "531")
    assert item.decision is None
    assert item.reason == REASON


def test_other_items_carry_no_reason(abstaining: ReviewSession) -> None:
    others = [i for i in abstaining.items() if i.code != "531"]
    assert others  # the fixture leaves other accounts for review
    assert all(i.reason is None for i in others)


def test_the_terminal_prints_the_reason_before_the_hand_mapping_prompt(
    abstaining: ReviewSession,
) -> None:
    out = io.StringIO()
    screen = TerminalReview(abstaining, lambda _prompt: "", out)
    item = next(i for i in abstaining.items() if i.code == "531")
    screen.show(item, 1, 1)
    text = out.getvalue()
    assert f"the model abstained: {REASON}" in text
    assert "must be mapped by hand" in text
    assert text.index("abstained") < text.index("must be mapped by hand")


def test_an_abstention_still_blocks_sign_off(abstaining: ReviewSession) -> None:
    assert not abstaining.release().ready_for_sign_off


def test_an_account_without_an_abstention_shows_no_model_line(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy
) -> None:
    session = make_session(sample_tb, sample_truth, ifrs, {"531": REASON})
    session.abstained.clear()  # the same items, but no abstention recorded
    out = io.StringIO()
    screen = TerminalReview(session, lambda _prompt: "", out)
    item = next(i for i in session.items() if i.code == "531")
    screen.show(item, 1, 1)
    assert "abstained" not in out.getvalue()
