# Caseware flow: run log (22 Nov 2026)

Branch `feat/caseware-flow`, cut from `fix/excel-multi-sheet-import` at `273dd60`.
The run was unattended: every choice that was Zeina's is listed under "Decisions taken".

## Steps

| Step | What | Status |
|---|---|---|
| 0 | Make today's work safe | DONE |
| 1 | The firm's home is the first screen | DONE (`27a47c4`) |
| 2 | An engagement is created once, then opened | DONE |
| 3 | The trial balance is imported inside the engagement | in progress |
| 4 | The engagement file the firm owns | planned |
| 5 | Proof and honest roadmap | planned |

## Step 0

- `uv run poe check` on the uncommitted work: `1860 passed, 27 deselected in 189.63s`, coverage
  99.93%, ruff, format and mypy clean. Nothing under `data/private`, `out/`, `evals/results`
  or `.env` was staged (all four are ignored).
- One commit, `273dd60 feat(ingest): the worksheet and the columns are confirmed before import`.
- Pushed with `-u`: `fix/excel-multi-sheet-import` (first try dropped the connection, second
  succeeded) and `feat/increment-8-deterministic-first` (`c8fff41`).
- Tag `demo-fallback-22nov` on `273dd60`, pushed.
- Browser suite before any change of this run: `1 failed, 26 passed`. The failure,
  `test_the_ai_stops_in_the_middle_and_try_again_brings_the_rest`, waited for the "Preparing
  the review" screen after "Try again"; with a model that answers at once that screen can come
  and go before the test looks. Fixed in step 1 (the test's model now holds its answer until
  the screen has been seen; the assertion is unchanged). Failure-matrix row 102.

## Step 1

- `GET /api/home` (`web/history.py::home_clients`): the firm's clients, the one signed most
  recently first, each with its signed periods newest first.
- The page opens on Home. The upload form became a dialog opened by "New engagement". The
  unfinished review is the "Open engagement" card above the clients, with Continue and Discard.
- `uv run poe check`: `1870 passed, 27 deselected`. Browser suite: `27 passed`.

## Step 2

- `web/engagements.py`: the open engagement (`open-engagement.json`), its rules, the
  remembered "Prepared by" (`prepared-by.txt`), and `next_period`.
- `POST /api/engagement/open` creates it before any file; `POST /api/engagement/close` is the
  "Home" button; `/api/saved-review/continue` and `/discard` now act on the engagement left
  open, with or without a trial balance.
- The dialog holds the client and the period only. The file is chosen in the Data section of
  the open engagement.
- ADR 0013, threat model "The open engagement", failure-matrix rows 99 to 102.
- `uv run poe check`: `1940 passed, 28 deselected`. Browser suite: `28 passed`.

## Decisions taken

1. **One primary button on Home.** "New engagement" is the primary button. When an engagement
   is already open (unfinished), "Continue" is the primary button instead and "New engagement"
   is shown switched off with the reason, because only one engagement is open at a time
   (ADR 0010) and the screen keeps one primary button (UI rule 5).
2. **A "Home" button in the top bar of an open engagement.** Not asked for in words, but
   without it an engagement created with a mistyped period could only be left by closing the
   program. It deletes nothing: the engagement waits on Home, where Discard asks first.
3. **The open engagement is its own small file**, beside the review in progress, whose format
   is unchanged. This was the smallest change that keeps an in-progress file of the previous
   version opening: its engagement is read from the review itself.
4. **For such an old review whose trial balance has several currencies**, the engagement's
   currency is the first in alphabetical order (ASSUMPTION-1). It only matters if that trial
   balance is replaced by a file with no currency column.
5. **Only the code of a known client is locked.** Its name and currency are filled in and
   stay editable (a client can be renamed; the code is what finds last period's choices).
6. **A new client typed with a code and the same name as an existing client is that client.**
   Refusing it would stop the accountant for no reason; a different name is refused.
7. **"Before you start" still comes before Home** when the AI program is not answering, as
   before this run. See "Better ways".
8. **A file of the open engagement that cannot be read is moved aside**, like a saved review
   that cannot be read (ADR 0010, decision 4), and Home says so.
9. **"Start next period" and the list of periods are not offered while an engagement is
   open... only "Start next period" is hidden**; reading signed periods stays possible.

## Browser runs

(filled in step 5)
