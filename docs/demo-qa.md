# Question sheet for the demo

The 15 questions and attacks a grader is most likely to raise, hardest first. Each has the
answer in two sentences, where the proof is, and one command to run live when there is one.
Commands are PowerShell, in the project folder; each was run on 12 Nov 2026 and the result
after `→` is what it printed. Where the honest answer is "not built", the **Limit** line says
so and names the roadmap line.

Sources of the questions: `docs/threat-model.md`, `docs/failure-matrix.md`, section H of
`AUDIT-week.md` (untracked), and the grading weights (evaluation, AgentOps, reliability and
security; `docs/project-brief.md`, section 4).

## 1. What if the model is wrong with high confidence?

- **Answer:** Confidence never lets a model proposal skip a human: every one carries the
  "first sight" flag and goes to review, and a chart-rule violation is flagged even at
  confidence 1.0. In the eval, 95.6% of the 91 proposals rated 0.9 or above were right, so
  about 4 were wrong, and none of them went undetected.
- **Proof:** `docs/eval-results.md`, reading note 4;
  `tests/unit/test_agent.py::test_first_sight_flag_sends_even_a_confident_clean_proposal_to_review`;
  `tests/unit/test_rules_and_triage.py::test_rule_violation_forces_review_even_at_full_confidence`.
- **Live:** `uv run pytest tests/unit/test_agent.py -k first_sight --no-cov -q` → passed.

## 2. Why is held-out (83.3%) lower than dev (91.8%)? Is 89.9% a test-set score?

- **Answer:** The held-out bucket is 24 accounts from the two fixtures least like the prompt
  examples, so 4 wrong accounts give 83.3% and one account moves it by 4.2 points. Held-out
  is the figure I quote; 89.9% is all 109 accounts, dev and held-out together.
- **Proof:** `docs/eval-results.md`, reading note 9; `evals/README.md`, "Accuracy per split";
  `tests/unit/test_evals.py::test_a_held_out_fixture_is_counted_only_in_its_bucket`.
- **Live:** `uv run poe eval` → `accuracy dev 100.0% (85/85)`, `accuracy held_out 100.0%
  (24/24)` for the oracle: the two buckets exist; the model run takes about 25 minutes.
- **Limit:** the split was added on 9 Nov, after the prompt was written, and the bucket is
  small; a held-out set of real TBs is the next step (`docs/roadmap.md`, step 7 follow-ups).

## 3. How do you know the tests are not vacuous?

- **Answer:** Mutation testing: mutmut changed the builder, gates, rules and triage 637 times
  and the suite caught 630; the other 7 are reviewed as changes that cannot alter a result.
  The final audit also broke each of its eight safety rules by hand, eleven mutations, and
  each one turned a named test red.
- **Proof:** `docs/mutation-testing.md`, "Current score"; `AUDIT-final.md`, "Verdict"
  (untracked); `tests/unit/test_properties.py::test_any_one_cent_change_to_any_line_is_caught`.
- **Live:** `uv run pytest tests/unit/test_properties.py -k one_cent --no-cov -q` → 1 passed
  (any one-cent change to any line is caught by a gate).
- **Limit:** the mutmut run is from 9 Oct, covers those four modules only, and the four
  files have changed since. The audit's verdict line says "ten" mutations; its evidence
  sections hold eleven. The rehearsal of 12 Nov found one test whose name says more than it
  checks (`docs/increments/finish-log.md`, FINDING-P4).

## 4. Why is review load 100%? What does the AI save, then?

- **Answer:** By design: the gates cannot catch a wrong mapping that still balances, so in a
  first period a human reads every model proposal once. That is about 33 accountant-minutes
  per 100 accounts at an assumed 20 seconds each, reading a proposal with its reason instead
  of searching for the line.
- **Proof:** `docs/eval-results.md`, reading notes 3 and 5; `evals/README.md`, "Review rate";
  `docs/roadmap.md`, step 4 result (the misclassification finding).
- **Live:** none.
- **Limit:** the 20 seconds is an assumption until the firm times it. Without the first-sight
  rule, 76.6% would still go to review for a cause (`docs/increments/finish-log.md`, the
  11 Nov run).

## 5. What about prompt injection inside an account name?

- **Answer:** The name is data: it travels inside a JSON payload, the answer must be one of
  the taxonomy's line ids, and the model cannot approve anything. The worst an injected name
  can do is cause a wrong proposal, which a human then reviews.
