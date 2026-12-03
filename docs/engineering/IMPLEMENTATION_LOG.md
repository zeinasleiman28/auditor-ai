# Implementation log

What was changed, what was run and what it printed, by date, oldest first. Each working
session adds one entry at the end. A finding's status is not recorded here: it is recorded
only in `REVIEW_FINDINGS.md`, beside this file.

**An entry gives:** the date and the step (named as in the register); the files changed; each
command with the line it printed (never "tests pass"); what was not done; the provider, the
model and the cost of any paid call ("none" when there was none). Nothing from a client's
file: no account name, code or amount.

Work before 30 Nov 2026 is in `docs/increments/`, one log per increment. Those files are
history and are not continued.

The entries of 30 Nov and 1 Dec 2026 were moved here from the register on 1 Dec 2026,
unchanged.

**30 Nov 2026.**

- Both probe scripts re-run at `3619bca`: every result as first reported. Nothing fixed.
- Baseline on the main folder, just before `3619bca` was committed: `uv run poe check`,
  `2418 passed, 42 deselected in 409.58s (0:06:49)`, coverage 99.62%;
  `uv run poe check-browser`, `42 passed, 2418 deselected in 170.17s (0:02:50)`.
- `uv run poe check` in the `ingesting-agent` folder, with the new test file: ruff `All
  checks passed!`, `265 files already formatted`, mypy `Success: no issues found in 88
  source files`, `2418 passed, 42 deselected, 6 xfailed in 454.29s (0:07:34)`, coverage
  99.64%. The browser tests were not re-run there.
- `tests/unit/test_review_findings_p0.py` added: `6 xfailed in 5.98s`. Each test is an
  expected failure that states what must hold once its finding is fixed. Ruff: `All checks
  passed!`, `1 file already formatted`.
- `docs/adr/0019-a-reading-is-checked-not-proven.md` written as Proposed.
- L1 blocked: the command that would read the private folder was refused by the session's
  permission check, and the refusal was not worked around. The script
  (prints counts, true or false, and patterns with every digit and letter masked; no name,
  code or amount) waits for Zeina to run it or to allow it.

**1 Dec 2026.**

- ADR 0019, decision 1 revised on Zeina's instruction: an account is never set aside because
  its balance equals the accounts under it. The two F-01 tests were rewritten to say so.
- Two tests added for F-04 (the control totals given to the screen; the import refused when
  they differ from those approved). Both are expected failures.
- `tests/unit/test_findings_register.py` added: it reads this file and fails when a finding
  is IMPLEMENTED or VERIFIED without a commit, without a named test, or with a test that
  does not exist or is still marked as an expected failure.
- F-31 added: the meaning of `*` stays unverified until the firm's accountant confirms it.
- K1 widened on Zeina's instruction (the Lebanese reference verified against Decree 4665/1981
  and Decision 111/1982 with amendments; three languages; a client's codes kept apart; Company
  M's chart with the accountant). F-24 rewritten, F-32 to F-35 added. No classification was
  added or changed: neither text has been read yet.
- ADR 0019, decision 1 revised again on Zeina's instruction: a code that starts other codes is
  a candidate too, never set aside by its code alone. F-36 added with its test. About 20
  existing tests in 8 files rely on today's rule (a search for the words, not a run); each
  will be named when C1 changes it.
- The shape-only script was rewritten to read one named workbook and print less; it has not
  been run.
- Demo scope for 2 Dec approved by Zeina: C1 on every import path, Company M through the
  existing import screen, control totals tied to the approval. The made-up demonstration
  copy (F-23) is built only after the real file's structure is understood.
- Zeina's decisions on K1: F-32 decided (unverified rules become reasons for review, never
  hard violations; K1.2a, after the demo); the five statuses kept; six references to obtain,
  none found in a primary source by four web searches today; the request for the firm's
  chart and the `*` question added to the accountant's list. The header of
  `taxonomies/charts/lebanese.yaml` says the same. No classification was added or changed,
  and no code was changed.

**1 Dec 2026, step C1** (ADR 0019 accepted by Zeina, with the totals row as corroborating
evidence only).

What changed:

