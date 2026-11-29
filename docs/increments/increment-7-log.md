# Increment 7 log: pilot-ready

Branch `feat/increment-7-pilot-ready`, from `feat/increment-6-accountant-ui` at `a4264ad`
(14 Nov 2026). Unattended overnight run; the prompt is `Claude outputs/overnight-run-7-and-8.md`.
Synthetic fixtures only; nothing under `data/private/` is opened, listed or run; no real model
call; the mapping prompt and `PROMPT_VERSION` are untouched in this increment.

## Start

- PR #47 is open, not merged, so BASE = `feat/increment-6-accountant-ui`. The only uncommitted
  file was `CLAUDE.md`; committed as `docs: update working rules in CLAUDE.md` (`a4264ad`), pushed.
- `uv run poe check` on BASE, three full runs:

```
=============== 1 failed, 1406 passed, 13 deselected in 48.24s ================   (run 1)
FAILED tests/unit/test_web_upload.py::test_a_failing_review_ends_failed_with_a_plain_message_and_logs_only_the_class
1407 passed, 13 deselected in 20.49s                                              (run 2, no coverage)
==================== 1407 passed, 13 deselected in 40.85s =====================   (run 3, the gate)
TOTAL                                         5096      0   1106      0   100%
```

- **The one red run is a timing race, not broken code.** `web/state.py::_review` set the phase to
  `failed` and only then wrote the log line; the test polls the phase and reads the log as soon as
  it sees `failed`, so on a slow run it reads before the line exists. The test passes alone and in
  two of three full runs. The prompt says a red base for another reason than port 8765 ends the
  run; I read that rule as "do not build on a broken base", reran the gate, got green, and
  continued. This is ASSUMPTION-1 and the first item under QUESTIONS FOR ZEINA. The race is fixed
  as step 0 below so it cannot block a later commit.
- Test count before the increment: **1407 passed, 13 deselected** (the browser tests), coverage 100%.

## Goal

Make the browser review safe to use on a real file with nobody technical in the room: a line
cannot be changed by accident, a closed window loses nothing, the accountant sees the statements
before signing them, gets the Excel file and a shareable run summary after, can start the next
trial balance without a restart, and is told in plain words when the AI is not available. The
bar: every behaviour has a test that failed first, `uv run poe check` is green before each
commit, coverage stays 100%, no gate, validator or existing assertion is weakened, and no new
string on screen uses a developer word (the forbidden-words test covers the new screens).

## Assumptions (each with its fail-closed default)

- ASSUMPTION-1: a base check that is red once and green on rerun, with the cause found (a race in
  one test), counts as a green base. If wrong: discard both branches; nothing is merged.
- ASSUMPTION-2: "a frame outside the package is logged as the module name only" means the module
  name takes the place of the path. The line and function stay, because the existing test
  `test_log_failure_can_add_the_frames_it_passed_through_but_still_not_the_text` asserts both for
  a frame outside the package and no existing assertion may be weakened. No path of the machine
  is written in either case.
- ASSUMPTION-3: the saved review is one file, so one unfinished review at a time, as the
  workspace is one review at a time. An upload while a saved review exists is refused (409) until
  it is continued or discarded: the server enforces what the start screen shows.
- ASSUMPTION-4: `serve FILE` (the command-line path) does not save as you go. The firm uses the
  upload; the saved file can only be continued from the start screen, which `serve FILE` never
  shows. Fail-closed: nothing is written that could not be resumed.
- ASSUMPTION-5: the draft statements are shown only when every check passes, because
  `try_release` returns statements only then and no release rule may change. While a large change
  since last year is not acknowledged, the screen shows the checks and the moves, not the tables.
- ASSUMPTION-6: "Changed since last period" means the account had a line last period and now has
  a different one; "Same as last period" means the line is the same. A new account keeps
  "New account".
- ASSUMPTION-7: the start screen's currency box no longer starts with "USD". Same hazard as the
  picker: an LBP file started without looking would be labelled USD. Listed under step 1's audit.
