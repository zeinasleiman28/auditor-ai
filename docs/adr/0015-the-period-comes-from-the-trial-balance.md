# ADR 0015: The period comes from the trial balance

- Status: Accepted
- Date: 2026-11-29
- Supersedes: in [ADR 0013](0013-an-engagement-is-opened-first.md), the parts that put the
  period in the "New engagement" dialog: in decision 2, "the period" among what the dialog
  asks and the line "the period must start before it ends, and a period end already signed
  for the client is refused here"; in the same decision, "Start next period ... opens the
  same dialog ... with the period"; in decision 4, "the period" among what the import takes
  from the open engagement. The rest of ADR 0013 stands: an engagement is still opened
  first, on the server, once, and the client, the currency and the preparer are still its
  own. [ADR 0012](0012-the-worksheet-and-the-columns-are-confirmed-before-import.md) stands
  and gains one row.

## Context

The "New engagement" dialog asked for "Period from" and "Period to" in two calendar
controls. The accountant typed two dates that the file in their hand already states, in its
heading ("As at 31 December 2022"), its worksheet name or its file name. Typing them first
had two costs: time on every engagement, and nothing compared what was typed with the file,
so last year's export imported into this year's engagement was noticed only when the figures
looked familiar.

## Decisions

1. **An engagement is created without a period.** The dialog asks for the client, the
   currency and "Prepared by". `OpenEngagement.period_start` and `period_end` may be empty;
   the top bar and Home then say "Period not set yet". The file keeps its format version: a
   file written by the earlier version holds a period and still opens, and that period is
   treated as the one expected (decision 4).
   *Rejected:* a second engagement type or a new format version. One optional pair of
   fields is the smallest change, and nothing that reads the file had to change.

2. **The period is read from the file by plain code** (`ingest/period.py`), never by a
   model. Three places, in this order: the rows above the column titles of the chosen
   worksheet (text in English or French, and cells that hold a real date), the worksheet
   name, the file name. A date written with digits is read day first, as in Lebanon, and
   month first only when day first is not a date. An end alone gets its start: the day after
   the client's last signed period when that makes one year or less, otherwise 1 January. A
   year alone is 1 January to 31 December.

3. **When in doubt, nothing is proposed.** Two places that disagree, one place with two
   different end dates, or a year before 1990 or after next year: the screen asks. The
   sign-off and "Same as last period" are keyed on the period end, and a signed period is
   never overwritten, so a wrong guess would stay with the client. Asking costs four
   keystrokes.
   *Rejected:* choosing the most likely date. A heading with this year's and last year's
   closing dates is common, and the program cannot know which one the file is for.

4. **The period is confirmed on the "check the file before importing" screen** (ADR 0012),
   in one row, "Period", with one line saying where it came from. Found: the screen's
   button imports with no extra click. Not found: the cursor waits in "To" and the button is
   off until the period is valid. "Start next period" stores the period expected (the day
   after the last signed period to one year later) on the engagement; the screen compares it
   with the file. The file says nothing: the expected period is used and said. They agree:
   shown. They disagree: one sentence names both, nothing is chosen, and the accountant
   picks one. That is how the wrong year's file is noticed before it is imported.

5. **A date is typed, never picked from a calendar.** Two plain text fields. `2022` in "To"
   is the whole year; `31122022`, `311222`, `31/12/2022`, `31-12-22` and `31.12.2022` are
   the same day; digits typed one after the other get their separators. Once a field holds
   a date it is written in words beside it ("31 December 2022"), so a swapped day and month
   is seen before the import. Enter imports when the period is valid.
   *Rejected:* keeping `type="date"`. It needs the mouse or three separate segments, opens a
   calendar nobody uses for a year end, and cannot take a year alone.

6. **The server is the authority.** `POST /api/upload` receives the two fields as typed
   (`period_from`, `period_to`), reads them again with the same rules (`web/period.py`) and
   checks again that the period starts before it ends and that its end is not already signed
   for the client; the page's own reading is a convenience. One table
   (`tests/typed_dates.json`) drives the tests of the server, of the page's function and of
   the real browser. Every other check of the upload is unchanged.

## Consequences

- One dialog asks three things instead of five, and the two dates are usually never typed.
- The wrong year's file is refused or questioned before the AI's work, not after it.
- The checks that were in the dialog (start before end, period already signed) are on the
  check screen and on the server; an already signed period is still refused before the
  review, not at the sign-off.
- The period travels with the file, as text of at most 40 characters that is parsed, never
  stored or logged as typed. The client, the currency and the preparer still never do.
- The heading is read above the row of column titles the program recognised (or the row
  remembered for this client). When the accountant chooses another row by hand, the period
  is not read again; they type the year.
- Arabic month names are not read yet; such a file asks for the year.
- `auditor-ai serve FILE ...` is unchanged: its period is still given on the command line.