- `src/auditor_ai/ingest/validate.py` (new): the rows that may be summary accounts (a code
  that starts other codes; a code that does so without its trailing zeros and equals them),
  the reviewer's answer, and the comparison of a balance column with the debit and credit
  read beside it.
- `ingest/loader.py`: no account is left out without the answer
  (`IngestOptions.summary_accounts`); with no answer the file is refused row by row. A
  balance column that differs refuses the file unless the reviewer chose the columns
  (`accept_balance_difference`). Accounts with both sides filled are said in a note. The
  rule of ADR 0018, decision 3, is removed.
- `ingest/content.py`, `web/reading.py`: the reading carries the control totals, and for a
  worksheet with candidates what each answer imports to (accounts, totals, whether the
  file's totals row agrees).
- `web/state.py`: the import takes the answer and the approved number of accounts and
  totals, and is refused when it reads anything else.
- `web/static/app.js`, `app.css`: the "Summary rows" question (all or none), the control
  totals line, both sent with the import.
- `cli.py`, `reconcile/command.py`, `synthetic/models.py`: `--summary-accounts`.
- Existing tests changed because the rule changed, each for the reason given in ADR 0019:
  `tests/unit/test_ingest_loader.py` (8 tests now give the answer; one renamed to
  `test_parent_that_is_posted_to_is_read_when_the_reviewer_says_so`),
  `tests/unit/test_ingest_content.py` (the helper gives the answer; the firm's-layout test
  now covers the question), `tests/unit/test_web_reading.py` (3), `tests/unit/test_reconcile.py`
  (the helper gives the answer), `tests/unit/test_web_static.py` (the list of page
  functions), `tests/browser/test_import_reads_the_file.py` (the firm's layout now answers
  the question), and `data/synthetic/tb_parent_accounts.truth.yaml` (its answer). The
  figures every synthetic fixture imports to are unchanged.
- New tests: `tests/unit/test_ingest_validate.py` (16), four in
  `tests/unit/test_ingest_loader.py`, one in `tests/unit/test_reconcile.py`; the nine tests
  of `tests/unit/test_review_findings_p0.py` for F-01 to F-05 and F-36 now pass with their
  expected-failure marks removed.

Results on the final tree:

- `uv run poe check`: ruff `All checks passed!`, `268 files already formatted`, mypy
  `Success: no issues found in 89 source files`,
  `2452 passed, 42 deselected, 2 xfailed in 208.86s (0:03:28)`, coverage 99.65%.
- `uv run poe check-browser`: `42 passed, 2454 deselected in 94.49s (0:01:34)`.
- The two expected failures left are F-06 and F-07 (not in the approved scope).

Not done, and not to be read as done:

- No finding is IMPLEMENTED: nothing is committed, and no one but the implementer has run
  the tests. F-01 to F-05 and F-36 are IN_PROGRESS.
- The real workbook has not been through the import: the diagnostic waits for its path.
- On the screen the answer is for all the candidate rows or none; row by row is only on
  the command line (codes).
- After the accountant changes the columns, the candidate rows are not listed before the
  answer, and no control totals are shown or sent: that import is not tied to an approval.
- A request that sends no approved totals is not checked (the command line, `serve FILE`,
  a direct request).
- The answer is not kept with the client's layout: it is asked at every import.
- The chart reference and a mark in the file are not yet evidence: none is verified.
- `reconcile/check.py` still knows only a code that starts other codes (F-26).
- A balance cell that is not an amount is skipped by the comparison, and the note still
  says the column agrees "on every account row".

**1 Dec 2026, the documents** (a review by Fable 5.2; no application code changed).

What changed:

- `docs/engineering/OVERNIGHT_IMPLEMENTATION_DIRECTIVE.md` (new): Zeina's directive of
  1 Dec, copied byte for byte.
- `docs/engineering/IMPLEMENTATION_LOG.md` (new, this file): the "Log" section of the
  register, moved here unchanged, with the rules for an entry above it.
- `docs/engineering/evidence/README.md` (new): what a report holds and what it must not.
- `docs/engineering/REVIEW_FINDINGS.md`: the log taken out; F-37 to F-45 added (documents
  that disagree, and decisions for Zeina). No status of an existing finding was changed.
- `CLAUDE.md`: a section "Where things are", after the playbook section. No rule was
  changed or removed.

Not done, and not to be read as done:

- No rule that disagrees with another was settled: F-27 and F-37 to F-42 wait for Zeina.
- `CLAUDE.md` was not shortened, and no `.claude/rules/` file was made (F-43; proposed).
- `AGENTS.md`, `ENGINEERING_PLAYBOOK.md`, `docs/plan.md`, `docs/architecture.md` and every
  ADR are unchanged.
- The master project document on Google Docs was not read: the session could not open it.
- Nothing committed. Cost: none.

**1 Dec 2026, step C1, columns chosen by hand** (finding F-04; Opus 5.5 built, Fable 5.1
reviewed read-only; no paid call).

The gap: once the accountant changed a column on the import screen, the rows that may be
summary accounts were not listed, no control totals were shown, and the import sent none, so
that import was tied to nothing (listed as "not done" in the entry above).

What changed:

- `web/app.py`: `POST /api/upload/columns`, the same guards as `/upload/preview` (token and
  origin, an open engagement with no trial balance, the size cap, the extension), the same
  currency rule as the import (`currency_for_import`); nothing kept, the workspace untouched.
- `web/state.py`: `check_columns` reads the worksheet with the columns chosen through
  `ingest/content.prove`, by the unchanged loader, and returns the same `ReadingOut` the
  preview gives: the accounts, the control totals, the candidate rows with what each answer
  imports to, or what did not add up.
- `ingest/content.py`: `prove` takes `accept_balance_difference` and `column_currency`, so the
  check reads exactly as the import will.
- `web/static/app.js`: after every column or currency change the page asks the server, shows
  "Reading the file with the columns you chose…", keeps Import off until the reply has come back
  and adds up, then shows the summary-rows question and the control totals as for columns read
  by the program; the import sends the number of accounts and the totals it showed. The page
  no longer sends `accept_balance_difference`: a balance column that differs refuses the
  import, as it refuses the check. A reply for other columns, another file, or a screen the
  accountant has left is dropped.
- `docs/failure-matrix.md`: row 131. `tests/unit/test_web_app.py`: the route list.
- Tests: six in `tests/unit/test_review_findings_p0.py` (the totals for chosen columns, the
  candidate rows, what does not add up, the route's guards, a balance column that differs, the
  currency rule); `tests/browser/test_import_reads_the_file.py::test_columns_chosen_by_hand_are_read_before_the_import_and_tied_to_it`
  (a "Type" column between the code and the name: the accountant names the name column, the
  three padded summary rows are asked, 4 accounts and 300,000 a side are approved and imported);
  the not-in-balance test now checks that a changed column is read again and Import stays off;
  the signed-balances step of `test_import_workbook.py` waits for the check.

Independent review (Fable 5.1, read-only, on the first version): FAIL, two blocking findings,
both reproduced by the reviewer: (1) the check passed `accept_balance_difference=True`, so a
balance column that differs was accepted without a word (ADR 0019, decisions 2 and 6); (2) a
change A, B, A with B's reply in flight left Import off for good. Should fix: the check's
currency rule differed from the import's (a currency column, a typed currency the program does
not know); a refused check was cached under the columns alone; Back during a check brought the
screen back; focus lost on the reply. All six fixed the same day; the fixes have not been
re-reviewed. Not fixed: the A, B, A race and Back-in-flight have no browser test (not made
deterministic); an import with rows in several currencies sends the account count but no totals.

