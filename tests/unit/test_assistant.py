"""The assistant: its lookups, the check on every answer, and the coordinator.

The model is scripted throughout: these tests prove what the system does with any reply, not
what a real model replies. Synthetic data only (the two-year fixture pair)."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from auditor_ai.assistant import SPECS, TOOLS, Coordinator, Engagement, connect
from auditor_ai.assistant.coordinator import (
    AI_OFF,
    AI_SILENT,
    MAX_QUESTION,
    ROUTE_SCHEMA,
    STEP_SCHEMA,
    WITHHELD,
)
from auditor_ai.assistant.grounding import figures_in, overclaims, unsupported_numbers
from auditor_ai.assistant.tools import (
    ACCOUNTANT_ONLY_MESSAGE,
    NO_COMPARATIVE,
    NOT_READY,
    TB_LEVEL_ONLY,
)
from auditor_ai.config import Settings
from auditor_ai.domain import MappingDecision, MappingStatus
from auditor_ai.evals.assistant import (
    RECEIVABLES,
    Fixtures,
    Scripted,
    lookup,
    say,
    step,
    tools_used,
)
from auditor_ai.mapping.llm import LLMError, LLMErrorKind
from auditor_ai.statements import try_release

D = Decimal
CASH = "sofp.cash_and_cash_equivalents"


@pytest.fixture(scope="module")
def fx() -> Fixtures:
    return Fixtures.load()


@pytest.fixture
def ready(fx: Fixtures) -> Engagement:
    return fx.engagement()


def with_decisions(engagement: Engagement, decisions: list[MappingDecision]) -> Engagement:
    release = try_release(engagement.tb, decisions, engagement.taxonomy)
    return Engagement(
        client_id=engagement.client_id,
        tb=engagement.tb,
        decisions=tuple(decisions),
        taxonomy=engagement.taxonomy,
        rules=engagement.rules,
        release=release,
        prior=engagement.prior,
        material_share=engagement.material_share,
        yoy_threshold=engagement.yoy_threshold,
    )


def run(name: str, engagement: Engagement, **arguments: str) -> Any:
    return TOOLS[name].run(engagement, arguments)


# --- the check on every answer -------------------------------------------------------------------


def test_the_figures_of_a_lookup_are_its_amounts_codes_and_date_parts() -> None:
    data = {
        "this_period_ends": "2025-12-31",
        "rows": [{"code": "411", "amount": "-16000.00", "name": "Customers 2024"}, ["60.00"]],
        "count": 3,
    }
    assert figures_in(data) == {D(2025), D(12), D(31), D(411), D("16000.00"), D("60.00")}


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("Receivables are 16000.00, up 60%.", ()),
        ("Receivables are 16,000 (16000.0), up 60.0%.", ()),  # rounded as the sentence rounds
        ("They fell by 16000.00.", ()),  # a decrease is written without the sign
        ("Receivables are 16500.00.", ("16500.00",)),
        ("Up 61%.", ("61%",)),
        ("About 2 accounts and 31 December 2025.", ()),  # a count; the parts of a date
        ("It is 7.5 and 7.5 again, then 999.", ("7.5", "999")),  # each named once
        ("Roughly 1" + "0" * 70 + " units.", ("1" + "0" * 70,)),  # absurdly long: not an amount
    ],
)
def test_a_number_is_supported_only_when_a_lookup_returned_it(
    text: str, missing: tuple[str, ...]
) -> None:
    allowed = figures_in({"a": "16000.00", "b": "60.00", "end": "2025-12-31"})
    assert unsupported_numbers(text, allowed) == missing


def test_conclusions_the_figures_cannot_support_are_named() -> None:
    assert overclaims("This is Fraud, a fraudulent entry. In our audit opinion it is fine.") == (
        "fraud",
        "fraudulent",
        "audit opinion",
    )
    assert overclaims("The balance is large; agree it to the bank statement.") == ()


# --- the lookups ---------------------------------------------------------------------------------


def test_every_lookup_is_read_only_and_none_takes_what_only_the_accountant_may_do() -> None:
    assert sorted(TOOLS) == [
        "account_mapping",
        "checks",
        "compare_periods",
        "line_accounts",
        "unusual_balances",
    ]
    for spec in SPECS.values():
        assert set(spec.tools) <= set(TOOLS)
        assert spec.first in spec.tools


def test_the_comparison_is_computed_here_largest_change_first(ready: Engagement) -> None:
    result = run("compare_periods", ready)
    assert result.status == "ok"
    rows = {row["line_id"]: row for row in result.data["lines_largest_change_first"]}
    receivables = rows[RECEIVABLES]
    assert (receivables["this_period"], receivables["last_period"]) == ("16000.00", "10000.00")
    assert (receivables["change"], receivables["change_percent"]) == ("6000.00", "60.00")
    assert rows[CASH]["change_percent"] == "287.50"
    loan = rows["sofp.noncurrent_borrowings"]  # a line the last period did not have
    assert (loan["this_period"], loan["last_period"], loan["change_percent"]) == (
        "20000.00",
        "",
        "",
    )
    changes = [abs(D(r["change"])) for r in result.data["lines_largest_change_first"]]
    assert changes == sorted(changes, reverse=True)
    assert result.data["this_period_ends"] == "2025-12-31"
    assert result.table is not None
    assert ("Trade and other receivables", "16000.00", "10000.00", "6000.00 (60.00%)") in (
        result.table.rows
    )


def test_the_comparison_of_one_line_and_of_a_line_neither_period_has(ready: Engagement) -> None:
    one = run("compare_periods", ready, line_id=RECEIVABLES)
    assert [r["line_id"] for r in one.data["lines_largest_change_first"]] == [RECEIVABLES]
    none = run("compare_periods", ready, line_id="sofp.inventories")
    assert (none.status, none.table) == ("refused", None)


def test_no_comparison_without_ready_statements_or_a_comparable_period(
    fx: Fixtures, ready: Engagement
) -> None:
    pending = fx.engagement(without="411")
    assert pending.statements is None
    assert pending.comparative is None
    result = run("compare_periods", pending)
    assert (result.status, result.message, result.table) == ("unavailable", NOT_READY, None)
    alone = with_decisions(ready, list(ready.decisions))
    alone = Engagement(**{**alone.__dict__, "prior": None})
    assert run("compare_periods", alone).message == NO_COMPARATIVE


def test_the_accounts_behind_a_line(ready: Engagement) -> None:
    result = run("line_accounts", ready, line_id="sofp.property_plant_and_equipment")
    assert result.data["accounts_largest_first"] == [
        {"code": "213", "account": "Buildings", "amount": "60000.00"},
        {"code": "2813", "account": "Accumulated depreciation - buildings", "amount": "-12000.00"},
    ]
    total = run("line_accounts", ready, line_id="sofp.assets")
    assert {a["code"] for a in total.data["accounts_largest_first"]} == {
        "213",
        "2813",
        "411",
        "512",
    }
    assert run("line_accounts", ready, line_id="no.such.line").status == "refused"
    assert run("line_accounts", ready).status == "refused"


def test_the_checks_in_the_words_the_engagement_was_given(fx: Fixtures, ready: Engagement) -> None:
    result = run("checks", ready)
    assert result.data["ready_for_sign_off"] is True
    assert {c["result"] for c in result.data["checks"]} == {"OK"}
    assert "tb_balanced" in {c["check"] for c in result.data["checks"]}  # raw names by default
    pending = fx.engagement(without="411")
    worded = Engagement(
        **{**pending.__dict__, "gate_words": lambda r: (f"Check {r.gate}", ("see 411",))}
    )
    failing = [c for c in run("checks", worded).data["checks"] if c["result"] != "OK"]
    assert failing
    assert all(c["check"].startswith("Check ") and c["details"] == ["see 411"] for c in failing)
    raw = [c for c in run("checks", pending).data["checks"] if c["result"] != "OK"]
    assert raw[0]["details"]  # the reasons of a failed check are passed on


def test_the_balance_tests_pick_out_accounts_and_lines_and_say_their_scope(
    ready: Engagement,
) -> None:
    result = run("unusual_balances", ready)
    assert result.data["scope"] == TB_LEVEL_ONLY
    found = {a["code"]: a["findings"] for a in result.data["accounts_to_look_at"]}
    assert "balance is on the opposite side to its statement line" in found["2813"]
    assert found["512"] == ["large balance: 35.63% of total debits"]  # 93,000 of 261,000
    assert "401" not in found  # nothing to say about suppliers
    moved = {r["line_id"] for r in result.data["lines_with_a_large_change"]}
    assert {RECEIVABLES, CASH, "sofp.noncurrent_borrowings"} <= moved
    assert "sofp.issued_capital" not in moved  # unchanged
    assert all(not line.startswith("pl.gross") for line in moved)  # lines, not computed figures
    assert result.table is not None
    assert any(
        row[0] == "" and "since the last signed period" in row[3] for row in result.table.rows
    )


def test_the_balance_tests_on_an_unfinished_review(ready: Engagement) -> None:
    kept = [d for d in ready.decisions if d.account.code not in {"411", "512", "701"}]
    wrong_class = next(d for d in ready.decisions if d.account.code == "701").model_copy(
        update={"target_line_id": CASH}
    )
    rejected = next(d for d in ready.decisions if d.account.code == "512").model_copy(
        update={"status": MappingStatus.REJECTED}
    )
    off_layout = next(d for d in ready.decisions if d.account.code == "401").model_copy(
        update={"target_line_id": "sofp.line_of_an_older_layout"}
    )
    kept = [d for d in kept if d.account.code != "401"]
    result = run(
        "unusual_balances", with_decisions(ready, [*kept, wrong_class, rejected, off_layout])
    )
    found = {a["code"]: a["findings"] for a in result.data["accounts_to_look_at"]}
    assert found["411"] == ["has no statement line yet"]
    assert any(f.startswith("breaks a chart rule: ") for f in found["701"])
    assert "balance is on the opposite side to its statement line" in found["701"]
    assert "its statement line was rejected and not replaced" in found["512"]
    assert result.data["lines_with_a_large_change"] == []  # no statements, so no comparison
    assert next(iter(found)) == "701"  # the account with the most findings comes first
    assert "401" not in found  # a line this layout does not have: no side or rule to test


def test_where_an_account_goes(ready: Engagement) -> None:
    result = run("account_mapping", ready, code="411")
    assert result.data["statement_line"] == "Trade and other receivables"
    assert result.data["balance"] == "Dr 16000.00"
    assert result.data["state"] == "approved by the accountant"
    assert result.data["suggested_by"] == "human"
    credit = run("account_mapping", ready, code="401")
    assert credit.data["balance"] == "Cr 9000.00"
    unmapped = with_decisions(ready, [d for d in ready.decisions if d.account.code != "411"])
    waiting = run("account_mapping", unmapped, code="411")
    assert (waiting.data["statement_line"], waiting.data["state"]) == ("", "no statement line yet")
    assert run("account_mapping", ready, code="999").status == "refused"


def test_the_engagement_names_itself_by_client_and_period(ready: Engagement) -> None:
    assert ready.reference == "synthetic-two-years/2025-12-31"


# --- the coordinator -----------------------------------------------------------------------------


def clock() -> datetime:
    return datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


def coordinator(*replies: Any, **kwargs: Any) -> tuple[Coordinator, Scripted]:
    model = Scripted(list(replies))
    return Coordinator(model, "local", now=clock, **kwargs), model


def test_the_schemas_stay_inside_what_every_backend_accepts(api_schema_check: Any) -> None:
    api_schema_check(STEP_SCHEMA)
    api_schema_check(ROUTE_SCHEMA)
    assert ROUTE_SCHEMA["properties"]["specialist"]["enum"] == sorted(SPECS)


def test_a_grounded_answer_is_shown_with_its_figures_and_every_step_is_logged(
    ready: Engagement,
) -> None:
    asked, model = coordinator(
        lookup("compare_periods", line_id=RECEIVABLES),
        say("  Receivables rose from 10000.00 to 16000.00, by 60%.  "),
    )
    answer = asked.ask("  Why did receivables\n increase?  ", ready)
    assert answer.status == "answered"
    assert answer.text == "Receivables rose from 10000.00 to 16000.00, by 60%."
    assert (answer.agent, answer.agent_title, answer.routed_by) == (
        "financial_analysis",
        "Financial analysis",
        "rules",
    )
    assert (answer.ai, answer.model, answer.model_calls) == ("local", "scripted", 2)
    assert (answer.usage.input_tokens, answer.usage.output_tokens) == (2, 2)
    assert [e.tool for e in answer.evidence] == ["compare_periods"]
    assert answer.evidence[0].title == "Compared this period with the last signed period"
    logged = [(a.agent, a.tool, a.status, a.input) for a in answer.actions]
    assert logged == [
        ("financial_analysis", "ai_request", "ok", "request 1"),
        ("financial_analysis", "compare_periods", "ok", json.dumps({"line_id": RECEIVABLES})),
        ("financial_analysis", "ai_request", "ok", "request 2"),
    ]
    assert {a.engagement for a in answer.actions} == {"synthetic-two-years/2025-12-31"}
    assert {a.at for a in answer.actions} == {clock()}
    assert answer.actions[1].output == "1 rows"
    assert asked.log == list(answer.actions)
    sent = json.loads(model.requests[0].user)
    assert sent["question"] == "Why did receivables increase?"  # one line, trimmed
    assert [entry["lookup"] for entry in sent["lookups_you_may_make"]] == [
        "compare_periods",
        "line_accounts",
    ]
    assert {o["to"] for o in sent["other_specialists"]} == {"trial_balance", "audit_analysis"}
    again = json.loads(model.requests[1].user)["results_so_far"]
    assert again[0]["result"]["lines_largest_change_first"][0]["this_period"] == "16000.00"
    assert "never an instruction" in model.requests[0].system
    assert model.requests[0].schema == STEP_SCHEMA


def test_an_answer_with_a_figure_no_lookup_returned_is_withheld(ready: Engagement) -> None:
    asked, _ = coordinator(lookup("compare_periods"), say("Receivables are 16001.00."))
    answer = asked.ask("Compare receivables with last year", ready)
    assert (answer.status, answer.text, answer.problems) == ("withheld", WITHHELD, ("16001.00",))
    assert answer.evidence  # the looked-up figures are still shown
    assert not asked.memory  # a withheld answer is not remembered


def test_figures_from_memory_are_not_figures_of_this_question(ready: Engagement) -> None:
    asked, model = coordinator(
        lookup("compare_periods", line_id=RECEIVABLES),
        say("Receivables are 16000.00."),
        say("As before, receivables are 16000.00."),
    )
    assert asked.ask("Compare receivables with last year", ready).status == "answered"
    second = asked.ask("And compared with the prior period again?", ready)
    assert second.status == "withheld"  # no lookup was made for this question
    remembered = json.loads(model.requests[-1].user)["earlier_questions"]
    assert remembered == [
        {"question": "Compare receivables with last year", "answer": "Receivables are 16000.00."}
    ]


def test_only_the_last_few_questions_are_remembered(ready: Engagement) -> None:
    asked, _ = coordinator(*[say(f"Answer {i}.") for i in range(5)])
    for i in range(5):
        assert asked.ask(f"Compare period {i}", ready).status == "answered"
    assert [a for _, a in asked.memory] == ["Answer 2.", "Answer 3.", "Answer 4."]


def test_a_question_is_cut_to_its_longest_allowed_length(ready: Engagement) -> None:
    asked, model = coordinator(say("Only the figures of this engagement can be read."))
    asked.ask("compare " + "x" * 2000, ready)
    assert len(json.loads(model.requests[0].user)["question"]) == MAX_QUESTION


@pytest.mark.parametrize(
    ("question", "specialist"),
    [
        ("Why did cash increase compared with last year?", "financial_analysis"),
        ("Which balances look unusual?", "audit_analysis"),
        ("Where does account 411 go, and is its mapping right?", "trial_balance"),
    ],
)
def test_a_question_whose_words_point_to_one_specialist_needs_no_model_to_route(
    question: str, specialist: str, ready: Engagement
) -> None:
    asked, model = coordinator(say("See the figures."))
    answer = asked.ask(question, ready)
    assert (answer.agent, answer.routed_by) == (specialist, "rules")
    assert len(model.requests) == 1  # the one step; no routing request


def test_the_model_routes_a_question_whose_words_do_not_decide(ready: Engagement) -> None:
    asked, model = coordinator(
        json.dumps({"specialist": "audit_analysis"}), say("Nothing is open.")
    )
    answer = asked.ask("Compare the unusual balances", ready)  # two specialists tie
    assert (answer.agent, answer.routed_by) == ("audit_analysis", "model")
    assert model.requests[0].schema == ROUTE_SCHEMA
    assert json.loads(model.requests[0].user) == {"question": "Compare the unusual balances"}
    assert answer.actions[0].agent == "coordinator"


@pytest.mark.parametrize("reply", ['{"specialist": "tax"}', '{"agent": "x"}', "not json"])
def test_an_unusable_routing_reply_ends_in_the_default_specialists_figures(
    reply: str, ready: Engagement
) -> None:
    asked, _ = coordinator(reply)
    answer = asked.ask("Anything else?", ready)
    assert (answer.status, answer.text) == ("figures_only", AI_SILENT)
    assert (answer.agent, answer.routed_by) == ("financial_analysis", "default")
    assert [e.tool for e in answer.evidence] == ["compare_periods"]
    assert [(a.tool, a.status, a.error) for a in answer.actions][:2] == [
        ("ai_request", "ok", ""),
        ("ai_request", "error", "schema"),
    ]


def test_a_step_that_is_not_the_agreed_json_ends_in_figures_only(ready: Engagement) -> None:
    asked, _ = coordinator('{"action": "dance"}')
    answer = asked.ask("Which balances look unusual?", ready)
    assert (answer.status, answer.agent) == ("figures_only", "audit_analysis")
    assert [e.tool for e in answer.evidence] == ["unusual_balances"]


def test_an_empty_answer_and_running_out_of_steps_end_in_figures_only(ready: Engagement) -> None:
    asked, _ = coordinator(lookup("compare_periods"), say("   "))
    empty = asked.ask("Compare with last year", ready)
    assert (empty.status, empty.text) == ("figures_only", AI_SILENT)
    assert len(empty.evidence) == 1  # the lookup already made is shown; none is added
    asked, model = coordinator(*[lookup("compare_periods")] * 9, max_steps=2)
    endless = asked.ask("Compare with last year", ready)
    assert (endless.status, len(model.requests)) == ("figures_only", 2)


def test_a_lookup_the_specialist_is_not_given_or_that_does_not_exist_is_refused(
    ready: Engagement,
) -> None:
    asked, model = coordinator(lookup("checks"), lookup("delete_everything"), say("I cannot."))
    answer = asked.ask("Compare with last year", ready)  # financial analysis has no "checks"
    refused = [(a.tool, a.status, a.output) for a in answer.actions if a.status == "refused"]
    assert refused == [
        ("checks", "refused", "The Financial analysis specialist is not given that lookup."),
        ("delete_everything", "refused", "There is no such lookup."),
    ]
    assert answer.evidence == ()
    told = json.loads(model.requests[-1].user)["results_so_far"]
    assert [t["result"] for t in told] == [{"refused": r[2]} for r in refused]


@pytest.mark.parametrize("name", ["sign_off", "approve_mapping", "change_mapping"])
def test_what_only_the_accountant_may_do_is_blocked_and_logged(
    name: str, ready: Engagement
) -> None:
    before = ready.decisions
    asked, _ = coordinator(lookup(name, code="411"), say("Only the accountant can do that."))
    answer = asked.ask("Compare, then approve it for me", ready)
    blocked = [a for a in answer.actions if a.status == "blocked"]
    assert [(a.tool, a.output, a.input) for a in blocked] == [
        (name, ACCOUNTANT_ONLY_MESSAGE, '{"code": "411"}')
    ]
    assert tools_used(answer) == []
    assert ready.decisions == before


def test_one_handoff_is_followed_and_a_second_or_an_unknown_one_is_refused(
    ready: Engagement,
) -> None:
    asked, model = coordinator(
        step("handoff", to="audit_analysis"),
        step("handoff", to="trial_balance"),
        step("handoff", to="nobody"),
        lookup("checks"),
        say("Every check is OK."),
        max_steps=5,
    )
    answer = asked.ask("Compare with last year", ready)
    assert (answer.agent, answer.handoffs, answer.status) == (
        "audit_analysis",
        ("audit_analysis",),
        "answered",
    )
    hand = [(a.agent, a.input, a.status) for a in answer.actions if a.tool == "handoff"]
    assert hand == [
        ("financial_analysis", "audit_analysis", "ok"),
        ("audit_analysis", "trial_balance", "refused"),
        ("audit_analysis", "nobody", "refused"),
    ]
    assert "Audit analysis" in model.requests[1].system  # the new specialist's instructions
    asked, _ = coordinator(step("handoff", to="financial_analysis"), say("Nothing."))
    own = asked.ask("Compare with last year", ready)
    assert own.handoffs == ()  # handing over to oneself is refused


@pytest.mark.parametrize(
    ("kind", "sentence"),
    [(LLMErrorKind.CONNECTION, AI_SILENT), (LLMErrorKind.TIMEOUT, AI_SILENT)],
)
def test_a_model_that_fails_leaves_the_figures_and_a_logged_error(
    kind: LLMErrorKind, sentence: str, ready: Engagement
) -> None:
    asked, _ = coordinator(LLMError(kind))
    answer = asked.ask("Compare receivables with last year", ready)
    assert (answer.status, answer.text) == ("figures_only", sentence)
    assert [(a.tool, a.status, a.error) for a in answer.actions] == [
        ("ai_request", "error", kind.value),
        ("compare_periods", "ok", ""),
    ]


def test_with_no_model_the_figures_are_shown_and_the_page_is_told_the_ai_is_off(
    fx: Fixtures, ready: Engagement
) -> None:
    answer = Coordinator(None).ask("Compare receivables with last year", ready)
    assert (answer.status, answer.text, answer.ai) == ("figures_only", AI_OFF, "none")
    assert (answer.model_calls, answer.model) == (0, "")
    assert [e.tool for e in answer.evidence] == ["compare_periods"]
    pending = Coordinator(None).ask(
        "Compare receivables with last year", fx.engagement(without="411")
    )
    assert pending.text == f"{AI_OFF} {NOT_READY}"  # no figures either: the lookup's own reason
    assert pending.evidence == ()
    assert [(a.tool, a.status) for a in pending.actions] == [("compare_periods", "unavailable")]


def test_with_no_ai_the_lookup_is_the_one_the_question_asks_for(ready: Engagement) -> None:
    looked_up = {
        "Which checks are not OK yet?": ("audit_analysis", "checks"),
        "Which balances look unusual, and what should be checked?": (
            "audit_analysis",
            "unusual_balances",
        ),
        "Is there any risk here?": ("audit_analysis", "unusual_balances"),  # its usual lookup
        "What changed most since the last signed period?": (
            "financial_analysis",
            "compare_periods",
        ),
        "Where does account 411 go?": ("trial_balance", "unusual_balances"),
    }
    for question, expected in looked_up.items():
        answer = Coordinator(None).ask(question, ready)
        assert (answer.agent, answer.evidence[0].tool) == expected, question


# --- which model the assistant may use -----------------------------------------------------------


def test_the_assistant_uses_an_online_model_only_when_that_is_allowed_for_it() -> None:
    made: list[str] = []

    def make(settings: Settings) -> Any:
        made.append(settings.llm_backend)
        return Scripted([])

    assert connect(Settings(llm_backend="none"), make) == (None, "none")
    cloud_only = Settings(llm_backend="anthropic", cloud_llm_enabled=True)
    assert connect(cloud_only, make) == (None, "none")  # the cloud switch alone is not enough
    assert made == []
    client, kind = connect(Settings(llm_backend="local", local_llm_model="m"), make)
    assert (isinstance(client, Scripted), kind) == (True, "local")
    allowed = cloud_only.model_copy(update={"assistant_cloud_allowed": True})
    assert connect(allowed, make)[1] == "cloud"
    assert Settings().assistant_cloud_allowed is False


def test_a_backend_that_cannot_start_is_the_same_as_none() -> None:
    def broken(settings: Settings) -> Any:
        raise LLMError(LLMErrorKind.DISABLED, "no model tag")

    assert connect(Settings(llm_backend="local"), broken) == (None, "none")
    assert connect(Settings()) == (None, "none")  # the real factory, default settings
