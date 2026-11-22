# ADR 0012: The worksheet and the columns are confirmed before the import

- Status: Accepted
- Date: 2026-11-22
- Supersedes: ingest decision I7 ("if no sheet is named and more than one sheet contains data,
  fail"). The other ingest decisions stand.

## Context

An accountant uploaded a workbook with a second worksheet and the import refused it. The
reader refused any workbook in which more than one sheet held anything, and the only way
round it in the browser was a text box under "More options" where the sheet's exact name had
to be typed. Real exports have a cover sheet, notes, hidden sheets, titles above the table,
column names we have not seen, and sometimes one signed balance column.

## Decisions

1. **The file is looked at first, then imported.** `POST /api/upload/preview` describes every
   worksheet (name, hidden or not, what it holds, the row that looks like the column titles,
   the columns recognised, the first 30 rows as text). It keeps nothing and decides nothing.
   The page shows this on one screen; the accountant confirms the worksheet, the title row and
   each column, and `POST /api/upload` imports exactly that.
   *Rejected:* keeping the file on the server between the two requests. The browser already
   holds it; sending it twice over loopback costs nothing and leaves the server stateless.

2. **A worksheet is read without being named only when it is the one candidate.** With no
   name: the only sheet holding data; else the only sheet whose title row is recognised,
   whatever its position, with a note naming the sheets not read. Two candidates (one may be
   hidden), or none among several sheets, is an error naming them. On the screen the same
   rule decides whether a worksheet is preselected; with two candidates none is, and Import
   stays off until one is chosen.
   *Rejected:* always the first sheet (wrong when a cover sheet comes first); the sheet with
   the most rows (a guess).

3. **Columns the accountant chose are used as chosen.** `IngestOptions.columns` with
   `header_row` skips title recognition; the choice is validated (a code, a name, and a debit
   and a credit column or one balance column; each column once; inside the file) and recorded
   as a note. Recognised titles were extended (English, French, Arabic) and stay exact
   matches; a title that names a field twice is left for the accountant.

4. **One signed balance column needs its sign said.** `balance_sign` is `debit_positive` or
   `credit_positive`; there is no default, and the screen preselects neither. The amount goes
   to its side as a positive `Decimal`, zero on the other, so ADR 0002 is unchanged.
   *Why not detect it:* a file with the sign reversed balances exactly as well. The balanced
   check validates the arithmetic, not the direction; a wrong choice shows in the review as
   balances on the unusual side of their lines.

5. **Problems name the worksheet and the row.** `IngestError.sheet` carries the worksheet;
   the page prints `Worksheet "TB 2025", row 8: ...`.

## Consequences

- A column mapping is not an account mapping: this screen only says where the figures are.
  Statement lines are still proposed, reviewed and approved in the review that follows, and no
  gate changed.
- The uploaded bytes are a copy in a temporary folder, removed after each request; the
  accountant's file is never opened for writing.
- Every worksheet of a workbook is now read (within the existing caps) instead of one. A sheet
  over the row or column cap is listed as too large and cannot be imported; it no longer
  blocks the trial balance beside it.
- A CSV goes through the same screen as one unnamed sheet. Its delimiter is still found by
  its titles, so a CSV with unknown titles is refused before the screen (not changed here).
- Subtotal rows are still refused, and leading zeros Excel dropped from a numeric code are
  still unrecoverable (`docs/open-questions.md`).
