# Observability-lite log

Spec: [week-plan.md](../week-plan.md) Step B7 (`<decisions_already_made>` and `<steps>`). Branch
`inc5c-observability` from `main` (increment 5 merged as PR C). Commits `obs(step N): <what>`, one
per step, after `uv run poe check` and `git ls-files data/private evals/results .env` (only the two
placeholders under `data/private/`). Standard library only; no new dependency.

## PLAN

Written 6 Nov 2026 before any code. The point of the increment is the "never log account data"
rule, so every step has a test for it, and `tests/unit/test_agent.py::test_amounts_never_reach_the_model`
passes unchanged (its line is pasted in STEP 2). There is no STOP 1 in this run.

What is measured: one `BatchMetrics` per model request (latency, tokens, outcome, retries,
backend, model, prompt version, a span id) under one trace id per `AgentProposer` run; a
`RunMetrics` over them (p50/p95 latency, token totals, tool failures, cost in `Decimal`). Where it
goes: one human summary line on stderr, one JSON log record per batch and per run through the
`auditor_ai` logger (keys allow-listed), an optional `--metrics-out` JSON file, the eval report,
and `GET /api/metrics`. What is never there: an account code, name, amount, rationale, client id or
file name. Nothing here changes a mapping, a gate or an amount.

### STEP 1: `observability/metrics.py` and `observability/pricing.py`
- Files: `src/auditor_ai/observability/__init__.py` (replaces the placeholder docstring; exports),
  `src/auditor_ai/observability/metrics.py`, `src/auditor_ai/observability/pricing.py` (the
  `Price`/`PRICES_PER_MILLION`/`cost_usd` table moved here from `evals/clients.py`, which re-imports
  them so `tests/unit/test_evals.py` passes unchanged; production may not import `evals`),
  `tests/unit/test_observability_metrics.py`.
- `Outcome = Literal["ok", "timeout", "connection", "rate_limit", "server_error", "client_error",
  "refusal", "truncated", "invalid_json", "schema_rejected", "disabled"]` and
  `outcome_of(kind: LLMErrorKind) -> Outcome` (`SCHEMA` -> `schema_rejected`, every other kind its own
  value; ASSUMPTION-1).
- `@dataclass(frozen=True) BatchMetrics(trace_id, span_id, batch_index, accounts, proposed,
  abstained, latency_s: float, tokens_in: int | None, tokens_out: int | None, outcome, retries,
  backend, model, prompt_version)`; `latency_s` is a float by design (time, not money; docstring).
- `@dataclass(frozen=True) RunMetrics(trace_id, started_at: datetime, batches)` with properties
  `total_accounts`, `proposed`, `abstained`, `unproposed` (accounts of non-ok batches),
  `p50_latency_s`, `p95_latency_s` (nearest-rank percentile; `None` with no batches),
  `tokens_in`, `tokens_out`, `tool_failures` (outcome != ok), `cost: Decimal | None` (sum over
  batches of `cost_usd(price key, usage)`; the key is `local` for backend `local`, else the model;
  `None` when a price is unknown, never a guessed zero; ASSUMPTION-2), `summary_line() -> str`
  (the one line the CLI prints) and `to_dict()` (cost as a string, `started_at` ISO, batches as
  dicts; no amount anywhere because none is stored).
- Three most important assertions: `p50`/`p95` on hand-built tuples of 1, 2 and 7 batches equal
  the nearest-rank values (1: both the one value; 2 of [1.0, 3.0]: p50 1.0, p95 3.0; 7 of 1..7:
  p50 4.0, p95 7.0); `cost` is a `Decimal` and `to_dict()["cost"]` is a `str`, `"0"` for a local run,
  `"6.1"`-style for an Anthropic run from the table, `None` for an unknown model; `tool_failures`
  counts every non-ok outcome and `unproposed` sums their accounts. Plus: every `LLMErrorKind`
  maps to an `Outcome`; `json.dumps(to_dict())` works and holds no float except the latency keys;
  `test_production_never_imports_evals` still passes with the pricing move.