Results on the final tree:

- `uv run poe check`: ruff `All checks passed!`, `271 files already formatted`, mypy
  `Success: no issues found in 89 source files`,
  `2460 passed, 43 deselected, 2 xfailed in 437.18s (0:07:17)`, coverage 99.53%.
- `uv run poe check-browser`, first run on the final tree:
  `2 failed, 41 passed, 2462 deselected in 4705.49s (1:18:25)`; the two
  (`test_upload_to_sign_off.py`, `test_zero_balance_tab.py`, the last two of the run, neither
  touching the import screen) then `2 passed in 12.30s` run on their own. The run before the
  review fixes was `43 passed, 2458 deselected in 170.39s (0:02:50)`. The 78-minute run is
  explained by the Windows System log (Kernel-Power events 506 and 507): the computer
  entered Modern Standby at 21:32:44 and left it at 22:48:07; the run ended at 22:48:39.
  The two tests were the ones running when it slept and timed out across the sleep
  (Playwright's 30 s). Their tracebacks were not kept (only the summary lines were).
  Run three times on their own afterwards: `2 passed in 12.89s`, `2 passed in 9.25s`,
  `2 passed in 5.94s`. The second full run on the same tree:
  `43 passed, 2462 deselected in 148.48s (0:02:28)`.
- `tests/unit/test_findings_register.py`: `6 passed`.

Not done, and not to be read as done:

- Nothing committed; F-04 stays IN_PROGRESS. The review fixes are not independently verified.
- A request that sends no approved totals is still not checked (the command line, `serve FILE`,
  a direct request).
- The two open expected failures are still F-06 and F-07.
- Cost: none.

**1 Dec 2026, step C1, columns chosen by hand: verification finished** (Opus 5.5 built;
Fable, read-only, reviewed; no paid call). Zeina set the workflow the same day: Fable advises
before a build and reviews after it, for every milestone.

Second review (Fable, `claude-fable-5-1`, on the fixed tree): PASS WITH FIXES. Both blocking
findings of the first review confirmed fixed (the second with a node harness replaying the
A, B, A race). Remaining: (A) the preview path proved a file whose currency column held LBP
while the engagement was in USD, and the import then refused it; (B) a refused check (500,
409, 413) was cached under the fields' key and never sent again; (C) a currency the page
itself refused was still sent to the check, so one sentence showed twice; (D) Enter in the
currency field with changed columns needed a second Enter; (E) typing a currency left the old
"Checked" line and totals on screen; (F) `ImportForm` still accepted `accept_balance_difference`
from a direct request.

What changed for them: `ingest/content.py` (`read_by_content` and `prove` take
`column_currency`), `web/reading.py` (`_read_one` and `read_sheets` pass the engagement's
currency as what a currency column must hold), `web/state.py` (the field removed from
`ImportForm` and `ingest_options`), `web/static/app.js` (`sendFile` returns the status; a
non-422 refusal is marked `retry` and sent again; the currency guard on the change event and
on Enter; Enter runs the check first when nothing is shown; stale totals removed while a typed
currency changes). Tests: `tests/unit/test_review_findings_p0.py::test_the_preview_reads_a_currency_column_as_the_import_does`,
`::test_the_import_takes_no_option_to_accept_a_balance_column_that_differs`.

Third review (Fable, `claude-fable-5-1`): PASS for F-04. A to F and both blocking fixes hold
(unit tests run, node harness for B and the race). Three minor page items fixed the same hour
(the Enter path had no currency guard; after a non-422 failure Enter did not send the check
again; stale totals were removed even when the currency came from the file's own column).
One pre-existing bug found: F-46.

Results on the final tree, nothing changed under the run (`git diff | md5sum` identical before
and after: `2452e1e17726b82e0edaf967bb5234a2`):

- `uv run poe check`, 23:27 to 23:36: ruff `All checks passed!`, `271 files already formatted`,
  mypy `Success: no issues found in 89 source files`,
  `2462 passed, 43 deselected, 2 xfailed in 484.74s (0:08:04)`, coverage 99.53%.
- `uv run poe check-browser`, 23:36 to 23:39: `43 passed, 2464 deselected in 215.98s (0:03:35)`.
- `tests/unit/test_findings_register.py`: `6 passed`.
- The run before it (started while the last three page edits landed, so not a clean record):
  `2462 passed, 43 deselected, 2 xfailed in 346.82s`; `43 passed, 2464 deselected in 245.39s`.

Fable's assessment of the whole product, asked for by Zeina, is kept verbatim in
`FABLE_ASSESSMENT_2026-12-01.md` beside this file. It names F-26 as the next milestone and
adds F-47 and F-48 to the register. No code was changed for it.

Not done, and not to be read as done:

- Nothing committed; F-04 stays IN_PROGRESS by the register's rule. The whole of C1 apart
  from the columns check has had no independent review.
- The A, B, A race, Back during a check, and the Enter paths are checked by the reviewer's
  node harness and by reading, not by an automated test.
- The command line and `serve FILE` still send no approved totals (F-26's milestone).
- The agent tool offers "fable" with no version; every review today ran as `claude-fable-5-1`,
  not 5.2.
- Cost: none.

**1 Dec 2026, F-26: the proof command follows ADR 0019** (Fable's milestone 1, approved by
Zeina; Opus 5.5 built; no paid call).

Reproduced first, on made-up files run through `auditor-ai reconcile`: the padded file (1000
over 1100 and 1200) with `--summary-accounts all` gave `Reconciliation: FAIL`, exit 1, with
`account_row_left_out_no_reason 3`, `account_row_count_differs 1` and both totals differing,
on an import that was right; with `none` it passed but counted `summary accounts read as
accounts: 0`. The prefix file (5 over 512 and 53) with `all` passed with the reason "summary
account equal to the accounts under it": the check's own evidence, which ADR 0019 does not
allow.

What changed:

- `reconcile/check.py`: `summary_candidates` (the check's own copy of the import's rule: a
  code that starts other codes; a padded code that equals the accounts under it);
  `Claim.summary_answer` and `Claim.set_aside`; the candidates per currency; a row left out
  only when the answer names it ("set aside by the reviewer's answer", with "does not equal
  the accounts under it" when it does not); a candidate the answer made an account is
  counted and reported; one set aside but imported is `summary_account_counted_twice`; one left
  out without the answer is `summary_account_left_out_without_the_answer`. The three old
  reasons (no balance, equal to its accounts, proven by the totals row) are gone: a row is
  never left out on the check's own evidence. The module docstring says so.
- `reconcile/command.py`: the claim carries the answer.
- `cli.py` unchanged: every file command already prints the account count and the totals
  per currency (`_report_ingest`); nothing approves them there, and the log says so.
- `tests/unit/test_reconcile.py`: four new tests (the padded file under all, none, no answer
  and counted twice; the answer as the one reason, with codes; the command on the padded and
  a balanced prefix file; the two copies of the rule agree on three sheets); the firm claim
  carries the answer; the counted-twice test expects 0 read as accounts; the report test's
  wording.
- `docs/failure-matrix.md` row 132; ADR 0019, consequences; register F-26 IN_PROGRESS.

One of Fable's acceptance lines was wrong for its fixture: `PREFIX` with `none` does not
balance (600 against 300), so the import refuses it; the test uses a prefix file that balances
with the parent as an account.

Results:

- `uv run pytest tests/unit/test_reconcile.py tests/unit/test_review_findings_p0.py
  tests/unit/test_cli.py`: `161 passed, 2 xfailed in 25.18s`.
- `uv run poe check`, 23:55 to 00:00 (2 Dec): ruff `All checks passed!`, `272 files already
  formatted`, mypy `Success: no issues found in 89 source files`,
  `2465 passed, 43 deselected, 2 xfailed in 264.35s (0:04:24)`, coverage 99.53%.
- The browser tests were not run: no page or route changed.
- `tests/unit/test_findings_register.py`: `6 passed`.

Not done, and not to be read as done:

- Nothing committed. Fable's independent review of this diff was asked for; its result is
  recorded below when it comes.
- The command line and `serve FILE` print the totals and approve nothing.
- Cost: none.

**2 Dec 2026, F-26: review and fixes** (Fable reviewed read-only; Opus 5.5 and Fable 5.2
sessions fixed; no paid call).

First review (`claude-fable-5-1`): PASS WITH FIXES, no blocking finding. It ran the check's
copy of the candidate rule against the import's on 20,000 random code sets: no disagreement.
Fixed after it: a file with candidates and no answer is `asked_summary_rows`, apart from
`figures_not_proven` (`reconcile/command.py`); a totals row that adds only the lowest-level
accounts while the answer made candidates accounts is left out with its own reason and is a
finding, `totals_row_disagrees_with_the_answer`, with its own line on the terminal; a subtotal
row has its own reason; a heading set aside is said to have no balance; the fixtures test runs
every fixture that imports with its own truth file's options and answer (12 files;
`tb_subtotal_rows` failed before and passes); the parity test has three more sheets.

Second review (`claude-fable-5-2`): FAIL on one hole in those fixes: a totals row with a
label ("Total général", in the name or the code cell) was taken as a subtotal row before the
disagreement was looked for, so `none` on such a file passed. Fixed: the disagreement is
looked for first; `test_a_totals_row_that_disagrees_with_the_answer_is_said` covers three
labels in both cells. Its three minor items fail safe and are F-49. This last fix has not been
re-reviewed.

Results:

- `uv run poe check` on the tree before the last fix, twice, the diff checksum
  `456e3b4a33144cd1fb5f60c20c62d518` the same before and after each:
  `2475 passed, 43 deselected, 2 xfailed in 35650.82s (9:54:10)` (00:11 to 10:05; the computer
  was in standby from 00:12 to 09:23, System log events 506 and 507) and
  `2475 passed, 43 deselected, 2 xfailed in 2073.91s (0:34:33)` (09:33 to 10:07, one standby).
- `uv run poe check` on the final tree, 10:10 to 10:16, checksum
  `99f56aef0dd63db8fe51ab53e2deb8ba` before and after: ruff `All checks passed!`,
  `272 files already formatted`, mypy `Success: no issues found in 89 source files`,
  `2475 passed, 43 deselected, 2 xfailed in 356.89s (0:05:56)`, coverage 99.54%.
- Two Fable sessions stalled across a standby and gave no report; the third ran with the
  computer kept awake.
- The browser tests were not run: no page or route changed.

Not done, and not to be read as done:

- Nothing committed; F-26 stays IN_PROGRESS. The last fix is not independently verified.
- F-49 (three small differences between the check and the import on subtotal rows).
- Cost: none.

**2 Dec 2026, C1, F-04 and F-26: the milestone closed for review** (no paid call).

- Final review of the last F-26 fix (Fable, `claude-fable-5-2`, read-only): PASS for F-26 as a
  whole. It ran `tests/unit/test_reconcile.py` (`60 passed`) and a probe of five cases on the
  padded sheet: no false pass and no false fail from testing the totals row before the label.
- F-49 assessed by the same review: one of its three differences fixed (the check reads a
  subtotal label as the import does: `unicodedata` NFKC, format characters removed; the test
  adds a label with a direction mark and one in full-width letters); two left open as Zeina's
  decisions, written in the register.
- `uv run poe check-browser`, 10:26 to 10:29, before that three-line fix, the diff checksum
  `99f56aef0dd63db8fe51ab53e2deb8ba` the same before and after:
  `43 passed, 2477 deselected in 189.04s (0:03:09)`.
- `uv run poe check` on the final tree, 10:30 to 10:35: ruff `All checks passed!`, `272 files
  already formatted`, mypy `Success: no issues found in 89 source files`,
  `2475 passed, 43 deselected, 2 xfailed in 299.14s (0:04:59)`, coverage 99.54%.

Not done, and not to be read as done: nothing committed (the commit messages wait for Zeina's
approval), so by the register's rule F-01 to F-05, F-36, F-04 and F-26 stay IN_PROGRESS; C1
apart from the columns check has had no independent review. Cost: none.


**3 Dec 2026, integration test of `slymanosky-version`** (Opus 5.5, no paid call; asked by
Zeina; not a playbook stage).

- Branch `integration/test-merge`, worktree `C:\Desktop\auditor-ai-integration`, from
  `ingesting-agent` at `3619bca` plus a byte-for-byte copy of its 34 uncommitted files.
  `main` and the `ingesting-agent` tree were not changed.
- Merged: one line of `998d6ee` (a blank API key is refused); test and failure-matrix row 133.
- Excluded: twelve groups of changes that weaken a control or contradict F-31, F-32, ADR 0016
  or ADR 0019, or that `ingesting-agent` already has. Each is in
  `evidence/2026-12-03-integration-slymanosky-version.md` with its reason.
- `uv run poe check`: `2478 passed, 43 deselected, 2 xfailed`, coverage 99.54%, ruff, format
  and mypy clean. `uv run poe check-browser`: `43 passed`.

Not done: no independent review; no finding's status changed. Cost: none.
