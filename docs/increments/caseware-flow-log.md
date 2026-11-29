# Caseware flow: run log (22 Nov 2026)

Branch `feat/caseware-flow`, cut from `fix/excel-multi-sheet-import` at `273dd60`. Pushed to
GitHub after every commit. Not merged, no pull request opened.
The run was unattended: every choice that was Zeina's is listed under "Decisions taken".

## Steps

| Step | What | Status | Why |
|---|---|---|---|
| 0 | Make today's work safe | DONE | The check was green, so one commit; both branches and the tag `demo-fallback-22nov` are on GitHub |
| 1 | The firm's home is the first screen | DONE | |
| 2 | An engagement is created once, then opened | DONE | |
| 3 | The trial balance is imported inside the engagement | DONE | |
| 4 | The engagement file the firm owns | DONE | One limit, by decision 14: a period kept in the earlier flat layout is not saved as one file |
| 5 | Proof and honest roadmap | DONE | The third of the three browser runs failed one test; the cause was found and fixed, and five more runs passed (see "Browser runs") |

No step was skipped and none needed a frozen file. `review/store.py` gained two methods
(`files`, `adopt`) and one private helper; nothing existing in it changed. `domain`,
`statements`, `mapping`, `taxonomy`, the ingest checks, `review/session.py`,
`review/signoff.py`, `assistant/tools.py`, `assistant/grounding.py` and every release gate are
untouched (`git diff 273dd60..HEAD --stat` lists none of them).

## Commits

