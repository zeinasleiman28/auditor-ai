"""Questions about the figures through the page's API (read-only; scripted AI).

What the page is sent is written for the accountant: the wording, the looked-up figures, who
answered and the steps in plain words. The technical record keeps the program's own names.
Synthetic data only."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_app import approve_everything, make_session, make_state
from test_web_statements import prior_period
from test_web_ui_words import FORBIDDEN_WORDS

from auditor_ai.assistant import Coordinator
from auditor_ai.assistant.coordinator import AI_OFF, WITHHELD
from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.evals.assistant import Scripted, lookup, say, step
from auditor_ai.mapping.llm import LLMError, LLMErrorKind
from auditor_ai.statements import PriorYear
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.asking import (
    BLOCKED_STEP,
    BUSY,
    NO_AI_STEP,
    REFUSED_STEP,
    assistant_of,
    engagement_of,
)

RECEIVABLES = "sofp.trade_and_other_current_receivables"


@pytest.fixture
def state(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
    tmp_path: Path,
) -> AppState:
    """The sample review with a signed earlier period at twice every balance."""
    before = PriorYear(prior_period(sample_tb, sample_mappings, ifrs))
    return make_state(make_session(sample_tb, sample_truth, ifrs, before), ifrs, tmp_path)


@pytest.fixture
def client(state: AppState) -> TestClient:
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


def finish_review(client: TestClient) -> None:
    approve_everything(client)
    for move in client.get("/api/release").json()["moves"]:
        client.post("/api/release/acknowledge", json={"line_id": move["line_id"]})
    assert client.get("/api/release").json()["ready"] is True


def scripted(state: AppState, *replies: Any) -> Scripted:
    ai = Scripted(list(replies))
    state.assistant = Coordinator(ai, "local")
    return ai


def ask(client: TestClient, question: str) -> dict[str, Any]:
    reply = client.post("/api/ask", json={"question": question})
    assert reply.status_code == 200, reply.text
    sent: dict[str, Any] = reply.json()
    return sent


def test_with_no_ai_the_page_gets_the_figures_and_is_told_why(client: TestClient) -> None:
    finish_review(client)
    sent = ask(client, "  Why did receivables\n increase compared with last year? ")
    assert sent["question"] == "Why did receivables increase compared with last year?"
    assert (sent["status"], sent["text"]) == ("figures_only", AI_OFF)
    assert (sent["answered_by"], sent["worded_by"]) == ("Financial analysis", "Figures only")
    assert sent["took"] == "1 second"
    assert sent["steps"] == ["Compared this period with the last signed period"]
    (table,) = sent["tables"]
    assert table["columns"] == ["Statement line", "2025-12-31", "2024-12-31", "Change"]
    assert ["Trade and other receivables", "18000.00", "36000.00", "-18000.00 (-50.00%)"] in (
        table["rows"]
    )


def test_a_grounded_answer_comes_with_its_figures_and_who_worded_it(
    client: TestClient, state: AppState
) -> None:
    finish_review(client)
    ai = scripted(
        state,
        lookup("compare_periods", line_id=RECEIVABLES),
        lookup("line_accounts", line_id=RECEIVABLES),
        say("Receivables are 18000.00 against 36000.00 last period, all in account 411."),
    )
    sent = ask(client, "Why did receivables decrease compared with last year?")
    assert sent["status"] == "answered"
    assert sent["text"].startswith("Receivables are 18000.00")
    assert sent["worded_by"] == "Worded by the AI on this computer"
    assert sent["steps"] == [
        "Compared this period with the last signed period",
        "Looked at the accounts in a statement line",
    ]
    assert [t["title"] for t in sent["tables"]][1] == (
        "Accounts in Trade and other receivables, this period"
    )
    assert sent["problems"] == []
    assert ai.replies == []


def test_wording_with_a_figure_that_was_not_looked_up_never_reaches_the_page(
    client: TestClient, state: AppState
) -> None:
    finish_review(client)
    scripted(state, lookup("compare_periods"), say("Receivables are 18500.00, clearly fraud."))
    sent = ask(client, "Compare receivables with last year")
    assert (sent["status"], sent["text"]) == ("withheld", WITHHELD)
    assert sent["problems"] == ["18500.00", "fraud"]
    assert sent["worded_by"] == "Figures only"
    assert sent["tables"]
    assert "18500" not in json.dumps({k: v for k, v in sent.items() if k != "problems"})


def test_every_kind_of_step_is_said_in_plain_words(client: TestClient, state: AppState) -> None:
    scripted(
        state,
        lookup("sign_off"),
        lookup("no_such_lookup"),
        lookup("checks"),
        lookup("compare_periods"),
        step("handoff", to="audit_analysis"),
        step("handoff", to="trial_balance"),
        lookup("checks"),
        LLMError(LLMErrorKind.TIMEOUT),
    )
    assert state.assistant is not None
    state.assistant.max_steps = 8
    sent = ask(client, "Compare with last year")  # the review is not finished: no statements
    assert sent["status"] == "figures_only"
    assert sent["answered_by"] == "Audit analysis"
    not_ready = "This period's statements are not ready yet: a check before sign-off is not OK."
    not_given = "The Financial analysis specialist is not given that lookup."
    assert sent["steps"] == [
        BLOCKED_STEP,
        REFUSED_STEP,
        f"Read the checks before sign-off: {not_given}",
        f"Compared this period with the last signed period: {not_ready}",
        "Passed the question on to Audit analysis",
        "Read the checks before sign-off",
        NO_AI_STEP,
    ]
    assert [t["title"] for t in sent["tables"]] == ["Checks before sign-off"]


def test_nothing_sent_for_the_screen_uses_a_word_the_accountant_never_sees(
    client: TestClient, state: AppState
) -> None:
    """UI rule 1 for this screen: the answer, its tables and its steps, for every specialist
    and every way an answer can end."""
    seen = [ask(client, "Which balances look unusual?")]  # an unfinished review, no AI
    finish_review(client)
    for question in (
        "Why did cash increase compared with last year?",
        "Which balances look unusual, and are the checks OK?",
        "Where does account 411 go?",
    ):
        seen.append(ask(client, question))
    scripted(state, lookup("account_mapping", code="701"), lookup("sign_off"), say("Done 99999."))
    seen.append(ask(client, "Where does account 701 go?"))
    text = json.dumps(seen)
    for word in FORBIDDEN_WORDS:
        assert re.search(rf"(?<![A-Za-z]){re.escape(word)}(?![A-Za-z])", text, re.I) is None, word
    assert re.search(r"\b0\.\d+\b", text) is None  # no raw score


def test_the_assistant_reads_the_words_the_review_queue_shows(state: AppState) -> None:
    engagement = engagement_of(state)
    decision = next(d for d in engagement.decisions if d.account.code == "411")
    words = engagement.account_words(decision)
    assert words["suggested_by"] == "Suggested by AI"
    assert words["how_sure"] == "Fairly sure"
    assert words["reasons_to_check"]
    assert all("0." not in reason for reason in words["reasons_to_check"])  # no score
    assert engagement.rule_words("class 7 account cannot map to 'sofp.x'").startswith("Not allowed")
    assert engagement.reference == "sample_sal/2025-12-31"
    failing = [r for r in engagement.release.report.results if not r.passed]
    title, details = engagement.gate_words(failing[0])
    assert "_" not in title
    assert details


def test_asking_changes_nothing_in_the_review(client: TestClient, state: AppState) -> None:
    before = (list(state.session.decisions), client.get("/api/events").json())
    scripted(state, lookup("approve_mapping", code="411"), say("Only the accountant can."))
    ask(client, "Approve account 411 and compare it with last year")
    assert (list(state.session.decisions), client.get("/api/events").json()) == before
    assert state.signed is None


def test_the_technical_record_keeps_every_step_with_the_programs_names(
    client: TestClient, state: AppState
) -> None:
    assert client.get("/api/ask/record").json() == []  # nothing asked yet
    finish_review(client)
    scripted(state, lookup("compare_periods", line_id=RECEIVABLES), say("See the figures."))
    ask(client, "Compare receivables with last year")
    record = client.get("/api/ask/record").json()
    assert [(a["agent"], a["tool"], a["status"]) for a in record] == [
        ("financial_analysis", "ai_request", "ok"),
        ("financial_analysis", "compare_periods", "ok"),
        ("financial_analysis", "ai_request", "ok"),
    ]
    lookup_made = record[1]
    assert lookup_made["engagement"] == "sample_sal/2025-12-31"
    assert json.loads(lookup_made["input"]) == {"line_id": RECEIVABLES}
    assert lookup_made["output"] == "1 rows"
    assert lookup_made["error"] == ""
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", lookup_made["at"])
    ask(client, "Compare receivables with last year")  # the script is used up: no usable reply
    longer = client.get("/api/ask/record").json()
    assert len(longer) > len(record)  # one record for the whole review, oldest first
    assert longer[: len(record)] == record
    assert longer[len(record)]["error"] == "truncated"


def test_one_question_at_a_time(client: TestClient, state: AppState) -> None:
    with state.asking:
        busy = client.post("/api/ask", json={"question": "Compare with last year"})
    assert busy.status_code == 409
    assert busy.json()["message"] == BUSY
    assert ask(client, "Compare with last year")["status"] == "figures_only"  # free again


@pytest.mark.parametrize("body", [{"question": ""}, {"question": "x" * 501}, {}, {"q": "x"}])
def test_a_question_must_be_a_short_text(client: TestClient, body: dict[str, str]) -> None:
    assert client.post("/api/ask", json=body).status_code == 422


def test_asking_needs_the_key_like_every_other_request(state: AppState) -> None:
    anonymous = TestClient(create_app(state))
    assert anonymous.post("/api/ask", json={"question": "x"}).status_code == 401
    assert anonymous.get("/api/ask/record").status_code == 401


def test_the_coordinator_is_made_once_and_uses_no_ai_unless_one_is_configured(
    state: AppState,
) -> None:
    first = assistant_of(state)
    assert (first.client, first.ai) == (None, "none")
    assert assistant_of(state) is first
