"""Run metrics: one record per model request, one summary per agent run.

What is measured: wall-clock latency of each request, the tokens it used, how it ended
(``Outcome``), how many retries were made (none today, recorded so the number is on the
report), and which backend, model and prompt version answered. A run is identified by a
``trace_id`` and each request by a ``span_id``; the same ids appear on the summary line, in
the JSON log, in the metrics file and in the eval report, so one request can be followed
across all of them.

What is never here: an account code, name, amount, rationale, client id or file name. The
dataclasses have no field that could hold one, so nothing has to be redacted downstream.

Latency is a ``float`` by design: it is time, not money. Token counts are integers. Cost is
``Decimal`` (principle 6) and leaves ``to_dict`` as a string; an unknown price is ``None``,
never a guessed zero (principle 9).
"""

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from auditor_ai.observability.pricing import LOCAL_PRICE_KEY, cost_usd

Outcome = Literal[
    "ok",
    "timeout",
    "connection",
    "rate_limit",
    "server_error",
    "client_error",
    "refusal",
    "truncated",
    "invalid_json",
    "schema_rejected",
    "disabled",
]
"""How a request ended: ``ok``, or one value per ``LLMErrorKind``."""

LOCAL_BACKEND = "local"
"""``Settings.llm_backend`` value whose cost is zero whatever the model tag."""

_OUTCOME_OF: dict[str, Outcome] = {
    "disabled": "disabled",
    "timeout": "timeout",
    "connection": "connection",
    "rate_limit": "rate_limit",
    "server_error": "server_error",
    "client_error": "client_error",
    "refusal": "refusal",
    "truncated": "truncated",
    "invalid_json": "invalid_json",
    "schema": "schema_rejected",
}
"""``LLMErrorKind`` values (strings, so this package imports nothing from ``mapping``) to the
outcome recorded; the agent's test proves every kind is here."""


def outcome_of(kind: str) -> Outcome:
    """The outcome recorded for a request that failed with the ``LLMErrorKind`` value ``kind``."""
    return _OUTCOME_OF[kind]


@dataclass(frozen=True)
class _Counts:
    """Token counts of one batch, in the shape the price table reads."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


@dataclass(frozen=True)
class BatchMetrics:
    """One model request (one batch of accounts). Counts, ids and names only."""

    trace_id: str
    span_id: str
    batch_index: int
    accounts: int
    proposed: int
    abstained: int
    latency_s: float
    """Wall-clock seconds around the request. A float by design: time, not money."""
    tokens_in: int | None
    tokens_out: int | None
    """What the request was charged (reported, or the worst case for a request that returned
    nothing); None for a request that never left the process (``disabled``)."""
    outcome: Outcome
    retries: int
    """Always 0 today: the clients make one request per batch. Recorded so it is on the report."""
    backend: str
    model: str
    prompt_version: str
    tokens_cache_read: int | None = None
    tokens_cache_write: int | None = None
    """Prompt-cache tokens, when the provider reports them; they have their own price."""

    def counts(self) -> _Counts:
        return _Counts(
            self.tokens_in or 0,
            self.tokens_out or 0,
            self.tokens_cache_read or 0,
            self.tokens_cache_write or 0,
        )


BATCH_FIELDS: tuple[str, ...] = tuple(f.name for f in fields(BatchMetrics))

RUN_FIELDS: tuple[str, ...] = (
    "total_accounts",
    "proposed",
    "abstained",
    "unproposed",
    "p50_latency_s",
    "p95_latency_s",
    "tokens_in",
    "tokens_out",
    "tool_failures",
    "cost",
)
"""The summary properties of ``RunMetrics``, in the order they are reported."""


def percentile(values: Sequence[float], p: float) -> float | None:
    """Nearest-rank percentile: the smallest value whose rank is at least ``p``% of the count.

    With one value both p50 and p95 are that value; with [1.0, 3.0] p50 is 1.0 and p95 is 3.0;
    with 1.0 to 7.0 p50 is 4.0 and p95 is 7.0. None without values.
    """
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass(frozen=True)
class RunMetrics:
    """One agent run: its batches and the numbers derived from them, nothing stored twice."""

    trace_id: str
    started_at: datetime
    batches: tuple[BatchMetrics, ...]

    @property
    def total_accounts(self) -> int:
        return sum(b.accounts for b in self.batches)

    @property
    def proposed(self) -> int:
        return sum(b.proposed for b in self.batches)

    @property
    def abstained(self) -> int:
        return sum(b.abstained for b in self.batches)

    @property
    def unproposed(self) -> int:
        """Accounts of the batches that failed: they got no proposal."""
        return sum(b.accounts for b in self.batches if b.outcome != "ok")

    @property
    def p50_latency_s(self) -> float | None:
        return percentile([b.latency_s for b in self.batches], 50)

    @property
    def p95_latency_s(self) -> float | None:
        return percentile([b.latency_s for b in self.batches], 95)

    @property
    def tokens_in(self) -> int:
        return sum(b.tokens_in or 0 for b in self.batches)

    @property
    def tokens_out(self) -> int:
        return sum(b.tokens_out or 0 for b in self.batches)

    @property
    def tool_failures(self) -> int:
        """Requests that did not end ``ok``, whatever the reason."""
        return sum(b.outcome != "ok" for b in self.batches)

    @property
    def cost(self) -> Decimal | None:
        """US dollars, in ``Decimal``, from the price table: zero for the local backend, the
        model's price otherwise; None as soon as one batch's price is unknown."""
        total = Decimal(0)
        for b in self.batches:
            if b.tokens_in is None and b.tokens_out is None:
                continue  # never left the process; nothing to price
            key = LOCAL_PRICE_KEY if b.backend == LOCAL_BACKEND else b.model
            priced = cost_usd(key, b.counts())
            if priced is None:
                return None
            total += priced
        return total

    def summary(self) -> dict[str, Any]:
        """The run's numbers by name (``RUN_FIELDS``), cost as text."""
        data: dict[str, Any] = {name: getattr(self, name) for name in RUN_FIELDS}
        data["cost"] = None if self.cost is None else str(self.cost)
        return data

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready: ids, the summary, and every batch. No amount anywhere."""
        return {
            "trace_id": self.trace_id,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            **self.summary(),
            "batches": [asdict(b) for b in self.batches],
        }

    def summary_line(self) -> str:
        """The one line the CLI prints on stderr at the end of a run."""
        return (
            f"agent: {self.total_accounts} accounts, {self.proposed} proposed, "
            f"{self.abstained} abstained, {self.unproposed} unproposed, "
            f"p50 {_seconds(self.p50_latency_s)}, p95 {_seconds(self.p95_latency_s)}, "
            f"tokens {self.tokens_in}/{self.tokens_out}, tool failures {self.tool_failures}, "
            f"cost {_dollars(self.cost)}, trace {self.trace_id}"
        )


def _seconds(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}s"


def _dollars(value: Decimal | None) -> str:
    return "n/a" if value is None else f"{value:.4f}"
