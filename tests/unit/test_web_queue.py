"""Unit tests for the queue view models: one row per account, amounts as text, sort and counts."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.ingest import load_trial_balance
from auditor_ai.mapping import FIRST_SIGHT_FLAG, RULE_PREFIX, ChartRules
from auditor_ai.review import ReviewAction, ReviewSession
from auditor_ai.statements import triage_all
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.queue import (
    AmountView,
    QueueRow,
    QueueStatus,
    build_queue,
    counts,
    empty_queue_reason,
    line_options,
    sort_rows,
)

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"


def agent(code: str, name: str, line: str, confidence: float = 0.8) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=name),
        target_line_id=line,
        confidence=confidence,
        rationale="agent guess",
        source=MappingSource.AGENT,
        flags=(FIRST_SIGHT_FLAG,),
    )


@pytest.fixture
def rules(ifrs: Taxonomy) -> ChartRules:
    return ChartRules.load(ifrs)


@pytest.fixture
def session(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, rules: ChartRules
) -> ReviewSession:
    """Agent proposals for every account but 531 (unproposed); 701 proposed to a wrong line."""
    names = {r.account_code: r.account_name for r in sample_tb.rows}
    proposals = [
        agent(code, names[code], "sofp.cash_and_cash_equivalents" if code == "701" else line)
        for code, line in sample_truth.items()
        if code != "531"
    ]
    triaged = triage_all(sample_tb, proposals, rules)
    return ReviewSession(
        sample_tb,
        triaged,
        ifrs,
        reviewer="Zeina",
        client_id="sample_sal",
        abstained={"531": "the name alone does not say which asset"},
    )


def test_every_non_dormant_code_appears_exactly_once(
    session: ReviewSession, rules: ChartRules
) -> None:
    rows = build_queue(session, rules)
    codes = [r.code for r in rows]
    assert codes == [r.account_code for r in session.tb.rows]
    assert len(set(codes)) == len(codes)


def test_statuses_and_counts_match_the_session(session: ReviewSession, rules: ChartRules) -> None:
    rows = build_queue(session, rules)
    by_code = {d.account.code: d for d in session.decisions}
    for row in rows:
        if row.code == "531":
            assert row.status is QueueStatus.UNPROPOSED
            assert row.line_id is None
            assert row.confidence is None
            assert row.abstain_reason == "the name alone does not say which asset"
        else:
            decision = by_code[row.code]
            assert row.status.value == decision.status.value
            assert row.line_id == decision.target_line_id
            assert row.line_title == session.taxonomy.lines_by_id()[decision.target_line_id].title
            assert row.confidence == decision.confidence
            assert row.source == "agent"
            assert row.flags == decision.flags
    tally = counts(rows)
    assert set(tally) == set(QueueStatus)
    assert tally[QueueStatus.UNPROPOSED] == 1
    assert tally[QueueStatus.NEEDS_REVIEW] == sum(
        d.status is MappingStatus.NEEDS_REVIEW for d in session.decisions
    )
    assert sum(tally.values()) == len(rows)


def test_chart_class_and_side_come_from_the_rules_and_the_tb(
    session: ReviewSession, rules: ChartRules
) -> None:
    rows = {r.code: r for r in build_queue(session, rules)}
    assert rows["701"].chart_class == "7"
    assert rows["701"].balance_side == "credit"
    assert rows["213"].balance_side == "debit"
    assert rows["701"].hard_flags == 1  # class 7 cannot map to cash
    assert any(f.startswith(RULE_PREFIX) for f in rows["701"].flags)
    assert rows["213"].hard_flags == 0


def test_dormant_accounts_are_excluded_and_rejected_shows_rejected(
    ifrs: Taxonomy, rules: ChartRules
) -> None:
    tb = TrialBalance(
        entity="Dormant SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=(
            TrialBalanceRow(
                account_code="101",
                account_name="Share capital",
                debit=Decimal("0"),
                credit=Decimal("100"),
                currency="USD",
            ),
            TrialBalanceRow(
                account_code="512",
                account_name="Bank",
                debit=Decimal("100"),
                credit=Decimal("0"),
                currency="USD",
            ),
            TrialBalanceRow(
                account_code="999",
                account_name="Closed account",
                debit=Decimal("5"),
                credit=Decimal("5"),
                currency="USD",
            ),
        ),
    )
    session = ReviewSession(
        tb,
        [agent("101", "Share capital", "sofp.issued_capital")],
        ifrs,
        reviewer="Zeina",
        client_id="dormant",
    )
    session.apply("101", ReviewAction.REJECT)
    rows = build_queue(session, rules)
    assert [r.code for r in rows] == ["101", "512"]
    assert rows[0].status is QueueStatus.REJECTED
    assert rows[1].status is QueueStatus.UNPROPOSED


def test_dual_currency_account_has_one_row_with_two_amounts(
    ifrs: Taxonomy, rules: ChartRules
) -> None:
    tb = load_trial_balance(
        FIXTURES / "tb_lbp_usd_two_currency.csv",
        entity="Two Currency SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
    ).trial_balance
    session = ReviewSession(tb, [], ifrs, reviewer="Zeina", client_id="two_ccy")
    rows = build_queue(session, rules)
    assert [r.code for r in rows] == ["101", "512", "601", "701"]
    bank = rows[1]
    assert bank.amounts == (
        AmountView("USD", "70000.00", "0"),
        AmountView("LBP", "900000000.00", "0"),
    )


def test_amounts_round_trip_through_decimal(session: ReviewSession, rules: ChartRules) -> None:
    """No float formatting anywhere: every amount string is the TB row's Decimal, exactly."""
    expected = {(r.account_code, r.currency): (r.debit, r.credit) for r in session.tb.rows}
    for row in build_queue(session, rules):
        for amount in row.amounts:
            debit, credit = expected[(row.code, amount.currency)]
            assert amount.debit == format(debit, "f")  # the exact digits, not a numeric equal
            assert amount.credit == format(credit, "f")
            assert Decimal(amount.debit) == debit
            assert Decimal(amount.credit) == credit
            assert "e" not in amount.debit.lower()  # no exponent notation


