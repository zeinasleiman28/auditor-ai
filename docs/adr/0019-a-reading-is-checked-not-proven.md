# ADR 0019: A reading is checked, not proven, and every path runs the same checks

- Status: Accepted (Zeina, 1 Dec 2026), with decision 1 as revised below and the totals
  row as corroborating only.
- Date: 2026-11-30; decision 1 revised twice on 2026-12-01 on Zeina's instruction
- Would supersede: in [ADR 0016](0016-the-import-reads-the-file-by-itself.md), decision 4
  ("the reading is proven by the unchanged import") and the word "proven" on the screen. In
  [ADR 0018](0018-the-import-accepts-what-the-file-holds.md), decision 3 ("the accounts are
  the lowest-level codes": a summary account set aside because of its code). Everything
  else in both stands.

## Context

Debits that equal credits prove that a trial balance balances. They do not prove which
columns were read or which rows are accounts. Four made-up files show it
(`docs/engineering/REVIEW_FINDINGS.md`, F-01, F-02, F-06, F-07): each balances, each is
stated as checked, and each imports wrong figures or wrong accounts.

- Summary accounts written with padding zeros (1000 over 1100 and 1200) are counted beside
  their accounts: the totals double and still balance.
- A file titled Debit, Credit, Balance, whose Debit and Credit are the period's movement,
  has its movement imported as the balance. The movement always balances.
- A column of row numbers is read as the account codes; a "Type" column as the names.

The command line and `serve FILE` read by titles only and share the first two.

## Decisions (proposed)

1. **A relationship between codes makes a candidate, never a proof.** A code is a
   *candidate* summary account when it is the start of other codes (5 over 512), or is so
   once its trailing zeros are removed (1000 over 1100). Neither that, nor a balance equal
   to the accounts under it, sets an account aside: a firm may post to an account that has
   sub-accounts, and equal balances can be a coincidence. A candidate is set aside only on
   evidence that comes from neither its code nor its balance:
   - the chart reference used for this client says that this level of code is a summary
     level (`taxonomies/charts/`, the statement with its source and its status);
   - a column or a mark in the file says which rows are summary rows, and what it means has
     been confirmed (the `*` of the firm's export has not: it stays unverified until the
     firm's accountant says, and the answer is recorded in the chart reference);
   - the accountant's answer on the import screen, recorded with the import (who, when,
     which codes) and kept with this client's layout.

   The file's own totals row is said beside the question when it equals the accounts
   without the candidates and not with them. It corroborates an answer and never gives one
   (Zeina, 1 Dec).
   A code found only by removing its trailing zeros is a candidate only when its balance
   equals the codes under it: otherwise every account ending in zero beside a neighbour
   would be asked about. That narrows what is asked, never what is left out.
   Today no level in the chart reference is verified and no mark is confirmed, so only the
   accountant's answer sets a candidate aside.

   Without one of these, every candidate stays in the file as it is and the import does not
   go ahead. The screen asks once for the file: it lists the candidates, and the accountant
   answers for all of them or row by row. The command line and `serve FILE` refuse the file,
   naming the rows and the option that answers. Nothing is excluded without saying, and
   nothing is counted twice without saying.
   *Rejected (Zeina, 1 Dec):* setting a candidate aside because its code starts other codes,
   or because it equals its accounts. An account left out is as wrong as one counted twice.

2. **A balance column beside a debit and a credit column is compared with them.** When the
   balance differs from debit minus credit (in either sign) on any row, the debit and credit
   are not the closing balance. On the import screen this is a question that names the rows
   and offers both readings. With no person in front of the file (the command line,
   `serve FILE`) the file is refused with the same sentence.
   *Rejected:* reading the balance column instead. Its sign is not known (ADR 0012,
   decision 4).

3. **A row with an amount on both sides is said.** A closing balance sits on one side. Rows
   with both sides filled are counted and stated on the import screen as "these columns may
   hold the period's movement"; they are a note, not a refusal, because some ledgers export
   total debits and total credits whose difference is the closing balance.

4. **Two candidates are asked, never chosen between.** Two columns that could be the account
   code, or two columns of text beside it, open the columns part with one question.

5. **Checks are separate from finding the columns** (`ingest/validate.py`). The loader calls
   them, so the browser, the command line and `serve FILE` run the same ones. Each returns a
   finding of one of three kinds: must be fixed in the file, needs the accountant's answer,
   for the reviewer to know.

6. **The screen says what was checked**, one clause each, and no longer says "proven":
   the number of accounts, debits equal credits, which summary accounts were set aside and
   why, whether a balance column agrees, whether the totals row agrees.

## Consequences

- A file that imported silently and wrongly now asks or is refused. Some files that import
  today with one press will show one question the first time; the answer is remembered with
  the client's layout.
- A file with candidate summary accounts and no evidence cannot be imported from the command
  line without the option that answers the question.
- The loader changes: this is money code. The figures every fixture of `data/synthetic/`
  imports to must stay the same. The tests and fixtures that today expect a summary account
  to be set aside by its code alone change with this decision, each one named in the commit:
  they then give the evidence (a totals row, the chart, or the answer) or expect the question.
- The firm's export, read today with no question, shows one question about its summary rows
  unless its totals row settles it.
- `auditor-ai reconcile` takes the same answer (`--summary-accounts`) and its check follows
  decision 1 (1 Dec): it finds the candidates with its own copy of the rule (a code that
  starts other codes; a padded code that equals the accounts under it), leaves a row out only
  when the answer names it, counts a candidate the answer made an account, and finds one the
  answer set aside but the import counted. A test runs both copies of the rule on the same
  sheets.
- The import screen shows the control totals (accounts, total debits, total credits) and
  sends them with the import, which is refused when it reads anything else.
- Not yet done: the answer row by row on the screen (it is all or none there; the command
  line takes codes); the rows listed before the answer once the accountant has changed the
  columns; decision 4 (two candidate columns are asked).
