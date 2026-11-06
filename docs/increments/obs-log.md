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

### REVIEW (6 Nov 2026): fresh-context subagent, `git diff main...inc5c-observability`
1. **Can an account field reach stderr or the metrics file?** Through this branch: none. The two
   logger calls are `agent._measure` (`extra=asdict(record)`, a `BatchMetrics` built from
   `len(batch)`, usage ints, the outcome, the backend, the model name and `PROMPT_VERSION`) and
   `cli._report_metrics` (`extra=` the `RunMetrics.summary()` ints, two floats and the cost
   text); the `event` message is always a literal; `json.dumps(default=str)` is never exercised;
   no `exc_info` anywhere, and the formatter never reads it. The stderr prints are the summary
   line and the metrics-out notices. The metrics file and `/api/metrics` are `to_dict()`, which
   has no field for an account. Pre-existing and unchanged: `main` prints `IngestError` and
   `error:` messages to stderr, and an ingest error names the row's code or amount (QUESTION-1);
   the new module docstring overstated this and was reworded.
2. **Any float in cost?** None. `cost_usd` multiplies int token counts by `Decimal` prices;
   `RunMetrics.cost` is `Decimal | None` accumulated from `Decimal(0)`; `summary()` writes
   `str(cost)`; `_dollars` and `print_summary` format a `Decimal` with `:.4f`; the eval report's
   `_money_text` is `str`. The only floats are the latency properties and `seconds`; tokens are
   ints.
3. **Hollow tests:** `test_the_web_layer_installs_no_handler` proved nothing (uvicorn configures
   logging only in `uvicorn.run`; a `get_logger()` call at import or in a route would have
   passed). Replaced by a static check that no module under `web/` names `get_logger` or
   `logging`. `test_get_logger_installs_one_stderr_handler_at_the_settings_level` depended on
   the developer's `.env` and left the global logger at INFO; it now clears the env and the
   env file and restores the level. The latency was never proven to be measured (a constant
   `0.0` passed every test); `test_latency_is_the_wall_clock_around_each_request` patches
   `perf_counter` and asserts `[1.5, 0.5]`. `test_no_field_can_hold_an_account` now asserts the
   set of text-typed fields exactly. The CLI "at the end" tests now assert the summary is the
   last stderr line. Left as noted: the metrics-route and eval tests restate hand-built data in
   places but each has a non-hollow assertion (404 detail, `cost == "0"`, `p50 is not None`,
   `tool_failures == requests`).

Other observations and what was done: a `--metrics-out` path that cannot be written raised a
traceback out of `main` and lost the run's exit code (fixed: `OSError` is caught and reported
as `metrics: could not write PATH: <reason>`; the exit code is the run's, FINDING-2);
`get_logger()` resets the level on every call (harmless; the install check is check-then-act,
single-threaded today); the runner's whole-run `RunMetrics` has an empty trace id (never
printed; noted); `BatchMetrics.model` is the local server's text, unbounded (QUESTION-2);
`observability/` imports nothing from `mapping/` (no cycle); `test_amounts_never_reach_the_model`
is byte-for-byte unchanged.

### REVIEW FIXES (6 Nov 2026)
- `obs(review): report an unwritable metrics file instead of raising; prove the latency is
  measured; static web-logger check; the logger test owns its state`. Red:
  `test_a_metrics_file_that_cannot_be_written_is_reported_not_raised` (`FileNotFoundError`):
  `3 failed, 3 passed` (two of the three were slips in the new tests). Green: see the line below.
