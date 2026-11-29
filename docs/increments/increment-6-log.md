# Increment 6 log: a web UI an accountant can use without a terminal

Branch `feat/increment-6-accountant-ui`, from `main` at `73e3d60` (12 Nov 2026). One entry per
step: what changed, why, and the evidence. Synthetic fixtures only; nothing under
`data/private/` is opened, listed or run.

## Baseline

`main` was up to date with `origin/main` and had no tracked change (`git status --short`
listed only the untracked audit files and `Claude outputs/`, which were there before this
run and are never committed). `uv run poe check` on `main`:

```
All checks passed!
156 files already formatted
Success: no issues found in 58 source files
TOTAL                                         4435      0    968      0   100%
Required test coverage of 95.0% reached. Total coverage: 100.00%
==================== 1294 passed, 11 deselected in 58.01s =====================
```

Test count before the increment: 1294 passed, 11 deselected (the browser tests); coverage 100%.

## Step 1: the UI rules are in CLAUDE.md

The section "UI rules: the user is an accountant, not an AI or software person" was inserted
word for word, as a `##` section like every other one. Nothing already in the file was
reworded, moved or removed. It sits after "Zeina's machine" and before "Renaming the project":
that is the end of the block of rule sections (Conventions, Working rules, Git workflow,
Zeina's machine) and directly in front of the next piece of reference material.

Why: every later step changes what an accountant reads on screen, and these rules are the
bar each of those changes is judged against, so they have to be in the file every session
reads first.

Two existing lines sit awkwardly beside the new rules. Both are kept; see QUESTIONS FOR ZEINA.

## Step 2: the server can start empty and build the review from an upload

What changed. A new `web/state.py` holds the one review of a run in a `Workspace` with four
phases: `empty`, `working` (with "done of total" accounts), `ready` and `failed` (with a
message written for the accountant and, for a refused file, its row problems). `AppState`
moved there unchanged. `create_app` now takes either a ready `AppState` (what `serve FILE`
builds, exactly as before) or a `Workspace`; every review route asks the workspace for the
open review first and answers 409 "no trial balance is open" until there is one.
`GET /api/status` reports the phase; `POST /api/upload` takes the file as the raw request
body and the per-file options of `serve FILE` as query parameters (an `UploadForm`, extra
fields forbidden). The body is counted as it streams and refused at the ingest cap whatever
`Content-Length` claims; the bytes go to a new private temporary folder as `upload.csv` or
`upload.xlsx` (the browser's name never becomes a path; only a cleaned display name is
kept), the unchanged `load_trial_balance` reads them, and the folder is removed in a
`finally`. Mapping proposals then run on a standard-library thread through the same
`CliPipeline` functions `serve FILE` uses; progress comes from a new `on_batch` callback on
`AgentProposer.propose_accounts` (counts only; the prompt and `PROMPT_VERSION` are
untouched). A second upload is 409 while a review is being built or open; a refused file
leaves the start screen open for another.

In `cli.py`, `serve`'s file argument is optional. With a file nothing changes. Without one,
the per-file options are refused (argparse exit 2, naming them), a missing model backend is
refused before the URL is printed, and the summary line and `--metrics-out` are written
from the uploaded run when the server stops.

Why. The accountant must never type a command, so the server has to come up before there
is a file; and the same pipeline must run for an upload as for the file argument, or the
demo and the upload would disagree.

Two findings on the way. The repository already had a static test forbidding any logger
reference under `web/` (`test_the_web_layer_never_touches_the_logger`), so the "technical
detail goes to the log" requirement is met through one new function,
`observability.log_failure(event, exc)`, which writes the event and the exception's class
only (`review_failed: RuntimeError`); the web layer cannot pass text into a record. And a
file name longer than 80 characters is shortened by its stem, keeping the extension visible.

Red, then green:

```
ERROR tests/unit/test_web_upload.py          (ModuleNotFoundError: auditor_ai.web.state)
1 error in 2.89s
14 failed, 1 passed, 58 deselected in 15.34s (tests/unit/test_cli.py, the serve-without-a-file tests)
```

```
TOTAL                                         4648      0    998      0   100%
==================== 1320 passed, 11 deselected in 48.39s =====================   (commit 1)
TOTAL                                         4728      0   1016      0   100%
==================== 1349 passed, 11 deselected in 47.23s =====================   (commit 2)
```

Machine note: two runs of the suite on this machine took 155 s and 982 s with no test
slower than 0.6 s when timed (`--durations`); the same files run in 16 to 48 s otherwise.
Nothing in the suite waits; the slowness is the machine, not a test.

## Step 3: the start screen and the progress screen

What changed. The page now begins by asking `GET /api/status`. When nothing is open it shows
one card: one sentence saying what to do, a drop area with a "choose a file" link (`.csv` or
`.xlsx`), the client's name and code, the period, the currency, the reviewer's name, a folded
"More options" (number format, sheet, Arabic Windows CSV, summary accounts) and one primary
button, Start. The file goes up as the raw body with the fields as query parameters
(`uploadRequest`). While the server works the card reads "Reading the file…" and then
"Classifying accounts, 12 of 19", polled every 1.5 s, with a bar whose width is set through
the CSSOM (the only way the CSP allows). A refused file shows the server's sentence and its
row problems, one per line, with "Try another file", which returns to the start card; the
server keeps the failed state, so a reload shows the same. When the review is ready the card
closes and the existing queue loads exactly as before. The page opened without its key now
says "This page was not opened the right way. Close it and open the review again from its
desktop shortcut." (no command name). No inline script, handler or style was added; the
static CSP tests are unchanged and pass. Keyboard shortcuts are ignored until the review is
open.

Why. Rule 6: the accountant uploads in the browser and never sees an empty table while the
model works; rule 3: a refused file says which rows to fix.

Smoke in a real browser (scratch script on the synthetic file, not committed): the start card
rendered, `tb_small_usd.csv` uploaded through the form, the review opened with 19 accounts
and the header showed the file and the entity; a second tab went straight to the review. The
browser console reported one error, a `pattern` attribute whose hyphen the browsers' `v`
flag rejects; fixed by escaping it.

Red, then green:

```
FAILED tests/unit/test_web_static.py::test_the_start_screen_has_every_field_one_primary_button_and_a_file_picker
FAILED tests/unit/test_web_static.py::test_the_blocker_names_no_command_or_url
FAILED tests/unit/test_web_static.py::test_upload_request_sends_the_raw_file_and_the_fields_as_query_parameters
FAILED tests/unit/test_web_static.py::test_working_text_counts_accounts_in_words
FAILED tests/unit/test_web_static.py::test_failed_card_lists_each_problem_and_offers_another_file
5 failed, 11 passed in 0.96s
```

```
TOTAL                                         4728      0   1016      0   100%
==================== 1354 passed, 11 deselected in 39.81s =====================
```

(One detour: the node helper in `test_web_static.py` decoded node's output with the Windows
code page, so "…" came back as U+FFFD; it now decodes UTF-8. A helper fix, no assertion
changed.)

## Step 4: a desktop launcher

What changed. `scripts/Start Auditor AI.cmd` is five lines: go to the project folder, select
the local backend, say "Keep this window open", run `auditor-ai serve --agent` (no file: the
start screen). `.gitattributes` gives `.cmd` files CRLF endings so Windows reads them; the
script has no labels, so LF would work too. `docs/firm-deployment.md` gains "Start without a
terminal": Send to → Desktop, double-click, upload, sign off, close. A test reads the command
inside the script, parses it with the real argparse, checks it is `serve` with no file and
`--agent`, runs the same per-file-option check as `main`, and builds `Settings` from every
`set AUDITOR_AI_*` line (an unknown name fails, and the backend must be `local`); another
test checks the `.gitattributes` line.

Why. Rule 6: the accountant never opens a terminal. The model tag and the run settings stay in
`.env` (deployment step 5), so the launcher never needs editing.

Red, then green:

```
FAILED tests/unit/test_docs_commands.py::test_the_launcher_starts_serve_without_a_file_on_the_local_backend
FAILED tests/unit/test_docs_commands.py::test_the_launcher_reaches_windows_with_crlf_line_endings
2 failed, 6 passed in 0.83s
```

```
TOTAL                                         4728      0   1016      0   100%
==================== 1356 passed, 11 deselected in 41.91s =====================
```

## Step 5: plain words everywhere

### Part 1: the certainty word and the plain reasons, derived on the server

What changed. `config.py` gains `fairly_sure_confidence = 0.70` (PLACEHOLDER, to confirm with
the firm; it may not exceed the auto-pass threshold, and `.env.example` lists it). A new
`web/wording.py` is the one place raw values become sentences: `Certainty.word(score)` gives
"Sure" at or above the triage auto-pass threshold (read from the policy, not a constant),
"Fairly sure" at or above 0.70, "Unsure" below; `plain_reason(flag)` gives each flag the
triage and the prior-year proposer write a sentence ("New account", "AI fairly sure", "Large
balance", "Breaks a rule: a class 7 (revenue) account cannot go to Cash and cash
equivalents", "Renamed since last year (was Bank)", "Balance moved to the credit side since
last year"), a "why" clause, whether it is a hard rule break, and whether it pins the account
to an individual decision (unsure, a rule broken, a balance that changed side; a rename does
not pin, as decided at STOP 1). A flag the module has never seen is shown as it is, never
hidden. `why_not_automatic` writes the one line for a sure suggestion that still waits
("Sure, but every new account is checked once before its line is reused next year").
`plain_gate` gives every check a title ("Every account is decided") and plain details ("411
was rejected and has no line"); `plain_move` writes "Inventories: 100.00 → 250.00";
`review_message` gives every refusal the session raises a sentence; `plain_ingest_problem`
replaces a setting name in an ingest problem with the control on the start screen.

Every queue row now carries `certainty`, `reasons`, `why_not_automatic`, `suggested_by`
("Suggested by AI", "Used last year", "Decided by Zeina", "No suggestion yet") and
`explanation` (the AI's words without the audit suffix, last year's approval, or the
reviewer's note); every line option a plain `reason`; every event a `label` and the two line
titles; every gate a `title` and `plain` details; every move a `text`; the engagement an
`empty_message`. The raw `confidence`, `flags`, `rationale`, gate names and details stay in
the API for the audit trail and the existing tests. Every refusal of a review route is now a
`RefusalError` with a `message` beside its unchanged `detail`; the demo's quoted body
`{"detail": "forbidden origin"}` is untouched.

Why. Rule 1 and rule 2: the accountant reads accounting words and a reason per row, and the
page must not have to parse our flag strings; rule 3: every error says what happened and
what to do.

Red, then green:

```
ERROR tests/unit/test_web_wording.py          (ModuleNotFoundError: auditor_ai.web.wording)
FAILED tests/unit/test_config.py::test_fairly_sure_threshold_defaults_and_must_stay_below_sure
FAILED tests/unit/test_web_queue.py::test_rows_carry_the_certainty_word_the_reasons_and_who_suggested
FAILED tests/unit/test_web_queue.py::test_a_sure_suggestion_that_waits_says_why
FAILED tests/unit/test_web_queue.py::test_line_options_carry_a_plain_reason
FAILED tests/unit/test_web_app.py::test_every_refusal_carries_a_plain_message_beside_its_detail
FAILED tests/unit/test_web_app.py::test_rows_events_gates_and_moves_carry_the_plain_fields
6 failed, 80 passed in 4.29s
```

```
TOTAL                                         4993      0   1068      0   100%
=============== 1377 passed, 11 deselected in 104.76s (0:01:44) ===============
```

### Part 2: the page in plain words, five columns

What changed. The page now shows only the derived words. Tabs: To check (both waiting
statuses), Accepted automatically, Approved, Rejected, No suggestion yet, All. Five columns:
Code, Account, Amount, Goes to, Why flagged (the reasons, rule breaks in red); no class, side,
score, flag count or status chip per row. One sentence at the top of each screen says what to
do there. The panel shows "From the trial balance", "Suggested line" with a coloured dot and
its word (Sure, Fairly sure, Unsure), who suggested it, the one line for a sure suggestion
that still waits, the AI's explanation (or last year's approval, or the reviewer's note),
"Why this needs your check", and a History in words ("Changed from Cash and cash
equivalents to Revenue"). The buttons read Approve, Reject, Change line, Later; the picker
greys a line with "Not allowed for a class 7 (revenue) account" and records "Zeina changes X
to Y". The keyboard legend sits behind a "?" button (and the ? key); the footer keeps the
counts. "Statements and sign-off" lists the checks as OK / Not yet with their titles and
plain details, the large changes since last year as "Inventories: 100.00 → 250.00", and a
sign-off form in plain words; after signing it says the decisions are saved and shows no
file path. Every error toast is the server's message. A lost connection shows a banner that
stays ("This window has lost its connection to the review. If the review was closed,
decisions not yet signed off are lost. Press Retry") instead of an eight-second toast, and a
401 after a restart says to open the review again from the desktop shortcut.

The browser click-through (`tests/browser/`) was rewritten for the new words, assertion for
assertion, and every server it starts now writes under a temporary private folder, never
`data/private/` (STOP 1, question 1); item 9's `git status` check became a unit test that
asks `git check-ignore` about the three release paths. `docs/demo.md` changed only the words
that name things on screen; every command line is untouched and its guarding test still
reads the gate name and detail from part (b).

Why. Rules 1, 2, 3 and 5. The raw values stay in the API for the audit trail; nothing the
accountant reads carries a score, a flag, a line id, a path or a command.

Red, then green (the static tests of part 1 already covered the page's new strings; the
browser run is the proof):

```
12 passed in 10.34s     (uv run pytest -m browser tests/browser, after the rewrite)
```

```
TOTAL                                         4993      0   1068      0   100%
=============== 1378 passed, 12 deselected in 106.12s (0:01:46) ===============
```

### Part 3: the forbidden words are a test

What changed. `tests/unit/test_web_ui_words.py` holds the list from UI rule 1 (agent,
proposer, confidence, conf, triage, flag, unproposed, auto-pass, threshold, token, session,
plus model, llm, taxonomy, rationale, command names, option names, Windows paths, raw line
ids, raw flags, raw scores) and fails if one appears, as a whole word, in the visible text and
shown attributes of `index.html`, in any string or template literal of `app.js` that could
reach the screen (markup and interpolations stripped; a bare key or path is not a sentence),
in the wording tables, or in any derived field of any API body: the status, the queue, an
account, the line options, the release, every refusal, a sign-off, the events, and the
upload's refusals (wrong type, wrong media type, a missing field, an unbalanced file, a file
over the cap). The AI's explanation is data and is excluded; the raw `detail` of a refusal is
never shown and is excluded.

Why. Rule 1 enforced by CI: a word that comes back in a later change fails the suite instead
of reaching the accountant.

What it caught at once. The toast for a correction against the chart rule said "Recorded as
an exception to the chart of accounts": "exception" reads as a software word, so it now says
"a departure from the chart of accounts". The test also showed that the raw rule text in a
decision's `warnings` is never displayed (the page shows a fixed sentence), so `warnings` is
not a screen field.

Red, then green:

```
FAILED tests/unit/test_web_ui_words.py::test_the_script_shows_no_forbidden_word
FAILED tests/unit/test_web_ui_words.py::test_no_api_message_for_the_screen_carries_a_forbidden_word
2 failed, 3 passed in 1.56s
```

```
TOTAL                                         4993      0   1068      0   100%
=============== 1383 passed, 12 deselected in 108.38s (0:01:48) ===============
```

## Step 6: review grouped by statement line

### Part 1: group approval on the server, as its own audit event

What changed. Every queue row now says whether it is `pinned` (no suggestion, the AI unsure,
a rule broken, or a balance that changed side since last year: each needs an individual
decision) and carries `line_order`, the suggested line's position in the taxonomy. A new
`POST /api/lines/{line_id}/approve` with `{codes}` approves the waiting accounts of one line
in one request, under the session lock, and records each as the event `group-approve`
("Approved with its group" on screen), distinct from `approve`. The request is refused as a
whole, nothing changed, when a code is unknown, is not on that line, is already decided, or
is pinned; the message names the codes and says "one by one". Bulk approval of a selection
refuses pinned codes the same way (bulk rejection does not: a rejection is a decision). The
event model is unchanged: a new action string was the smallest change that keeps the two
kinds apart in the audit trail. Nothing changed in what counts as final for the gates.

Why. Rule 4: a rule enforced only in the page can be bypassed by calling the API directly, so
the server is the one that refuses; and the audit trail must show that an account was
approved with its group rather than looked at on its own.

Tests: a clean group is approved and each event is `group-approve`; a group with a pinned
row is refused and no row changes; an Unsure row is refused from its group; a code from
another line, an already decided code, an unknown code, an empty list and an extra field are
refused; bulk approval refuses a pinned row; the gates give the same result for a review done
by groups and one done account by account; a Hypothesis test over every subset of a clean
group shows that no row outside the request changes.

Red, then green:

```
FAILED tests/unit/test_web_groups.py::test_rows_say_whether_they_are_pinned_and_carry_the_line_order
FAILED tests/unit/test_web_groups.py::test_a_clean_group_is_approved_and_each_event_is_a_group_approval
FAILED tests/unit/test_web_groups.py::test_a_group_with_a_pinned_row_is_refused_as_a_whole
FAILED tests/unit/test_web_groups.py::test_an_unsure_row_is_refused_from_its_group
FAILED tests/unit/test_web_groups.py::test_a_code_from_another_line_or_already_decided_or_unknown_is_refused
FAILED tests/unit/test_web_groups.py::test_bulk_approval_refuses_a_pinned_row_but_bulk_rejection_does_not
FAILED tests/unit/test_web_groups.py::test_the_gates_agree_for_group_and_individual_approval
FAILED tests/unit/test_web_groups.py::test_group_approval_never_changes_a_row_outside_the_request
FAILED tests/unit/test_web_app.py::test_the_route_list_covers_every_api_route
FAILED tests/unit/test_web_app.py::test_every_api_route_needs_the_token[/api/lines/pl.revenue/approve]
FAILED tests/unit/test_web_app.py::test_every_api_route_refuses_a_foreign_origin[/api/lines/pl.revenue/approve]
11 failed, 50 passed in 24.84s
```

```
TOTAL                                         5037      0   1082      0   100%
=============== 1393 passed, 12 deselected in 116.18s (0:01:56) ===============
```

(One detour: `from conftest import ...` in a unit test resolves to the browser conftest in
the full run, so the property test builds its session from the synthetic CSV and truth file.)

### Part 2: the queue grouped by statement line

What changed. On the "To check" tab the accounts are no longer one flat list. A pinned
section, "Check these one by one", comes first with the accounts that need an individual
decision; then one group per statement line, in the taxonomy's order, each with a header
("Property, plant and equipment · 2 accounts") and one "Approve group (N)" button that sends
that group's codes to the new route. The toast says "2 accounts approved under Property,
plant and equipment" and the history reads "Approved with its group". The header checkbox
selects every account shown; the selection bar's "Approve selected" and "Reject selected"
are visible buttons. Keyboard movement follows the displayed order. The other tabs stay
flat. A node test checks the grouping function (pinned first, one group per line in
taxonomy order, codes sorted) and a static test the group markup; the click-through still
passes; a headless-browser run on the seeded session approved a group through its button.

Why. Rule 4: accountants read by statement line, so a misplaced account stands out inside
its group; the pinned ones cannot ride along.

One layout defect found on the screenshot and fixed before the commit: the group headers were
sticky with the grid header's offset although the list is its own scroll box, which hid the
first pinned account behind a blank band.

Green:

```
TOTAL                                         5037      0   1082      0   100%
============= 1395 passed, 12 deselected in 47873.88s (13:17:53) ==============
```

(The wall clock is the machine, which slept during the run overnight; the suite itself runs
in about two minutes, as the earlier lines show.)

## Step 7: the explanation must match the account

The cause. Account 101 is "Share capital", class 1, a credit balance; its explanation on screen
read "Share capital is a class 4 credit balance". Nothing of ours writes a class number into
a rationale: the agent copies the model's text as data and only collapses whitespace, and the
prompt's chart hints tell the model that class 1 maps to equity. A test replays a recorded
model reply with that exact sentence through the real `AgentProposer` and shows the decision's
rationale is the sentence verbatim: the class is the model's own mistake, so the fix is a
deterministic check, not a code fix (and not a prompt change: rule 4 of this run).

What changed. `mapping/explanation.py` has one function, `mismatches(text, code,
chart_class, side)`, that compares every chart class ("class 4", "classe 4"), balance side
("debit balance", "credit side", "solde débiteur") and account code ("account 401", "code
401", "compte 401") the explanation names with the account's own, and returns a plain clause
per difference. `triage` runs it on every proposal that is not a human decision, after the
existing validators, and adds the hard flag `RULE: the explanation does not match this
account (names class 4; the account is class 1)`. On the page the text is hidden (the
`explanation` field is None; the raw rationale stays in the API for the audit trail), the
reason reads "The AI's explanation did not match this account and was hidden", the account
is pinned to an individual decision, and group or bulk approval refuses it. An explanation
that names nothing passes; a zero balance names no side and a code outside the chart names
no class. Failure-matrix row 50.

Why. Rule 7: a reviewer who reads a wrong class next to a right line, or the reverse, cannot
tell which to trust. The check is strict on purpose: a false alarm costs one individual
check, never a wrong figure. The oracle's rationale ("ground truth") names nothing, so the
evaluation in CI is unchanged.

Red, then green:

```
ERROR tests/unit/test_explanation.py          (ModuleNotFoundError: auditor_ai.mapping.explanation)
```

```
TOTAL                                         5074      0   1102      0   100%
=============== 1401 passed, 12 deselected in 118.40s (0:01:58) ===============
```

## Step 8: the download, the browser test, the documents, the self-check

A1, the download (approved at STOP 1). `GET /api/workbook` builds the signed statements as an
Excel file in memory (`export.workbook_bytes`, the same workbook `--export` writes) and the
page's "Download the Excel file" button, shown once signed, fetches it with the key and lets
the browser save it as `statements-<client>-<period>.xlsx`. Nothing is written into the
project folder; before the sign-off the route answers 409 with "Sign off first". A test loads
the downloaded bytes with openpyxl, reads "Signed off by Zeina" on the cover and checks that
no `.xlsx` exists anywhere under the test's folder. (A first version compared two downloads
byte for byte; an xlsx carries its creation time, so the test compares the content.)

The browser test. `tests/browser/test_upload_to_sign_off.py` starts `auditor-ai serve
--agent` with no file, the local backend on a fake model that answers the fixture's truth
lines (one account unsure, so one is pinned), and a temporary private folder; then, in a real
browser: the start screen, the upload of `tb_small_usd.csv`, "Preparing the review", the
grouped queue with the unsure account on top, every group approved through its button, the
pinned account decided on its own after reading "AI unsure", every check OK, the sign-off,
the download (the saved file starts with `PK`), and a fresh visit that goes straight to the
signed review. The suite-wide fixture that deletes every `AUDITOR_AI_*` variable during a
test is overridden in that module (the server reads them while the test runs); the
developer's `.env` stays unread. Both browser modules together:

```
13 passed in 10.89s     (uv run pytest -m browser tests/browser)
```

One run before the fixture override failed the click-through's item 7 as well as the new
test; items 1 to 7 and the whole suite passed on every run since (three runs), and item 7
now prints the undecided accounts if it ever fails again. Not reproduced.

The documents. `docs/threat-model.md` gains "The upload endpoint": what an attacker can send,
what stops it, the test that proves it. `docs/failure-matrix.md` rows 51 to 58: the lying
`Content-Length`, the wrong kind of file, the file name as a path, the second upload, a
failure while preparing, a pinned account in a group or bulk approval, the server stopping
while the page is open, a developer word coming back. ADR 0009 records the raw-body upload
(no new dependency; multipart rejected), one trial balance per run (several clients rejected
for now), group approval as its own event (reusing `approve` rejected; page-only enforcement
rejected), the wording derived on the server, and the download. `docs/roadmap.md`: increment
6 done, "save work as you go" first, several clients at once planned, the 0.70 threshold
among the thresholds to confirm with the firm. `docs/demo.md` gains an optional part (g) with
no command line; `docs/firm-deployment.md` names the download button.

Green, on the tree with the download, the browser test and the documents:

```
TOTAL                                         5091      0   1104      0   100%
==================== 1405 passed, 13 deselected in 42.29s =====================   (code and tests)
============== 1405 passed, 13 deselected in 2818.27s (0:46:58) ===============   (with the documents; the machine slept again)
```

The self-check. A fresh-context, read-only agent read the page files and every message the
API sends against the eight rules (the first attempt stalled on the slow machine; the second
answered). MATCH on rules 2, 4, 6, 7 and 8; FLAG on 1, 3 and 5, fifteen items, all fixed in
`fix(web): wording after the self-check`: the History count said "events" (now "entries");
ten refusal messages said what happened but not what to do ("That cannot be done. Nothing
was changed." now ends "Reload the page and try again"; "The file was not sent as a file"
is now "The file could not be received. Choose it again and press Start"; the sign-off name
mismatch now says "Type your name exactly as you entered it on the start screen"; and so on);
the signed screen with a failed export showed two primary buttons (Retry is a plain button
now); the "Later" action had four names (its history label is "Left for later" now). One
flag was not applied: the column header "Why flagged" is the name rule 5 itself prescribes;
the agent noted that rule 1's list ("flag") and rule 5 contradict each other there. See the
questions.

## STOP 2: Zeina's answers (13 Nov 2026)

- Q1, Q2, Q7: as decided, no change. Q3: `.xlsm` stays refused by the upload. Q5: 0.70 stays
  a placeholder to confirm with the firm. Q6: bulk rejection of pinned accounts stays allowed.
- Q4: 500 stays separate from 422. The 500 path now logs where the failure happened:
  `log_failure(event, exc, with_traceback=True)` writes the exception's class and the frames
  it passed through as file, line and function. Not the source lines, and never the
  exception's own text: the sentinel test showed that a source line echoes a literal from code,
  and the text may hold a sheet name or a cell (principle 8). Say if you want the text anyway.
  Tests: `test_log_failure_can_add_the_frames_it_passed_through_but_still_not_the_text`;
  the two upload tests assert the frames and the absence of the sentinels. Failure-matrix row
  55 and the threat-model table say so.
- Q8: the launcher checks `where uv` and `if not exist ".env"` before starting; a missing one
  prints what is missing and which step of `docs\firm-deployment.md` fixes it (1 or 5) and
  `pause`s until a key is pressed. Test:
  `test_the_launcher_checks_for_uv_and_dot_env_and_names_the_deployment_step` (the step
  numbers are checked against the deployment page).
- Q9: the fifth column is "Why this needs your check", on the page and in CLAUDE.md rule 5;
  rules 1 and 5 no longer contradict each other. (The panel section of the same name keeps
  it; the words test passes with the old name gone.)

```
TOTAL                                         5096      0   1106      0   100%
=============== 1407 passed, 13 deselected in 118.67s (0:01:58) ===============
13 passed in 18.70s     (uv run pytest -m browser tests/browser)
```

## QUESTIONS FOR ZEINA

1. **`serve FILE` and UI rule 6.** The Commands section says "`auditor-ai serve FILE ...
   --reviewer NAME` starts the browser review queue", and UI rule 6 says the trial balance is
   "never passed in a terminal". Both lines are kept: the decision for this increment is that
   `serve <file>` keeps working for the demo and the tests, and the firm uses the upload.
   Should the Commands line say so once the upload exists?
2. **Section order in CLAUDE.md.** The file mixes rule sections and reference sections
   (Commands and Layout come before Conventions; "Rules before you write code" comes after
   "Renaming the project"), so no position is after every rule section and before every
   reference section. The new section went at the end of the main rule block. Say if you
   want it elsewhere. (Answered at STOP 1: both lines stay; the position is fine.)
3. **`.xlsm` is not accepted by the upload** (`.csv` and `.xlsx` only, UI rule 6), while the
   command line still reads it. A macro workbook is not what a firm should be uploading;
   say if a client export needs it.
4. **An unexpected error while reading the file answers 500** with the plain "Something went
   wrong" message and `preparing the review failed`; the exception's class goes to the log.
   A refused file (ingest problems) is 422 with the rows. Say if 500 should also be 422.
5. **The "Fairly sure" threshold is 0.70, a placeholder.** It sits in `config.py` beside the
   other firm thresholds and in `.env.example`; the roadmap lists it among the questions for
   the firm. Confirm it, or change `AUDITOR_AI_FAIRLY_SURE_CONFIDENCE`.
6. **Bulk rejection of a pinned account is allowed; bulk approval is not.** Rule 4 excludes
   pinned accounts from group approval; I read a rejection as a decision the reviewer may
   make for several accounts at once. Say if rejection should be one by one too.
7. **The server's own flags apply to whatever is uploaded.** With no file, `--agent`,
   `--mappings`, `--export` and `--metrics-out` stay on the command line (the launcher passes
   `--agent` only); the start screen carries the per-file options and nothing else, as
   decided. A `--mappings` file given to the launcher would apply to every upload of that
   run.
8. **The desktop launcher assumes `uv` on the PATH and `.env` in the project folder**
   (deployment steps 1 and 5). It sets only the backend; a missing model tag is refused
   before the URL with the usual message, in the black window.
9. **"Why flagged" against rule 1's "flag".** Rule 5 names the fifth column "Why flagged";
   rule 1 forbids "flag". The column keeps rule 5's name (the forbidden-words test matches
   whole words, so "flagged" passes). Say "Why check" if you prefer, and I will change both
   the page and rule 5.