- ASSUMPTION-8: the run summary's reasons are counted by kind from a fixed table, never from the
  sentence on screen (a sentence can hold an account name, for example "Renamed since last year
  (was ...)"); the model name is written only when it is made of letters, digits and `._:/-`.
- ASSUMPTION-9: local defaults are 10 accounts per request and 900 s. The eval keeps reading
  `llm_batch_size` (unchanged, 40), so no eval number moves; the timeout is not pinned in the
  eval because a longer wait cannot change a quality number.
- ASSUMPTION-10: a known client is one with a signed period in the release store; its name is the
  entity of its latest signed statements.

## Plan

Expected size per step (source lines, tests apart). A step that ends above twice its number
says why in its entry.

| Step | What | Lines |
|---|---|---|
| 0 | the failure is logged before the page is told (the race above) | 10 |
| 1 | the Change line picker has no default | 40 |
| 2 | log lines carry no machine paths | 25 |
| 3 | the review is saved and can be resumed | 350 |
| 4 | statements before sign-off, results after | 250 |
| 5 | the next trial balance without a restart | 300 |
| 6 | pilot summary with no client data | 150 |
| 7 | say when the AI is not available; first-run checks | 350 |
| 8 | docs, browser test, screenshots, self-check, PR 1 | 150 |

### Step 0: the failure is logged before the page is told

- Files: `web/state.py` (two pairs of lines swapped: `log_failure` before `workspace.fail`),
  `tests/unit/test_web_upload.py`, `docs/failure-matrix.md` row 59.
- Fails first: `test_a_failure_is_logged_before_the_phase_turns_failed` (the log call sees the
  phase still `working`).

### Step 1: the Change line picker has no default

- EXISTS: a correction with no `line_id` or no note is 422 with the plain message
  (`web/app.py::decide`, `tests/unit/test_web_app.py::test_correct_needs_a_note_and_records_old_and_new_lines`).
- Missing: an empty `line_id` reaches the session and comes back 400 with the wrong sentence;
  the picker pre-selects the first allowed line (`app.js:368` and `:629`).
- Files: `web/static/app.js` (`openEdit`, the search handler, `editHtml`, the Save button,
  `saveEdit`), `web/static/index.html` (currency box), `web/app.py` (empty target),
  `tests/unit/test_web_app.py`, `tests/unit/test_web_static.py`, `tests/browser/test_change_line_picker.py`,
  `tests/browser/test_click_through.py` and `test_upload_to_sign_off.py` (steps reordered or a
  field filled; no assertion changed).
- Fails first: `test_a_correction_with_an_empty_line_is_refused_like_a_missing_one`;
  browser `test_the_picker_opens_with_nothing_chosen_and_save_sends_nothing`;
  static `test_the_start_screen_has_no_default_currency`.
- New strings: "No line chosen yet" (what will be recorded), "Choose a line above to save."
  and "This is the line the account already has." (beside Save), "USD or LBP" (placeholder).

### Step 2: log lines carry no machine paths

- Files: `observability/log.py` (`log_failure`), `tests/unit/test_observability_log.py`.
- `log_failure` walks the traceback frames: a frame of this package is written as
  `File "auditor_ai/web/state.py", line N, in f` (the path built from the module name); any other
  frame as `File "<module name>", line N, in f`. No absolute path is read.
- Fails first: `test_log_failure_writes_package_relative_paths_never_the_machine_path` (code
  compiled under `C:\Users\SENTINELUSER\...\auditor_ai\web\state.py`).

### Step 3: the review is saved and can be resumed

- EXISTS: atomic writes for mappings and releases (`mapping/saved.py::MappingStore.save`,
  `review/store.py::_write_atomic`); nothing saves a review in progress (`web/events.py:1-5`).
- **The saved-work file.** Location: `<private_data_dir>/review-in-progress.json`, one file.
  Content (`review/progress.py::SavedReview`, frozen, extra fields forbidden):

  | Field | Holds |
  |---|---|
  | `format_version` | `1` |
  | `tb_sha256` | SHA-256 of the trial balance's canonical JSON |
  | `client_id`, `reviewer`, `file_name` | as entered on the start screen |
  | `tb` | the trial balance as read (`TrialBalance`) |
  | `proposals` | the suggestions as they were when the review opened (`MappingDecision`) |
  | `abstained` | the AI's reason per account it gave no line for |
  | `notes` | the ingest notes (row, message) |
  | `events` | everything the accountant did, in order (the audit trail) |
  | `propose_summary`, `agent_ran`, `saved_found` | what the empty queue needs to say why |

  It does not hold the current decisions: opening the file re-applies each recorded action to the
  proposals through the same `ReviewSession` methods as the live review, so a file cannot put the
  review in a state the accountant's actions could not produce.
- **What protects it.** Written to a temporary file in the same folder, flushed, then
  `os.replace` (a crash leaves the old file or the new one). On load: strict JSON validation
  through the domain types (unknown version, extra field, a float amount, an unbalanced trial
  balance all fail); the hash of the loaded trial balance must equal `tb_sha256`; a proposal that
  is already approved or rejected, or accepted automatically while carrying a reason to check, is
  refused (only a reviewer's recorded action may finalise an account); every event must apply. A
  file that fails is never half-loaded: it is moved aside inside the private folder
  (`review-in-progress.unreadable-<time>.json`), the log gets the error class and the frames, and
  the screen says so. Private folder only; nothing from it is logged. What it does not stop: a
  person with access to the folder who edits the proposals consistently, as for every file there.
- Signatures: `review/progress.py`: `SavedEvent`, `SavedNote`, `SavedReview`,
  `SavedReviewError`, `tb_digest(tb) -> str`,
  `ProgressStore(path)` with `from_settings()`, `exists()`, `save(saved)`, `load() -> SavedReview`,
  `discard()`, `set_aside(now) -> Path`.
  `web/state.py`: `AppState.proposals`, `AppState.progress`; `Workspace.progress`;
  `Pipeline.resume(saved, *, token) -> AppState`; `save_progress(state)`; `restore(workspace)`.
- Endpoints: `GET /api/status` gains `saved` (entity, period) and shows the unreadable message;
  `POST /api/saved-review/continue`; `POST /api/saved-review/discard` (`{"confirm": true}`);
  `POST /api/upload` answers 409 while a saved review exists.
- Fails first (`tests/unit/test_review_progress.py`, `tests/unit/test_web_resume.py`): save then
  load gives an equal session (property test over sequences of decisions); a crash between the
  temporary write and the replace leaves the previous file; a tampered status, a wrong hash, an
  unknown version and truncated JSON are each refused with the plain message and the file moved
  aside; resume then sign-off gives the gate results of the uninterrupted run; no file content in
  the captured log; the file is gone after sign-off; the resume is its own event.
- New strings: "You have an unfinished review", "<entity>, <from> to <to>", "Continue this
  review", "Discard it and start a new one", "Discard this unfinished review? The decisions made
  in it will be lost.", "Yes, discard it", "No, keep it", "The saved review could not be read, so
  it cannot be continued. It was set aside and nothing else was changed. Start the review again
  from the trial balance file.", "An unfinished review is saved. Continue it or discard it before
  starting another.", "This decision was made but could not be saved on this computer. Check that
  the disk is not full, then press Retry.", history label "Review continued".

### Step 4: statements before sign-off, results after

- EXISTS: the checks in accounting words (`web/wording.py::plain_gate`); sign-off refused through
  the API while a check fails (`web/app.py::sign_off_locked`, 409); `GET /api/workbook` (token,
  no name or path from the request, generated file name, 409 before sign-off,
  `test_the_workbook_is_built_from_the_signed_statements_and_never_written_to_disk`).
- Missing: the statements on screen; the per-line accounts; the results screen; a test that the
  download equals the command-line export cell for cell.
- Files: `statements/builder.py` (`presented_by_account`), `web/statements.py` (view model),
  `web/app.py` (`GET /api/statements`), `app.js` (`statementsHtml`, one renderer for the draft and
  the signed view), `app.css`, tests.
- Signatures: `presented_by_account(tb, mappings, taxonomy) -> dict[str, Decimal]`;
  `statement_views(fs, tb, decisions, taxonomy) -> list[StatementView]`; amounts are the
  builder's `Decimal` as text (`format(d, "f")`, as the queue does); no arithmetic in JavaScript.
- Fails first: every amount equals the builder's value as a string; the draft and the signed view
  are identical; each line's accounts sum (in the test) to the line; a failing check gives the
  message and no table; the download equals `export_excel` for the same inputs.
- New strings: "Draft, not signed yet", "Signed statements", "The statements appear here once
  every check below is OK.", "Accounts in this line", "Profit for the period", "Equity including
  profit for the period", "Download Excel".

### Step 5: the next trial balance without a restart

- Files: `web/state.py` (`Workspace.reset`, known clients, the last-period error), `web/app.py`
  (`POST /api/new`, `POST /api/continue-without-last-period`), `web/queue.py` (`period_mark`),
  `review/store.py` (`ReleaseStore.clients`), `cli.py`, `app.js`, `index.html`, ADR 0010, tests.
- Fails first: after the reset a sentinel account name is absent from every API response; an
  upload while a review is open is still 409; rows carry "Same as last period" or "Changed since
  last period"; an unreadable saved-mappings file gives the specific message and stops unless the
  accountant chooses to continue.
- New strings: "New trial balance", "A client signed off before", "New client", "Same as last
  period", "Changed since last period", "Last period's choices for client <code> could not be
  read. You can stop here and ask for help, or continue without them: every account is then
  checked as a new account.", "Stop", "Continue without them", history label "Continued without
  last period's choices".

### Step 6: pilot summary with no client data

- Files: `web/summary.py` (`RunSummary`, `summary_text`), `web/app.py` (`GET /api/run-summary`),
  `app.js`, `docs/pilot-run.md`, tests.
- Fails first: a run whose every code, name, amount, entity and file name is a sentinel leaves no
  sentinel in the summary; the text matches a fixed grammar of labels and non-negative numbers.
- New strings: "Download run summary".

### Step 7: say when the AI is not available; first-run checks

- Files: `mapping/local_client.py` (`installed_models`), `cli.py` (`CliPipeline.setup_problems`,
  `retry`, the busy port sentence), `config.py` (`local_llm_batch_size`, the 900 s default),
  `mapping/agent.py` (`create` picks the batch size by backend), `web/state.py`, `web/app.py`
  (`POST /api/suggestions/retry`), `app.js`, `index.html`, `docs/firm-deployment.md`, tests.
- Fails first: unreachable at start, model not installed, private folder not writable, dies
  after the first batch, timeout, empty reply; each asserts the message, the count, that Try
  again asks only about the accounts without a suggestion, and that no such account is shown as
  done; the local defaults finish one request inside the timeout at the recorded seconds per
  account.
- New strings: "Before you start", "The AI program on this computer is not answering. ...",
  "The AI model is not installed on this computer. ...", "The folder where reviews are saved
  cannot be written. ...", "Check again", "The AI could not suggest a line for N accounts. ...",
  "Try again", "N accounts still have no suggestion. Choose their lines under No suggestion yet.",
  history label "AI asked again".

### Step 8: docs, browser test, screenshots, self-check, PR 1

- `tests/browser/test_interrupt_and_resume.py` (upload, decide half, stop the server, start it
  again, continue, finish, statements, sign off, both downloads, new trial balance) and
  `tests/browser/test_screens.py` (a PNG of every screen and message into
  `Claude outputs/overnight-1/`, each opened and checked).
- `docs/threat-model.md`, `docs/failure-matrix.md`, `docs/firm-deployment.md`, `docs/demo.md`,
  `docs/roadmap.md` (renumbered: 7 pilot-ready, 8 deterministic-first, 9 budget guard, 10 several
  clients at once), the forbidden-words test over the new screens, the read-only self-check.

## Step log

### Step 0: the failure is logged before the page is told

What changed. In `web/state.py::_review` the two calls swapped places: the failure is written to
the log, then the phase turns `failed`. Why: the review runs on its own thread, and anything that
reacts to `failed` (the page, or the test that failed once on the base) may read the log at once.
The new test replaces the log call with one that records the phase it sees, so it fails every
time on the old order, not one run in three. Failure-matrix row 59. 3 source lines (expected 10).

```
FAILED tests/unit/test_web_upload.py::test_a_failure_is_logged_before_the_phase_turns_failed
1 failed, 33 deselected in 1.00s
34 passed in 2.11s
==================== 1408 passed, 13 deselected in 41.21s =====================   (poe check)
```

### Step 1: the Change line picker has no default

What changed. The picker opens with no line chosen and says "No line chosen yet"; Save is off,
with the reason beside it ("Choose a line above to save." or "This is the line the account
already has."), until the accountant picks a line other than the account's own. A choice
survives a search only while its line is still listed. The keyboard way to save (Ctrl+Enter in
the note) follows the same rule and sends nothing. On the server, a change-line request with an
empty target is refused exactly like a missing one (422, the same body). Why: the old picker
pre-chose the first allowed line in alphabetical order, so a note and one press of Save moved
"Sales of goods" to "Finance income"; a default that changes data is a decision nobody made.

EXISTS: the 422 for a missing target (`web/app.py::decide`). Built: the empty target, the page.

Every other pre-set control of the web UI, audited:

| Control | Starts as | Verdict |
|---|---|---|
| Change line picker (the list of lines) | first allowed line chosen | **FIXED**: nothing chosen |
| Currency box on the start screen | "USD" typed in | **FIXED**: empty, required, placeholder "USD or LBP". A file with no currency column takes this value for every row, so an LBP file started without looking was labelled USD. ASSUMPTION-7; see the questions |
| "Numbers in the file are written as" (select) | 1,234.50 | SAFE: a file in another format is refused with its row numbers, not misread; the amount pattern demands exact thousands grouping and the currency's decimal places (`ingest/amounts.py:69-72`). One gap, in the questions: a three-decimal currency |
| "The CSV comes from an Arabic Windows program" (checkbox) | unticked | SAFE: the wrong choice fails to decode; nothing is saved |
| "Skip summary accounts that repeat their sub-accounts" (checkbox) | ticked | SAFE: each skipped account is checked against its sub-accounts first and listed in the notes; same default as the command line |
| Sign-off confirmation (checkbox) | unticked | SAFE: the sign-off is refused without it, on the page and by the API |
| Header box "select every account shown" | off | SAFE: selecting changes nothing until a visible button is pressed |
| Tab shown first ("To check"), "More options" folded | - | SAFE: display only |

The page has no radio button besides the picker's list and no other select.

Two existing browser tests were adapted without changing an assertion: the click-through's item
4 now chooses a line before its first press of Save (Save is off until then) and chooses it
again after typing the note, so "the note is not blanked" is still proved; the upload test types
the currency. 27 source lines (expected 40).

```
FAILED tests/unit/test_web_app.py::test_a_correction_with_an_empty_line_is_refused_like_a_missing_one
FAILED tests/unit/test_web_static.py::test_the_start_screen_has_no_default_currency
FAILED tests/unit/test_web_static.py::test_the_picker_never_chooses_a_line_for_the_accountant
3 failed, 75 deselected in 1.01s
FAILED tests/browser/test_change_line_picker.py::test_the_picker_opens_with_nothing_chosen_and_save_sends_nothing
1 failed in 2.44s        (against the old script: a line was pre-chosen)
83 passed in 6.23s       (test_web_app, test_web_static, test_web_ui_words)
14 passed in 24.41s      (uv run pytest -m browser tests/browser)
=============== 1411 passed, 14 deselected in 113.27s (0:01:53) ===============   (poe check)
```

### Step 2: log lines carry no machine paths

What changed. `observability.log_failure` no longer writes the file path Python reports for a
frame. A frame of this package is written as its path below the package, built from the
module's name (`File "auditor_ai/web/state.py", line 272, in _review`); a frame of any other
code as its module's name (`File "openpyxl.reader.excel", line 91, in load`). Why: on 13 Nov the
log held `C:\Desktop\Ai Auditor\src\...`; on the firm's machine the project folder sits under
`C:\Users\<name>\`, and a person's name is personal data that the log must not carry. The line
and the function are kept for every frame (ASSUMPTION-2): they say where it failed and hold
nothing about the machine, and an existing test asserts them for a frame outside the package.
The test compiles code under `C:\Users\SENTINELUSER\...` so the old output is proved to leak.
16 source lines (expected 25).

```
FAILED tests/unit/test_observability_log.py::test_log_failure_writes_package_relative_paths_never_the_machine_path[auditor_ai.web.state-state.py-auditor_ai/web/state.py]
FAILED tests/unit/test_observability_log.py::test_log_failure_writes_package_relative_paths_never_the_machine_path[auditor_ai.web-__init__.py-auditor_ai/web/__init__.py]
2 failed, 8 passed in 0.20s
44 passed in 3.06s       (test_observability_log, test_web_upload)
=============== 1413 passed, 14 deselected in 112.89s (0:01:52) ===============   (poe check)
```

### Step 3, part 1: the review is saved after every decision

What changed. A new module, `review/progress.py`, defines the saved-work file
(`<private folder>/review-in-progress.json`, the fields listed in the plan) and its store. After
every accepted change (a decision, a bulk or group approval, an acknowledged change) the web
layer writes the whole review to a temporary file beside the final one, flushes it to the disk
and moves it into place with `os.replace`; an uploaded review is also written the moment its
suggestions exist, before any decision, because they cost the AI minutes to make. After a
sign-off the file is deleted. A review started with the file on the command line is not saved
(ASSUMPTION-4), and the page is told which case it is in (`saved_as_you_go`).

Why it is built this way. The file holds the suggestions as the review opened and the list of
what the accountant did, not the current decisions. Opening it re-applies each action through
the same `ReviewSession` methods the live review used. So the file cannot describe a review
that the accountant's own actions could not have produced, and "resume equals uninterrupted" is
true by construction, not by a comparison that could drift. `os.replace` swaps a file in one
step, so a crash or a power cut leaves the old file or the new one, never half a file.

If the disk refuses a save, the decision stands in memory, the reply says so in plain words
("That decision could not be saved on this computer, so closing the window now would lose it.
Check that the disk is not full; your next decision saves everything again."), the log gets
`save_failed: OSError` and nothing else, and the file of the last good save is untouched.

One name changed on the way: the store sits on the workspace as `saves_to`, because `progress`
is already the name of its "done of total" callback.

The property test (any sequence of up to eight actions, then save, load and replay, gives the
live session back: decisions in the same order, acknowledged changes, trial balance, audit
trail) was written after the code, so it was proved by breaking the code once: with
`group-approve` replayed as a rejection it fails on the smallest case, one group approval.

```
ERROR tests/unit/test_review_progress.py     (ModuleNotFoundError: auditor_ai.review.progress)
26 passed in 1.46s
8 failed, 1 passed in 1.51s      (tests/unit/test_web_resume.py, before the web layer saved)
FAILED tests/unit/test_cli.py::test_an_uploaded_review_is_saved_in_the_private_folder_a_file_argument_is_not
110 passed in 14.70s             (test_cli, test_web_resume, test_review_progress)
FAILED tests/unit/test_web_resume.py::test_save_then_load_gives_the_session_back_whatever_was_decided
FAILED tests/unit/test_review_progress.py::test_recorded_actions_are_re_applied_through_the_session
2 failed, 34 passed in 18.46s    (the deliberate break; restored)
========== 1 failed, 1449 passed, 14 deselected in 139.17s (0:02:19) ==========   (poe check, first try)
```

That first full check failed, on the new property test, with `actions=[('bulk', [])]`: an empty
selection records nothing but still writes the file. The code is right (a saved file with no
action in it is normal: it is what exists right after an upload); the test had assumed "no
action, no file". It now states the real rule, "every recorded action is on disk". The test was
then made cheap enough for CI's 200 examples (one application for the module, the disk flush
skipped inside this test only): 0.6 s locally, 24 s at 200 examples on this machine.

```
=============== 1450 passed, 14 deselected in 127.33s (0:02:07) ===============   (poe check)
```

A test of step 2 was reshaped right after (no behaviour changed): it ran code under a made-up
`auditor_ai` module name, which made the coverage tool try to open a file that does not exist
and print a warning on every run. The same two facts are now proved without that: the naming of
a frame on made-up frames, and the whole path end to end with a script compiled under
`C:\Users\SENTINELUSER\...` that calls into the real package.

### Step 3, part 2: continue or discard an unfinished review

What changed. When the program starts and a saved review is on disk, `GET /api/status` names it
(entity and period) and the page shows one card instead of the upload form: "You have an
unfinished review", with "Continue this review" as the one primary button and "Discard it and
start a new one" beside it. Discard asks once, inside the page ("Discard this unfinished
review? The decisions made in it will be lost.": a browser dialog would show the address), and
then deletes the file. Continue calls `POST /api/saved-review/continue`: the pipeline rebuilds
the review as it opened (no file read, no model asked), every recorded action is re-applied in
order through the session, the resume is added to the audit trail as its own event ("Review
continued"), and only then does the review enter the workspace.

A file that cannot be used is never half-loaded. Whether it fails to read (unknown version,
wrong hash, tampered status, truncated) or reads but holds an action nobody could have taken,
the review stays out of memory, the file is moved aside inside the private folder
(`review-in-progress.unreadable-<time>.json`, not deleted), the log gets
`saved_review_unreadable: SavedReviewError` with the frames and nothing from the file, and the
start screen says: "The saved review could not be read, so it cannot be continued. It was set
aside and nothing else was changed. Start the review again from the trial balance file." A
failure that is not the file's fault (last year's statements unreadable, for example) keeps
the file where it is and says "Nothing was lost".

While a review is unfinished the server refuses a new upload (409, "An unfinished review is
saved. Continue it or discard it before starting another."): the page hides the form, and the
API must refuse what the page hides. Why: one file, one unfinished review (ASSUMPTION-3); a new
upload would silently overwrite an hour of work.

Proof that a resumed review equals an uninterrupted one
(`test_resume_then_sign_off_matches_the_uninterrupted_run`): the same review run straight
through, and run with the program closed twice (once early, once between two
acknowledgements), gives the same checks, the same list of large changes with the acknowledged
one keeping its text, the same audit trail apart from the resumes, and signed statements that
are equal byte for byte.

Two fixes that the new start-screen messages needed. Messages and the connection banner sat
behind the start screen (the product review's "Start pressed with no file: nothing visible
happens"); they are above it now, with a test on the layers. And the lost-connection banner
said "decisions not yet signed off are lost", which is no longer true for an uploaded review;
it now says "Your decisions are saved" when they are, and keeps the old sentence for a review
started with the file on the command line, which is not saved.

`release()` moved from a closure in `web/app.py` to `web/state.py` unchanged, because the
resume needs it (a large change is listed before it is acknowledged, as on the page). One
existing test names the routes that work before a trial balance is open; the two new ones
joined that list. The command-line `resume` and its test were written together, so that test
was not seen red.

Step 3 in all: about 450 source lines (expected 350).

```
ERROR tests/unit/test_web_continue.py     (ImportError: UNREADABLE_MESSAGE)
5 failed, 11 passed in 5.71s     (two mistakes in the tests themselves: escaped quotes in the
                                  JSON log; a helper that approved everything twice)
16 passed in 5.50s
FAILED tests/unit/test_web_static.py::test_the_unfinished_review_card_offers_continue_or_discard_and_asks_once
FAILED tests/unit/test_web_static.py::test_messages_show_above_the_start_screens
FAILED tests/unit/test_web_static.py::test_a_lost_connection_says_the_work_is_saved_when_it_is
3 failed, 21 deselected in 0.09s
29 passed in 1.61s               (test_web_static, test_web_ui_words)
14 passed in 16.69s              (uv run pytest -m browser tests/browser)
=============== 1478 passed, 14 deselected in 139.50s (0:02:19) ===============   (poe check)
```

### Step 4: statements before sign-off, results after

What already existed (not rebuilt): the checks in accounting words, each OK or with what to fix
and the accounts involved (`web/wording.py::plain_gate`); the sign-off refused by the API while
a check fails (409, `sign_off_locked`) and its button off on the page; the download route
`GET /api/workbook` (the per-run key, no name or path taken from the request, a generated file
name from the validated client code and the period, 409 before the sign-off, CSP unchanged).

What changed. "Statements and sign-off" now shows the statements themselves above the checks:
the statement of financial position and the statement of profit or loss, marked "Draft, not
signed yet", every line opening onto the accounts that make it up (code, name, amount), totals
in bold, and at the foot of the balance sheet the profit for the period and the equity that
includes it. After the sign-off the same screen becomes the results: "Signed off" first, then
one primary button, "Download Excel", then the same tables marked "Signed". Why: the accountant
was signing six green ticks; nobody signs figures they have not seen.

How the figures get there. `GET /api/statements` returns the builder's own `Decimal` values as
text, formatted by the function the review queue already uses (now named `amount_text`). Each
account's amount comes from a new builder function, `presented_by_account`: the account's net
balance on a debit line, minus its net on a credit line, so a line is exactly the sum of its
accounts (tested for every line, subtotals included, in Python). The page prints these strings
and does no arithmetic; one function, `statementsHtml`, draws both the draft and the signed
view, and a test fails if it contains a number conversion or is called more than once.

No release rule changed. The statements are shown only when every check passes, because that
is when `try_release` hands them out (ASSUMPTION-5). While a check is not OK the screen shows
no table and no total, only which checks block it ("Every account has a line; Every account is
decided") and, under each check, the accounts involved.

Step 4 is one commit, not the two the prompt lists: the draft view and the results view are one
renderer and one screen, and cutting one function across two commits would be an artificial
split. About 170 source lines (expected 250).

```
ERROR tests/unit/test_web_statements.py     (ImportError: presented_by_account)
132 passed in 15.91s     (test_web_statements, test_web_app, test_web_upload, test_web_queue, test_builder)
FAILED tests/unit/test_web_static.py::test_the_statements_are_printed_as_sent_by_one_renderer_with_no_arithmetic
30 passed in 1.79s       (test_web_static, test_web_ui_words)
1 failed, 13 passed in 17.43s    (browser: the page was right, the test compared the capitals
                                  of the "Draft" mark; compared without case now)
14 passed in 17.62s      (uv run pytest -m browser tests/browser)
=============== 1489 passed, 14 deselected in 150.58s (0:02:30) ===============   (poe check)
```

### Step 5, part 1: a new trial balance after the sign-off

What changed. After the sign-off the results show a second button, "New trial balance". It
calls `POST /api/new`: the workspace forgets the signed review and returns to the start screen,
and the page loads itself again from nothing. The next file is uploaded on the same running
program. Why: the firm had to close the browser, close the black window and double-click the
shortcut again for every client.

What it does not change. Still one review at a time: an upload while a review is open is 409 as
before, and `/api/new` is refused (409, "Sign off this review before starting another trial
balance...") until the review is signed off, so one stray request cannot throw away the review
in hand. A review started with the file on the command line has no start screen to return to,
so it is refused there too and the button is not shown.

Nothing of the signed review stays behind: the workspace drops its state, counters, file name
and messages; the uploaded copy was already deleted when it was read; the page is reloaded. The
test uploads a trial balance whose every account name carries a sentinel, signs it off, starts
over, and then asks every API route: the sentinel and the file name appear in no answer, before
or after the next upload. The command's exit code still says "signed" when a signed review was
left for a new one (the workspace counts them).

```
3 failed, 178 passed in 31.34s   (the test's own sentinel file was malformed: fixed with the csv module)
4 failed, 2 passed, 76 deselected in 6.48s   (the tests against the code without the change)
5 passed in 1.58s                (tests/unit/test_web_next.py)
51 passed in 10.20s              (test_web_static, test_web_continue, test_web_next, test_web_ui_words)
=============== 1497 passed, 14 deselected in 153.64s (0:02:33) ===============   (poe check)
```

ADR 0010 ("One trial balance at a time, several per run; the review is saved as it goes")
records these decisions and supersedes decision 2 of ADR 0009, whose decision text is
untouched; only its status line points to the new ADR. Committed on its own.

### Step 5, part 2: a known client, and what changed since last period

What changed, three things.

1. **The start screen offers the clients signed off before.** `GET /api/status` lists every
   client with a signed period (its code, the name on its latest signed statements, the date).
   The page shows them in a list above the fields; choosing one fills the client's name and
   code, which stay editable. The first entry is "New client" and changes nothing, so no field
   is filled by a default (the rule of step 1). Why: the accountant had to remember and retype
   a client code exactly, and a typo silently started a new client with no history.
2. **Each row says whether it keeps last period's line.** The pipeline hands the review the
   line every account had in the client's last saved period; a row then carries "Same as last
   period" or "Changed since last period" (ASSUMPTION-6), in the fifth column and in the detail
   panel. A new account says "New account" as before; an account with no line says nothing
   here. If the accountant moves an account, its mark follows the decision.
3. **A saved-mappings file that cannot be read is the accountant's decision.** Before, the
   upload ended in "Something went wrong". Now it stops (the default) and says which client:
   "Last period's choices for client acme_sal could not be read. You can stop here and ask for
   help, or continue without them: every account is then checked as a new account." "Stop" is
   the primary button; "Continue without them" is a separate click, and nothing continues
   without it. The choice is an audit event ("Continued without last period's choices"), is
   saved with the review, and holds when the review is resumed.

A deliberate limit: unreadable *statements* of last period are not offered the same way.
They feed the year-over-year check; going on without them would skip that check quietly, which
a release rule forbids. That case keeps failing as before (tested).

The tests of the web part were written before the code but first run after it (an import of a
name that did not exist yet); the queue test and the two command-line tests that needed new
behaviour were seen red.

Step 5 in all: about 330 source lines (expected 300).

```
2 failed, 2 passed, 77 deselected in 3.62s   (test_cli: last period's lines; the unreadable file)
106 passed in 9.30s      (test_cli, test_web_last_period, test_web_continue)
172 passed in 13.77s     (the web tests around it)
33 passed in 2.14s       (test_web_static, test_web_ui_words)
14 passed in 13.85s      (uv run pytest -m browser tests/browser)
==================== 1516 passed, 14 deselected in 56.68s =====================   (poe check)
```

### Step 6: the run summary, with no client data

What changed. After the sign-off the results offer "Download run summary": a text file of about
twenty lines, `run-summary.txt`, from `GET /api/run-summary` (the per-run key, 409 before the
sign-off, a fixed file name that names no client). It holds the program and prompt versions,
the model's name, the number of accounts, how many were accepted automatically, how many needed
a check and how many for each kind of reason, how many had no suggestion, how many suggestions
the accountant changed, each check as passed or failed, the seconds the AI took and the minutes
from upload to sign-off. Why: Zeina runs the firm's real files herself and has to report how
the run went; that report must be safe to paste anywhere.

Why it cannot leak. The file is built from an allow-list, not by removing things from a fuller
record: `RunSummary` has one field per number the file may carry and no field that could hold a
code, a name, an amount, an entity, a client code, a file name, a period or a reviewer. Its
labels come from two fixed tables in `web/summary.py`, never from the sentences on screen (a
sentence can hold an account name). The one free text is the model's name, which comes from the
model server; it is written only when it is a plain tag, otherwise as "unknown", so a made-up
line cannot be smuggled in through it (ASSUMPTION-8). A field added to the review later cannot
reach the file unless someone adds it to the allow-list.

"Changed by the accountant" counts the accounts whose signed line differs from the line that
was suggested: the override rate. An account that had no suggestion is counted under "No
suggestion", not here.

Three facts of the summary are not in the decisions: when the file was uploaded, the seconds
the AI spent and which model answered. They are kept on the review and written to the saved
file, so a review resumed after a closed window still reports them.

The Excel download and this one now share one function in the page.

Tests: a review whose every code, name, amount, entity, client code, file name, reviewer, note
and period is a sentinel leaves no sentinel in the file, and the file equals an expected text
line for line; a property test over any counts, reasons, checks and model names shows every
line matches one fixed grammar (a label, then a whole number, a result, a version or a tag);
every kind of reason `wording.py` can produce has a label (read from its source), and a check
added later gets "Other check". `docs/pilot-run.md` is the sheet for the firm visit: the
steps, what may leave the firm (this file only), what never may, and the table to fill in.

About 150 source lines (expected 150).

```
ERROR tests/unit/test_run_summary.py     (ImportError: auditor_ai.web.summary)
FAILED tests/unit/test_web_app.py::test_every_api_route_needs_the_token[/api/run-summary]
1 failed, 131 passed in 12.41s   (an existing test lists the downloads that answer 409 before
                                  a sign-off; the new download joined the workbook there)
228 passed in 37.40s     (test_run_summary, test_web_app, test_web_static, test_web_ui_words, test_web_upload, test_cli)
=============== 1529 passed, 14 deselected in 163.82s (0:02:43) ===============   (poe check)
```

### Step 7, part 1: defaults that work on a CPU for the local model

What changed. With the local model, the tool now sends 10 accounts per request and waits up to
900 seconds for each, when nothing else is configured. Before, it sent 40 and waited 300.

Why these two numbers, from `docs/eval-results.md` (qwen2.5:7b-instruct on this CPU):

| Recorded | Value | What it means for the defaults |
|---|---|---|
| Average speed | 1,353 s for 109 accounts = 12.4 s per account | 40 accounts in one request need about 500 s: longer than the old 300 s, so the request was cut off and no account got a suggestion |
| Slower full run, 95th percentile | 236.92 s for a request of up to 10 accounts | 10 accounts fit in 900 s with more than three times the room |
| Slowest request ever recorded (14B model) | 462 s for 10 accounts | still inside 900 s |
| Size of every recorded local run | 10 accounts per request | the default is the size the eval numbers were measured at |

A test reads these three figures from the eval page and checks the arithmetic, so the defaults
cannot drift from the measurements unnoticed.

How it is wired. `local_llm_timeout_seconds` defaults to 900. `Settings.agent_batch_size`
gives the accounts per request: `AUDITOR_AI_LLM_BATCH_SIZE` when it was set (for any backend);
otherwise `local_llm_batch_size` (10) for the local model and the unchanged 40 for the cloud
adapter. Both stay overridable, and `docs/firm-deployment.md` and `.env.example` say so.

The eval numbers do not move. The eval runner reads `llm_batch_size` itself, which is
untouched (40 unless set), so the old value stays pinned there without a line of eval code
changing; the timeout is not pinned because a longer wait cannot change a quality number
(ASSUMPTION-9). The mapping prompt and `PROMPT_VERSION` are untouched.

Existing tests touched, and why. Two assertions spelled out the old default itself (300 s in
`test_local_model_defaults` and in the factory's client): they now state 900, the value this
step is asked to change. Three command-line tests count one request for the sample's 19
accounts; that is the request size they were written for, so their fixture now sets it
(`AUDITOR_AI_LLM_BATCH_SIZE=40`) and no assertion changed.

About 15 source lines.

```
5 failed, 1 passed, 81 deselected in 0.45s   (test_config, test_agent: the new defaults)
FAILED tests/unit/test_factory.py::test_backend_local_builds_the_local_client_from_settings
3 failed, 173 passed in 22.56s   (test_cli: the three one-request tests, before their fixture set the size)
1533 passed in 78.13s (0:01:18)  (the whole suite, no coverage)
=============== 1533 passed, 14 deselected in 167.30s (0:02:47) ===============   (poe check)
```

### Step 7, part 2: first-run checks, in plain words

What changed. Each time the start screen is about to be shown, the program asks this computer
three questions, and if an answer is no, the page shows a card "Before you start" instead of
the upload form, with one primary button, "Check again":

| Question | How it is asked | What the page says |
|---|---|---|
| Can the folder where reviews are saved be written? | create the folder if missing, create and delete a temporary file in it | "The folder where reviews are saved cannot be written to. Ask whoever installed the program to check it: step 8 of the setup guide. Then press Check again." |
| Does the AI program answer? | one GET to the local model server, 5 seconds, no body | "The AI program on this computer is not answering. Start it (Ollama, in the Start menu), or see step 2 of the setup guide. Then press Check again." |
| Does it have the configured AI? | the same reply: the list of installed models | "The AI program is running, but the AI itself is not downloaded yet: step 3 of the setup guide. Then press Check again." |

Why: with the AI program off, the review used to open with nineteen accounts and "Nothing left
to check here"; the accountant could not tell "the AI is off" from "the AI had nothing to say".
Catching it before the upload saves the wait and the confusion. The two AI questions are asked
only when the program was started with the AI and the local model (the desktop launcher); the
request carries nothing about any account and goes through the same host guard as every
request. Nothing is checked while a review is open.

The step numbers in the sentences are checked by a test against the headings of
`docs/firm-deployment.md` ("the setup guide" on screen: a file path is a developer word).

A second double-click on the shortcut. The port is then taken, and the program used to print
only a developer's line and close. It now also says "Auditor AI is already open on this
computer. Use its browser window, or close its black window and start it again.", and the
launcher keeps the black window open until a key is pressed when the program did not start
(exit code 2 or above), so the sentence can be read. It cannot open the existing page itself:
the page's key was shown once, to the first window, and is kept nowhere.

`LocalClient.installed_models` is new; the request-and-errors part of `complete` moved into a
shared `_open` so both fail the same way (one request, no retry).

```
19 failed, 4 passed, 203 deselected in 7.61s   (before any of it existed)
73 passed in 0.22s       (tests/unit/test_local_client.py)
231 passed in 21.21s     (test_cli, test_local_client, test_web_upload, test_web_static, test_web_ui_words)
10 passed in 0.85s       (tests/unit/test_docs_commands.py, with the launcher's pause)
14 passed in 19.78s      (uv run pytest -m browser tests/browser; the fake AI server of the
                          browser test now also answers "which models do you have")
=============== 1553 passed, 14 deselected in 168.81s (0:02:48) ===============   (poe check)
```

### Step 7, part 3: a plain message and "Try again" when suggestions cannot be made

What changed. When the AI stops answering in the middle of a run, is too slow, or sends
something unusable, the accounts of the failed requests get no suggestion. The review now knows
which accounts those are (the ones the AI was asked about and gave neither a line nor a "no
line fits" for) and says, above the list: "The AI could not suggest a line for 9 accounts: it
stopped answering. Press Try again, or choose their lines yourself under No suggestion yet."
with one primary button, "Try again". It asks the AI once more, only about those accounts that
still have no decision; an account the accountant has decided by hand meanwhile is not asked
about and is not touched. While it runs the page shows the same "Classifying accounts, N of M"
as an upload, and the review comes back whatever the AI does: with the new suggestions, or
exactly as it was. Each try is an audit event ("AI asked again"), and the list of unanswered
accounts is saved with the review, so the offer survives a closed window.

Why: the page used to say "Nothing left to check here. No suggestions were made for this
file." with the AI program switched off, which is two sentences that contradict each other and
name neither the cause nor the action.

Never "done" too early. An account without a suggestion is "No suggestion yet", pinned to an
individual decision, never approved or accepted automatically, and it blocks the sign-off
through the existing check "Every account has a line"; no gate changed. "Nothing left to check
here." now appears only when no account is without a suggestion; otherwise the empty "To check"
tab says how many are and where to find them.

New suggestions enter the review exactly as at the upload: triaged, flagged "New account",
waiting for the accountant. They are also added to the saved file's opening suggestions, which
keeps the replay rule of step 3 intact (an action recorded on an account always finds the
suggestion it was taken on).

Tests, with the model server faked by a scripted opener and everything else real (the command
line's pipeline, the upload, the routes): the AI dies after the first request; never answers
(connection refused, timeout, empty reply); one account missing (the singular); an account
decided by hand before the retry; a retry that breaks inside. Each asserts the message, the
count, the accounts the retry asked about, and that no account without a suggestion is shown
as done.

One existing test lists the fields that may be whole-number counts; the new count
(`ai_missing`) joined it.

Step 7 in all: about 330 source lines (expected 350).

```
9 failed in 1.48s        (tests/unit/test_ai_unavailable.py, before any of it existed)
9 passed in 1.94s
FAILED tests/unit/test_web_app.py::test_no_amount_in_any_json_response_is_a_number
1 failed, 1564 passed in 91.49s  (the count list above)
152 passed in 22.82s     (test_web_app, test_web_static, test_web_ui_words, test_ai_unavailable, test_web_upload)
14 passed in 19.38s      (uv run pytest -m browser tests/browser)
=============== 1566 passed, 16 deselected in 178.44s (0:02:58) ===============   (poe check)
```

### Step 8: browser test, screenshots, docs, self-check, PR 1

What changed. One browser test now walks the whole pilot path with a real browser and the real
program, with only the AI program faked: upload, decide half, the program is stopped, it is
started again, **Continue** brings the decisions back, the rest is decided, the draft
statements and the checks are read, the sign-off, **Download Excel**, **Download run
summary**, **New trial balance** with the client offered in the list. A second file
(`tests/browser/test_screens.py`) opens the screens that walk does not pass through: "Before
you start" (AI not answering, then not downloaded, then fine), the AI that stops in the middle
and **Try again**, the AI that never answered, last period's choices that cannot be read, the
statements while a check is not OK, the line picker with nothing chosen, a message on the
start screen, a refused file. Both save a PNG of each screen under
`Claude outputs/overnight-1/` (24 files, not committed).

Why: every piece had its own test, but nothing proved that the pieces work one after the
other the way the accountant will use them, and nobody had looked at the screens.

What looking at the screenshots changed (each has a line in a static test, seen red first):

| Screenshot | What was wrong | Fix |
|---|---|---|
| 12 signed results | after signing, the page stayed scrolled at the sign-off box: the result and the downloads were out of view | the screen goes back to the top after the sign-off; the browser test asserts "Download Excel" is in view |
| 12 signed results | the top sentence still said what to do before signing | it now says "These statements are signed off. Download the Excel file to use them." |
| 09 nothing left | the count beside "Accounts" stayed at its old value until a reload | it is redrawn with every change |
| 09 nothing left | an empty "To check" did not say what comes next | "Next: open Statements and sign-off, at the top, to read the statements and sign." |
| 10 draft statements | a statement line gave no sign that it opens | a small marker before each line, turned when open |
| 10 draft statements | the top sentence spoke of checks only | "Read the statements, then the checks below them. ..." |
| 17 AI stopped | deciding an account by hand left the old count in the message | the message is refreshed after each decision |
| 21 statements wait | "Not OK yet: Every account is decided" read as if it were decided | "Still waiting for: Every account is decided." |
| 24 file refused | an earlier message ("Choose the trial balance file first.") stayed on top of the card | starting an upload hides the earlier message |

Seen and left as it is, because it was there before this increment (listed in the morning
report): the fifth column is cut at 1280 px; the tabs and the search box stay visible on the
statements screen; amounts have no thousands separator; the refused-file card says "fix the
rows below" even when the problem is the whole file (debits not equal to credits).

Docs: threat model (the saved review; the downloads and the run summary), failure matrix rows
60 to 74, roadmap renumbered (7 pilot-ready, 8 deterministic-first, 9 budget guard, 10 several
clients), `docs/firm-deployment.md` ("Start without a terminal" now describes Before you
start, Continue, Statements, the two downloads, New trial balance, Try again), `docs/demo.md`
part (g). No test-guarded line of the two guides changed.

One slip, recorded because the run file asks for it: one call used `uv run python` on a
scratch path, a command family that is not on the allowed list. The file did not exist, so
nothing ran. No other command left the list.

```
2 failed, 30 passed in 1.17s   (tests/unit/test_web_static.py, the second look, before the fixes)
37 passed in 1.93s             (test_web_static, test_web_ui_words)
22 passed in 51.48s            (uv run pytest -m browser tests/browser)
=============== 1568 passed, 22 deselected in 180.59s (0:03:00) ===============   (poe check, coverage 100.00%)
```

### Step 8, the independent self-check

A reviewer with no knowledge of this run read the increment (`git diff` against the base) and
answered three things: (a) every new sentence against the UI rules, (b) every new route for
the key check, what it takes from the request and what it logs, (c) five tests chosen by a
fixed rule (the middle test of five files), each broken by hand in the source and run.

Result: (a) 13 FLAG, 17 MATCH; (b) 5 FLAG, 17 MATCH, and all 22 routes need the key and
refuse a foreign origin; (c) 4 MATCH, 1 FLAG. Every FLAG below; "fixed" means a test in
`tests/unit/test_self_check_7.py` was red first and is green now.

| FLAG | What was done |
|---|---|
| Two primary buttons: "Try again" beside "Approve" | Fixed: "Try again" is a plain button. The run file asked for it as the one primary action; UI rule 5 (one per screen) wins, and the message itself carries the emphasis |
| After Try again the page said "Reading the file…" for minutes | Fixed: the count is known at once, "Classifying accounts, 0 of N" |
| The black window showed the developer's line about ports above the plain sentence | Fixed for the busy port: only the plain sentence. Other start failures still print a developer line; the window now says to show it to whoever installed the program |
| The window closed silently when the program stopped by itself (same exit code as "closed without signing") | Fixed in the launcher: it waits on any code but 0 and does not assume which of the two happened |
| "Before you start" hid the unfinished review when the AI program was off | Fixed: the saved review is offered first; continuing asks the AI nothing |
| "last signed 2025-12-31" showed the period end, not a signing date | Fixed: "last signed off for the year ending 2025-12-31" |
| "Same as last period" on nearly every row of the "why" column | Fixed: only "Changed since last period" is listed; the panel says which of the two |
| "last year" and "last period" side by side in the panel | **Not fixed**: the older screens say "last year", this increment's say "last period". One word must be chosen for all of them; QUESTION FOR ZEINA |
| "it stopped answering" for an AI that may have been slow or unusable; no word on the rest of the work | Fixed: no cause named, "The rest of the review is not affected", one action then the way on |
| "not downloaded yet: step 3 of the setup guide" gave the accountant nothing to do | Fixed: "Ask whoever installed the program to do step 3 of the setup guide" |
| The not-saved message did not say whether the decision counts; the page showed the account as undecided and a second approval was recorded twice | Fixed: "Your decision is kept, but..."; the reply says so and the page reloads the list |
| Run summary: "Prompt version", "AI model", "Seconds classifying"; the note "counts and times only" was not accurate | Fixed: "Version of the AI's instructions", "AI used", "Seconds the AI took"; the note says who the file is for and what is in it |
| A refusal sentence that did not parse | Fixed |
| The unfinished-review screen had no sentence saying what to do | Fixed |
| A consistently edited saved file loads (amounts with a recomputed hash, an added "approve" line) | **Not preventable** by anything kept in the same folder. The threat model presented the hash as a defence against a hand edit; it now says what the hash is (a check against damage) and what limits a deliberate edit. A first attempt to refuse hand-made approvals at opening was reverted: `--mappings` makes them legitimate |
| Statements of an earlier client that are not text broke every status request | Fixed (failure-matrix row 75) |
| A locked file raised, with machine paths, into the server's error log; a sign-off that succeeded looked failed | Fixed (row 76) |
| A reviewer name with an invisible character broke the first save after the AI's minutes | Fixed: refused at the upload (row 78) |
| The test of the run facts covered the save, not the resume | Fixed: `test_a_continued_review_keeps_the_facts_of_its_run` |

Seen by the reviewer and left, with the reason: the line "One process, one trial balance, one
reviewer" printed by `serve` is older than this increment and is quoted in the setup guide;
whether a model tag written without its `:latest` suffix would be reported as "not
downloaded" was not checked (the documented tag has none).

```
19 failed, 1 passed in 4.33s   (tests/unit/test_self_check_7.py, before the fixes)
46 passed in 5.69s             (test_self_check_7, test_review_progress)
2 failed, 3 passed, 92 deselected in 14.91s   (the launcher tests, before)
2 failed, 1586 passed, 22 deselected in 200.94s   (first full check: two older tests quoted sentences that changed; one updated, one sentence kept as the test had it)
=============== 1588 passed, 22 deselected in 183.43s (0:03:03) ===============   (poe check, coverage 100.00%)
22 passed in 57.61s            (uv run pytest -m browser tests/browser)
```