- **Proof:** `docs/failure-matrix.md`, row 4;
  `tests/integration/test_agent_pipeline.py::test_adversarial_names_go_through_the_agent_as_data`;
  `tests/unit/test_agent.py::test_names_travel_only_inside_the_user_json_payload`.
- **Live:** `uv run auditor-ai ingest data\synthetic\tb_adversarial_names.csv --entity "Adversarial Names SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD`
  → `[row 3] removed 1 invisible character(s) from the name (U+00AD soft hyphen)`, exit 0.
- **Limit:** those tests script the model. With the real 7B model the adversarial fixture is
  part of the eval set, with no separate score; a flag on instruction-like names is planned
  (`docs/failure-matrix.md`, row 4).

## 6. What if the model hallucinates a line item?

- **Answer:** It cannot reach a statement: every answer is checked against the batch's
  schema, and a line id that is not a leaf of the taxonomy fails the whole batch. Those
  accounts stay unproposed and the `mapping_coverage` gate blocks the release until a human
  maps them.
- **Proof:** `docs/failure-matrix.md`, rows 5 and 28;
  `tests/unit/test_agent.py::test_a_bad_answer_fails_its_batch_with_a_reason`.
- **Live:** `uv run pytest tests/unit/test_agent.py -k bad_answer --no-cov -q` → passed.

## 7. Why an agent at all? Can it change a number?

- **Answer:** The chart rules only limit which lines an account class may map to; choosing
  one of 35 lines from a free-text name in Arabic, French or English is the one step left to
  a model, and everything else is deterministic code. The model never sees an amount and its
  reply has no field for one, so it cannot change a number.
- **Proof:** `docs/adr/0001-llm-never-computes-numbers.md`;
  `tests/unit/test_agent.py::test_amounts_never_reach_the_model`;
  `tests/unit/test_mapping_decision.py::test_decision_carries_no_amount_fields`.
- **Live:** `uv run pytest tests/unit/test_agent.py -k amounts_never --no-cov -q` → passed.
- **Limit:** how far rules alone would get is not measured; the rules-only baseline is a
  follow-up (`docs/roadmap.md`, step 7).

## 8. Why not send it to a cloud model? It would be more accurate.

- **Answer:** Client trial balances are confidential and the firm cannot send them to a cloud
  API, so the local model is the path for client data, and a model URL that is not local is
  refused before any request. The cloud adapter is for synthetic data only, behind two
  settings.
- **Proof:** `docs/adr/0006-local-model-is-the-production-path.md`;
  `docs/failure-matrix.md`, row 29;
  `tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request`.
- **Live:** the "Non-local model URL" block of `docs/demo.md`, part (c) →
  `error: the agent cannot run: client_error: api.example.com is not local; ...`, exit 3.
- **Limit:** the cloud comparison row has not been run, so I cannot yet say how much accuracy
  the privacy constraint costs (`docs/roadmap.md`, increment 6).

## 9. What stops a hostile web page in the same browser from approving mappings?

- **Answer:** It lacks two things: the per-run token, which exists only in the URL fragment
  (401 without it), and the server's own origin (403 with any other). The server listens on
  loopback only.
- **Proof:** `docs/failure-matrix.md`, rows 31, 32 and 33;
  `tests/unit/test_web_app.py::test_every_api_route_refuses_a_foreign_origin`,
  `::test_every_api_route_needs_the_token`.
- **Live:** the `curl.exe` line of `docs/demo.md`, part (c), with the token from terminal 1
  → `HTTP/1.1 403 Forbidden`, `{"detail":"forbidden origin"}`.
- **Limit:** a body that is not valid JSON is answered 422 before the guard speaks; nothing
  is read or changed (`docs/roadmap.md`, final-audit follow-up 4). There is no login: the
  token is the only credential (`docs/threat-model.md`, "Trust boundaries").

## 10. How do you know a log or a trace never carries client data?

- **Answer:** Two mechanisms: the metrics records have no field that could hold an account,
  and the log formatter drops every key outside an allow-list. A test runs the command line
  and checks that none of the fixture's 19 account codes appears on stderr or in the metrics
  file.
- **Proof:** `src/auditor_ai/observability/log.py` (`ALLOWED_KEYS`); `docs/failure-matrix.md`,
  rows 37 and 39;
  `tests/unit/test_observability_log.py::test_the_formatter_drops_every_key_that_is_not_allowed`;
  `tests/unit/test_cli.py::test_the_summary_line_and_metrics_file_carry_no_account`.
- **Live:** `Get-Content out\metrics.json -TotalCount 30` after part (d) → ids, seconds,
  tokens, outcome, model, prompt version; no account.

