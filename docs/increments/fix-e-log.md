# Fix-E log: Codex audit fixes, browser click-through tests, local-model evals

Branch `fix/codex-audit` from `main` at `b063bd6` (PR D merged, `1258 passed`). Inputs:
`AUDIT-codex.md` (untracked, the second-opinion audit of `inc5-review-web` before PRs C and D
merged), `docs/week-plan.md` Steps B4, B5 and B9. One run, six phases; the only stop lines are
"STOP: PR E red" and "STOP: push by hand". Every commit after `uv run poe check` and
`git ls-files data/private evals/results .env` (only the two placeholders). Commits named per
phase: `obs(docs)`, `fix(N)`, `inc5(fix)`, `fix(audit-b)`, `evals`, plus the revert of `54f02ed`.

## PLAN (6 Nov 2026)

### Phase 0: local model and poster line (done before this plan, previous session)
`.env` from `.env.example` with backend `local` and `qwen2.5:7b-instruct`; the run on the synthetic
fixture; the summary line is item 7 of the DONE LIST in `obs-log.md`; commit `02d1763
obs(docs): local-model summary line`. FINDING-3 there: three tests read the developer's `.env`
and reach the model. That is fixed first here (step 0), or no check on this machine is green.

### Phase 1: the five open Codex items, red test first, `fix(N): <what>`
- **Step 0 (prerequisite, FINDING-3 of obs-log):** `tests/conftest.py` autouse fixture
  `isolated_settings`: `Settings.model_config["env_file"] = None`, every `AUDITOR_AI_*` variable
  removed from the environment, `get_settings.cache_clear()` before and after. Regression test
  `test_a_dotenv_selecting_the_local_backend_changes_nothing` (cwd with a `.env` naming the local
  backend; `get_settings().llm_backend == "none"`). Commit `fix(0): tests never read .env`.
- **Step 1, stderr redaction.** `ingest/amounts.py` and `ingest/loader.py` messages drop every
  raw value: amounts (`'987654.321' has more than ...` becomes `more than 2 decimal place(s)
  ...`), codes (`duplicate account code 512` becomes `duplicate account code (first on row N)`;
  the parent-account mismatch names the row and the count of sub-accounts, not the balances),
  names (the subtotal label is no longer echoed), the totals-row mismatch (row and category only)
  and the `TrialBalance` validator messages, which the loader maps to categories (`trial balance
  does not balance in USD`, `duplicate account code within a currency`) instead of echoing
  pydantic's text. Notes (stdout, for the reviewer) are unchanged: they are the report, not an
  error. Tests: `tests/unit/test_cli.py::test_ingest_errors_never_echo_a_code_name_or_amount`
  (two files with sentinels 999123 / SENTINELNAME / 987654.321 through `ingest` and `serve`; no
  sentinel in stderr; `row N` and the category words present); existing exact-text assertions in
  `test_ingest_loader.py` and the four `expected_errors` truth files move to the new text (same
  strength, exact equality). Commit `fix(1): ingest errors name the row and the category only`.
- **Step 2, app.js selection and stale search.** `moveFocus` guards `findIndex === -1` on the
  anchor (an anchor filtered out becomes the focused row); the filter input also resets
  `S.anchor`. Line searches go through `fetchLines(code, q)` with a sequence number; a reply
  that is not the latest is dropped. Test `tests/unit/test_web_static.py::test_move_focus_after_
  the_anchor_is_filtered_out` and `::test_a_stale_lines_reply_is_discarded` run the extracted
  functions under node (skipped without node). Commit `fix(2): selection survives a filter;
  stale line searches are dropped`.
- **Step 3, one lock per session.** `AppState.lock: threading.Lock`; `decide`, `bulk`,
  `acknowledge` and `sign_off` run under it. Test `test_web_app.py::test_a_correction_racing_a_
  sign_off_leaves_one_release_matching_the_saved_mappings`: two threads on a barrier (one
  correction, one sign-off; `finalize_sign_off` wrapped to wait briefly for the correction, so
  the race is deterministic); exactly one release on disk; the statements digest in the sign-off
  equals the digest of statements rebuilt from the saved mappings. Commit `fix(3): one lock per
  session across every mutating route`.
