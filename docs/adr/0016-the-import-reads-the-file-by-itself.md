# ADR 0016: The import reads the file by itself and proves the reading

- Status: Accepted
- Date: 2026-11-29
- Supersedes: decisions 1 and 2 of
  [ADR 0012](0012-the-worksheet-and-the-columns-are-confirmed-before-import.md) ("the
  accountant confirms the worksheet, the title row and each column"; "a worksheet is read
  without being named only when it is the one candidate"). Decisions 3 to 5 of ADR 0012 stand:
  columns the accountant chooses are used as chosen, one balance column needs its sign said,
  problems name the worksheet and the row. In
  [ADR 0013](0013-an-engagement-is-opened-first.md), "the currency" among what the dialog asks.

## Context

On 29 Nov a firm's real export was imported. Its titles were "DB LL", "CR LL", "DB Bal LL"
and "CR Bal LL", and the account-code column had no title. Titles were compared whole against
a word list (`ingest/headers.py`), so only the name column was recognised; the two worksheets
tied; the accountant was asked for the worksheet and three columns; and the Lebanese pounds
were about to be labelled USD, the currency typed in the dialog. Every firm's export will
have titles the list has not seen. The plan of 29 Nov sets the rule: prove what can be
proven, use it without a question, show it with "Change", ask only the rest.

## Decisions

1. **Columns are found by what they hold** (`ingest/content.py`, plain code, no model). The
   account codes are the column of unique whole numbers, preferring one in which a shorter
   code starts the codes under it; the names are the text column beside it. The amounts are
   the columns of numbers. A title is not needed for any of them.
2. **Titles are read by their parts.** A side ("DB", "Dr", "CR", "مدين"), a kind ("Bal",
   "Solde", "Opening", "Mvt") and a currency mark ("LL", "L.L.", "LBP", "USD", "$"). "DB Bal LL"
   is debit, closing balance, Lebanese pounds. A column right after a debit whose title names
   no side is its credit, and the screen says so. Which column is the debit is never guessed.
3. **The closing pair.** With several debit and credit pairs: the one titled as a balance;
   else the one pair that balances with no row filled on both sides. An opening pair is never
   read as the balance. When another pair gives the same balance on every row, the screen
   says so.
4. **The reading is proven by the unchanged import** (`loader.load_sheet`): debits equal
   credits, every summary account equals its sub-accounts, a totals row equals the accounts. A
   row with amounts and neither a code nor a name is a totals row and is checked the same way.
   Known titles are still read first; their reading is proven the same way, and a layout
   whose own check failed (opening plus movement is not closing) is never replaced.
5. **The worksheet** is the one whose reading is proven; with several, the one with the most
   detailed codes, and the screen names the others. Two equally detailed are asked.
6. **The currency** comes from the titles of the columns read, else a currency column, else
   the engagement's; for a known client the last signed period's is offered as a question;
   otherwise it is asked. A file titled in one currency is never read in another: when the
   titles and the engagement disagree, both are named and the accountant picks. "New
   engagement" no longer asks for the currency. The import sends it as `confirmed_currency`;
   the server reads it again against the currencies it knows.
7. **The screen states what was read**, one line per part (worksheet, period, currency,
   columns) with "Change", then what was checked. A part opens only for a question, and then
   says in one sentence what did not add up and on which rows.
8. **Still asked:** the sign of a single balance column (decision 4 of ADR 0012: a reversed
   file balances just as well), and which of two untitled amount columns is the debit.
9. **This client's layout of last time** is used when the figures prove it again; otherwise
   the reading by content replaces it.

*Rejected:* a model reading the titles. It would guess where arithmetic can prove, and a
wrong column would balance only by chance; plain code with a proof costs nothing per file.
*Rejected:* a longer word list. It fails on the next firm's abbreviations; reading by parts
and by content does not depend on having seen them.

## Consequences

- A file whose figures add up imports with no choice made; the accountant reads four lines
  and presses Import. A file that does not add up names the rows.
- The worksheet is read once more per preview (the proof is a full import in memory); the
  caps of ADR 0012 bound it.
- `serve FILE` and the command line still read by titles (`find_header`): unchanged.
- The client code is suggested from the client name and stays editable.
- Arabic month names and an untitled pair with no debit title are still asked.