| Commit | What |
|---|---|
| `273dd60` | `feat(ingest): the worksheet and the columns are confirmed before import` (step 0, on `fix/excel-multi-sheet-import`; tagged `demo-fallback-22nov`) |
| `27a47c4` | `feat(web): the firm's home lists clients and engagements` |
| `07a91dd` | `feat(web): create an engagement once, with its client and period` |
| `b0030ab` | `docs(adr): an engagement is opened first` |
| `83d6921` | `feat(web): import the trial balance inside the open engagement` |
| `5cb7382` | `docs: demo script for the engagement flow` |
| `9d87af3` | `feat(review): save a signed period as one engagement file` |
| `c5b2997` | `feat(web): open an engagement file after checking it` |
| `5aa72cf` | `docs: threat model for the engagement file` |
| `7a07ab0` | `test(browser): wait for the answer itself and collect a stopped server's connections` |
| (this file's commit) | `docs: what the engagement flow covers and what is still missing` |

Every commit is under Zeina's name only; no attribution line in any of them.

## The check

Last line of `uv run poe check`, on the final tree:

```
=============== 2019 passed, 30 deselected in 254.92s (0:04:14) ===============
```

Ruff, the format check and strict mypy are clean; coverage is 99.94% (the three lines not
covered were not covered before this run either). The run started at `1860 passed, 27
deselected`: 159 unit tests and 3 browser tests were added.

## Browser runs

`uv run pytest -m browser --no-cov -q tests/browser`, 30 tests.

The three runs asked for, on the tree of `5aa72cf`:

| Run | Result |
|---|---|
| 1 | `30 passed in 94.79s` |
| 2 | `30 passed in 92.07s` |
| 3 | `1 failed, 29 passed in 89.74s` |

Run 3 was not waved through. Four more runs to find the test gave: `1 failed, 29 passed`
(`test_ask`), `1 failed, 28 passed, 1 error` (`test_click_through`, `test_change_line_picker`),
`30 passed`, `1 failed, 29 passed` (`test_ask`). Both causes are in tests this run did not
write and are outside what the tests check: `test_ask` read the newest answer card while it
was still the "Looking up the figures" card, and the other two were failed by a
`ResourceWarning` about a connection of a test server that an earlier test had stopped under
an open page. Fixed in `7a07ab0` without changing an assertion (failure-matrix row 110).

Five runs after the fix:

| Run | Result |
|---|---|
| 1 | `30 passed in 99.37s` |
| 2 | `30 passed in 119.31s` |
| 3 | `30 passed in 91.29s` |
| 4 | `30 passed in 92.28s` |
| 5 | `30 passed in 90.61s` |

Before this run the suite was `1 failed, 26 passed`: a third flaky test,
`test_the_ai_stops_in_the_middle_and_try_again_brings_the_rest`, waited for a screen that could
come and go. Fixed in step 1 (failure-matrix row 102).

## Screenshots

The program was started with the settings of `scripts\Start Auditor AI Demo.cmd` (the local
AI, 10 accounts per request, 900 seconds, everything saved under `out\demo`), without opening
a browser window and on a free port. The local AI (Ollama, already running on this computer)
classified the made-up accounts; the whole walk took 357 seconds. One picture per screen, in
`out\demo\screens` (ignored by git):

| File | Screen |
|---|---|
| `01-home-nothing-signed.png` | Home of a firm with nothing signed |
| `02-new-engagement.png` | The New engagement dialog |
| `03-engagement-data-import-the-trial-balance.png` | The open engagement, Data, the import panel |
| `04-section-before-the-trial-balance-is-imported.png` | Financial statements before any import |
| `05-check-the-file-before-importing.png` | Check the file before importing |
| `05-preparing-the-review.png` | Classifying accounts, 0 of 10 |
| `06-data-review-by-statement-line.png` | Data: the review, by statement line |
| `07-one-account-and-why-it-needs-a-check.png` | One account in the detail panel |
| `08-replace-the-trial-balance-question.png` | Replace the trial balance? |
| `09-data-every-account-decided.png` | Data with every account decided |
| `10-overview.png`, `11-issues.png`, `12-queries.png` | Overview, Issues, Queries |
| `13-financial-statements-draft.png` | The draft statements |
| `13-checks-and-sign-off.png` | The checks and the sign-off box |
| `13-signed-results.png` | The signed results |
| `14-home-client-signed-period-and-the-firms-files.png` | Home: the client, its period, "Your firm's files" |
| `15-save-a-copy-downloaded.png` | Save a copy |
| `16-open-an-engagement-file-already-here.png` | Open an engagement file: already on this computer |
| `17-signed-period-read-only.png` | A signed period, read-only |
| `18-start-next-period.png` | Start next period: the dialog filled in, the code locked |
| `19-check-the-file-before-importing.png`, `19-preparing-the-review.png` | The second file |
| `20-next-period-same-as-last-period.png` | Next period: "Same as last period" |
| `21-home-open-engagement-continue-or-discard.png` | Home with an open engagement |
| `22-discard-question.png` | Discard this engagement? |
| `23-next-period-financial-statements-draft.png`, `23-next-period-checks-and-sign-off.png`, `23-next-period-signed-results.png` | The second period, signed |
| `24-home-two-signed-periods.png` | Home with two signed periods |

The made-up periods that walk signed were moved to `out\demo\from-the-screenshot-run` (with
one saved engagement file under `copies`), so the demonstration launcher opens on an empty
Home, as `docs/demo.md` expects.

## What each step built

**Step 0.** `uv run poe check` on the uncommitted work: `1860 passed, 27 deselected in
189.63s`. Nothing under `data/private`, `out/`, `evals/results` or `.env` was staged. One
commit, `273dd60`. Pushed with `-u`: `fix/excel-multi-sheet-import` (the first try dropped
the connection, the second succeeded) and `feat/increment-8-deterministic-first`. Tag
`demo-fallback-22nov` on `273dd60`, pushed.

**Step 1.** `GET /api/home` lists the firm's clients, the one signed most recently first. The
page opens on Home; the upload form became a dialog; the unfinished review is the "Open
engagement" card above the clients.

**Step 2.** `web/engagements.py`: the open engagement (`open-engagement.json`), its rules, the
remembered "Prepared by", `next_period`. `POST /api/engagement/open`, `POST
/api/engagement/close`. ADR 0013, threat model "The open engagement", failure-matrix rows 99
to 102.

**Step 3.** `POST /api/upload` reads the file's options only and takes the client, the
period, the currency and the preparer from the open engagement. `POST
/api/trial-balance/replace`. The four other sections say to import first. `docs/demo.md`,
`docs/accountant-demo-readiness.md`, `docs/pilot-run.md` and the browser steps of
`docs/firm-deployment.md` follow the new steps. `tests/browser/test_engagement_flow.py` walks
the whole path. Failure-matrix rows 103 to 105.

**Step 4.** `review/package.py`: `pack`, `unpack`, `verify`. `GET
/api/history/{client}/{period_end}/file` ("Save a copy"), `POST /api/engagement-file` ("Open an
engagement file"), the folder of the firm's files on Home with a Copy button. 26 refusal
fixtures. ADR 0014, threat model "The engagement file", failure-matrix rows 106 to 109.

**Step 5.** The browser runs and the screenshots above; `CLAUDE.md` (Layout); the README
paragraph on Home; `docs/roadmap.md` ("What Caseware Cloud has that this does not yet", and
five follow-ups); failure-matrix row 110.

## Decisions taken

1. **One primary button on Home.** "New engagement" is the primary button. When an engagement
   is already open, "Continue" is the primary button instead and "New engagement" is shown
   switched off with the reason, because only one engagement is open at a time (ADR 0010) and
   a screen keeps one primary button (UI rule 5).
2. **A "Home" button in the top bar of an open engagement.** Not asked for in words, but
   without it an engagement created with a mistyped period could only be left by closing the
   program. It deletes nothing: the engagement waits on Home, where Discard asks first.
3. **The open engagement is its own small file**, beside the review in progress, whose format
   is unchanged. This was the smallest change that keeps an in-progress file of the previous
   version opening: its engagement is read from the review itself.
4. **For such an old review whose trial balance has several currencies**, the engagement's
   currency is the first in alphabetical order (ASSUMPTION-1). It only matters if that trial
   balance is then replaced by a file with no currency column.
5. **Only the code of a known client is locked.** Its name and currency are filled in and
   stay editable (a client can be renamed; the code is what finds last period's choices).
6. **A new client typed with the code and the name of an existing client is that client.** A
   different name with that code is refused, naming the client.
7. **"Before you start" still comes before Home** when the AI program is not answering, as
   before this run (roadmap, follow-up 3).
8. **A file of the open engagement that cannot be read is moved aside**, like a saved review
   that cannot be read (ADR 0010, decision 4), and Home says so.
9. **"Start next period" is not offered while an engagement is open** (it could not be
   created); reading the signed periods stays possible.
10. **"Check the file" also needs an open engagement**, like the import.
11. **An upload that carries the engagement's details is refused**, not ignored, so a page or
    a script that still sends them fails loudly.
12. **"Replace the trial balance" loads the page again** on the import panel; the audit trail
    of the replaced file goes with its decisions, which is what the question says.
13. **The demo script uses the two made-up years** (`tb_prior_year_2024.csv`, then
    `tb_current_year_2025.csv`), and its command-line part moved to port 8766 so it does not
    take the launcher's port.
14. **The engagement file holds exactly three files and a manifest.** A period kept in the
    earlier flat layout (two files, mappings elsewhere) is refused for "Save a copy" with a
    plain message rather than packed in a second shape; it stays readable where it is.
15. **An engagement file is opened only from Home** (no engagement open in this run), so last
    period's figures cannot change under a review in hand.
16. **A period already on this computer in the earlier flat layout is never replaced** by a
    file for the same period, even though the bytes cannot be compared.
17. **The limit of the checks is written down, not hidden**: the digests have no secret, so a
    whole period rebuilt by hand would open (ADR 0014, "What the checks do not prove").
18. **Two flaky browser tests outside this run's files were fixed** rather than recorded as
    noise, without changing what they assert.
19. **The screenshot run's data was moved aside, not deleted**, so the demonstration starts
    on an empty Home.
20. **UI rule 6 in `CLAUDE.md` was left as written** ("Start screen: drop or choose the
    file, enter entity, period and currency, click Start"). The rules are Zeina's; the Layout
    section says what is true now. The rule should be reworded to the engagement flow.

## What to click, in order

1. Double-click `scripts\Start Auditor AI Demo.cmd`. The browser opens on **Home**: one
   sentence and **New engagement**.
2. **New engagement**: Client **New client**, name `Sample Trading SAL`, code `sample`,
   Period from `2024-01-01`, Period to `2024-12-31`, Currency `USD`, your name under
   **Prepared by**. **Create engagement**.
3. The engagement opens in **Data**. Open **Financial statements**: it says to import the
   trial balance first. **Go to Data**.
4. Choose `data\synthetic\tb_prior_year_2024.csv`, **Check the file**, then **Import trial
   balance**. Wait for "Classifying accounts".
5. Approve the groups and decide the accounts under "Check these one by one". **Replace the
   trial balance** shows its question; choose **No, keep this file**.
6. **Financial statements**: read, type your name, tick the box, **Sign off and save**.
7. **Go to Home**: the client is listed with its period and your name. **Open** on the
   client shows the period; **Open** on the period shows it read-only; **Save a copy**
   downloads `sample-2024-12-31.auditorai`.
8. Under **Your firm's files**: **Copy** copies the folder path; **Open an engagement
   file** with the file just saved answers that the period is already on this computer.
9. **Start next period** on the client: the code is locked, the period is 2025. **Create
   engagement**, import `data\synthetic\tb_current_year_2025.csv`, open the tab **All**, click
   an account: **Last period: Same as last period**.
10. **Home** in the top bar: the engagement waits as **Open engagement**, with **Continue**
    and **Discard**.

If tonight's work is not what you want to show: `git checkout demo-fallback-22nov`.