def row(code: str, confidence: float | None, hard: int = 0) -> QueueRow:
    return QueueRow(
        code=code,
        name=f"account {code}",
        chart_class=code[0],
        balance_side="debit",
        amounts=(AmountView("USD", "1", "0"),),
        line_id="pl.revenue",
        line_title="Revenue",
        confidence=confidence,
        source="agent",
        status=QueueStatus.NEEDS_REVIEW,
        flags=tuple(f"{RULE_PREFIX}bad" for _ in range(hard)),
        hard_flags=hard,
        rationale="r",
        abstain_reason=None,
    )


def test_sort_hard_flags_first_then_confidence_then_code() -> None:
    rows = [row("500", 1.00), row("300", 0.77), row("200", 0.41), row("100", 0.95, hard=1)]
    assert [(r.code, r.confidence) for r in sort_rows(rows)] == [
        ("100", 0.95),
        ("200", 0.41),
        ("300", 0.77),
        ("500", 1.00),
    ]
    tie = [row("B", 1.00), row("A", 1.00), row("C", None)]
    assert [r.code for r in sort_rows(tie)] == ["C", "A", "B"]


def test_line_options_mark_violating_targets_and_offer_leaves_only(
    session: ReviewSession, rules: ChartRules
) -> None:
    options = {o.line_id: o for o in line_options(session, rules, "701")}
    assert "sofp.assets" not in options  # a subtotal is never offered
    assert options["pl.revenue"].violates == ()
    assert options["pl.revenue"].title == session.taxonomy.lines_by_id()["pl.revenue"].title
    assert options["sofp.cash_and_cash_equivalents"].violates
    assert options["sofp.cash_and_cash_equivalents"].violates[0].startswith("class 7 account")
    narrowed = line_options(session, rules, "701", "revenue")
    assert [o.line_id for o in narrowed] == ["pl.revenue"]


# --- The empty queue says why (Codex audit, item 5) -----------------------------------------


def unproposed_session(sample_tb: TrialBalance, ifrs: Taxonomy) -> ReviewSession:
    return ReviewSession(sample_tb, [], ifrs, reviewer="Zeina", client_id="sample_sal")


def test_empty_queue_reason_names_the_agent_flag_and_the_missing_saved_mappings(
    sample_tb: TrialBalance, ifrs: Taxonomy, rules: ChartRules
) -> None:
    rows = build_queue(unproposed_session(sample_tb, ifrs), rules)
    assert counts(rows)[QueueStatus.NEEDS_REVIEW] == 0
    reason = empty_queue_reason(rows, agent_ran=False, saved_found=False)
    assert reason is not None
    assert "--agent" in reason
    assert "did not run" in reason
    assert "no saved mappings" in reason
    assert "E" in reason  # how to proceed by hand


def test_empty_queue_reason_fits_what_actually_happened(
    sample_tb: TrialBalance, ifrs: Taxonomy, rules: ChartRules
) -> None:
    rows = build_queue(unproposed_session(sample_tb, ifrs), rules)
    only_agent = empty_queue_reason(rows, agent_ran=False, saved_found=True)
    assert only_agent is not None
    assert "--agent" in only_agent
    assert "no saved mappings" not in only_agent
    ran = empty_queue_reason(rows, agent_ran=True, saved_found=False)
    assert ran is not None
    assert "--agent" not in ran
    assert "proposed nothing" in ran
    assert "no saved mappings" in ran
    both = empty_queue_reason(rows, agent_ran=True, saved_found=True)
    assert both is not None
    assert "proposed nothing" in both
    assert "--agent" not in both


