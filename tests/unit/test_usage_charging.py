"""Every request that leaves the process is charged: real usage when the client reports it,
the worst case (max output tokens plus a generous input estimate) when it does not.

Usage is recorded before any parsing or validation, so a bad answer can never skip the
charge. The charge is in tokens; the eval turns tokens into money with its price table.
"""

import io
import json
import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from auditor_ai.config import Settings
from auditor_ai.domain import TrialBalance, TrialBalanceRow
from auditor_ai.evals import runner as runner_module
from auditor_ai.evals.clients import cost_usd
from auditor_ai.evals.runner import EXIT_USAGE, run_evals, same_client
from auditor_ai.mapping import (
    AgentProposer,
    ChartRules,
    LLMError,
    LLMErrorKind,
    LLMReply,
    LLMRequest,
    LLMUsage,
    estimate_input_tokens,
)
from auditor_ai.taxonomy import load_framework

IFRS = load_framework("ifrs_full")
RULES = ChartRules.load(IFRS)
MAX_OUTPUT = 8000
REPORTED = LLMUsage(input_tokens=100, output_tokens=20, cache_read_tokens=80)


@dataclass
class Client:
    """Raises ``error`` once if given, else answers ``text`` with ``REPORTED`` usage."""

    text: str = '{"mappings": []}'
    error: LLMError | None = None
    requests: list[LLMRequest] = field(default_factory=list)

    def complete(self, request: LLMRequest) -> LLMReply:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return LLMReply(self.text, "fake", REPORTED)


def one_account() -> TrialBalance:
    rows = (
        TrialBalanceRow(
            account_code="512",
            account_name="Bank",
            debit=Decimal("5"),
            credit=Decimal("0"),
            currency="USD",
        ),
        TrialBalanceRow(
            account_code="701",
            account_name="Sales",
            debit=Decimal("0"),
            credit=Decimal("5"),
            currency="USD",
        ),
    )
    return TrialBalance(
        entity="Demo SAL", period_start=date(2025, 1, 1), period_end=date(2025, 12, 31), rows=rows
    )


def proposer(client: Any) -> AgentProposer:
    return AgentProposer(client, IFRS, RULES, batch_size=40, max_output_tokens=MAX_OUTPUT)


# --- Requirement 1: no usage back means the worst case is charged ---------------------------


@pytest.mark.parametrize(
    "kind",
    [
        LLMErrorKind.TIMEOUT,
        LLMErrorKind.CONNECTION,
        LLMErrorKind.RATE_LIMIT,
        LLMErrorKind.SERVER_ERROR,
        LLMErrorKind.CLIENT_ERROR,
        LLMErrorKind.REFUSAL,
        LLMErrorKind.TRUNCATED,
        LLMErrorKind.INVALID_JSON,
    ],
)
def test_a_failure_without_usage_is_charged_the_worst_case(kind: LLMErrorKind) -> None:
    client = Client(error=LLMError(kind))
    result = proposer(client).propose_accounts(one_account(), ["512"])
    (request,) = client.requests
    assert result.failures[0].kind == kind
    assert result.usage == LLMUsage(
        input_tokens=estimate_input_tokens(request), output_tokens=MAX_OUTPUT, estimated_requests=1
    )


def test_a_failure_that_reports_usage_is_charged_its_real_usage() -> None:
    real = LLMUsage(input_tokens=1500, output_tokens=8000)
    client = Client(error=LLMError(LLMErrorKind.TRUNCATED, "hit the limit", usage=real))
    result = proposer(client).propose_accounts(one_account(), ["512"])
    assert result.failures[0].kind == LLMErrorKind.TRUNCATED
    assert result.usage == real
    assert result.usage.estimated_requests == 0


def test_the_input_estimate_counts_everything_sent_and_rounds_up() -> None:
    request = LLMRequest(system="نظام" * 10, user='{"accounts": []}', schema={"type": "object"})
    sent = request.system + request.user + json.dumps(request.schema, sort_keys=True)
    assert estimate_input_tokens(request) == math.ceil(len(sent.encode("utf-8")) / 3)
    assert (
        estimate_input_tokens(request) > len(sent) / 4
    )  # generous: more than the usual 4 chars a token


def test_usage_adds_the_estimate_count_and_thinking_tokens() -> None:
    total = LLMUsage(1, 2, thinking_tokens=5, estimated_requests=1) + LLMUsage(
        10, 20, thinking_tokens=7
    )
    assert total == LLMUsage(11, 22, thinking_tokens=12, estimated_requests=1)


def test_the_eval_report_charges_every_failed_request_at_the_worst_case() -> None:
    settings = Settings(_env_file=None, llm_max_output_tokens=MAX_OUTPUT)
    client = Client(error=LLMError(LLMErrorKind.TIMEOUT))
    report = run_evals(same_client(client), "fake", "claude-opus-5-5", settings)
    assert report.total_usage.estimated_requests == len(report.fixtures) == 10
    assert report.total_usage.output_tokens == 10 * MAX_OUTPUT
    assert report.total_usage.input_tokens == sum(estimate_input_tokens(r) for r in client.requests)
    assert report.total_cost_usd == cost_usd("claude-opus-5-5", report.total_usage)
    assert report.total_cost_usd is not None
    assert report.total_cost_usd > 0


# --- Requirement 2: usage is recorded before parsing or validation ---------------------------


@pytest.mark.parametrize(
    "text",
    [
        "not json {",
        '{"mappings": [{"code": "512"}]}',
        '{"mappings": []}',
        (
            '{"mappings": [{"code": "512", "rationale": "x", "abstain": false, '
            '"line_id": "sofp.current_assets", "confidence": 0.9}]}'
        ),
    ],
    ids=["invalid-json", "field-errors", "wrong-coverage", "non-leaf-line"],
)
def test_a_reply_that_fails_validation_still_records_its_real_usage(text: str) -> None:
    result = proposer(Client(text=text)).propose_accounts(one_account(), ["512"])
    assert result.decisions == ()
    assert result.failures[0].kind in (LLMErrorKind.INVALID_JSON, LLMErrorKind.SCHEMA)
    assert result.usage == REPORTED
    assert result.usage.estimated_requests == 0


# --- DISABLED never leaves the process, so it is charged nothing ----------------------------


def test_a_disabled_cloud_is_charged_nothing() -> None:
    client = Client(error=LLMError(LLMErrorKind.DISABLED, "the cloud model is switched off"))
    result = proposer(client).propose_accounts(one_account(), ["512"])
    assert result.failures[0].kind == LLMErrorKind.DISABLED
    assert result.usage == LLMUsage()
    assert result.usage.estimated_requests == 0


def test_the_eval_runner_fails_fast_when_the_cloud_is_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No fixture is visited and no report is written: the refusal comes before the run."""

    def must_not_run(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("run_evals must not be called while the cloud switch is off")

    monkeypatch.setattr(runner_module, "run_evals", must_not_run)
    target = tmp_path / "report.json"
    out, err = io.StringIO(), io.StringIO()
    code = runner_module.main(["--client", "anthropic", "--out", str(target)], out=out, err=err)
    assert code == EXIT_USAGE
    assert "disabled: the cloud model is switched off" in err.getvalue()
    assert not target.exists()
    assert out.getvalue() == ""