- `poe check`: `1258 passed in 36.39s`, coverage 100%.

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
- FINDING-2 (6 Nov, review): `--metrics-out` pointing into a missing folder raised
  `FileNotFoundError` out of `main` (a traceback, and the run's exit code lost) although the run
  itself had finished. `_report_metrics` now catches `OSError` and prints
  `metrics: could not write PATH: <reason>` to stderr; the exit code is the run's.
- FINDING-3 (6 Nov, local-model run): the test suite reads the developer's `.env`. With
  `AUDITOR_AI_LLM_BACKEND=local` and a model tag set there, three tests that expect the default
  backend (`test_cli.py::test_backend_none_names_the_variable`,
  `test_cli.py::test_backend_local_without_a_model_names_the_variable`,
  `test_evals.py::test_local_without_any_model_exits_3`) build a real `LocalClient` and send the
  fixture's account names to the model on 127.0.0.1:11434 (ten requests of about 394 s each
  from the eval test alone). CI has no `.env`, so it never saw this. Not fixed in this commit
  (docs only): the fix belongs in PR E as a conftest fixture that clears the `AUDITOR_AI_`
  environment and sets `env_file` to `None` for every test, with a regression test that a
  `.env` selecting the local backend changes nothing. Until then, run `uv run poe check` with
  `.env` moved aside.

## QUESTIONS FOR ZEINA

- QUESTION-1: pre-existing and unchanged: `main` prints `IngestError` and `error:` messages to
  stderr, and an ingest error can name a row's account code or amount (`duplicate account code
  ...`, the unbalanced totals). That is the operator's own terminal, not a log, and it predates
  this increment; the new module docstring now says so. Keep it (the operator needs the row), or
  move those messages to stdout with the report?
- QUESTION-2: `BatchMetrics.model` is the model name the local server returns, unbounded text
  that reaches the log, the metrics file and `/api/metrics`. Not account data. Cap it (say 100
  characters) in `LocalClient`, or leave it?

## COMMANDS FOR ZEINA

The summary line on the synthetic fixture with the local model (Ollama running,
`AUDITOR_AI_LOCAL_LLM_MODEL` in `.env`), plus the metrics file:
```
AUDITOR_AI_LLM_BACKEND=local uv run auditor-ai run data/synthetic/tb_small_usd.csv --client demo --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD --agent --metrics-out out/metrics.json
```
Prefix `AUDITOR_AI_LOG_LEVEL=INFO` to also see the `batch` and `run_summary` JSON records. In the
browser: `serve ... --agent`, then
`curl -H "X-Review-Token: <token from the URL>" http://127.0.0.1:8765/api/metrics`.

## PR TEXT

**Observability: per-batch latency, tokens, tool failures and structured run log** (PR D,
`inc5c-observability` into `main`).

**What changed.** The course asks for logs and traces across model interactions and for
latency, token, cost, tool-failure and retry metrics; the evals had them, production runs did
not. Now `src/auditor_ai/observability/` (standard library only, ADR 0008) holds one
`BatchMetrics` per model request (latency, tokens charged, outcome, retries, backend, model,
prompt version, span id) under one trace id per agent run, and a `RunMetrics` that derives
p50/p95 latency, token totals, tool failures and cost in `Decimal`. The mapping agent records
them; `run`, `review` and `serve` end with one summary line on stderr and write `--metrics-out
PATH` as JSON when asked; the `auditor_ai` JSON logger emits one `batch` and one `run_summary`
record at INFO (default level WARNING, so an ordinary run logs nothing); the eval report and
summary gain p50/p95 latency and tool failures from the same records (no second measurement);
`GET /api/metrics` returns the run's metrics behind the token and origin guard. The token price
table moved from `evals/clients.py` to `observability/pricing.py` (re-exported, tests unchanged)
so production never imports `evals`.

**The rule this increment is about.** No account code, name, amount, rationale, client id or
file name can reach stderr, the metrics file, the eval report or the route. Two mechanisms,
both tested: the metrics dataclasses have no field that could hold one, and the log formatter
emits only keys in `ALLOWED_KEYS` (built from those dataclasses), dropping everything else
(`test_the_formatter_drops_every_key_that_is_not_allowed`: a record with `code`, `name`,
`debit`, `client_id`, `reason` loses all five). The CLI test reads stderr and the metrics file
and asserts none of the fixture's 19 codes, its entity, an amount, the client id or the file
name appears. `test_amounts_never_reach_the_model` is unchanged. Failure-matrix rows 39 and 40.