### STEP 2: the agent records one `BatchMetrics` per batch
- Files: `src/auditor_ai/mapping/agent.py`, `tests/unit/test_agent.py` (new tests only).
- `AgentResult` gains `metrics: tuple[BatchMetrics, ...] = ()` and `trace_id: str = ""`;
  `AgentProposer` gains `backend: str = ""` (filled by `create` from `Settings.llm_backend`; the
  eval runner passes its client name). `propose_accounts` makes `trace_id = uuid4().hex` once,
  and per batch: `span_id = uuid4().hex`, `time.perf_counter()` around `client.complete`, the
  outcome `ok` or `outcome_of(exc.kind)`, tokens from the reply's usage, or the charged usage of a
  failed request that left the process, `None` for `DISABLED` (ASSUMPTION-3), `retries=0`,
  `model` from the reply or the client's `model` attribute when it has one (ASSUMPTION-4),
  `prompt_version=PROMPT_VERSION`. A parse failure (`invalid_json`, `truncated`, `schema_rejected`)
  keeps the reply's usage and latency.
- Three most important assertions: an ok batch has `outcome == "ok"`, `accounts == proposed +
  abstained`, tokens from the fake usage, one span per batch and one trace for the run; a
  `TIMEOUT` batch has `outcome == "timeout"`, `retries == 0`, exactly one request made and tokens
  equal to the worst-case charge; a truncated batch has `outcome == "truncated"` and the usage the
  error carried. `test_amounts_never_reach_the_model` **must pass unchanged**; plus a new test that
  `json.dumps(asdict(metrics))` for a TB with amount `12345.67` and name `Bank` contains neither.

### STEP 3: `observability/log.py`
- Files: `src/auditor_ai/observability/log.py`, `src/auditor_ai/config.py` (`log_level` default
  `WARNING`, same four-value `Literal`; ASSUMPTION-5), `tests/unit/test_observability_log.py`,
  `tests/unit/test_config.py` (one assertion on the new default).
