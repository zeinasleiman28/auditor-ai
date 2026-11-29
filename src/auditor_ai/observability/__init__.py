"""Observability without a platform (ADR 0008): run metrics and a structured log, stdlib only.

* ``metrics``: ``BatchMetrics`` (one model request: latency, tokens, outcome, retries, backend,
  model, prompt version, span id) and ``RunMetrics`` (one agent run under one trace id: p50/p95
  latency, token totals, tool failures, cost in ``Decimal``); ``to_dict`` for the metrics file
  and ``summary_line`` for the terminal.
* ``log``: ``get_logger()``, the ``auditor_ai`` logger writing one JSON object per line to
  stderr; ``ALLOWED_KEYS`` is the whole vocabulary a line may carry, and the formatter drops
  every other key, so no account code, name, amount or client id can be logged;
  ``log_failure(event, exc)`` is the one call the web layer may make, and it writes the
  exception's class, never its text.
* ``pricing``: the token price table in ``Decimal`` and ``cost_usd``.

The mapping agent records the metrics; the CLI prints the summary line, logs the run and writes
``--metrics-out``; the eval runner and ``GET /api/metrics`` reuse the same ``RunMetrics``.
"""

from auditor_ai.observability.log import ALLOWED_KEYS, JsonFormatter, get_logger, log_failure
from auditor_ai.observability.metrics import (
    BATCH_FIELDS,
    RUN_FIELDS,
    BatchMetrics,
    Outcome,
    RunMetrics,
    outcome_of,
    percentile,
)
from auditor_ai.observability.pricing import LOCAL_PRICE_KEY, PRICES_PER_MILLION, Price, cost_usd

__all__ = [
    "ALLOWED_KEYS",
    "BATCH_FIELDS",
    "LOCAL_PRICE_KEY",
    "PRICES_PER_MILLION",
    "RUN_FIELDS",
    "BatchMetrics",
    "JsonFormatter",
    "Outcome",
    "Price",
    "RunMetrics",
    "cost_usd",
    "get_logger",
    "log_failure",
    "outcome_of",
    "percentile",
]
