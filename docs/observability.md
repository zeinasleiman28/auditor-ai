# Observability

What a run of the mapping agent measures, where the numbers go, and what can never be in them.
Standard library only (ADR 0008); no platform this week.

## What is measured

One record per model request (one batch of accounts), `BatchMetrics` in
`src/auditor_ai/observability/metrics.py`:

| Field | Meaning |
|---|---|
| `trace_id` | The run: one uuid4 hex per `AgentProposer.propose_accounts` call. |
| `span_id` | The request: one uuid4 hex per batch. |
| `batch_index`, `accounts`, `proposed`, `abstained` | Position and counts. |
| `latency_s` | Wall-clock seconds around the request. A float: time, not money. |
| `tokens_in`, `tokens_out`, `tokens_cache_read`, `tokens_cache_write` | What the request was charged: the provider's usage, or the worst case when nothing came back; `null` for a request that never left the process (`disabled`). |
| `outcome` | `ok`, or one value per `LLMErrorKind`: `timeout`, `connection`, `rate_limit`, `server_error`, `client_error`, `refusal`, `truncated`, `invalid_json`, `schema_rejected`, `disabled`. |
| `retries` | Always 0 today (one request per batch, no retry); recorded so the number is on the report. |
| `backend`, `model`, `prompt_version` | `AUDITOR_AI_LLM_BACKEND`, the model the reply named (or the client's configured tag), `PROMPT_VERSION`. |

`RunMetrics` derives the run's numbers from those records and stores nothing twice:
`total_accounts`, `proposed`, `abstained`, `unproposed` (accounts of failed batches),
`p50_latency_s` and `p95_latency_s` (nearest-rank), `tokens_in`, `tokens_out`,
`tool_failures` (requests that did not end `ok`), and `cost` in `Decimal` from the price table
in `observability/pricing.py` (zero for the local backend; `n/a` for a model with no price,
never a guess).

## Where it goes

1. **The summary line.** `run`, `review` and `serve` print one line on stderr when the agent ran:
   ```
   agent: 19 accounts, 18 proposed, 1 abstained, 0 unproposed, p50 0.42s, p95 0.42s, tokens 700/120, tool failures 0, cost 0.0000, trace 3f2a...
   ```
2. **The JSON log.** `get_logger()` (`observability/log.py`) is the `auditor_ai` logger: one JSON
   object per line on stderr, keys `ts`, `level`, `event`, `trace_id`, `span_id` and then only
   metric fields. The agent logs one `batch` record per request and the CLI one `run_summary`
   record, both at INFO. The default level is WARNING, so a plain run shows nothing;
   `AUDITOR_AI_LOG_LEVEL=INFO` shows them.
3. **The metrics file.** `--metrics-out PATH` writes `RunMetrics.to_dict()` as JSON: the ids,
   the summary, `started_at`, and every batch. The path is yours (not under `evals/results/`).
4. **The eval report.** `auditor-ai-eval` reuses the same records: `p50_latency_s`,
   `p95_latency_s` and `tool_failures` in the report and one line in the summary, with no
   second measurement; `seconds` per fixture is the sum of its batches' latency.
5. **The browser.** `GET /api/metrics` (token and origin checks like every `/api` route)
   returns the same `to_dict()` for the served session, for the demo and for `curl`; 404 when the
   agent did not run.

The `trace_id` is the same in all five, so one request can be followed from the terminal line
to the file to the eval report.

## What is never logged

No account code, name, amount, rationale, client id or file name. Two mechanisms, both tested:

- The dataclasses have no field that could hold one; `tests/unit/test_observability_metrics.py`
  and `tests/unit/test_agent.py::test_metrics_never_carry_an_account` check that the fixture's
  codes, a name and an amount are absent from the records.
- The formatter allow-lists keys. `ALLOWED_KEYS` in `log.py` is built from the dataclasses; a
  record carrying `code`, `name`, `debit`, `client_id` or `reason` loses them
  (`tests/unit/test_observability_log.py::test_the_formatter_drops_every_key_that_is_not_allowed`;
  failure-matrix row 39). The CLI test reads stderr and the metrics file and asserts none of the
  fixture's 19 codes appears (`tests/unit/test_cli.py::test_the_summary_line_and_metrics_file_carry_no_account`).

`web/` installs no handler and prints nothing; uvicorn's access log is off (row 37).

## Reading a trace

```
AUDITOR_AI_LOG_LEVEL=INFO uv run auditor-ai run data/synthetic/tb_small_usd.csv --client demo \
  --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD \
  --agent --metrics-out out/metrics.json
```
stderr shows one `batch` JSON line per request, one `run_summary` line, then the summary line;
`out/metrics.json` has the same `trace_id`; `grep <trace_id>` across them lines everything up.