- `ALLOWED_KEYS: frozenset[str]` = `{"ts", "level", "event", "trace_id", "span_id"}` plus the field
  names of `BatchMetrics` and the property names of `RunMetrics` (built from the dataclasses, so a
  new field needs no second list; `batches` and `started_at` are not keys). `JsonFormatter.format`
  emits one JSON object: `ts` (UTC ISO), `level`, `event` (the message), `trace_id`, `span_id`
  (`null` when absent), and every record attribute whose name is in `ALLOWED_KEYS`; anything else
  on the record is dropped. `get_logger() -> logging.Logger` returns the `auditor_ai` logger with
  one stderr handler (resolved at emit time, so pytest's capture sees it), `propagate = False`,
  level from `get_settings().log_level`; a second call installs nothing more.
- Three most important assertions: a record with extra keys `code`, `name`, `debit`, `client_id`,
  `reason` and the allowed `trace_id` is formatted without any of the five and with `trace_id`
  (the redaction test); the formatted line is one JSON object with exactly `ts`, `level`, `event`,
  `trace_id`, `span_id` plus allowed keys; `get_logger()` twice gives one handler, the default level
  is `WARNING`, and `AUDITOR_AI_LOG_LEVEL=INFO` admits an INFO record. Plus: `web/` installs no
  handler (`logging.getLogger("uvicorn*")` and `"auditor_ai"` have no handler after importing
  `auditor_ai.web.app` and `server`; and `test_the_app_module_never_logs` passes unchanged).

### STEP 4: the CLI summary line and `--metrics-out`
- Files: `src/auditor_ai/cli.py`, `tests/unit/test_cli.py` (new tests only).
- `pipeline_options` gains `--metrics-out PATH`. `_propose` returns `(decisions, abstained,
  metrics: RunMetrics | None)`; `_run`, `_review`, `_serve` gain `err: TextIO` and end with
  `_report_metrics(args, metrics, err)`: when the agent ran, print `metrics.summary_line()` to
  stderr (`agent: N accounts, P proposed, A abstained, U unproposed, p50 Xs, p95 Ys, tokens I/O,
  tool failures F, cost C, trace <id>`), log `run_summary` at INFO through `get_logger()` with the
  `RunMetrics` properties as extra, and write `to_dict()` as JSON to `--metrics-out` when given;
  when the agent did not run, print nothing and, if `--metrics-out` was given, say on stderr that
  nothing was written (ASSUMPTION-6). The agent logs one `batch` record at INFO per batch.
- Three most important assertions: with the fake adapter, stderr has exactly one line starting
  `agent: 19 accounts, 19 proposed, 0 abstained, 0 unproposed,` ending `tool failures 0, cost n/a,
  trace <hex>` (the fake model has no price); the `--metrics-out` file parses, every key at every
  depth is in `ALLOWED_KEYS | {"batches", "started_at"}`, and no account code of the fixture (the
  19 codes read from the truth file), no name and no amount digit string appears in stderr or
  the file; a failing batch (timeout fake) shows `tool failures 1` and `unproposed 19`. Plus:
  without `--agent` stderr has no `agent:` line and `--metrics-out` is reported as not written;
  `test_review_signs_off_saves_and_exports` and the existing `Agent:` line tests pass unchanged.

### STEP 5: the eval runner reuses `RunMetrics`
- Files: `src/auditor_ai/evals/runner.py`, `tests/unit/test_evals.py` (new tests only).
- `AgentProposer(..., backend=client_name)` in `run_fixture`; `FixtureRun.seconds` becomes the sum
  of the batches' `latency_s` and `FixtureRun` gains `batches: tuple[BatchMetrics, ...]`
  (`Timed` stays for the smoke test). `EvalReport` gains `p50_latency_s`, `p95_latency_s`,
  `tool_failures` from one `RunMetrics` over every fixture's batches; `to_dict` unchanged
  otherwise; `print_summary` gains one line `latency per batch   p50 Xs / p95 Ys, tool failures F`.
  The eval table columns in `docs/eval-results.md` are unchanged.
- Assertions: the oracle run has `tool_failures == 0` and p50 == p95 == the only batches' value
  shape (floats, >= 0); a run whose client raises `TIMEOUT` reports `tool_failures` equal to the
  batch count and `FixtureRun.seconds == sum(latency_s)`; the report JSON still has
  `total_cost_usd` as a string and no key that is an account code.

### STEP 6: `GET /api/metrics`
- Files: `src/auditor_ai/web/app.py`, `src/auditor_ai/cli.py` (passes the metrics into
  `AppState`), `tests/unit/test_web_app.py`.
- `AppState.metrics: RunMetrics | None = None`; `GET /api/metrics` returns `to_dict()` or 404
  `"the agent did not run in this session"`. Added to `ROUTES`, so
  `test_every_api_route_needs_the_token` and `test_every_api_route_refuses_a_foreign_origin` cover
  it, and `test_the_route_list_covers_every_api_route` proves the list is still complete.
- Assertions: 401 without the token, 403 with a foreign origin (both from the parametrised pair);
  with metrics set, the body's `cost` is a string, no key is `debit`/`credit`, the only floats are
  the three latency keys, and no account code of the fixture is in the body; without metrics, 404.
  `app.py` still contains no `logging` and no `print(`.

### STEP 7: docs
- `docs/observability.md` (one page), `docs/adr/0008-observability-without-a-platform.md`,
  `docs/failure-matrix.md` rows 38 and 39, `docs/roadmap.md` step 10, CLAUDE.md Layout line for
  `observability/`, `README.md` one paragraph under the run/serve commands.

Then the fresh-context review (three questions), `obs(review)` commits, PR TEXT.

### Scoped out
Langfuse/OTel or any platform; a change to the review panel; retries (recorded as 0, never
performed); per-account timing; logging from `web/`; a metrics file under `evals/results/`.

## STEP LOG

Baseline on `main` after PR C (`e052dc1`, 6 Nov 2026): `1220 passed in 14.95s`.

### STEP 1 (6 Nov 2026): obs(step 1): run metrics (BatchMetrics, RunMetrics) and the price table in observability
- `src/auditor_ai/observability/metrics.py` (`Outcome`, `outcome_of`, `BatchMetrics`,
  `percentile`, `RunMetrics` with `summary`, `summary_line`, `to_dict`), `pricing.py` (the
  `Price` table and `cost_usd`, moved from `evals/clients.py`, which re-exports them; the price
  reader is a `Protocol`, so `observability/` imports nothing from `mapping/`, ASSUMPTION-8),
  `__init__.py` (the placeholder docstring replaced). Cache tokens on the batch record
  (ASSUMPTION-7).
- Red (module absent): `1 error in 0.30s`. Green: `12 passed in 0.44s` in
  `tests/unit/test_observability_metrics.py` (nearest-rank p50/p95 for 1, 2 and 7 batches; no
  batches gives `None` and `n/a`; `tool_failures` and `unproposed`; every `LLMErrorKind` has an
  outcome; cost `Decimal(0)` and `"0"` for local, `"6.10"` for the opus table row, `None` for an
  unknown model; `to_dict` keys exactly `RUN_FIELDS` plus ids, batches, `started_at`; the
  summary line verbatim; no field can hold an account).
  `tests/unit/test_evals.py` and `test_synthetic_isolation.py` pass unchanged with the move.
- `poe check`: `1232 passed`, coverage 100%. (This entry was committed with STEP 2.)

### STEP 2 (6 Nov 2026): obs(step 2): the agent records one BatchMetrics per batch
- `mapping/agent.py`: `AgentResult.metrics` and `.trace_id`; `AgentProposer.backend` (filled by
  `create` from `Settings.llm_backend`); `propose_accounts` times each `client.complete`,
  records `ok` or `outcome_of(kind)`, the tokens charged (reported, or the worst case; `None`
  for `DISABLED`), the model from the reply or the client's `model` attribute, `retries=0`,
  `PROMPT_VERSION`, one span id per batch under one trace id (`_measure`).
- Red: `6 failed, 52 deselected in 0.50s` (no `metrics` attribute). Green: `6 passed` in
  `tests/unit/test_agent.py`: an ok batch (counts, tokens equal the fake usage, one trace, one
  span per batch, batch indexes, sums match `result.usage`); a `TIMEOUT` batch (outcome, retries
  0, exactly one request, worst-case tokens, model `""`); a `TRUNCATED` batch keeps the usage the
  error carried; `DISABLED` has `None` tokens and a non-JSON answer is `invalid_json`, an empty
  mapping list `schema_rejected`; `create` records the backend; `test_metrics_never_carry_an_account`.
- `tests/unit/test_agent.py::test_amounts_never_reach_the_model` **unchanged** (`git diff` on the
  file touches no existing test): `1 passed in 0.13s`.
- `poe check`: `1238 passed`, coverage 100%.

### STEP 3 (6 Nov 2026): obs(step 3): the JSON log with an allow-list of keys
- `src/auditor_ai/observability/log.py`: `ALLOWED_KEYS` (header keys plus `BATCH_FIELDS` and
  `RUN_FIELDS`, built from the dataclasses), `JsonFormatter` (header keys first, then only the
  allowed record attributes), `StderrHandler` (resolves `sys.stderr` at emit time),
  `get_logger()` (one handler, `propagate` off, level from the settings). `config.py`:
  `log_level` default `INFO` becomes `WARNING` (ASSUMPTION-5). `mapping/agent.py`: `_measure`
  logs each record as one `batch` event at INFO. `observability/__init__.py` exports the log.
- Red (module absent): `1 error in 0.35s`. Green: `26 passed in 1.07s` for
  `tests/unit/test_observability_log.py`, the new agent test and `test_config.py`:
  **the redaction test** (`test_the_formatter_drops_every_key_that_is_not_allowed`: a record
  with `code`, `name`, `debit`, `client_id`, `reason` loses all five and keeps `trace_id`);
  one JSON object per line with the five header keys first; `ALLOWED_KEYS` is exactly the
  header plus the metrics fields and holds no account key; `get_logger()` twice installs one
  handler at WARNING, logs nothing at INFO until `AUDITOR_AI_LOG_LEVEL=INFO`; the default is
  WARNING; **the web layer installs no handler** (uvicorn loggers empty after importing
  `web.app` and `web.server`); `test_agent.py::test_each_batch_is_logged_as_json_without_account_data`
  (a timeout batch and an ok batch give two `batch` records with 32-char ids and none of the
  account's code, name or amount on stderr). `test_the_app_module_never_logs` unchanged.
- `poe check`: `1245 passed in 29.11s`, coverage 100%.

### STEP 4 (6 Nov 2026): obs(step 4): the CLI summary line, the run_summary record and --metrics-out
- `cli.py`: `--metrics-out PATH` on `run`, `review`, `serve`; `_agent_decisions` builds the
  `RunMetrics` (started-at taken before the call); `_propose` returns a `Proposed` (decisions,
  abstention reasons, metrics or None); `_run`, `_review`, `_serve` take `err` and end, in a
  `finally`, with `_report_metrics`: the summary line on stderr, the `run_summary` record at
  INFO through `get_logger()`, and the JSON file when asked. Without the agent nothing is
  printed, and `--metrics-out` is reported as not written (ASSUMPTION-6).
- Red: `5 failed, 44 deselected in 4.03s`. Green: `5 passed` in `tests/unit/test_cli.py`:
  `test_the_summary_line_and_metrics_file_carry_no_account` (exactly one `agent:` line, its
  numbers, a 32-char trace shared with the file, every key at every depth in `ALLOWED_KEYS |
  {batches, started_at}`, none of the fixture's 19 codes quoted in the file or as a word on
  stderr, no entity, amount, client id or file name in either); a timeout batch gives
  `19 unproposed` and `tool failures 1`; without `--agent` no line and the not-written notice;
  `serve` and a stopped `review` each print the line once; at INFO the log holds one `batch` and
  one `run_summary` record with the same trace id as the line and only allowed keys.
- `test_review_signs_off_saves_and_exports` and the `Agent:` line tests pass unchanged.
- `poe check`: `1250 passed in 29.23s`, coverage 100%.

### STEP 5 (6 Nov 2026): obs(step 5): the eval runner reuses RunMetrics
- `evals/runner.py`: `Harness.backend` (the client name) goes to `AgentProposer`; `run_fixture`
  no longer wraps the client in `Timed` (kept for `--smoke`): `FixtureRun.seconds` is the sum of
  the batches' `latency_s` and `FixtureRun.batches` holds the records; `_report` builds one
  `RunMetrics` over every fixture's batches for `EvalReport.p50_latency_s`, `p95_latency_s`,
  `tool_failures`; `print_summary` gains `latency per batch   p50 X / p95 Y, tool failures F`.
  The columns of `docs/eval-results.md` are unchanged.
- Red: `2 failed, 58 deselected in 3.58s`. Green: `2 passed` in `tests/unit/test_evals.py`: the
  oracle report has `tool_failures == 0`, p50 <= p95, one batch record per request, `seconds`
  equal to the batches' latency, every record `ok` with backend `oracle`, the JSON and the summary
  line; a timing-out client gives `tool_failures == requests`, every account unproposed, every
  record `timeout` with `retries == 0`. The existing report, cost and summary tests pass unchanged.
- `poe check`: `1252 passed in 30.12s`, coverage 100%.

### STEP 6 (6 Nov 2026): obs(step 6): GET /api/metrics
- `web/app.py`: `AppState.metrics: RunMetrics | None`; `GET /api/metrics` returns
  `RunMetrics.to_dict()` or 404 `the agent did not run in this session`. Behind the same `guard`
  as every `/api` route; added to `ROUTES`, so `test_every_api_route_needs_the_token` and
  `test_every_api_route_refuses_a_foreign_origin` cover it and
  `test_the_route_list_covers_every_api_route` proves the list is still complete. `cli.py`:
  `_serve_rest` hands the run's metrics to the state. The page is not changed.
- Red: `4 failed, 2 passed, 83 deselected in 4.03s` (the route list, the two guard tests for the
  new route, the two new tests). Green: `6 passed`:
  `test_web_app.py::test_metrics_route_serves_the_run_as_text_amounts_and_404_without_a_run`
  (404 and its detail without a run; with a run the body's `cost` is the string `"0"`, no leaf is
  `debit`/`credit`/`amount`, the only floats are the three latency keys, none of the fixture's
  codes is quoted, `Cache-Control: no-store`), the token and origin tests for `/api/metrics`,
  and `test_cli.py::test_serve_hands_the_run_metrics_to_the_app` (19 accounts with `--agent`,
  `None` without). `test_the_app_module_never_logs` passes unchanged.
- `poe check`: `1256 passed in 30.86s`, coverage 100%.

### STEP 7 (6 Nov 2026): obs(step 7): docs
- `docs/observability.md` (what is measured, where it goes, what is never logged, reading a
  trace), `docs/adr/0008-observability-without-a-platform.md` (stdlib now; the hook point for
  Langfuse/OTel named), `docs/failure-matrix.md` rows 39 (a log line attempts to carry an
  account field: dropped by the formatter) and 40 (a failed model request goes unnoticed:
  `tool failures N`), `docs/roadmap.md` step 10 and increment 5c, CLAUDE.md Layout line for
  `observability/`, README "What a run measures".
- Docs only; `poe check`: `1256 passed in 30.30s`, coverage 100%.

## ASSUMPTIONS

- ASSUMPTION-1: the spec's `outcome` list omits `rate_limit`, `server_error` and `refusal`, three
  kinds `LLMErrorKind` has. Folding them into another value would record a wrong reason
  (principle 9), so `Outcome` has one value per kind; `SCHEMA` is spelled `schema_rejected` as the
  spec says.
- ASSUMPTION-2: `RunMetrics.cost` is `Decimal | None`, not `Decimal`: an unknown price (a fake
  client, a new model tag) is `None` and prints `n/a`, as the eval report already does; a local
  run is `Decimal("0")`. A zero for an unknown price would be a guess.
- ASSUMPTION-3: a failed batch's tokens are what the agent charged for it (the usage the error
  carried, else the worst-case estimate), so the per-batch tokens add up to `AgentResult.usage`;
  only `DISABLED`, which never left the process, has `None`.
- ASSUMPTION-4: the model name of a failed batch comes from the client's `model` attribute when it
  has one (`LocalClient` and `AnthropicClient` do), else `""`; an ok batch records the model the
  reply named.
- ASSUMPTION-5: `Settings.log_level` keeps its four values (`tests/unit/test_config.py` sets
  `DEBUG`); only the default moves from `INFO` to `WARNING` as the spec asks, so a plain run
  prints the human summary line and no JSON record.
- ASSUMPTION-7: `BatchMetrics` also carries `tokens_cache_read` and `tokens_cache_write`
  (optional, `None` when the provider reports none): the Anthropic price has a cache-read and
  a cache-write rate, so a cost without them would understate a cloud run.
- ASSUMPTION-8: `observability/` imports nothing from `mapping/` (the agent imports it, so the
  reverse would be an import cycle): `outcome_of` takes the `LLMErrorKind` *value* and the
  price table reads token counts through a `Protocol` that `LLMUsage` satisfies.
- ASSUMPTION-6: the summary line is printed when the agent ran (`--agent` and at least one
  unmapped account); a run without the agent has nothing to measure and prints no line. With
  `--metrics-out` and no agent run, stderr says the file was not written.

## FINDINGS

- FINDING-1 (6 Nov, step 6): `test_metrics_never_carry_an_account` and
  `test_each_batch_is_logged_as_json_without_account_data` asserted that `"512"` was absent from
  the whole JSON text, and a random hex trace id contained `512` once in the full run (flaky).
  Both now check the text fields by name (`outcome`, `backend`, `model`, `prompt_version`, and
  the log header) and that the ids are hex; the CLI test already used quoted codes for the file
  and word boundaries for stderr.

## QUESTIONS FOR ZEINA

## COMMANDS FOR ZEINA

## PR TEXT