def test_empty_queue_reason_is_none_once_anything_was_proposed(
    session: ReviewSession, rules: ChartRules
) -> None:
    rows = build_queue(session, rules)
    assert empty_queue_reason(rows, agent_ran=False, saved_found=False) is None
    assert empty_queue_reason([], agent_ran=False, saved_found=False) is None  # no accounts


# --- Plain words on every row (increment 6) ------------------------------------------------------


def test_rows_carry_the_certainty_word_the_reasons_and_who_suggested(
    session: ReviewSession, rules: ChartRules
) -> None:
    rows = {r.code: r for r in build_queue(session, rules)}
    assert rows["411"].certainty == "Fairly sure"  # 0.8: below auto-pass, at or above 0.70
    assert rows["411"].reasons == ("New account", "AI fairly sure", "Large balance")
    assert rows["411"].suggested_by == "Suggested by AI"
    assert rows["411"].explanation == "agent guess"
    assert rows["411"].why_not_automatic is None  # only a sure suggestion needs that line
    assert "Breaks a rule: a class 7 (revenue) account cannot go to Cash and cash equivalents" in (
        rows["701"].reasons
    )
    assert rows["701"].hard_flags == 1
    assert rows["531"].certainty is None
    assert rows["531"].reasons == ()
    assert rows["531"].suggested_by == "No suggestion yet"
    assert rows["531"].explanation is None
    session.apply("411", ReviewAction.APPROVE)
    approved = {r.code: r for r in build_queue(session, rules)}["411"]
    assert approved.explanation == "agent guess"  # the audit suffix is not shown as the AI's words
    assert approved.suggested_by == "Suggested by AI"
    session.correct("701", "pl.revenue", "sales, not cash")
    corrected = {r.code: r for r in build_queue(session, rules)}["701"]
    assert corrected.suggested_by == "Decided by Zeina"
    assert corrected.explanation == "Note: sales, not cash"
    assert corrected.reasons == ()


def test_a_sure_suggestion_that_waits_says_why(
    sample_tb: TrialBalance, ifrs: Taxonomy, rules: ChartRules
) -> None:
    names = {r.account_code: r.account_name for r in sample_tb.rows}
    sure = agent("758", names["758"], "pl.other_income", 0.95)  # small: not a large balance
    session = ReviewSession(sample_tb, triage_all(sample_tb, [sure], rules), ifrs, "Zeina", "s")
    (queue_row,) = [r for r in build_queue(session, rules) if r.code == "758"]
    assert queue_row.certainty == "Sure"
    assert queue_row.status is QueueStatus.NEEDS_REVIEW
    assert queue_row.why_not_automatic == (
        "Sure, but every new account is checked once before its line is reused next year"
    )


def test_rows_say_whether_last_periods_line_is_kept_or_changed(
    session: ReviewSession, rules: ChartRules, sample_truth: dict[str, str]
) -> None:
    """Increment 7, step 5: for a client signed off before, each account that had a line last
    period says whether it still has it. A new account, and an account with no line now, say
    nothing here (they already say "New account" or "No suggestion yet")."""
    assert all(r.period_mark is None for r in build_queue(session, rules))  # a first-year client
    last = {code: line for code, line in sample_truth.items() if code != "622"}  # 622 is new
    rows = {r.code: r for r in build_queue(session, rules, last_lines=last)}
    assert rows["411"].period_mark == "Same as last period"
    assert rows["701"].period_mark == "Changed since last period"  # suggested to cash this time
    assert rows["622"].period_mark is None  # no line last period: a new account
    assert rows["531"].period_mark is None  # a line last period, none suggested now
    marks = [r.period_mark for r in rows.values()]
    assert marks.count("Same as last period") == 16
    assert marks.count("Changed since last period") == 1
    # The accountant moves 411 away from last period's line: the mark follows the decision.
    session.correct("411", "sofp.other_current_financial_assets", "reclassified this year")
    after = {r.code: r for r in build_queue(session, rules, last_lines=last)}
    assert after["411"].period_mark == "Changed since last period"


def test_line_options_carry_a_plain_reason(session: ReviewSession, rules: ChartRules) -> None:
    options = {o.line_id: o for o in line_options(session, rules, "701")}
    assert (
        options["sofp.cash_and_cash_equivalents"].reason
        == "Not allowed for a class 7 (revenue) account"
    )
    assert options["pl.revenue"].reason is None