**Tests.** `main` before: `1220 passed`. This branch: `1258 passed`, coverage 100%.
No new dependency.

**Try it on the synthetic fixture** (the agent needs a backend; with Ollama running and
`AUDITOR_AI_LOCAL_LLM_MODEL` set in `.env`):
```
AUDITOR_AI_LLM_BACKEND=local uv run auditor-ai run data/synthetic/tb_small_usd.csv --client demo --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD --agent --metrics-out out/metrics.json
```
The last stderr line is the summary (`agent: 19 accounts, ... trace <id>`); add
`AUDITOR_AI_LOG_LEVEL=INFO` to see the JSON records; `out/metrics.json` carries the same trace id.
With `serve ... --agent`, `curl -H "X-Review-Token: <token>" http://127.0.0.1:8765/api/metrics`
returns the same JSON.

**Docs.** `docs/observability.md`, ADR 0008 (why stdlib now; the Langfuse/OTel hook point is a
second handler on the logger or a callback after `AgentProposer._measure`), failure-matrix rows
39 and 40, roadmap step 10 and increment 5c, CLAUDE.md Layout line, README "What a run measures".

**What Zeina must do herself.** Read `observability/log.py` line by line (`ALLOWED_KEYS` and
`JsonFormatter.format` are the answer to "how do you know a trace never leaks an account"); run
the summary line once with `--agent` on the local model and keep the output for the poster
(Ollama was not running during this build, so no live line is in the log); answer
ASSUMPTION-1 to ASSUMPTION-8 in `docs/increments/obs-log.md` if any is wrong.

## DONE LIST (6 Nov 2026)

1. PRs merged: PR B #32 (increment 4, 1145 tests on main), PR C #36 (increment 5, 1220), PR D #37 (observability, 1258).
2. Serve: `uv run auditor-ai serve data/synthetic/tb_small_usd.csv --client demo --reviewer "Zeina" --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD` (prints `Review queue: http://127.0.0.1:8765/#token=...`).
3. Summary line with backend local on the synthetic fixture: done on 6 Nov, see 7 (the command is under COMMANDS FOR ZEINA; the shape is `agent: 19 accounts, P proposed, A abstained, U unproposed, p50 Xs, p95 Ys, tokens I/O, tool failures F, cost 0.0000, trace <id>`).
4. Zeina: the 10-minute click-through of week-plan Step B4 on the synthetic fixture (findings back as `inc5(fix)` commits).
5. Zeina: Audit B (Step B5) and Audit C (Step B9) prompts; read `observability/log.py` line by line before the demo.
6. Zeina: the poster (Step C1), with one real summary line from a local `--agent` run as the AgentOps screenshot.
7. Poster evidence line (6 Nov 2026; qwen2.5:7b-instruct through Ollama 0.23.2 on 127.0.0.1:11434;
   CPU, 32 GB RAM, no GPU; `.env` from `.env.example` with backend `local` and that model tag):
   `agent: 19 accounts, 19 proposed, 0 abstained, 0 unproposed, p50 394.05s, p95 394.05s, tokens 2005/1170, tool failures 0, cost 0.0000, trace 6c1f4d60aac74612bcad8aebeb933790`
   One request for the 19 accounts; the model runs at about 8 output tokens/s here, so the run
   needed `AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=560` on the command line (the 300 s default timed
   out: `outcome timeout, tool failures 1`). An earlier attempt failed with `outcome connection`
   because the Ollama server was not started (`ollama list` reads the model store without it;
   `ollama ps` starts it). Exit code 1 is expected: all 19 mappings are `needs_review`, so the
   `mappings_final` gate blocks the draft until the review.