- **Step 4, recoverable sign-off.** `finalize_sign_off` saves the mappings and the release pair,
  then exports inside a guard: an `OSError` becomes `SignOffResult.export_error` (text of the
  failure, no account) and the result is returned signed. `retry_export(result, session,
  released, *, taxonomy, notes)` exports again from the saved sign-off without touching the
  stores. `POST /api/sign-off` after a sign-off whose export failed retries the export (200 with
  `export_error` cleared) instead of 409; `review` prints the warning and still exits 0. Tests in
  `test_review.py` (export into a missing folder: signed, three files, `export_error` set; retry
  after the folder exists: workbook written, the three files untouched) and `test_web_app.py`
  (the same through the route). Failure-matrix row 41. Commit `fix(4): a failed export is a
  warning on a signed release, retried without overwrite`.
- **Step 5, empty-queue message.** `web/queue.py::empty_queue_reason(rows, *, agent_ran,
  saved_found) -> str | None`: `None` while any row has a proposal; otherwise why (the agent did
  not run: add `--agent`; no saved mappings for this client). `AppState.agent_ran`,
  `AppState.saved_found` (from `cli._propose`), `EngagementOut.empty_reason`, the page shows it in
  the "Nothing here" card. Tests on the view model (`test_web_queue.py`) and the route. Commit
  `fix(5): the empty queue says why and names --agent`.

### Phase 2: the click-through as browser tests
`uv add --dev playwright`; `uv run playwright install chromium`. Marker `browser` registered,
`-m "not browser"` in the default `addopts` (so `poe check` and CI skip it; `uv run pytest -m
browser tests/browser -q` runs it), documented in README. `tests/browser/conftest.py`: a free
port; `served_cli` runs `cli.main([... "serve", "--no-browser", "--port", N])` in a thread with a
runner that builds `uvicorn.Server` (stopped through `should_exit`), no `--agent`; `served_seeded`
serves `create_app(AppState)` over a `ReviewSession` pre-seeded with 18 agent proposals (the
`test_web_app.make_session` shape) and stores under `data/private/` for client `browser-demo`
(removed at teardown). `tests/browser/test_click_through.py`: ten tests, one per B4 item. A
failing item is a UI bug: fix, commit `inc5(fix): <item>`; the harness is its own commit.

### Phase 3: Audit B on the branch
Fresh-context read-only subagent with the Step B5 prompt against `fix/codex-audit` vs `main`;
output `docs/increments/inc5-audit.md`. Each FAIL and each H-rated top fix: `fix(audit-b):
<what>` with its proving test. M and L go to `docs/roadmap.md`.

### Phase 4: 7b versus 14b
`ollama pull qwen2.5:14b-instruct`; the inc4 eval command for each tag (batch size 10, timeout
900 s, machine "CPU, 32 GB RAM, no GPU"); two rows in `docs/eval-results.md`. A run over 40
minutes or a failed pull is recorded as "14b: not run (reason)". Commit `evals: 7b vs 14b local
rows`.

