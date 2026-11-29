"""The AI's explanation must match the account it explains (increment 6, UI rule 7).

Observed on screen: account 101 (class 1, a credit balance) with the explanation "Share
capital is a class 4 credit balance". The first test shows where that class number comes from:
the model's own text, copied through unchanged (our code only collapses whitespace), although
the prompt told the model class 1 is capital. The rest tests the deterministic check that runs
after the existing validators: a class, a balance side or an account code named in the
explanation that differs from the account's own hides the text and sends the account to an
individual check, and it can never be accepted automatically or with a group."""

import json
from datetime import date
from decimal import Decimal

import pytest
from test_web_app import make_state

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.mapping import (
    FIRST_SIGHT_FLAG,
    RULE_PREFIX,
    AgentProposer,
    ChartRules,
    LLMReply,
    LLMRequest,
    LLMUsage,
    TriagePolicy,
    system_prompt,
    triage,
)
from auditor_ai.mapping.explanation import EXPLANATION_FLAG, mismatches
from auditor_ai.review import ReviewSession
from auditor_ai.statements import triage_all
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.queue import build_queue

D = Decimal
SENTENCE = "Share capital is a class 4 credit balance"
POLICY = TriagePolicy(auto_pass_confidence=0.90, material_share=D("1.0"))


def row(code: str, debit: str = "0", credit: str = "0", name: str = "") -> TrialBalanceRow:
    return TrialBalanceRow(
        account_code=code,
        account_name=name or f"account {code}",
        debit=D(debit),
        credit=D(credit),
        currency="USD",
    )


def decision(
    code: str, line: str, rationale: str, confidence: float = 0.95, name: str = ""
) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=name or f"account {code}"),
        target_line_id=line,
        confidence=confidence,
        rationale=rationale,
        source=MappingSource.AGENT,
        flags=(FIRST_SIGHT_FLAG,),
    )


@pytest.fixture
def rules(ifrs: Taxonomy) -> ChartRules:
    return ChartRules.load(ifrs)


class RecordedModel:
    """Answers with the sentence seen on screen, for account 101."""

    model = "recorded"

    def complete(self, request: LLMRequest) -> LLMReply:
        accounts = json.loads(request.user)["accounts"]
        mappings = [
            {
                "code": a["code"],
                "abstain": False,
                "line_id": "sofp.issued_capital",
                "confidence": 0.95,
                "rationale": SENTENCE,
            }
            for a in accounts
        ]
        return LLMReply(json.dumps({"mappings": mappings}), self.model, LLMUsage(10, 5, 0, 0))


def test_the_class_in_the_explanation_comes_from_the_model_not_from_our_code(
    ifrs: Taxonomy, rules: ChartRules
) -> None:
    tb = TrialBalance(
        entity="X",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=(row("101", credit="50000", name="Share capital"), row("512", "50000", name="Bank")),
    )
    result = AgentProposer(RecordedModel(), ifrs, rules, 40, 8000).propose_accounts(tb, ["101"])
    (proposed,) = result.decisions
    assert proposed.rationale == SENTENCE  # copied through as data: nothing of ours wrote it
    hints = system_prompt(ifrs, rules)
    class_1 = next(line for line in hints.splitlines() if line.startswith("- class 1 "))
    assert "sofp.equity_before_profit" in class_1  # the model was told class 1 is capital


# --- the check ----------------------------------------------------------------------------------


def test_a_class_side_or_code_that_differs_is_a_mismatch() -> None:
    kw = {"code": "101", "chart_class": "1", "side": "credit"}
    assert mismatches(SENTENCE, **kw) == ["names class 4; the account is class 1"]
    assert mismatches("Compte de classe 4, solde créditeur", **kw) == [
        "names class 4; the account is class 1"
    ]
    assert mismatches("A debit balance on a capital account", **kw) == [
        "names a debit balance; the account's balance is credit"
    ]
    assert mismatches("Solde débiteur", **kw) == [
        "names a debit balance; the account's balance is credit"
    ]
    assert mismatches("Account 401 is a supplier", **kw) == [
        "names account 401; this account is 101"
    ]
    assert mismatches("Code 4011 looks like a customer", **kw) == [
        "names account 4011; this account is 101"
    ]
    assert mismatches("Le compte 101 est le capital, classe 1, solde créditeur", **kw) == []
    assert mismatches("Share capital is a class 1 credit balance", **kw) == []
    assert mismatches("Paid-in capital, as the name says", **kw) == []
    both = mismatches("Class 4 debit balance, account 401", **kw)
    assert len(both) == 3


