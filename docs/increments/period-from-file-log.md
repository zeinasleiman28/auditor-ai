# Period from the file, and fast date entry: log (29 Nov 2026)

Branch `feat/period-from-file`, cut from `evidence/final` at `7136672`. Not merged, no pull
request opened. The accounting engine is unchanged. Two things on the branch are not from
this work: see the section near the end.

## Steps

| Step | Status | Note |
|---|---|---|
| 0. Safe start | DONE | The tree was clean, so there was no snapshot commit. `uv run poe check` was green before the first change. |
| 1. An engagement is created without a period | DONE | Committed together with step 3 (see decision 1). ADR 0015 is its own commit. |
| 2. Read the period from the file | DONE | `src/auditor_ai/ingest/period.py`, 73 tests. Committed first: it depends on nothing else. |
| 3. The period on the check screen, typed fast | DONE | `src/auditor_ai/web/period.py` and the page. |
| 4. Proof | DONE | Three browser paths, six screenshots, docs, four failure rows. The screenshots were taken without the AI (see decision 14). |

## Commits

| Hash | Message |
|---|---|
| `1d8ed94` | `feat(ingest): read the period from the trial balance` |
| `eb2f6a0` | `feat(web): the period is confirmed on the check screen, not typed in the dialog` |
| `d631570` | `docs(adr): the period comes from the trial balance` |
| `f81f596` | `docs: demo steps and failure rows for the period from the file` |
| the commit after it | `docs(increments): take another session's plan file out of this branch` |

## Results

Last line of `uv run poe check`:

```
=============== 2260 passed, 40 deselected in 400.31s (0:06:40) ===============
```

`uv run poe check-browser`, three runs:

```
run 1: =============== 40 passed, 2260 deselected in 148.13s (0:02:28) ===============
run 2: =============== 40 passed, 2260 deselected in 155.21s (0:02:35) ===============
run 3: =============== 40 passed, 2260 deselected in 151.80s (0:02:31) ===============
```

Screenshots, in `out\demo\screens\` (not committed; `out` is ignored):
`period-01-new-engagement-no-dates`, `period-02-engagement-period-not-set-yet`,
`period-03-check-screen-period-found`, `period-04-check-screen-period-not-found`,
`period-05-check-screen-year-typed`, `period-06-check-screen-periods-disagree`.

## Decisions taken for you

Each is the safer of the options I saw. Say which ones you want changed.

**Commits**

1. Steps 1 and 3 are one commit, with a subject that names both, instead of the two messages
   in the plan. They change the same functions of the same files, and the dialog without
   dates cannot import anything until the check screen has the period, so step 1 alone would
   have left the browser tests red.

**The engagement**

2. The engagement has one optional period, not a second "expected" pair. "Start next period"
   stores the expected period there, so the top bar shows it before the import; a plain new
   engagement shows "Period not set yet". After the import it holds the period that was
   confirmed.
3. "Replace the trial balance" keeps that period, as its question already says. The next
   file is then compared with it, so a second file for another year is named, not imported
   silently.
4. `POST /api/engagement/open` still accepts a period when one is sent (both dates, checked
   as before). The page never sends one. This keeps the earlier version's engagement file
   and the existing server tests working unchanged; one date alone is refused.

**Reading the file**

5. Stricter than asked in two places: two places that give different full dates in the same
   year propose nothing; and a full date is preferred to a bare year from an earlier place
   (heading "Year 2022", file name "TB 30-06-2022": 30 June 2022 is used).
6. A month and a year with no day ("TB Feb 2024") is read as the end of that month.
7. A row that says when the report was printed ("Printed on", "Imprimé le") is not read.
8. Two dates are a start and an end only when joined by "to", "au", "until", "through" or a
   dash. "31/12/2021 and 31/12/2022" is two closing dates: nothing is proposed.
9. The heading is the rows above the row of column titles the program recognised (or the row
   remembered for this client), 30 rows at most. If the accountant chooses another row by
   hand, the period is not read again: they type the year.
10. Arabic month names and Arabic-Indic digits are not read. Such a file asks for the year.
11. `ingest/preview.py` was split into `raw_sheets` and `describe_sheets` (its behaviour and
    its tests are unchanged). The preview shortens a cell to 60 characters, which cut the
    date off a long heading, so the period is read from the full rows of the same reader.
    I judged this file not to be one of the frozen "checks in ingest".

**Typing a date**

12. A typed year must be from 1990 to next year, like a year read from a file. A typing
    mistake such as 2202 would otherwise be signed and stay with the client.
13. A typed date is read day first only. Month first is a fallback for files, not for
    typing: `12/31/2022` typed is refused with a sentence. `2022-12-31` is also accepted.
    A year alone in From is 1 January. Separators are added from the fifth digit, because
    four digits may be a year; the fields are filled in full on leaving them or on Enter.

**Proof**

14. The screenshots were taken with the demo launcher's settings, with three differences:
    a private folder of their own (`out\demo\period-from-file-run`), because `out\demo`
    holds an open engagement that I did not want to discard; `serve` started directly on a
    free port instead of the launcher, because the launcher stops whatever older copy holds
    its port and starts the local AI; and no `--agent`, so no model was contacted. The
    "periods disagree" screenshot uses an engagement file that already holds a period,
    because signing a period first needs the AI.
15. Also updated, though not listed: `CLAUDE.md` (UI rule 6 and the layout notes named the
    dates in the dialog) and two rows of `docs/threat-model.md` (the period now travels with
    the file).

**Tests changed, none weakened**

16. Tests that described the dialog's two date fields now assert that no date field exists
    and that the same checks happen on the check screen. Two server tests watch `raw_sheets`
    instead of `preview_file`. One assertion, `"Date" not in dialogValues`, became
    `"new Date" not in`: the function now calls `longDate` to word the expected period and
    still does no date arithmetic.

## Two things on this branch that are not from this work

Another session was working in the same folder while this ran.

- `e62bee4` (`docs(evals): the assistant's scenarios live on the local model, 6 of 8`) was
  committed by that session at 18:10, after this branch was checked out, so it landed here
  and not on `evidence/final`. I left it alone. `evidence/final` is still at `7136672`.