### Phase 5: PR E, Audit C, finish
PR TEXT here; `git revert --no-edit 54f02ed` last; push; PR E "Audit fixes, browser
click-through tests, local-model evals"; `gh pr checks --watch`; regular merge commit; `git
switch main && git pull`; Audit C (Step B9) by a fresh-context read-only subagent into
`AUDIT-week.md`, nothing fixed from it; week-plan Status rows B4, B5, B6, B9; DONE LIST.

### Assumptions
- ASSUMPTION-1: "never account code, name or amount" covers error messages (stderr); the
  reviewer notes on stdout keep their amounts, as the report does. File names, sheet names,
  currency codes, row numbers, column labels and counts are not account data.
- ASSUMPTION-2: changing an exact-text assertion to the new exact text (and the four truth
  files' `expected_errors`) is not weakening a test; every assertion keeps its form.
- ASSUMPTION-3: the lock is a plain `threading.Lock` held for the whole handler; FastAPI runs
  these `def` handlers in a thread pool, so the lock is what serialises them.
- ASSUMPTION-4: an export failure is an `OSError` (missing folder, locked file, disk full); any
  other exception is a bug and still propagates.
- ASSUMPTION-5: the browser tests write synthetic files under `data/private/` for client
  `browser-demo` only and delete exactly those files at teardown.
- ASSUMPTION-6: Phase 2's "three columns" for the TSV is the spec; the page copies four today
  (status included), so that item is expected to fail and be fixed.
- ASSUMPTION-7: the 14b eval runs with the same settings as the 7b row; "a single run" means
  one `auditor-ai-eval` invocation.

## STEP LOG

### STEP 0 (6 Nov 2026): fix(0): tests never read .env
- Red: `tests/unit/test_config.py::test_a_dotenv_selecting_the_local_backend_changes_nothing`:
  `AssertionError: assert 'local' == 'none'` (`1 failed, 19 deselected in 0.27s`).
- Fix: `tests/conftest.py::isolated_settings` (autouse): `env_file` off, every `AUDITOR_AI_*`
  variable removed, the settings cache cleared before and after.
- Green, with the real `.env` (backend local, model set) in the repo root: `1259 passed in
  14.97s`; the three tests of FINDING-3 no longer reach the model. `poe check`: `1259 passed in
  28.26s`, coverage 100%, ruff and mypy clean.

### STEP 1 (6 Nov 2026): fix(1): ingest errors name the row and the category only
- Red: `tests/unit/test_cli.py::test_ingest_errors_never_echo_a_code_name_or_amount` (4 cases:
  row errors and an unbalanced file, each through `ingest` and `serve`): `assert '999123' not in
  '5 problem(s...'` with the duplicate, the three-decimal amount, the subtotal label, the parent
  balances and the totals all echoed; `4 failed`.
- Fix: `ingest/amounts.py` (every `AmountError` without the cell), `ingest/loader.py` (code
  type errors, duplicate code, parent mismatch, totals mismatch, subtotal row without the label;
  `_check_balanced` names the currency only and runs only on a file with no row error),
  `cli._load_hand_mappings` (entry positions instead of codes; pydantic locations without the
  input). Notes unchanged (stdout, the reviewer's report).
- Assertions moved to the new exact text (same form): `test_ingest_loader.py` (7 tests, the
  subtotal test now also asserts the label is absent), `test_ingest_amounts.py` (3 `match=`),
  `test_cli.py::test_unknown_code_in_hand_mappings_is_a_usage_error` (also asserts the code is
  absent), and the four `expected_errors` truth files. Failure-matrix row 41.
- Green: `1263 passed in 15.42s`; `poe check`: `1263 passed in 29.05s`, coverage 100%.

### STEP 2 (6 Nov 2026): fix(2): selection survives a filter; stale line searches are dropped
- Red: `tests/unit/test_web_static.py::test_move_focus_after_the_anchor_is_filtered_out`
  (node, the extracted `moveFocus`): `TypeError: Cannot read properties of undefined (reading
  'code')`, the audit's reproduction; `::test_a_stale_lines_reply_is_discarded`: `app.js has no
  function fetchLines`; `::test_the_filter_input_resets_the_selection_anchor`: no
  `S.anchor = null` in the filter handler.
- Fix (`web/static/app.js`): `moveFocus` restarts the anchor at the focused row when the anchor
  is not visible; the filter handler resets `S.anchor`; `fetchLines(code, q)` numbers each
  search and returns `null` for a reply that is no longer the newest; `openEdit` and the picker
  input use it and ignore `null`. `node --check` clean.
- Green: `tests/unit/test_web_static.py`: `10 passed in 0.38s`; `poe check`: `1266 passed in
  28.83s`, coverage 100%.

### STEP 3 (6 Nov 2026): fix(3): one lock per session across every mutating route
- Red: `tests/unit/test_web_app.py::test_a_correction_racing_a_sign_off_leaves_one_release_
  matching_the_saved_mappings`. A first version (barrier only) passed without a lock: the
  correction finished before the sign-off read the gates. The test now sends the correction once
  `finalize_sign_off` has been entered (an event set by a wrapper that then waits up to 0.5 s
  for the correction): `AssertionError: assert 'e7e2e23b...' == 'c85b0476...'`, the digest of
  the statements rebuilt from the saved mappings differs from the signed digest; `1 failed`.
- Fix: `AppState.lock` (`threading.Lock`, one per state) held for the whole of `decide`,
  `bulk`, `acknowledge` and `sign_off` (`sign_off_locked` holds the body). Failure-matrix row 42.
- Green: `tests/unit/test_web_app.py`: `40 passed in 3.53s`; `poe check`: `1267 passed in
  29.31s`, coverage 100%.

### STEP 4 (6 Nov 2026): fix(4): a failed export is a warning on a signed release, retried without overwrite
- Red: `tests/unit/test_review.py` collection: `ImportError: cannot import name 'retry_export'`
  (`1 error in 3.71s`); `tests/unit/test_web_app.py::test_a_failed_export_still_signs_off_and_
  a_second_post_retries_the_export` and `tests/unit/test_cli.py::test_review_with_a_failed_
  export_is_signed_and_warns`: `FileNotFoundError` out of `finalize_sign_off` through starlette
  and `main` after the three files were written (the audit's "saved release, unsigned UI").
- Fix: `review/signoff.py`: `SignOffResult.signoff` and `.export_error`; the export runs last
  under an `OSError` guard; `retry_export(result, session, released, *, taxonomy, notes)`
  writes the workbook from the saved sign-off and nothing else (unchanged result without a
  failure; `ReviewError` for a release without statements). `web/app.py`: `SignOffOut.
  export_error`; a sign-off request on a signed release whose export failed calls
  `export_again` (event `export`), the lock still held; `cli._review_rest` prints the
  `warning:` line on stderr and exits 0; `app.js` shows the error and an "Export again" button.
  Failure-matrix row 43.
- Green: `1271 passed in 15.75s`; `poe check`: `1271 passed in 30.58s`, coverage 100%.

### STEP 5 (6 Nov 2026): fix(5): the empty queue says why and names --agent
- Red: `tests/unit/test_web_queue.py` collection: `ImportError: cannot import name
  'empty_queue_reason'` (`1 error in 3.89s`); the route, page and CLI tests behind it.
- Fix: `web/queue.py::empty_queue_reason(rows, *, agent_ran, saved_found)` (None once any row
  has a proposal or there are no rows; otherwise the reasons that apply and what to do);
  `AppState.agent_ran` / `saved_found`, `EngagementOut.empty_reason`; `cli.Proposed.saved_found`
  and `_serve_rest` wires both; `app.js` adds the reason to the "Nothing here" card when no
  filter is active.
- Green: `1277 passed in 17.13s` after one slip in the static test (it read one line of the
  markup; it now reads the `render` function); `poe check` below.

### STEP 5 (6 Nov 2026): fix(5): the empty queue says why and names --agent
- Red: `tests/unit/test_web_queue.py` collection: `ImportError: cannot import name
  'empty_queue_reason'` (`1 error in 3.89s`); the route, page and CLI tests behind it.
- Fix: `web/queue.py::empty_queue_reason(rows, *, agent_ran, saved_found)` (None once any row
  has a proposal or there are no rows; otherwise the reasons that apply and what to do);
  `AppState.agent_ran` / `saved_found`, `EngagementOut.empty_reason`; `cli.Proposed.saved_found`
  and `_serve_rest` wires both; `app.js` adds the reason to the "Nothing here" card when no
  filter is active.
- Green: `1277 passed` after one slip in the static test (it read one line of the markup; it
  now reads the `render` function); `poe check`: see the DONE line of Phase 1 below.

## PHASE 2 (6 Nov 2026): the click-through as browser tests

- Dependency: `uv add --dev playwright` (playwright 1.64.1, greenlet, pyee; dev group only,
  `tests/unit/test_dependencies.py::test_playwright_is_a_dev_dependency_only`);
  `uv run playwright install chromium` (chromium 1248). Marker `browser` registered;
  `-m "not browser"` in the default `addopts`, so `poe check` and CI deselect the folder
  (`1278 passed, 11 deselected`); README row for the command.
- Harness: `tests/browser/conftest.py` (`cli_server`: `auditor-ai serve` on the synthetic
  fixture, `--currency USD --no-browser`, no agent, through a `uvicorn.Server` runner stopped
  with `should_exit`; `seeded_server`: `create_app` over a `ReviewSession` with 18 agent
  proposals, stores under `data/private/` for client `browser-demo`, removed at teardown;
  chromium headless, a fresh context per test with clipboard permissions).
  `tests/browser/test_click_through.py`: the ten B4 items in order, one session.
- First run: `6 failed, 5 passed`. Harness slips (not UI bugs): a toast read before the next
  one replaced it (now `wait_toast` waits for the text and reports the toast it found), chip
  text read through CSS `text-transform` (now `text_content`), the Windows clipboard's CR, a
  wait for a hidden element to become visible, and a note typed in the millisecond window
  between a line click and the panel's re-render (the tests now type the note first, as a
  person does, and assert it survives).
- UI bugs found, each its own `inc5(fix)` commit:
  1. Item 6: Copy as TSV copied four columns (status included); three now (code, name, line).
  2. Item 4: choosing a line after typing the note blanked the note (the option click and the
     picker's arrow keys re-rendered the panel without keeping it; `openEdit` and the search
     box already did). `rerenderEdit` keeps the note and the search text.
- Final browser run: `11 passed in 13.45s` (item 1 runs on both servers).

## PHASE 3 (6 Nov 2026): Audit B on the branch

Fresh-context, read-only subagent with the Step B5 prompt against `fix/codex-audit` vs `main`;
output `docs/increments/inc5-audit.md` (177 lines). Verdict **PASS, no FAIL item**: every
`/api` route behind the one guard (the route list is pinned by a test), the lock held by the
four mutating routes, no number amounts, no float in the money path, no logging in `web/`,
`access_log=False` asserted, mutation 8 (origin check removed) failed exactly the 11 origin
cases and was reverted, `test_review_signs_off_saves_and_exports` and
`test_amounts_never_reach_the_model` byte-identical to `main`, browser suite `11 passed`.
No H or M fix, so no `fix(audit-b)` commit; the five L items are on the roadmap (section 11).
Its three questions for Zeina are at the end of the audit file.

## FINDINGS

- FINDING-1 (6 Nov, Phase 2): one browser run gave `1 failed, 10 passed` while the Audit B
  subagent was running the unit suite and its own browser run on the same machine (both use
  client `browser-demo` under `data/private/`, and chromium timeouts are 10 s). The two runs
  before and the two after were `11 passed`. Not reproduced alone; the browser suite is not
  safe to run twice at once on one checkout (roadmap question 3 of the audit: a `tmp_path`
  store would remove the shared folder).

## PHASE 4 (6 Nov 2026): 7B versus 14B

- `ollama pull qwen2.5:14b-instruct`: 9.0 GB, interrupted once at 17% by a session restart,
  resumed, `success`.
- Settings as the inc4 row (`AUDITOR_AI_LLM_BATCH_SIZE=10`, timeout 900 s, machine "CPU, 32 GB
  RAM, no GPU"), one `auditor-ai-eval --client local --model <tag>` per tag under
  `timeout 2400`, reports to `evals/results/local-<tag>-fixe.json` (gitignored). No code
  change: the runner already takes `--model`.
- 7B: `accuracy 89.9% (98/109)`, rare 100%, `undetected errors 0`, `abstained 1.8% (2/109)`,
  `unproposed 0`, `latency per batch p50 110.56s / p95 236.92s, tool failures 0`, 1,522 s.
- 14B: `exit=124 elapsed=2400s`, killed at the cap after 9 of 14 batches (p50 247 s, max 462 s;
  69 of 70 accounts proposed, 1 abstained, 0 tool failures). Recorded as "14b: not run" in
  `docs/eval-results.md`, with the partial latency as the reason.

## PR TEXT

Title: `Audit fixes, browser click-through tests, local-model evals`

Branch `fix/codex-audit` from `main` at `b063bd6` (PR D). Tests: **1258 before, 1278 after**
(`uv run poe check`, coverage 100%), plus **11 browser tests** that `poe check` and CI deselect
(`uv run pytest -m browser tests/browser -q`: `11 passed in 13.86s`). Log: `docs/increments/fix-e-log.md`.

**Phase 0, local model.** The poster evidence line in `obs-log.md` (qwen2.5:7b-instruct through
Ollama on CPU, 19 of 19 accounts proposed in one 394 s request). While doing it: the test suite
read the developer's `.env` and three tests sent the fixture to the model (FINDING-3 there);
`tests/conftest.py` now isolates every test from `.env` and the `AUDITOR_AI_*` environment,
with a regression test.

**Phase 1, the five open items of the Codex audit** (`AUDIT-codex.md`), each red test first:
1. Ingest error messages never carry a code, a name or an amount: row, column and category only
   (`ingest/amounts.py`, `ingest/loader.py`, `cli._load_hand_mappings`); the loader checks the
   balance itself so the model's message is never echoed. Sentinel test through `ingest` and
   `serve`; exact-text assertions and the four truth files moved to the new text. Failure-matrix
   row 41.
2. `app.js`: Shift+Arrow after the anchor was filtered out no longer throws (the anchor restarts
   at the focused row; the filter resets it); line searches carry a sequence number and a stale
   reply is dropped. Node-run tests of the extracted functions.
3. One `threading.Lock` per session, held for the whole of every mutating route. Test: a
   correction sent inside the sign-off's window; without the lock the saved mappings do not
   rebuild the signed statements. Failure-matrix row 42.
4. Recoverable sign-off: the mappings and the release pair are saved first and the release is
   signed; a failed export is `SignOffResult.export_error`, a warning in `review` and in the
   page, and `retry_export` (a second `POST /api/sign-off`, or the "Export again" button) writes
   the workbook from the saved sign-off without touching the three files. Failure-matrix row 43.
5. The empty "needs review" tab says why (no saved mappings, the agent did not run) and names
   `--agent`; `empty_queue_reason` on the view model, `EngagementOut.empty_reason`.

**Phase 2, the Step B4 click-through as tests** (`tests/browser/`, marker `browser`, playwright +
chromium as a dev dependency only). Two real servers on a free loopback port (`auditor-ai serve`
itself without the agent; `create_app` over a seeded session), the ten B4 items in order. Two UI
bugs found and fixed: Copy as TSV copied four columns (three now), and choosing a line after
typing the note blanked the note.

**Phase 3, Audit B** on this branch vs `main` (`docs/increments/inc5-audit.md`): PASS, no FAIL;
the route × (token, origin, lock) table is there; five L items are on the roadmap.

**Phase 4, 7B vs 14B.** Two rows in `docs/eval-results.md`, same fixtures and settings as the
inc4 row, machine "CPU, 32 GB RAM, no GPU":
- qwen2.5:7b-instruct: accuracy 89.9% (98/109), rare lines 100%, 0 undetected errors, abstention 1.8%, 0 unproposed, latency per batch p50 110.56 s / p95 236.92 s, 1,522 s in all.
- qwen2.5:14b-instruct: **not run** to completion: the run exceeded the 40-minute cap (9 of 14 batches, p50 247 s per batch, 69 of 70 accounts proposed, 0 tool failures), so the row records that, not an accuracy.

**Last commit:** the revert of `54f02ed` (restores the push/merge blocks in `.claude/settings.json`).

**What Zeina does herself:** the manual click-through once more on the merged `main` (the
tests cover the ten items, a person still looks at the page); the poster with the summary line;
Company A end to end on the local model; the three questions at the end of `inc5-audit.md`.

## PHASE 5 (6 Nov 2026): PR E, Audit C

- Last commit before the push: `22e0cc1 Revert "chore: allow gh pr and git push for this run"`
  (`.claude/settings.json` back to attribution-off only). Push, PR E #38, CI green on the
  first run (lint/format/types, Semgrep, gitleaks, tests on ubuntu and windows), merged with a
  merge commit: `main` at `8d2d38d`, `1278 passed, 11 deselected in 43.75s`.
- Audit C (Step B9, fresh-context, read-only subagent): `AUDIT-week.md` (229 lines, untracked).
  Verdict PASS with one FAIL (stale status prose in `docs/architecture.md`, `README.md`,
  `docs/threat-model.md`, the CLAUDE.md approved-dependency line) and one new H demo risk (a
  second `serve` on a busy port prints a URL and token before uvicorn fails to bind). Nothing
  fixed from it, by instruction; it feeds Step C3.

## DONE LIST (6 Nov 2026)

1. PRs merged: PR C #36 (increment 5, 1220 tests), PR D #37 (observability, 1258), PR E #38
   (this branch, 1278 unit tests plus 11 browser tests deselected by default).
2. Browser run line: `uv run pytest -m browser tests/browser -q` → `11 passed in 13.86s`
   (ten B4 items; item 1 on both servers; two UI bugs fixed on the way).
3. Eval rows (`docs/eval-results.md`, CPU, 32 GB RAM, no GPU): 7B 89.9% (98/109), rare 100%,
   0 undetected errors, 1.8% abstained, p50 110.56 s / p95 236.92 s per batch; 14B: not run
   (exceeded the 40-minute cap after 9 of 14 batches, p50 247 s per batch).
4. Audit C top 5, by demo risk: (1) refuse a busy port before printing the URL, with a test
   and matrix row 44; (2) correct the stale status prose in architecture.md, README,
   threat-model.md and the CLAUDE.md dependency line; (3) a held-out split in the eval truth
   files with its own columns; (4) name a chart-rule violation on a human correction as a
   warning; (5) run the model-free evals as a CI step.
5. Zeina herself: a manual click-through on the merged `main` to confirm what the tests saw;
   the poster (summary line in `obs-log.md` item 7, eval rows above); Company A end to end on
   the local model inside her machine (Step C4).
6. Zeina also: the questions in `inc5-audit.md` (3) and `AUDIT-week.md` (4), and this branch
   `docs/fix-e-finish` (the B9 row and this list; committed, not pushed: it is hers to PR).
