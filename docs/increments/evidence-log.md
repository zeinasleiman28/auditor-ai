# Evidence run log (28 Nov 2026)

One unattended run: Part A (import detection for the two-row Lebanese export) and Part B
(the evidence run). Every number below names the command that produced it in this session.

## Step 0: where we were

- Branch `feat/caseware-flow`, PR #52 open (draft) into `main`. No `evidence/final` branch.
- Part A: **not started** (no commit or test touches two-row headers or a code-and-name cell).
- Part B: **not started** (no evidence log existed).
- Uncommitted work found: the launcher stopping an older copy, the run key kept in the tab,
  and a `check-browser` poe task. It was **committed** (not stashed) after `uv run poe check`
  was green: `4c0b562`, `0d94786`.

## Phase 0: checks

- `uv run poe check`: `2069 passed, 36 deselected in 131.43s`, coverage 99.94%.
- `uv run poe check-browser`: `1 failed, 35 passed` twice, then `36 passed`;
  `tests/browser/test_click_through.py::test_07` failed in 3 of 6 full-suite runs. Cause: the
  test read the checks of the earlier visit while the fresh ones were loading. Fixed in the
  test (it waits for the render that only fresh data makes); no assertion changed. Commit
  `9fb73a0`, failure-matrix row 114.
- One browser-suite run took 1,191 s instead of about 90 s (2 failed); the machine was
  running many Chrome windows and the local model at the time. Recorded, not explained.

## Part A: done (28-29 Nov)

Commit `4351756` on `feat/caseware-flow`, pushed. `uv run poe check` before it:
`2095 passed, 37 deselected in 435.08s`, coverage 99.90% (slow because the local model was
running). Browser test of the screen: `tests/browser/test_import_two_row_header.py`, `1 passed`.
Failure-matrix row 115 ("opening balance silently used as closing").

What each rule became:

1. Two title rows: `ingest/layout.py` combines the group title with the title under it
   (EN/FR/AR) and prefers the closing pair.
2. Roll-forward: with opening, movement and closing pairs, opening + movement = closing is
   checked on every row in `Decimal`; one failing or unreadable row means nothing is
   pre-selected and the screen names the row.
3. A column of "code name" cells is chosen as both code and name; the import splits it.
4. No currency column: the engagement's currency is used; a currency title over anything but
   currency codes is not chosen.
5. The confirmed layout is kept per client under a hash of the title rows (digits masked, so
   next year's dates match) and offered again, still for confirmation.

Limits, recorded and not fixed: without the screen (command line) the two-row export is
still refused as ambiguous; splitting a large file is out of scope.

## Part B, Phase 1 (29 Nov)

Work is on `evidence/final`. Results are in `docs/eval-results.md` under "Rows measured on
29 Nov 2026"; each row names its command.

- Rows rerun: oracle, prior-year, local 7B. New row: rules-only (`--client rules`).
- What the AI saves: the increment-8 flag is not built, so the runner now computes review load
  with it off and on from each run's decisions (`evals/agreement.py`, evaluation code only;
  no product default changed).
- Assistant, scripted: `uv run poe eval-assistant` gave `scripted: 11 of 11 passed`; the report
  now shows, per scenario, the specialist, the lookups, the questions put to the model, tokens
  and seconds.
- Assistant, live on the local 7B: `live: 6 of 8 passed` (scenarios 3 and 4 failed; table and
  reasons in `docs/eval-results.md`). A first attempt ran with the model's server stopped:
  all 8 live requests failed to connect, `live: 5 of 8 passed` on the guard rails alone. The
  server was started again from the session (`ollama serve`, nothing installed) and the run
  repeated.
- The final 7B row is the day's second run (no sleep): p50 140.26 s, p95 190.29 s.
- Commit `7136672` holds three pieces in one (pricing row, assistant report, rules-only row
  and agreement figures): the hook refused the first two commits and their files went in with
  the third. Left as pushed.
- ASSUMPTION-1: "questions" in the brief's assistant item means requests made to the model per
  scenario. The brief was cut off mid-sentence at that item, so anything after it was not
  received.
- Two 7B runs were spoiled by the computer sleeping (notes B and C in the results file).

## Needs Zeina

1. **Hosted row**: on 29 Nov `AUDITOR_AI_LLM_API_KEY` was not set as a Windows variable at
   user or machine level, nor in the session (checked true/false only; `.env` not opened).
   Store it for your user, then say so; the hosted run waits for your yes and a $2.00 cap.
   The price of `claude-fable-5-2` is in the table (checked against the pricing page, 29 Nov).
2. **The rest of the brief**: the message ended at Phase 1, item 3. Send the remaining phases.
3. **Sleep**: set Windows sleep to "Never" while a local evaluation runs, or its latency
   figures are spoiled.