def test_a_zero_balance_or_a_code_outside_the_chart_skips_that_part() -> None:
    assert mismatches("A debit balance", code="9", chart_class=None, side="zero") == []
    assert mismatches("Class 9 account", code="9", chart_class=None, side="zero") == []
    assert mismatches("Account 401", code="9", chart_class=None, side="zero") == [
        "names account 401; this account is 9"
    ]


def test_triage_sends_a_contradicting_explanation_to_review_even_at_full_confidence(
    rules: ChartRules,
) -> None:
    contradicting = decision("101", "sofp.issued_capital", SENTENCE, 1.0)
    triaged = triage(row("101", credit="50000"), contradicting, D("100000"), rules, POLICY)
    assert triaged.status is MappingStatus.NEEDS_REVIEW
    (flag,) = [f for f in triaged.flags if f.startswith(RULE_PREFIX + EXPLANATION_FLAG)]
    assert flag == f"{RULE_PREFIX}{EXPLANATION_FLAG} (names class 4; the account is class 1)"
    matching = decision(
        "101", "sofp.issued_capital", "Share capital, a class 1 credit balance", 1.0
    )
    clean = triage(row("101", credit="50000"), matching, D("100000"), rules, POLICY)
    assert not any(EXPLANATION_FLAG in f for f in clean.flags)
    human = MappingDecision.model_validate(
        {**contradicting.model_dump(), "source": "human", "status": "approved", "flags": ()}
    )
    assert triage(row("101", credit="50000"), human, D("100000"), rules, POLICY) == human


def test_the_sentence_seen_on_screen_is_hidden_and_the_account_pinned(
    sample_tb: TrialBalance, ifrs: Taxonomy, rules: ChartRules
) -> None:
    """Regression for the exact sentence: account 101 of the synthetic sample."""
    proposals = [decision("101", "sofp.issued_capital", SENTENCE, 0.95, name="Share capital")]
    session = ReviewSession(
        sample_tb, triage_all(sample_tb, proposals, rules), ifrs, "Zeina", "s", rules=rules
    )
    (queue_row,) = [r for r in build_queue(session, rules) if r.code == "101"]
    assert queue_row.explanation is None  # hidden
    assert queue_row.rationale == SENTENCE  # kept in the API for the audit trail
    assert "The AI's explanation did not match this account and was hidden" in queue_row.reasons
    assert queue_row.pinned
    assert queue_row.hard_flags == 1
    assert queue_row.status.value == "needs_review"
    assert queue_row.certainty == "Sure"
    assert queue_row.why_not_automatic is not None
    assert "explanation" in queue_row.why_not_automatic


def test_a_pinned_explanation_mismatch_is_refused_from_group_approval(
    sample_tb: TrialBalance, ifrs: Taxonomy, rules: ChartRules, tmp_path: object
) -> None:
    from pathlib import Path  # noqa: PLC0415

    from fastapi.testclient import TestClient  # noqa: PLC0415

    from auditor_ai.web.app import TOKEN_HEADER, create_app  # noqa: PLC0415

    proposals = [
        decision("101", "sofp.issued_capital", SENTENCE, 0.95, name="Share capital"),
        decision("120", "sofp.issued_capital", "Reserves brought forward", 0.95),
    ]
    session = ReviewSession(
        sample_tb, triage_all(sample_tb, proposals, rules), ifrs, "Zeina", "s", rules=rules
    )
    state = make_state(session, ifrs, Path(str(tmp_path)))
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    reply = client.post("/api/lines/sofp.issued_capital/approve", json={"codes": ["101", "120"]})
    assert reply.status_code == 400
    assert "101" in reply.json()["message"]
    alone = client.post("/api/lines/sofp.issued_capital/approve", json={"codes": ["120"]})
    assert alone.status_code == 200
