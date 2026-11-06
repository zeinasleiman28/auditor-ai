# ADR 0008: Observability without a platform

**Status:** Accepted (6 Nov 2026)

## Context

The course grades "AgentOps and observability": logs and traces across model and tool
interactions, and metrics for latency, tokens, cost, task success, tool failures, retries and
agent errors. The evals already measured latency, tokens and cost on the synthetic set; a
production run (`run`, `review`, `serve`) measured nothing, had no trace id, and the rule that
no account data may be logged (CLAUDE.md principle 8) was enforced only by not logging at all.

A platform (Langfuse, OpenTelemetry) would add a dependency, a sink, and a place where client
data could travel. The firm's machine is offline from such services by design (ADR 0006).

## Decision

1. **Standard library only.** `src/auditor_ai/observability/` uses `time`, `logging`, `json`,
   `uuid`, `math`, `decimal`. No new dependency.
2. **The agent measures; nothing else does.** `AgentProposer` records one `BatchMetrics` per
   request under one `trace_id` per run; `RunMetrics` derives every summary number from those
   records. The CLI, the eval runner and `GET /api/metrics` reuse the same objects, so there is
   one measurement and one vocabulary.
3. **The log cannot carry an account.** `ALLOWED_KEYS` is built from the metrics dataclasses;
   the JSON formatter drops every other key. There is no field for a code, a name, an amount or
   a client id, so there is nothing to redact. Default level WARNING; `AUDITOR_AI_LOG_LEVEL=INFO`
   shows the records. `web/` installs no handler; uvicorn's access log stays off.
4. **Money stays `Decimal`.** Cost comes from the price table (moved to
   `observability/pricing.py` so production never imports `evals`), zero for the local backend,
   `None` for an unknown price. Latency is a float, because it is time.
5. **Retries are recorded, not performed.** `retries` is 0 on every record today; the field
   exists so the report shows the number rather than omitting the concept.

## Consequences

- Every run prints one summary line and can write one metrics file; the eval report gains
  p50/p95 latency and tool failures from the same records; the browser exposes the run's
  metrics behind the token.
- A platform later is one adapter: a second `logging.Handler` on the `auditor_ai` logger (for
  logs) or a function called with each `BatchMetrics` after `AgentProposer._measure` (for
  spans). That is the hook point; the records already carry trace and span ids. Roadmap step 10.
- The metrics file is the user's path, not under `evals/results/`, so it is never committed by
  accident and never mistaken for an eval.
- What is not measured: per-account timing (the agent works in batches), the deterministic
  stages (ingest, triage, gates run in milliseconds and call no tool), and anything in the
  browser.