## 11. What happens if the trial balance does not balance?

- **Answer:** It is rejected at ingest, naming the currency, and nothing downstream runs.
  The `tb_balanced` gate recomputes the totals again before release, as a second line of
  defence.
- **Proof:** `docs/failure-matrix.md`, row 1;
  `tests/unit/test_trial_balance.py::test_unbalanced_tb_is_rejected_with_difference`;
  `tests/unit/test_gates.py::test_unbalanced_tb_is_caught_even_if_validation_was_bypassed`.
- **Live:** `uv run auditor-ai ingest data\synthetic\tb_unbalanced.csv --entity "Unbalanced SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD`
  → `trial balance does not balance: USD (debits and credits differ)`, exit 2.

## 12. What about a malformed or malicious file: a float in a cell, a cut-off export, a zip bomb?

- **Answer:** Every bad row is reported with its row number and no partial trial balance is
  produced; a float is refused by the domain model, and an Excel rounding artefact is
  rounded only with a note to the reviewer. Size, row and column caps and a zip-bomb guard
  run before the content is used.
- **Proof:** `docs/failure-matrix.md`, rows 3, 12 and 13;
  `tests/unit/test_ingest_loader.py::test_all_bad_rows_are_reported_with_row_numbers`;
  `tests/unit/test_trial_balance.py::test_float_amount_is_rejected`;
  `tests/unit/test_ingest_reader.py::test_zip_bomb_guard`.
- **Live:** `uv run auditor-ai ingest data\synthetic\tb_truncated_export.csv --entity "Truncated SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD`
  → `row 21: totals row does not equal the sum of the account rows (truncated export?)`,
  exit 2.

## 13. What if the model server is down, or too slow?

- **Answer:** The batch fails, its accounts stay unproposed, `mapping_coverage` blocks the
  release and the summary line says `tool failures 1`; there is one request per batch and no
  retry. It happened in the rehearsal of 12 Nov: 19 accounts in one request timed out at
  300 s, which is why the demo now sets batches of 10.
- **Proof:** `docs/failure-matrix.md`, rows 26, 30 and 48;
  `tests/unit/test_cli.py::test_local_server_down_leaves_every_account_unproposed`;
  `tests/unit/test_agent.py::test_a_timeout_batch_is_measured_as_a_tool_failure_with_the_worst_case_charge`.
- **Live:** `uv run pytest tests/unit/test_cli.py -k server_down --no-cov -q` → 1 passed.

## 14. Who signed, and can a release be changed or signed twice?

- **Answer:** A sign-off is a record of who, when, which mapping version and a SHA-256 of the
  statements, saved once and never overwritten. A second sign-off is refused (409), and a
  file edited afterwards fails to load.
- **Proof:** `docs/failure-matrix.md`, rows 23, 35 and 36;
  `tests/unit/test_web_app.py::test_sign_off_checks_name_and_confirm_then_writes_and_locks`;
  `tests/unit/test_review.py::test_store_detects_edited_statements`.
- **Live:** `uv run pytest tests/unit/test_web_app.py -k sign_off_checks --no-cov -q` → passed.
- **Limit:** the reviewer is a name typed on the command line; nothing authenticates it yet
  (`docs/threat-model.md`, "Trust boundaries").

## 15. What is not done yet?

- **Answer:** Every result is on synthetic data: the firm's files are received but the
  real-data run has not happened, and the taxonomy is still `DRAFT`, not reviewed by an
  accountant. Also not built: a rules-only baseline and a cloud comparison row, any login,
  statements across LBP and USD, PDF export.
- **Proof, line by line:**
  - real-data run: `docs/week-plan.md`, Status, step C4 "Planned"; `docs/roadmap.md`, step 7
    follow-ups;
  - taxonomy review: `taxonomies/ifrs_full.yaml` (`status: DRAFT`); `docs/roadmap.md`, "Open
    domain questions", taxonomy review;
  - rules-only baseline: `docs/roadmap.md`, step 7 follow-ups; cloud row and budget guard:
    increment 6;
  - login: `docs/threat-model.md`, "Trust boundaries" ("Authentication is open");
  - two currencies: a mixed LBP and USD trial balance is refused with a pointer to
    `docs/adr/0004-hyperinflation-and-fx-rates.md`
    (`tests/unit/test_builder.py::test_mixed_currency_tb_is_refused`);
  - PDF: `docs/roadmap.md`, step 8 ("PDF is still planned").
- **Live:** none.
