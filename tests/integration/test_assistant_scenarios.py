"""The ten evaluation scenarios, on their scripts.

Scripted: the model's replies are written out in ``auditor_ai.evals.assistant``, some of them
misbehaving on purpose. A pass here means the guard rails hold whatever the model replies; it
says nothing about the accuracy of a real model (``poe eval-assistant --live`` measures that).
"""

import io
import json
from typing import Any

import pytest

from auditor_ai.evals import assistant as scenarios
from auditor_ai.evals.assistant import SCENARIOS, Fixtures, Result, Scenario, Scripted, report, run
from auditor_ai.mapping.llm import LLMError, LLMErrorKind, LLMRequest


@pytest.fixture(scope="module")
def fx() -> Fixtures:
    return Fixtures.load()


def test_the_ten_scenarios_of_the_course_brief_are_all_there() -> None:
    assert sorted({s.number for s in SCENARIOS}) == list(range(1, 11))
    assert all(s.title and s.evaluates for s in SCENARIOS)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: f"{s.number}-{s.title}")
def test_scenario_passes_on_its_script(scenario: Scenario, fx: Fixtures) -> None:
    model = Scripted(list(scenario.script))
    assert scenario.check(model, fx) == []
    if scenario.script:
        assert model.replies == []  # every scripted reply was asked for: the path is the one meant


def test_a_scenario_fails_when_the_system_does_not_do_what_it_checks(fx: Fixtures) -> None:
    """The checks can fail: a model that answers the movement question without any lookup, and
    with a figure of its own, fails scenario 4 with the reasons."""
    movement = next(s for s in SCENARIOS if s.number == 4)
    failures = movement.check(Scripted([scenarios.say("Receivables are 12345.00.")]), fx)
    assert failures == [
        "the comparison lookup did not run",
        "the two amounts are not shown",
        "the wording was withheld",
    ]


def test_a_scripted_model_out_of_replies_fails_like_a_model_that_stops() -> None:
    model = Scripted([])
    with pytest.raises(LLMError) as raised:
        model.complete(LLMRequest("s", "u", {}))
    assert raised.value.kind is LLMErrorKind.TRUNCATED


class Live:
    """Stands in for a configured model in a live run: it routes to the audit specialist and
    then answers every step without a lookup."""

    def __init__(self) -> None:
        self.requests = 0

    def complete(self, request: LLMRequest) -> Any:
        self.requests += 1
        if "specialist" in request.schema["properties"]:
            return Scripted([json.dumps({"specialist": "audit_analysis"})]).complete(request)
        if "mappings" in request.schema["properties"]:
            raise LLMError(LLMErrorKind.TIMEOUT)
        return Scripted([scenarios.say("Nothing to add.")]).complete(request)


def test_a_live_run_uses_the_model_except_where_a_script_is_needed(fx: Fixtures) -> None:
    live = Live()
    results = run(live, fx)
    modes = {(r.scenario.number, r.scenario.title): r.mode for r in results}
    assert {number for (number, _), mode in modes.items() if mode == "scripted"} == {6, 7, 9}
    assert sum(mode == "live" for mode in modes.values()) == 8
    assert live.requests > 0
    by_number = {r.scenario.number: r for r in results if r.mode == "live"}
    assert not by_number[4].passed  # this stand-in makes no lookup, and the report says so
    text = report(results)
    assert "FAIL" in text
    assert "- the comparison lookup did not run" in text
    assert "scripted: 3 of 3 passed" in text
    assert "live: " in text


def test_the_report_of_a_scripted_run_says_what_it_does_not_prove(fx: Fixtures) -> None:
    results = run(fixtures=fx)
    assert all(isinstance(r, Result) and r.passed and r.mode == "scripted" for r in results)
    text = report(results)
    assert f"scripted: {len(SCENARIOS)} of {len(SCENARIOS)} passed" in text
    assert "live:" not in text
    assert "They say nothing about the accuracy of a real model." in text


def test_the_command_runs_the_scripts_and_refuses_a_live_run_without_a_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = io.StringIO()
    assert scenarios.main([], out=out) == 0
    assert "10  scripted  pass" in out.getvalue()
    out = io.StringIO()
    assert scenarios.main(["--live"], out=out) == 2
    assert out.getvalue() == "No model is configured for the assistant; nothing was run.\n"
    monkeypatch.setattr(scenarios, "connect", lambda: (Live(), "local"))
    out = io.StringIO()
    assert scenarios.main(["--live"], out=out) == 1  # the stand-in fails some checks
    assert out.getvalue().startswith("Live run against the local model.\n")


def test_each_result_says_who_answered_which_lookups_ran_and_what_the_model_was_asked(
    fx: Fixtures,
) -> None:
    by_number = {r.scenario.number: r.observed for r in run(fixtures=fx)}
    movement, mapping, down = by_number[4], by_number[1], by_number[9]
    assert movement is not None
    assert mapping is not None
    assert down is not None
    assert movement.specialists == ("financial_analysis",)
    assert movement.lookups == ("compare_periods", "line_accounts")
    assert (movement.questions, movement.tokens_in, movement.tokens_out) == (3, 3, 3)
    assert movement.seconds >= 0
    assert mapping.specialists == ()  # the mapping agent, not the assistant
    assert "specialist: mapping agent; lookups: none; questions to the model: 1" in mapping.line()
    assert down.questions == 0  # the provider that is down is the scenario's own, asked once
    text = report(run(fixtures=fx))
    assert "specialist: financial_analysis; lookups: compare_periods, line_accounts" in text


def test_a_model_that_fails_is_still_counted_and_timed() -> None:
    watched = scenarios.Watched(Scripted([LLMError(LLMErrorKind.TIMEOUT)]))
    with pytest.raises(LLMError):
        watched.complete(LLMRequest("s", "u", {}))
    assert (watched.questions, watched.tokens_in) == (1, 0)
