"""Unit tests for the run metrics: percentile maths, Decimal cost, failure counts, and the rule
that nothing in them can hold an account."""

import json
from dataclasses import fields
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from auditor_ai.mapping import LLMErrorKind, LLMUsage
from auditor_ai.observability import (
    BATCH_FIELDS,
    RUN_FIELDS,
    BatchMetrics,
    Outcome,
    RunMetrics,
    outcome_of,
    percentile,
)
from auditor_ai.observability.pricing import PRICES_PER_MILLION, cost_usd
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"

STARTED = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)


def batch(  # noqa: PLR0913 (a test helper with one keyword per field)
    index: int,
    latency: float,
    *,
    outcome: str = "ok",
    accounts: int = 10,
    tokens: tuple[int | None, int | None] = (100, 20),
    backend: str = "local",
    model: str = "qwen2.5:7b-instruct",
    **extra: int | None,
) -> BatchMetrics:
    ok = outcome == "ok"
    return BatchMetrics(
        trace_id="t" * 32,
        span_id=f"s{index:031d}",
        batch_index=index,
        accounts=accounts,
        proposed=accounts - 1 if ok else 0,
        abstained=1 if ok else 0,
        latency_s=latency,
        tokens_in=tokens[0],
        tokens_out=tokens[1],
        outcome=outcome,  # type: ignore[arg-type]
        retries=0,
        backend=backend,
        model=model,
        prompt_version="3",
        **extra,
    )


def run(*batches: BatchMetrics) -> RunMetrics:
    return RunMetrics("t" * 32, STARTED, batches)


# --- Percentiles ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("latencies", "p50", "p95"),
    [
        ([2.5], 2.5, 2.5),
        ([1.0, 3.0], 1.0, 3.0),
        ([7.0, 1.0, 4.0, 2.0, 6.0, 3.0, 5.0], 4.0, 7.0),
    ],
)
def test_p50_and_p95_are_nearest_rank(latencies: list[float], p50: float, p95: float) -> None:
    metrics = run(*(batch(i, s) for i, s in enumerate(latencies)))
    assert metrics.p50_latency_s == p50
    assert metrics.p95_latency_s == p95


def test_no_batches_means_no_percentile_and_zero_counts() -> None:
    empty = run()
    assert percentile([], 50) is None
    assert empty.p50_latency_s is None
    assert empty.p95_latency_s is None
    assert (empty.total_accounts, empty.tokens_in, empty.tool_failures) == (0, 0, 0)
    assert empty.cost == Decimal(0)
    assert "p50 n/a, p95 n/a" in empty.summary_line()


# --- Counts and cost -------------------------------------------------------------------------


def test_tool_failures_count_every_non_ok_outcome_and_unproposed_sums_their_accounts() -> None:
    metrics = run(
        batch(0, 1.0),
        batch(1, 2.0, outcome="timeout", accounts=7),
        batch(2, 0.5, outcome="schema_rejected", accounts=3),
        batch(3, 0.1, outcome="disabled", accounts=4, tokens=(None, None)),
    )
    assert metrics.tool_failures == 3
    assert metrics.unproposed == 14
    assert metrics.total_accounts == 24
    assert (metrics.proposed, metrics.abstained) == (9, 1)
    assert metrics.tokens_in == 300  # the disabled batch adds nothing
    assert "tool failures 3" in metrics.summary_line()


def test_every_error_kind_has_an_outcome() -> None:
    outcomes = {outcome_of(kind.value) for kind in LLMErrorKind}
    assert len(outcomes) == len(LLMErrorKind)
    assert outcome_of(LLMErrorKind.SCHEMA.value) == "schema_rejected"
    assert "ok" not in outcomes


def test_cost_is_decimal_zero_for_the_local_backend_and_text_in_the_dict() -> None:
    metrics = run(batch(0, 1.0), batch(1, 1.0))
    assert metrics.cost == Decimal(0)
    assert isinstance(metrics.cost, Decimal)
    data = metrics.to_dict()
    assert data["cost"] == "0"
    assert isinstance(data["cost"], str)
    assert "cost 0.0000" in metrics.summary_line()


def test_cost_for_a_priced_cloud_model_comes_from_the_table_in_decimal() -> None:
    usage = LLMUsage(1_000_000, 100_000, 500_000, 0)
    metrics = run(
        batch(
            0,
            1.0,
            backend="anthropic",
            model="claude-opus-5-5",
            tokens=(1_000_000, 100_000),
            tokens_cache_read=500_000,
            tokens_cache_write=0,
        )
    )
    assert metrics.cost == cost_usd("claude-opus-5-5", usage) == Decimal("6.10")
    assert metrics.to_dict()["cost"] == "6.10"
    assert all(isinstance(p.input, Decimal) for p in PRICES_PER_MILLION.values())


def test_an_unknown_price_is_none_never_a_guess() -> None:
    metrics = run(batch(0, 1.0, backend="anthropic", model="fake"))
    assert metrics.cost is None
    assert metrics.to_dict()["cost"] is None
    assert "cost n/a" in metrics.summary_line()


# --- Shape ---------------------------------------------------------------------------------


def test_to_dict_is_json_and_holds_only_the_known_keys() -> None:
    metrics = run(batch(0, 1.25), batch(1, 0.75, outcome="timeout"))
    data = metrics.to_dict()
    text = json.dumps(data)
    assert set(data) == {"trace_id", "started_at", "batches", *RUN_FIELDS}
    assert all(set(b) == set(BATCH_FIELDS) for b in data["batches"])
    assert data["started_at"] == "2026-11-06T09:00:00+00:00"
    floats = [k for k, v in data.items() if isinstance(v, float)]
    assert floats == ["p50_latency_s", "p95_latency_s"]
    assert json.loads(text)["batches"][1]["outcome"] == "timeout"


def test_summary_line_has_every_number_in_the_spec_order() -> None:
    metrics = run(batch(0, 1.0, accounts=19))
    assert metrics.summary_line() == (
        "agent: 19 accounts, 18 proposed, 1 abstained, 0 unproposed, p50 1.00s, p95 1.00s, "
        "tokens 100/20, tool failures 0, cost 0.0000, trace " + "t" * 32
    )


def test_no_field_can_hold_an_account() -> None:
    """The dataclasses have no text field but ids, backend, model, prompt version and outcome,
    so an account code, name or amount has no place to land; the fixture's codes prove it."""
    truth = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}")
    text = json.dumps(run(batch(0, 1.0, accounts=len(truth.mappings))).to_dict())
    fields_by_name = {f.name: f for f in fields(BatchMetrics)}
    assert not any(f'"{code}"' in text for code in truth.mappings)
    assert {f.name for f in fields(BatchMetrics)} == set(BATCH_FIELDS)
    texts = {f.name for f in fields(BatchMetrics) if f.type in (str, Outcome)}
    assert texts == {"trace_id", "span_id", "outcome", "backend", "model", "prompt_version"}
    numbers = set(BATCH_FIELDS) - texts
    assert all(fields_by_name[n].type in (int, float, int | None) for n in numbers)
