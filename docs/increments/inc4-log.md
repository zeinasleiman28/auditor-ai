# Increment 4 log: the local model becomes the production path

Spec: [inc4-5-prompt.md](inc4-5-prompt.md) (steps 0 to 13). Background: [inc4-plan.md](inc4-plan.md).
Branches: step 1 on `fix/increment-3-prereqs`, steps 2 to 13 on `inc4-local-model` (based on it).
Commits: `inc4(step N): <what>`, one per step, each after `uv run poe check` and
`git ls-files data/private evals/results .env` (must print nothing).

## PLAN

Written once, 30 Oct 2026, before any code. Every step below is offline (no model call) except the
live half of step 12. Baseline on `fix/increment-3-prereqs`: 1,021 tests collected, 1,015 green and
the 6 uncommitted step 1 tests red; `main` is 971 green.

### Revision (2 Nov 2026, evening, after PR A; `week-plan.md` step A3)

- State: PR A (#31, `fix/increment-3-prereqs`) is merged; `main` = `66a11fb`, clean tree,
  `1027 passed in 10.05s` (`uv run pytest -q --no-cov`). Branch `inc4-local-model` is cut from
  `main`. Steps 0 to 3 are complete (commits `0795ac6`, `ce4f40d`, `263532d`, `6ae1c2d`, `a99e3e5`);
  this run starts at step 4. The test baseline is now 1,027 (replaces ASSUMPTION-4).
- Answers: `LOCAL_SERVER_IS_RUNNING_NOW` = yes (Ollama 0.23.2 answers on `127.0.0.1:11434`);
  `MACHINE` = Intel Core Ultra 7 155H (16c/22t), 31.4 GB RAM, Intel Arc iGPU (no dedicated VRAM;
  Ollama runs on CPU); `LOCAL_MODELS_TO_EVALUATE` = **none yet**: `/api/tags` lists no model, see
  ASSUMPTION-1 (revised) and Q5.
- Steps to build: 4, 5, 6, 7, 8, 9, 10, 11, 12 (live half only once a tag exists), 13, the
  fresh-context review, READY FOR PR, STOP 2. Increment 5 is not started in this run.
- Live server needed per step: 4 no · 5 no · 6 no · 7 no · 8 no (fake opener) · 9 no (fake opener)
  · 10 no (fake client) · 11 no · 12 offline half no, live half yes · 13 no.
- The five tests Audit A looks for, by name:
  1. host-guard refusal: `tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request`
  2. backend none, exit 3: `tests/unit/test_cli.py::test_backend_none_names_the_variable`
  3. exactly one request: `tests/unit/test_local_client.py::test_exactly_one_request_per_complete`
     (parametrised over success, 404, timeout, refused connection, non-JSON body, truncation)
  4. import direction: `tests/unit/test_local_client.py::test_the_mapping_package_never_imports_evals`
     (static, over `src/auditor_ai/mapping`), next to the existing
     `tests/unit/test_synthetic_isolation.py::test_no_production_module_imports_the_synthetic_package`
  5. no float in cost: `tests/unit/test_evals.py::test_cost_is_decimal_never_float` (see Q4)
- Files this run touches. Production: `src/auditor_ai/config.py`, `src/auditor_ai/netguard.py`
  (new), `src/auditor_ai/mapping/local_client.py` (new), `src/auditor_ai/mapping/factory.py` (new),
  `src/auditor_ai/mapping/__init__.py` (exports `LocalClient`; the factory is not re-exported, so
  importing the package never loads the SDK), `src/auditor_ai/cli.py`. Evals:
  `src/auditor_ai/evals/clients.py`, `src/auditor_ai/evals/runner.py`. Tests:
  `tests/unit/test_config.py`, `test_netguard.py` (new), `test_local_client.py` (new),
  `test_factory.py` (new), `test_cli.py`, `test_evals.py`. Docs: `docs/adr/0006-local-model-is-the-production-path.md`
  (new), `docs/eval-results.md` (new), `docs/failure-matrix.md`, `docs/roadmap.md`,
  `docs/firm-deployment.md` (new), `README.md`, `CLAUDE.md`, `.env.example` (the six new
  variables, so the firm's `.env` can be copied from it), this log, `docs/week-plan.md` (status).
- Step details that change against the 30 Oct text: step 10 adds the Decimal cost (Q4); step 11's
  rows are 26 to 30 (step 2 took row 25); step 12's live half runs only after Q5 is answered, and
  its commands use the settings in ASSUMPTION-7.

### STEP 0: logs and spec in the repo (done, this commit)
- Files: `docs/increments/inc4-log.md`, `inc5-log.md`, `inc4-plan.md` (copy of the 26 Oct plan),
  `inc4-5-prompt.md` (the prompt's increment sections).
- State check pasted under STEP LOG.

### STEP 1 (done, PR A): abstentions as their own eval bucket (`fix/increment-3-prereqs`)
- `src/auditor_ai/evals/metrics.py`:
  `FixtureScore.abstained: int`; properties `abstention_rate` (abstained / accounts, None when 0
  accounts) and `review_load` ((reviewed + abstained + unproposed) / accounts);
  `score_fixture(name, truth, acceptable, triaged, rare, abstained: AbstractSet[str] = frozenset())`;
  a code both decided and abstained raises `ValueError` containing "buckets"; an abstained code
  outside the truth is ignored; `unproposed` becomes accounts with neither a decision nor an
  abstention. `Totals` gains `abstained` and the same two properties; `totals()` sums it.
- `src/auditor_ai/evals/runner.py`: `run_fixture` passes `{a.code for a in result.abstained}`;
  `EvalReport.to_dict` adds `abstained`, `abstention_rate`, `review_load` to `totals`;
  `print_summary` prints `  abstained           <pct> (<n>/<accounts>)`, `  review load         <pct>`
  and keeps `  unproposed          <n>`.
- Tests: the six red tests in `tests/unit/test_evals.py` (already written) go green; no other test
  changes.

### STEP 2 (done, PR A): `PromptError` is caught; settings reach the prompt
- `src/auditor_ai/cli.py::main`: `PromptError` joins the `except` tuple (exit 3, `error: ...`).
- `src/auditor_ai/evals/runner.py::main`: same, exit 3.
- `src/auditor_ai/mapping/agent.py`: `AgentProposer` gains the field `prompt: PromptSpec | None = None`;
  `create()` loads it once with `default_prompt(taxonomy, s)`; `propose_accounts` calls
  `system_prompt(self.taxonomy, self.rules, self.prompt)`.
- `runner.py`: `Harness` gains `prompt: PromptSpec`; `run_fixture` passes it to `AgentProposer`;
  `prompt_sha256` hashes `system_prompt(taxonomy, rules, default_prompt(taxonomy, s))`.
- Tests: `tests/unit/test_cli.py::test_a_broken_prompt_file_is_a_usage_error` (a tmp taxonomy dir
  with a broken `prompts/mapping.yaml`, `run --agent` with the fake adapter: exit 3, `error:` on
  stderr, no `Traceback` anywhere); `tests/unit/test_evals.py::test_a_broken_prompt_file_exits_3`
  and `::test_run_evals_reads_the_prompt_from_the_configured_taxonomy_dir` (a prompt file whose
  0.9 anchor meaning is a distinctive sentence; the fake client asserts that sentence is in the
  system prompt it receives).

### STEP 3 (done, PR A): abstention through the CLI; prompt digest pinned
- No production change expected. (6) `tests/unit/test_cli.py::test_review_shows_the_abstention_reason`
  (fake adapter abstains on one account; `review` prints `the model abstained: <reason>` and exits
  `EXIT_BLOCKED`) and `::test_run_counts_the_abstention` (`1 abstention(s)`). Both inject the fake
  through `adapter_module.AnthropicClient.from_settings` as today; step 9 moves them to the factory.
- (7) `tests/unit/test_prompts.py`: `PROMPT_DIGESTS = {PROMPT_VERSION: "<sha256>"}` over
  `system_prompt(taxonomy, rules) + "\n" + json.dumps(response_schema(["1000", "2000"],
  sorted(leaf_ids)), sort_keys=True)`; `test_prompt_text_and_schema_are_pinned_to_the_version`
  fails with "bump PROMPT_VERSION" when either changes. The command used is pasted in STEP LOG.

### STEP 4: settings
- `src/auditor_ai/config.py`: `llm_backend`, `local_llm_base_url`, `local_llm_model`,
  `local_llm_timeout_seconds`, `local_llm_api`, `eval_machine`, exactly as decided, with docstrings.
- Tests in `tests/unit/test_config.py`: `test_local_model_defaults`, `test_local_fields_load_from_a_dotenv_file`
  (a tmp `.env` with the six fields, `Settings(_env_file=path)`), `test_local_timeout_override`,
  `test_unknown_backend_is_rejected`. See FINDING-1 for the "but not the key" half.

### STEP 5: netguard
- `src/auditor_ai/netguard.py::host_kind(url: str) -> Literal["loopback", "private", "public", "name", "invalid"]`
  with `ipaddress` and `urllib.parse` only; never resolves a name.
- `tests/unit/test_netguard.py::test_host_kind[...]`, parametrised with every URL in the spec.

### STEP 6: the client moves to production code
- `src/auditor_ai/mapping/local_client.py`: `LocalClient` (frozen dataclass: `base_url`, `model`,
  `timeout_seconds=300.0`, `max_output_tokens=8000`, `api="openai"`), `from_settings`,
  `complete`; `_http_only_opener`, `_HTTP_ONLY`, `_reply`, `_usage` move here. `__post_init__`
  checks the scheme only (step 7 adds the host guard).
- `src/auditor_ai/evals/clients.py`: imports `LocalClient`; `OpenAICompatibleClient = LocalClient`
  with the one-release comment. `src/auditor_ai/mapping/__init__.py` exports `LocalClient`.
- Tests: `tests/unit/test_local_client.py` (the copied client tests, against `LocalClient`, plus
  `test_from_settings_without_a_model_names_the_variable`); the existing tests in
  `tests/unit/test_evals.py` keep passing with one edit, see ASSUMPTION-2; the output of
  `grep -rn "evals" src/auditor_ai/mapping` (nothing) is pasted.

### STEP 7: host guard in the client
- `LocalClient.__post_init__` calls `host_kind` and raises `LLMError(CLIENT_ERROR, "<host> is not
  local; allowed: localhost, 127.0.0.0/8, ::1, 10/8, 172.16/12, 192.168/16")` unless loopback or
  private.
- Tests: `tests/unit/test_local_client.py::test_local_hosts_construct[...]`,
  `::test_non_local_hosts_are_refused_before_any_request[...]` (a fake opener counts zero calls).

### STEP 8: native Ollama shape
- `LocalClient.complete` with `api="ollama"`: `POST {base without /v1}/api/chat`, body
  `{model, messages, stream: false, format: <schema>, options: {temperature: 0, num_predict: N}}`;
  text from `message.content`; usage from `prompt_eval_count` / `eval_count`; `done_reason ==
  "length"` is `TRUNCATED` with usage.
- Tests (both shapes, fake opener): exact URL and whole body dict; reply; usage; truncation; 404 is
  `CLIENT_ERROR` whose message is "model <tag> not found; run `ollama pull <tag>`"; refused
  connection is `CONNECTION`; timeout is `TIMEOUT`; non-JSON body is `INVALID_JSON`; exactly one
  request per `complete()` in every case.

### STEP 9: factory and CLI
- `src/auditor_ai/mapping/factory.py::make_llm_client(settings=None) -> LLMClient`: none raises
  `LLMError(DISABLED, ...)` naming `AUDITOR_AI_LLM_BACKEND`; local returns
  `LocalClient.from_settings`; anthropic imports the adapter inside the branch.
- `cli._agent_decisions` uses the factory (an `LLMError` is still a `UsageError`, exit 3).
- `docs/adr/0006-local-model-is-the-production-path.md` is started here with the behaviour change
  (`--agent` now needs `AUDITOR_AI_LLM_BACKEND`); step 13 completes it.
- Tests: the existing CLI agent tests gain only `monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND",
  "anthropic")` (including `test_agent_off_by_default_is_a_clear_usage_error`, which keeps asserting
  the cloud-switch text); new `test_backend_none_names_the_variable`,
  `test_backend_local_without_a_model_names_the_variable`,
  `test_backend_local_proposes_through_a_fake_server` (run output and review screen);
  `tests/unit/test_factory.py`: each branch, and a fresh subprocess asserting `"anthropic" not in
  sys.modules` after `import auditor_ai.mapping.factory`.

### STEP 10: eval runner
- `runner.py`: `--client local` reads `local_llm_base_url` / `local_llm_model` when `--base-url` /
  `--model` are omitted (exit 3 naming `AUDITOR_AI_LOCAL_LLM_MODEL` when neither gives a model);
  `--smoke` sends two invented accounts (ASSUMPTION-5) and prints served model, `PROMPT_VERSION`,
  `local_llm_api`, `schema accepted: yes/no`, latency in seconds; exit 1 on a schema failure before
  the eval loop. `EvalReport` gains `local_llm_api: str | None` and `machine: str`.
  `--client prior-year` is added for the offline baseline row (ASSUMPTION-3).
- Cost in Decimal (added 2 Nov, Q4): `Price` fields, `cost_usd`, `FixtureRun.cost_usd` and
  `EvalReport.total_cost_usd` become `Decimal` (`Decimal | None` where None means "no price");
  `to_dict` writes them as strings; `PRICES_PER_MILLION["local"] = Price(0, 0)` and
  `run_fixture` prices `--client local` under the key `local`, so the table shows `0.00 (local)`
  whatever the tag. Evals-only change; no production module reads a cost.
- Tests: `test_smoke_stops_on_a_schema_failure` (fake client counts one request),
  `test_report_records_local_api_and_machine`, `test_local_without_any_model_exits_3`,
  `test_prior_year_row_is_reproducible`, `test_cost_is_decimal_never_float` (`cost_usd` returns a
  `Decimal`; the report JSON carries cost as a string; the existing cost assertions move from
  `pytest.approx` to exact `Decimal` equality).

### STEP 11: failure-matrix rows 26 to 30
- `docs/failure-matrix.md`: local server down; model not pulled; schema ignored or rejected;
  non-local URL refused; slow model (timeout, one request, no retry). Each names a step 5 to 10 test.

### STEP 12: eval results
- Offline now: `uv run poe eval` (oracle) and `auditor-ai-eval --client prior-year`;
  `docs/eval-results.md` with those two rows filled and the local rows "pending: run the commands
  in docs/increments/inc4-log.md". Live half: skipped (ASSUMPTION-1); exact commands under
  COMMANDS FOR ZEINA.

### STEP 13: docs, review, STOP 2
- ADR 0006 completed; README "Run with a local model"; `docs/roadmap.md` "Increments after step 9";
  `docs/firm-deployment.md`; CLAUDE.md Layout lines. Then the fresh-context review, `inc4(review)`
  commits, PR TEXT, "READY FOR PR".

### Options not taken
- Keeping `_HTTP_ONLY` in `evals/clients.py` so the old tests stay byte-identical: it would make
  production code read a name from the evals package (import direction reversed). Rejected.
- A retry loop in `LocalClient`: the decision says one request per batch. Not added.
- A default local model tag: fail closed instead (decision).

## STEP LOG

### STEP 0 (30 Oct 2026)
State check, as found:
```
$ git branch --show-current
fix/increment-3-prereqs
$ git log --oneline main..HEAD
e85cc9f fix(mapping): make the abstention reason a Rationale, like every mapping rationale
9ffd716 fix(mapping): charge every request that left the process, real usage or worst case
9eabb2d fix(mapping): send only the JSON Schema subset the structured-outputs API supports
$ git status --short
 M tests/unit/test_evals.py
?? AUDIT-haiku.md
?? AUDIT.md
?? "Claude outputs/"
$ git rev-parse --short main
b03f4bd
$ ls docs/increments src/auditor_ai/mapping/local_client.py src/auditor_ai/netguard.py \
     src/auditor_ai/mapping/factory.py src/auditor_ai/web
(none exist)
$ grep -n "llm_backend\|local_llm" src/auditor_ai/config.py
(nothing)
$ uv run pytest -q --no-cov -p no:cacheprovider
6 failed, 1015 passed in 15.76s      # the 6 are the uncommitted step 1 tests
```
Matches the prompt's description. Nothing differs.

### STEP 1 (2 Nov 2026): `ce4f40d` feat(evals): count abstentions as their own bucket
- `FixtureScore` and `Totals` gain `abstained`, `abstention_rate`, `review_load`; `score_fixture`
  takes `abstained` (keyword-only) and raises "buckets" for a code both decided and abstained;
  `unproposed` no longer includes abstentions (`metrics.py`, the only place it was miscounted).
- The lint fix (missing `print_summary` import, one long line) went in the same commit: a lint-only
  commit would have carried the six red tests and broken "green before every commit".
- See FINDING-2. 1,021 passed.

### STEP 2 (2 Nov 2026): `263532d` fix: handle PromptError in CLI and eval runner
- As planned. Prompt digest checked before and after the change: system prompt
  `b38df909…` (byte-identical to `main`) and prompt + schema `2949ba95…`, both unchanged.
- Failure-matrix row 25. 1,024 passed.

### STEP 3 (2 Nov 2026): `6ae1c2d` test(cli): abstention path; `a99e3e5` feat: pin prompt version
- (6) `test_run_counts_the_abstention`, `test_review_shows_the_abstention_reason`: a fake that
  abstains on the first account and proposes for the other 18. No production change was needed.
- (7) `PROMPT_DIGESTS = {"3": "2949ba95…"}` in `tests/unit/test_prompts.py`. `main` is still v2
  (`c9a77ee4…`); v3 exists because 9eabb2d changed the schema. Digest command, run from the repo
  root: `uv run python <script>` computing
  `sha256(system_prompt(IFRS, rules) + "\n" + json.dumps(response_schema(["1000", "2000"], leaves),
  sort_keys=True))`, the same formula the test uses. The test was shown to fail when the schema
  gains one key in memory. 1,027 passed.

### STEP 4 (2 Nov 2026): inc4(step 4): local model settings
- Six fields in `config.py` as decided, with docstrings; the same six in `.env.example`.
- Red: `6 failed, 13 passed in 0.53s` (`tests/unit/test_config.py`). Green: `19 passed in 0.21s`.
  `test_unknown_backend_is_rejected` also covers an unknown `local_llm_api` and a zero timeout.

### STEP 5 (2 Nov 2026): inc4(step 5): host guard
- `src/auditor_ai/netguard.py::host_kind`, standard library only, never resolves a name. The
  networks are listed explicitly; `ipaddress.is_private` was tried first and rejected because it
  also accepts documentation (2001:db8::/32), benchmarking and carrier-grade NAT ranges the
  decision never named.
- Red: `1 error in 1.68s` (module missing). Green: `26 passed in 0.07s`
  (`tests/unit/test_netguard.py`, 25 URLs plus a test that `socket.getaddrinfo` is never called).

### STEP 6 (2 Nov 2026): inc4(step 6): the local client moves to mapping
- `src/auditor_ai/mapping/local_client.py::LocalClient` is the former `OpenAICompatibleClient`
  with `from_settings`, `api`, the 300 s default and the http(s) check at construction (the
  existing ftp test still passes, since it constructs inside `pytest.raises`). The opener,
  `_reply` and `_usage` moved with it; `evals/clients.py` keeps `OpenAICompatibleClient =
  LocalClient` with the one-release comment. `mapping/__init__.py` exports `LocalClient`.
- The one edit to `tests/unit/test_evals.py` (ASSUMPTION-2): `clients_module` now names
  `auditor_ai.mapping.local_client`, so the four opener patches reach the client.
- Red: `1 error in 0.29s` (`LocalClient` not exported). Green: `73 passed in 8.53s`
  (`test_local_client.py`, `test_evals.py`, `test_synthetic_isolation.py`).
  `grep -rn "evals" src/auditor_ai/mapping` → nothing. Audit test 4 exists:
  `test_local_client.py::test_the_mapping_package_never_imports_evals`.

### STEP 7 (2 Nov 2026): inc4(step 7): host guard in the client
- `LocalClient.__post_init__` calls `host_kind` and raises `CLIENT_ERROR` "<host> is not local;
  allowed: …" unless loopback or private. The message carries the hostname only, never the path.
  `from_settings` inherits it. No override setting.
- Red: `8 failed, 26 passed in 0.59s`. Green: `34 passed in 0.13s`. Audit test 1 exists:
  `test_local_client.py::test_non_local_hosts_are_refused_before_any_request` (six URLs; the fake
  opener records zero calls).

### STEP 8 (2 Nov 2026): inc4(step 8): native Ollama shape
- `LocalClient.complete` branches on `api`: `ollama` posts `{base without /v1}/api/chat` with
  `{model, messages, stream: false, format: <schema>, options: {temperature: 0, num_predict}}`,
  reads `message.content`, `prompt_eval_count` / `eval_count`, and `done_reason == "length"` is
  `TRUNCATED` with usage. Both shapes: HTTP 404 is `CLIENT_ERROR` "model <tag> not found; run
  `ollama pull <tag>`". Still one request per call; the exception path has no loop.
- Red: `8 failed, 55 passed in 0.37s`. Green: `63 passed in 0.24s`. Audit test 3 exists:
  `test_local_client.py::test_exactly_one_request_per_complete` (7 outcomes × 2 shapes).

### STEP 9 (2 Nov 2026): inc4(step 9): backend selector in the CLI
- `src/auditor_ai/mapping/factory.py::make_llm_client`; `cli._agent_decisions` calls it (an
  `LLMError` is still a `UsageError`, exit 3). The adapter import sits inside the `anthropic`
  branch; `mapping/__init__.py` does not re-export the factory, so the isolation tests hold.
- ADR 0006 started (`docs/adr/0006-local-model-is-the-production-path.md`), with the behaviour
  change: `--agent` on the cloud now needs `AUDITOR_AI_LLM_BACKEND=anthropic` as well.
- The eight existing adapter tests in `tests/unit/test_cli.py` gained exactly
  `monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")` (one gained the `monkeypatch`
  parameter to hold it); `test_agent_off_by_default_is_a_clear_usage_error` still asserts the
  cloud-switch text. Their fake `from_settings` still works because the factory imports the
  same class object the tests patch.
- Red: `4 failed, 31 passed in 6.47s` (`test_cli.py`), `1 error in 3.96s` (`test_factory.py`).
  Green: `49 passed in 7.25s` (`test_cli.py`, `test_factory.py`, `test_synthetic_isolation.py`).
  Audit test 2 exists: `test_cli.py::test_backend_none_names_the_variable`. The fresh-subprocess
  SDK check is `test_factory.py::test_importing_the_factory_does_not_load_the_sdk`.

### STEP 10 (2 Nov 2026): inc4(step 10): eval runner on the local settings
- `--client local` builds its client through the factory from a copy of the settings with
  `--model` / `--base-url` applied when given; with neither a model flag nor
  `AUDITOR_AI_LOCAL_LLM_MODEL` it exits 3 naming both. `--smoke` sends two invented USD accounts
  (`512` bank, `701` sales; ASSUMPTION-5) and prints served model, `PROMPT_VERSION`,
  `local_llm_api`, `schema accepted yes/no (<kinds>)`, latency; exit 1 on no, and no report.
  `--client prior-year` (ASSUMPTION-3) saves the 2024 truth, proposes 2025 with
  `PriorYearProposer`, triages and scores: 1 unproposed (the new loan), 0 undetected.
- `EvalReport` gains `local_llm_api` and `machine`; `Harness` gains `priced_as`.
- Cost is `Decimal` end to end (Q4): `Price`, `cost_usd`, `FixtureRun.cost_usd`,
  `EvalReport.total_cost_usd`; the JSON writes cost as text; `PRICES_PER_MILLION["local"]` is
  zero, so every local row costs `0`, whatever the tag.
- Tests edited on purpose: `test_cost_from_prices` (`pytest.approx` → exact `Decimal`),
  `test_oracle_scores_perfectly…` (`0.0` → `Decimal("0")`), `test_command_runs_a_local_model`
  (local cost is now `"0"`, not `None`), and `test_local_needs_a_model` renamed to the planned
  `test_local_without_any_model_exits_3` with the new message. None was weakened; each asserts
  the decided behaviour.
- Red: `10 failed, 47 passed in 10.23s`. Green: `57 passed in 17.83s`. Audit test 5 exists:
  `test_evals.py::test_cost_is_decimal_never_float`.

### STEP 11 (2 Nov 2026): inc4(step 11): failure-matrix rows 26 to 30
- Rows: local server down, model not pulled, schema ignored or rejected, non-local URL
  refused, slow model. Every row names tests from steps 5 to 10.
- One named test did not exist and was written: `tests/unit/test_cli.py::test_local_server_down_leaves_every_account_unproposed`
  (`1 passed` on first run: the behaviour existed, the row needed a name).

### STEP 12 (2 Nov 2026): inc4(step 12): eval results, offline rows
- `docs/eval-results.md` with the oracle row (`accuracy 100.0% (109/109)`, 0 undetected, review
  load 100%) and the prior-year row (`90.9% (10/11)`, 1 unproposed, 0 undetected), both at cost
  `0` and 0 tokens, from `evals/results/oracle-inc4.json` and `prior-year-inc4.json` (gitignored).
- Live half not run: `GET /api/tags` on loopback was refused at this step (Ollama stopped since
  the morning probe) and no model is pulled (Q5). The local row is "pending" with the exact
  commands under COMMANDS FOR ZEINA. Nothing was sent anywhere.
- Dates: the step entries above said 3 Nov; the session ran on the evening of 2 Nov (the
  reports and commits are stamped 2 Nov UTC). Corrected in this commit.

### STEP 12, live half (5 Nov 2026): inc4(review): fill eval rows for qwen2.5:7b-instruct
- Pulled `qwen2.5:7b-instruct` (4.7 GB) after one transient DNS failure (FINDING-4). Smoke:
  schema accepted on the OpenAI shape. Full run with batch size 10, timeout 900 s:
  ```
  Eval: local (qwen2.5:7b-instruct) on 10 fixtures, 109 accounts
    accuracy            89.9% (98/109)
    rare-line accuracy  100.0% (3/3)
    review rate         100.0%; for cause 76.6%
    undetected errors   0 (target 0)
    abstained           1.8% (2/109)
    review load         100.0%
    unproposed          0
    confidence 0.5-0.7: 68.8% of 16
    confidence 0.9-1.0: 95.6% of 91
    truth through gates: 8 ready, 2 blocked
    tokens 23640 in / 6425 out (thinking 0, cache read 0), cost $0.0000, 1353.20s
  ```
  14 batches; per-batch latency p50 81 s, p95 124 s (per-fixture seconds / batches: the report
  records seconds per fixture, not per request). Report in `evals/results/` (gitignored).
- `docs/eval-results.md` local row filled; reading rewritten (points 4 to 7). Poster numbers:
  abstention 1.8%, review load 100% (about 33 min per 100 accounts at 20 s per item).
- `docs/week-plan.md` A6 and A7 rows updated. Audit A (`inc4-audit.md`): all 8 items PASS.

### STEP 13 (2 Nov 2026): inc4(step 13): docs
- ADR 0006 completed with the trade-off table; README "Run with a local model";
  `docs/roadmap.md` "Increments after step 9" (1–3 done, 4 done, 5 next, 5b and 6 planned) and
  the step 7 result updated; `docs/firm-deployment.md` (ten numbered steps for the firm's
  Windows machine); CLAUDE.md Layout lines for `netguard.py`, `mapping/local_client.py`,
  `mapping/factory.py` and the backend settings.

### REVIEW (2 Nov 2026): inc4(review): fresh-context findings
A read-only subagent answered the five questions over `git diff main...inc4-local-model`:
1. Client data to a non-local host with `llm_backend=local`: **none**. Both paths (CLI and eval)
   reach `LocalClient.__post_init__` before a socket; the opener has no redirect handler and no
   proxy handler (verified against a local 302 and `HTTP_PROXY`); IPv4-mapped and link-local
   IPv6, `127.1`, `0x7f000001`, userinfo tricks are all refused or fail to resolve.
2. Model call with `llm_backend=none`: **none in the CLI**. `auditor-ai-eval --client local|
   anthropic` picks the backend from its flag and does not read the setting; by design for an
   evals-only command, now stated in ADR 0006.
3. Float near money or cost: **none** (hits are seconds, rates and docstrings; grep pasted in
   the review).
4. Hollow tests: **none**. Two gaps closed here: the opener's redirect/proxy refusal is now
   asserted (`test_the_real_opener_follows_no_redirect_and_uses_no_proxy`) and the runner
   refuses a non-local `--base-url` with exit 3 and zero requests
   (`test_local_refuses_a_non_local_base_url`). Failure-matrix row 29 names both.
5. Production imports of evals/synthetic: **none** outside those two packages.
Noted, not changed: `EXIT_SMOKE_FAILED` and `EXIT_UNDETECTED` are both 1 (the spec says exit 1);
the scheme check is case-sensitive (fail-closed); a 3xx reply reads `HTTP 302` (safe, terse).
Green: `1145 passed`, 100%.

## ASSUMPTIONS

- ASSUMPTION-1 (revised 2 Nov): the server answers (`GET /api/tags` on loopback, read-only: Ollama
  0.23.2, zero models) and the machine is known, but no model tag was given and none is pulled.
  Nothing is pulled by the agent (CLAUDE.md: ask before installing). Step 12's live half waits for
  a tag from Zeina (Q5); until then it is skipped, the offline rows are filled, and the exact
  commands are under COMMANDS FOR ZEINA. No tag is guessed and nothing is sent anywhere.
- ASSUMPTION-2: the local-client tests in `tests/unit/test_evals.py` monkeypatch
  `auditor_ai.evals.clients._HTTP_ONLY`. After step 6 the opener lives in
  `auditor_ai.mapping.local_client`, so a patch on the evals module no longer reaches the client and
  those tests would open real sockets. "Unchanged" cannot hold for them; the one edit is the patch
  target (`local_client_module._HTTP_ONLY`). Their copies in `test_local_client.py` are the lasting
  tests.
- ASSUMPTION-3: the "prior-year (two-year fixture)" row of the eval table is produced by
  `auditor-ai-eval --client prior-year`: 2024 truth saved as a `ClientMappings` set, the
  `PriorYearProposer` run on the 2025 TB, triaged and scored against the 2025 truth, exactly as
  `tests/integration/test_prior_year_reuse.py` does. Tokens and cost are zero; latency is the
  proposer's wall clock. No new module.
- ASSUMPTION-4 (superseded 2 Nov): the baseline is 1,027 green on `main` after PR A; "final count
  ≥ 971 + new tests" is read against 1,027.
- ASSUMPTION-5: the smoke test's two accounts are invented in code (a bank account in debit and a
  sales account in credit, USD) inside a two-row balanced TB, so `AgentProposer.propose_accounts`
  runs unchanged. The served model name comes from the `LLMReply` through a thin recording wrapper
  in the runner.
- ASSUMPTION-6: `AgentProposer` gains an optional `prompt` field (step 2). It is the smallest change
  that lets `create()` honour the `Settings` it is given; direct constructors (the eval harness)
  pass the spec explicitly.
- ASSUMPTION-7: on this machine a 7B model runs on the CPU (the Arc iGPU has no dedicated VRAM and
  Ollama does not use it by default), so one 40-account batch can take minutes. The code defaults
  stay as decided (timeout 300 s, batch 40); the live commands for step 12 set
  `AUDITOR_AI_LLM_BATCH_SIZE=10` and `AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=900` so a slow answer
  is not read as a failure. Batch size is a run setting, so the metrics are comparable; the
  smaller batch is recorded in the report's `settings`.
- ASSUMPTION-8: whether a given model honours the OpenAI `response_format` shape through Ollama's
  `/v1` is not known in advance; `--smoke` decides it per model and the answer is a FINDING, as the
  decision says. The default `local_llm_api=openai` is kept.
- ASSUMPTION-9: `LocalClient.timeout_seconds` defaults to 300.0 (the decision), where
  `OpenAICompatibleClient` defaulted to 120.0. The copied tests pass the timeout explicitly, so
  "behaviour identical" holds for every test; the alias inherits the new default and that is
  stated in its comment.

## FINDINGS

- FINDING-1: the API key is readable from `.env` today. `Settings.model_config` sets
  `env_file=".env"` for every field, `.env.example` lists `AUDITOR_AI_LLM_API_KEY`, and no test
  asserts the key is environment-only. The spec's "the API key stays environment-only as today" is
  not what the code does. Not changed in this increment (not in the decisions; smallest diff); the
  step 4 `.env` test covers the six new fields only. See QUESTIONS FOR ZEINA.
- FINDING-2: the six step 1 tests read three names the plan did not list: `auto_passed`,
  `needs_review` and `FixtureScore.review_rate` (the test calls it "unchanged", but only `Totals`
  had it). Added as properties over existing counts: `needs_review = reviewed`,
  `auto_passed = proposed - reviewed`, `review_rate = reviewed / proposed`. The four buckets add up
  to the account count by construction. No test was edited.
- FINDING-3 (2 Nov): `git ls-files data/private evals/results .env` prints `data/private/.gitkeep`
  and `data/private/README.md`, two placeholders tracked since before this branch. The pre-commit
  check is read as "nothing besides those two"; they hold no client data.

- FINDING-4 (5 Nov): `qwen2.5:7b-instruct` honours the OpenAI wire shape (`local_llm_api=openai`,
  the default) on the first try; the native Ollama shape was not needed. Smoke output, verbatim:
  ```
  Smoke: local (qwen2.5:7b-instruct) via openai
    served model        qwen2.5:7b-instruct
    PROMPT_VERSION      3
    local_llm_api       openai
    schema accepted     yes
    latency             131.13s for 1 request(s), 1511 in / 124 out
  ```
  The 131 s for two accounts is the first load of the model plus prompt processing on CPU
  (1,511 tokens in); it is not the per-account cost. The `ollama pull` had failed once earlier
  with `lookup registry.ollama.ai: no such host`; `nslookup` against the router and 1.1.1.1
  both resolved and port 443 answered, so the failure was transient and the retry succeeded.

## QUESTIONS FOR ZEINA

- Q1 (from FINDING-1): keep reading the API key from `.env`, or make it environment-only with a test
  in a later increment? Default taken: unchanged.
- Q2: the three unfilled answer lines (models, server, machine). Fill them when you have the firm's
  or your own machine ready; step 12's commands below need only the model tag.
- Q3: the local suite takes about 9.9 s without coverage (`uv run pytest --no-cov`), against the
  5 s budget in CLAUDE.md. It was already over before step 1. Not fixed this week, by your
  decision; lower the `dev` Hypothesis counts or speed up the slow tests later?
- Q4 (2 Nov): the eval cost is a `float` today (`Price`, `cost_usd`, `FixtureRun.cost_usd`,
  `EvalReport.total_cost_usd`), which contradicts non-negotiable 1 and CLAUDE.md principle 6, and
  the "no float in cost" test cannot be written against it. Default taken: convert the cost path
  to `Decimal` in step 10 (evals only, four names, existing assertions become exact). Say "closed"
  to keep it, or "float stays" to drop the conversion and the test.
- Q5 (2 Nov): no model is pulled. Run `ollama pull qwen2.5:7b-instruct` (about 4.7 GB) and give me
  the exact tag from `ollama list`; step 12's live half runs then, before or after the build. Until
  then the local rows are "pending".

## COMMANDS FOR ZEINA

Before step 12 (your terminal, once):
```
ollama pull qwen2.5:7b-instruct
ollama list
```
Step 12 live half, in PowerShell from the repo root, with Ollama running (`ollama serve` or the
tray app) and `<tag>` replaced by the line `ollama list` prints (expected `qwen2.5:7b-instruct`):
```
$env:AUDITOR_AI_LLM_BACKEND = "local"
$env:AUDITOR_AI_LOCAL_LLM_MODEL = "<tag>"
$env:AUDITOR_AI_LLM_BATCH_SIZE = "10"
$env:AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS = "900"
$env:AUDITOR_AI_EVAL_MACHINE = "Intel Core Ultra 7 155H (16c/22t), 31.4 GB RAM, Intel Arc iGPU (CPU inference)"
uv run auditor-ai-eval --client local --smoke
# If it prints "schema accepted     no", try the native shape and keep whichever says yes:
$env:AUDITOR_AI_LOCAL_LLM_API = "ollama"
uv run auditor-ai-eval --client local --smoke
# Then the full run (minutes per batch on CPU; 109 accounts in 10 fixtures, about 12 batches):
uv run auditor-ai-eval --client local --out evals/results/local-<tag>.json
```
Paste the summary block it prints (nothing in it is client data) and I fill the local row of
`docs/eval-results.md` as `inc4(review): fill eval rows`.

## PR TEXT

Title: `Increment 4: the local model is the production path`

Body (plain text, no attribution line):

```
AUDITOR_AI_LLM_BACKEND selects the agent's model: none (default, refuses), local
(production: Ollama or any OpenAI-compatible server on this machine or the LAN),
anthropic (synthetic data and evals only; still needs the cloud switch). ADR 0006.

- netguard.host_kind: loopback / private / public / name / invalid from the URL
  text alone; never resolves a name.
- mapping/local_client.LocalClient: the former eval-only client, now production;
  standard library; refuses non-local hosts at construction, before any socket;
  one request per batch, no retry; OpenAI and native Ollama wire shapes; 404
  names the tag and the pull command.
- mapping/factory.make_llm_client: the one place a client is chosen; the CLI
  uses it; the SDK is imported only inside the anthropic branch.
- Eval runner: --client local reads the settings (flags still win), --smoke
  checks a model honours the schema before any eval, --client prior-year is the
  no-model baseline; reports record wire shape and machine; cost is Decimal.
- Docs: ADR 0006, README "Run with a local model", docs/eval-results.md
  (oracle, prior-year and qwen2.5:7b-instruct rows filled), docs/firm-deployment.md,
  failure-matrix rows 26-30, roadmap "Increments after step 9".

Behaviour change: --agent on the cloud now needs AUDITOR_AI_LLM_BACKEND=anthropic
as well as the cloud switch (default none exits 3 naming the variable).

Tests: 1027 passed on main -> 1145 passed, coverage 100%, poe check green on
every commit. No new dependency. git ls-files data/private evals/results .env
prints only the two tracked placeholders.

Local row (qwen2.5:7b-instruct, CPU): accuracy 89.9% (98/109), rare lines 3/3,
undetected errors 0, abstention 1.8%, review load 100%, 14 batches at p50 81 s /
p95 124 s, cost 0. Audit A: 8/8 PASS (docs/increments/inc4-audit.md).
```

Things Zeina does herself: pull the model and run the three commands (then paste the summary
so the local row is filled as `inc4(review): fill eval rows`); push `inc4-local-model`, open
PR B against `main`, read the one diff the week plan names, merge when CI is green; read
`docs/firm-deployment.md` once as the firm would.
