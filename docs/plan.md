# Plan (29 Nov 2026)

This file is the plan. It replaces `docs/week-plan.md` (the 3 to 9 Nov plan, finished) as the
file a session reads after `CLAUDE.md`. `docs/roadmap.md` stays as the history of what was
built. A session starts with: "Read CLAUDE.md and docs/plan.md. Do Step N."

## Why the old plan is out of date

Checked in the repo on 29 Nov:

- `docs/week-plan.md` ends on 9 Nov. `CLAUDE.md` still tells every session to read it.
- `docs/roadmap.md` marks increment 8 as "Next" (it was committed on 14 Nov) and lists what
  Caseware has that this does not, with no order and no owner.
- `CLAUDE.md` says real trial balances go through a local model only. Zeina decided on 22 Nov
  that a hosted model may be used, the firm's files included. No ADR records it.
- ADR 0012 and UI rule 6 say the accountant confirms the worksheet and every column. Zeina's
  direction since 22 Nov is the opposite: the program does the work and is right; the
  accountant reads the result and signs.
- The work sits on three stacked branches (`feat/caseware-flow`, `evidence/final`,
  `feat/period-from-file`). `main` has none of it, and CI runs only on `main` and on pull
  requests.

## The rule every step follows: prove it, do it, show it

1. **Prove it.** The program decides by itself whatever it can prove: with arithmetic (debits
   equal credits, sub-accounts add up to their summary account, opening plus movement equals
   closing), or with a decision the firm already made (last period's approved line).
2. **Do it.** A proven choice is used without a question.
3. **Show it.** Each choice is stated in one line with a "Change" link. Nothing is silent
   (principle 9 stands).
4. **Ask only what cannot be proven**, in one sentence that says what did not add up.
5. The accountant's sign-off stays (principle 3). The model still never produces a number
   (principle 1).

Why this rule: a question the program could have answered costs the accountant time on every
file; a guess the program could not prove costs a wrong statement. Proof removes both.

## How a step is run

- One Claude Code session at a time in this folder. Two sessions overwrite each other's files.
- Zeina is present. A session asks her when a choice is hers and never decides a screen for
  her. A step that changes a screen shows her the screen before it is called done.
- Every prompt names its model. Builds: Fable 5.2. Documents and housekeeping: Opus 5.5.
- Commit and push each finished behaviour. No attribution line. A merge needs Zeina's yes.
- A step is done when its "Done when" lines are true and `uv run poe check` and
  `uv run poe check-browser` are green.

## Step 0. Housekeeping (with Step 1, same session)

- `CLAUDE.md`: sessions read `docs/plan.md`; UI rule 6 and the ingest layout line describe
  Step 1; the "local model only" lines follow the hosted-model ADR below.
- `docs/week-plan.md`: one line at the top saying it is historic.
- `docs/roadmap.md`: increment 8 marked done, a row for the period from the file, and the
  Caseware list pointing here for its order.
- A new ADR, "A hosted model may read the firm's files": what each agent sends (the mapping
  agent sends code, name, balance side and currency, never an amount), what the firm agreed
  to, and that the default stays off. **Needs Zeina:** confirm what the firm agreed to.
- Pull requests, in this order, each merged with Zeina's yes once CI is green:
  `feat/caseware-flow`, `evidence/final`, `feat/period-from-file`.

## Step 1. The import reads the file by itself (now)

**Problem, seen on a real file on 29 Nov.** Column titles are compared whole against a fixed
word list (`ingest/headers.py`, `HEADER_ALIASES`). The file's titles were "DB LL", "CR LL" and
"DB Bal LL", and its code column had no title. Result: only the name column was recognised,
two worksheets tied, the accountant was asked for the worksheet and three columns, and
Lebanese pounds were about to be labelled USD. Every new firm's export will have titles the
list has not seen.

**Fix.** Read the file by what it holds, and prove the reading. Plain code, no model.

1. **Columns by content.** The code column is the one of unique digit strings in which a
   shorter code is the start of the codes under it. The name column is the text column beside
   it. Amount columns are the columns of numbers. A title is not needed.
2. **Titles by their parts.** "DB", "Dr", "Deb", "CR", "Cr", "Bal", "Solde", their Arabic
   forms and a currency mark ("LL", "L.L.", "LBP", "USD", "$") are read inside a title, so
   "DB Bal LL" is debit, closing balance, Lebanese pounds.
3. **The debit and credit pair.** A pair is accepted when its totals are equal on the
   lowest-level accounts. With a movement pair and a closing pair, the closing pair is used
   (titled as a balance, or the pair in which no row has both sides filled). When both pairs
   give the same net on every row, that is recorded as a note.
4. **Summary accounts and totals.** The existing check stays: a summary account is skipped
   only when its sub-accounts add up to it. A totals row with no label is recognised by
   equalling the sum of the lowest-level accounts.
5. **The worksheet.** Every worksheet is read. The one that passes 1 to 4 is used. If two
   pass, the one with the most detailed codes is used and the other is named in a note.
6. **The currency.** A currency in the titles sets the currency. USD is never assumed when
   the titles name another one. "New engagement" stops asking for the currency: it comes from
   the file like the period, and the screen asks only when the file does not say (a known
   client's last currency is offered).
7. **The client code** is suggested from the client name and stays editable.
8. **The screen.** "Check the file before importing" becomes a statement of what was read:
   worksheet, period, currency, the columns, the number of accounts, "debits equal credits".
   Each line has "Change". The import button is ready. A question appears only for what was
   not proven.
9. **What still gets asked.** The sign of a single balance column (ADR 0012, decision 4): a
   file with the sign reversed balances equally well, so arithmetic cannot prove it.

**Done when**
- A made-up workbook with the real file's layout imports with no choice made, and the trial
  balance read equals its truth file.
- A file in which nothing balances asks, and says which row or total did not add up.
- Seen on 29 Nov with the real file: a column of amounts was used as the currency ("currency an amount differs from the file's currency option USD") and the unlabelled totals row
  (row 7) was refused as "account name is missing". A column of numbers is never the
  currency, and a row with no name whose amounts equal the sum of the accounts is the totals
  row. A test for each.
- Error messages on screen follow the UI rules: no "option", no field names, one sentence
  per problem, grouped, not one line per row.
- A property test: the same accounts under shuffled columns and abbreviated titles read to
  the same trial balance.
- A new ADR supersedes decisions 1 and 2 of ADR 0012; failure-matrix rows for each refusal.
- Zeina imports the real file herself and is asked nothing.

## Step 2. The screens follow Caseware

**Needs Zeina first:** screenshots of Caseware's sign-in, client list, new engagement and
engagement screens. Then: a mockup of each screen, her corrections, and only then the build.
**Done when** Zeina approves the built screens against the screenshots.

## Step 3. The review shows only what the program could not settle

Measured on 29 Nov (`docs/eval-results.md`): rules with no model map 13 of 109 accounts; the
local 7B model maps 98 of 109. The Lebanese chart's code prefixes decide the statement line
for most accounts, and that table is a document today (`docs/prefix-table-for-the-firm.md`),
not code.

- The prefix table becomes data under `taxonomies/charts/`.
- A line is accepted when two independent sources agree (prefix rule, last period's approved
  line, the model) and no rule is against it. Everything else is listed with its reason.
- The hosted model row is measured (**Needs Zeina:** the API key and a spending cap).
- **Zeina decides** whether a large balance still always goes to her (it does today).

**Done when** the evaluation table shows the review load with acceptance on, with zero
undetected errors, on a set that includes a returning client.

## Steps 4 to 8, in this order

| Step | What | Why here |
|---|---|---|
| 4 | The trial balance and the results are also saved in the firm's own client folder | Asked on 29 Nov; small; the firm owns its files |
| 5 | Adjusting journal entries | Statements cannot be final without them; today an adjustment means a new export |
| 6 | Sign-in with preparer and reviewer roles | Adjustments and documents need to record who prepared and who reviewed |
| 7 | Working-paper documents (lead sheets, memos, attached evidence) | They are built from the adjusted balances and signed by role |
| 8 | Review, risk and disclosure agents | They read the adjustments and the working papers, so those come first |

Each step gets its "Done when" lines when it becomes the next step.

## Course evidence (in parallel, Opus 5.5)

From `docs/increments/evidence-log.md`: the evidence run stopped after Phase 1 because the
pasted prompt was cut off. Still to do: Phase 2 (the documents say what is true: README,
report, evidence index, poster), Phase 3 (repository hygiene), Phase 4 (evaluation and
browser tests in CI), and the hosted row.
