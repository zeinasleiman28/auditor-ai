# ADR 0018: The import accepts what the file holds

- Status: Accepted (Zeina, 30 Nov 2026)
- Date: 2026-11-30
- Supersedes: in [ADR 0002](0002-amount-input-policy.md), the rule that an amount with more
  decimal places than the currency's minor unit is an error. In
  [ADR 0015](0015-the-period-comes-from-the-trial-balance.md), decisions 1 to 4 for an
  engagement that has a period: the period is typed once in "New engagement" and the file
  is not read for it. In the loader, the refusals for a summary account, a totals row and a
  subtotal row that do not add up. Everything else in those ADRs stands.

## Context

On 30 Nov a real export was refused four ways: Lebanese-pound amounts with three or more
decimals (the ledger computes them from US dollars at a rate), more than twenty summary
accounts that did not equal their sub-accounts, a row with amounts and no name, and a
period proposed from a file name that held a year and an export date. None of these is
something the accountant can fix in the export, and none of them makes the trial balance
wrong. The reference product (Caseware) imports the amounts the file holds, takes the year
end from the engagement, and reports one thing: whether the trial balance is in balance.

## Decisions

1. **Only debits that do not equal credits refuse a file**, together with what makes a row
   unreadable: an amount cell that is not a number, the same account code twice, an account
   row with no code. Everything else the loader notices is a note for the reviewer
   (principle 9: nothing is silent).

2. **Amounts are kept as the file holds them.** An amount with more decimals than the
   currency uses is read with the fewest decimals that hold it, up to six, and one note
   lists the rows. Excel's binary noise is still cleaned, with a note. More than six
   decimals is still an error. The statements round once, at the statement line, as before.
   *Rejected:* rounding each row to the currency's decimals. The rounded debits can differ
   from the rounded credits by a cent, which would refuse a file that balances.

3. **The accounts are the lowest-level codes.** A summary account (its code starts other
   codes) is set aside. One that does not equal its sub-accounts is set aside with a note
   saying so. If the lowest-level accounts alone do not balance but do balance with those
   summaries, the summaries are accounts that are posted to and they are read, each with a
   note. If neither balances, the file is refused.
   *Rejected:* reading every row when the lowest-level accounts do not balance. Summaries
   that do equal their sub-accounts would then be counted twice.

4. **A totals row, a subtotal row and a row with amounts and no name are never accounts.**
   Each gets a note. A totals row that equals the accounts is said to have been checked;
   one that does not is said not to. If the file then does not balance, the rows with
   amounts and no name are named in the refusal, since one of them may be an account.
   *Rejected:* importing a nameless row under its code. A totals row whose code cell holds
   something would become an account with the whole file's debits and credits.

5. **The period is the engagement's.** "New engagement" asks for the year end; the start is
   the day after the client's last signed period when that makes a year or less, otherwise
   one year before the end, and it stays editable on the import screen. An engagement that
   has a period is not compared with the file. Only an engagement left without one (made by
   an earlier version) still has its period read from the file, and there a year standing
   beside a date of another year in the same place now proposes nothing.

## Consequences

- A file that is cut short is no longer refused for its totals row; the note says the
  totals row does not equal the accounts, and the reviewer reads it.
- Amounts in a trial balance may carry up to six decimals. The domain model already allowed
  it; the release gates and the Excel export round to the currency as before.
- The wrong year's file is no longer noticed by the program. It can come back as a note
  that never blocks.