- `docs/plan.md`, a new file of that session, was picked up by my `git add docs` and went
  into `f81f596`, which was already pushed. My mistake: I added the folder without looking
  at what was new in it. The next commit takes the file out of the branch again and leaves
  it on the disk, untracked, exactly as that session had it. It stays visible in the
  history of `f81f596`, because I do not rewrite pushed commits.

## One bug found on the way

Typing `1/2/2022` key by key became `12/20/22`: the field added separators to any run of
digits. The browser run of the typed-date table caught it before the commit. Fixed
(failure-matrix row 119).

## What to click to see it

1. Double-click `scripts\Start Auditor AI Demo.cmd`. If Home shows an open engagement from
   an earlier demo, press **Continue** or **Discard** first.
2. **New engagement**. Choose **New client**, type a name, a code, `USD` and your name.
   There is no date to type. **Create engagement**. The top bar says **Period not set yet**.
3. Choose `data\synthetic\tb_small_usd.csv`, **Check the file**. Under **Period**: 01/01/2025
   and 31/12/2025, "Found in the file's heading", each date in words beside its field.
4. In **To**, type `311224`: the field becomes 31/12/24, the words say 31 December 2024,
   and the sentence under the row says the period must start before it ends. Type `2025`
   and press Tab: both fields are filled again.
5. **Import trial balance**. Review, sign off, **Go to Home**. Home lists 31 December 2025.
6. **Start next period** on that client. The dialog names 1 January 2026 to 31 December
   2026 and asks for no date. **Create engagement**.
7. Choose `tb_small_usd.csv` again (last year's file), **Check the file**: one sentence
   names both periods, two buttons, the import is off. Press **Use 1 January 2025 to
   31 December 2025**: it says that period is already signed off.
8. To see "Not found in the file. Type the year.": import any trial balance with no date in
   its heading or its name, for example a copy of `tb_small_usd.csv` without its first two
   lines, saved as `export.csv`. The cursor is already in **To**; type the year, press Enter.
