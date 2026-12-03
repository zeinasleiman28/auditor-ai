# Review findings register

One row per finding from the diagnosis of the import (30 Nov 2026), its critical review, the
import-wizard design, the investigation of the firm's real export and the review of the
project's documents (1 Dec 2026). This file is the only place a finding's status is recorded.
What was changed and run, by date, is in `IMPLEMENTATION_LOG.md`, beside this file.

**Rules.** A finding is `IMPLEMENTED` only with a named test that passes and the commit that
made it pass. It is `VERIFIED` only when a reviewer other than the implementer has re-run
that test on that commit. `ACCEPTED_RISK` and `REJECTED` are Zeina's decisions, with the
date. A finding is never closed by a new proposal.

Statuses: `OPEN`, `IN_PROGRESS`, `IMPLEMENTED`, `VERIFIED`, `ACCEPTED_RISK`, `REJECTED`.

**Evidence so far.** "Reproduced" means a made-up file run through the code at commit
`3619bca` on 30 Nov 2026 showed the behaviour. "Code read" means the behaviour follows from
the code and was not run. No finding has an implementation commit yet.

## P0: a wrong figure or a wrong account can be imported without a question

| ID | Finding | Root cause and files | Proposed fix | Regression test | Evidence | Commit | Status |
|---|---|---|---|---|---|---|---|
| F-01 | Summary accounts written with padding zeros (1000 over 1100, 1200) are counted beside their accounts: total debits 600 against a true 300, stated as checked. | A summary account is recognised only when its code is the start of another code. `ingest/loader.py` (`_parents`), `ingest/content.py` (`_Sums`). | ADR 0019, decision 1 (revised 1 Dec): equal balances raise a question and never answer it; a candidate is set aside only on other evidence (the chart reference, a confirmed mark in the file, the file's totals row, the accountant's recorded answer); without it the import waits or is refused. | `tests/unit/test_review_findings_p0.py::test_padded_summary_accounts_are_never_imported_without_an_answer`, `::test_padded_summary_accounts_are_asked_on_the_import_screen` (passes) | Reproduced | none: in the working tree, not committed | IN_PROGRESS |
| F-02 | A file titled Debit, Credit, Balance whose Debit and Credit are the movement has the movement imported as the closing balance (4 of 7 accounts wrong). | With a debit and a credit title on the row, the balance column is dropped unread. `ingest/headers.py` (`guess_header`, `find_header`), `ingest/content.py` (`_by_titles`). | ADR 0019, decisions 2 and 3. | `tests/unit/test_review_findings_p0.py::test_movement_columns_are_never_imported_as_the_closing_balance`, `::test_balancing_alone_never_marks_a_reading_checked` (expected failures today) | Reproduced on both paths | none: in the working tree, not committed | IN_PROGRESS |
| F-03 | A reading is called "proven" when debits equal credits. That proves the balance, not the columns or the rows. | `ingest/content.py` (`prove`), `web/static/app.js` (`proofHtml`). | ADR 0019, decisions 5 and 6: checks apart from finding columns (`ingest/validate.py`); the screen lists what was checked. | `tests/unit/test_review_findings_p0.py::test_balancing_alone_never_marks_a_reading_checked` (passes); a wording test to add with the screen change | Code read | none: in the working tree, not committed | IN_PROGRESS |
| F-04 | The import screen shows no control totals, and the approval is not tied to what was shown. Columns chosen by hand were imported with no totals at all (1 Dec). | `web/static/app.js` (`confirmHtml`), `web/state.py` (`ImportForm`). | Review step: account count, total debits, total credits, exclusions; the import is refused when what it computes differs from what was approved. Columns chosen by hand are read by the server first (`POST /api/upload/columns`, `web/state.py` `check_columns`), with the import's own rules: a balance column that differs refuses, a currency column must hold the import's currency. | `tests/unit/test_review_findings_p0.py::test_the_import_screen_is_given_the_control_totals`, `::test_the_import_is_refused_when_the_totals_differ_from_those_approved`, `::test_columns_chosen_by_hand_are_given_their_control_totals`, `::test_columns_chosen_by_hand_list_the_rows_that_may_be_summary_accounts`, `::test_the_check_of_chosen_columns_never_hides_a_balance_column_that_differs`, `::test_the_check_of_chosen_columns_reads_the_currency_as_the_import_does`, `tests/browser/test_import_reads_the_file.py::test_columns_chosen_by_hand_are_read_before_the_import_and_tied_to_it` (pass) | Reproduced; three independent read-only reviews by Fable (`claude-fable-5-1`) on 1 Dec: FAIL (two blocking findings), PASS WITH FIXES (two should-fix, four minor), PASS after all were fixed. Each review ran the unit tests and a node harness for the page's race | none: in the working tree, not committed | IN_PROGRESS |
| F-05 | The command line and `serve FILE` read by titles only, so a fix made only in the import screen's reader leaves them wrong. | `ingest/loader.py` (`_header` calls `find_header`). | ADR 0019, decision 5: the checks are called by the loader. | `tests/unit/test_review_findings_p0.py::test_movement_columns_are_never_imported_as_the_closing_balance` (runs through `load_sheet`; passes) | Reproduced (with F-02) | none: in the working tree, not committed | IN_PROGRESS |
| F-06 | A column of row numbers is read as the account codes; the real codes become the names. | The first column of unique whole numbers with text beside it wins. `ingest/content.py` (`_code_and_name`). | ADR 0019, decision 4: two candidates are asked. | `tests/unit/test_review_findings_p0.py::test_a_row_number_column_is_not_the_account_code` (expected failure today) | Reproduced | none | OPEN |
| F-07 | A "Type" column between the code and the name is read as the account name. | The nearest text column is taken. `ingest/content.py` (`_name_beside`). | ADR 0019, decision 4. | `tests/unit/test_review_findings_p0.py::test_two_text_columns_are_asked_not_chosen_between` (expected failure today) | Reproduced | none | OPEN |
| F-36 | A code that is the start of other codes (5 over 512) is set aside as a summary account because of its code, whether or not the firm posts to it; one that does not equal its accounts is set aside too. | ADR 0018, decision 3. `ingest/loader.py` (`_skip_parent_accounts`), and the same rule in `reconcile/check.py`. | ADR 0019, decision 1 (Zeina, 1 Dec): a relationship between codes makes a candidate, never a proof; set aside only on other evidence, else asked or refused. | `tests/unit/test_review_findings_p0.py::test_a_code_that_starts_other_codes_is_a_candidate_not_set_aside` (passes) | Code read; the test shows today's behaviour | none: in the working tree, not committed | IN_PROGRESS |

## P1: files that cannot be read, or choices made without saying

| ID | Finding | Root cause and files | Proposed fix | Regression test | Evidence | Commit | Status |
|---|---|---|---|---|---|---|---|
| F-08 | A CSV whose titles are not in the word list is refused before the reader by content runs. | `ingest/preview.py` (`raw_sheets` calls `_read_csv_with_header`). | The delimiter is chosen by which one gives a table the content reader can read. | to write (C3) | Reproduced | none | OPEN |
| F-09 | Account codes that are not whole numbers (`10.10`, `1010-00`, `A1010`): nothing is read and nothing is asked. | `ingest/content.py` (`_code`). | The syntax of a code comes from the chart file (F-24). | to write (C3) | Reproduced | none | OPEN |
| F-10 | `500-`, `500.00-`, `500 CR`, `500 Dr`, `USD 500` are refused as amounts. | `ingest/amounts.py` (`_parse_text`). | A trailing minus and a Dr or Cr suffix are read, each with a note. | to write (C3) | Reproduced | none | OPEN |
| F-11 | The number format is an option under "More options"; French text amounts fail on every row under the default. | `web/state.py` (`PreviewForm.number_format`). | Detected when exactly one format reads every amount; shown in the Configure step. | to write (C3) | Reproduced | none | OPEN |
| F-12 | An amount column with a D/C marker column is read as one signed balance. | `ingest/content.py` (`_by_content`). | A column role of its own. | to write (C3) | Reproduced | none | OPEN |
| F-13 | Pairs in two currencies side by side are asked as "which holds the closing balance". | `ingest/content.py` (`_closing`). | Ask which is the reporting currency. | to write (C3) | Reproduced | none | OPEN |
| F-14 | Two name columns (two languages): the first is taken with no note. | `ingest/content.py` (`_name_beside`). | Same as F-07. | to write (C2) | Reproduced | none | OPEN |
| F-15 | A file that does not balance: the message gives neither the size nor the direction of the difference. | `ingest/loader.py` (`_check_balanced`). | A finding of its own in the Validate step, on the accountant's screen only. | to write (W1) | Reproduced | none | OPEN |
| F-16 | A layout remembered for a client is used again whenever it balances again. | `web/reading.py` (`_read_one`). | Checked again with every check of ADR 0019. | to write (W1) | Code read | none | OPEN |
| F-17 | Opening, movement and closing pairs with abbreviated titles: the closing pair is asked although opening plus movement equals closing would settle it. | `ingest/content.py` (`_closing`) does not use `ingest/layout.py` (`_first_break`). | Use the roll-forward check. | to write (C2) | Reproduced (asked: safe) | none | OPEN |
| F-18 | A side word the list has not seen ("Debtor") is asked every time; the answer is not kept. | `ingest/content.py` (`DEBIT_WORDS`, `CREDIT_WORDS`). | A vocabulary file on the firm's computer. | to write (K1) | Reproduced (asked: safe) | none | OPEN |
| F-19 | Columns titled by a year, or holding last year's figures, have no role. | `ingest/content.py` (`title_parts`). | A role in the Map step, used for checks only. | to write (W2) | Reproduced (asked: safe) | none | OPEN |
| F-20 | The evidence for each column is not shown, and a correction by the accountant is recorded only as "columns chosen by the reviewer". | `web/static/app.js` (`columnsWords`), `ingest/loader.py` (`_chosen_header`). | The Map step shows the evidence per column; the note names who chose what. | to write (W2) | Code read | none | OPEN |

## P2 and decisions for Zeina

| ID | Finding | Proposed handling | Evidence | Commit | Status |
|---|---|---|---|---|---|
| F-21 | Opening, movement and last year's figures have nowhere to be stored (`domain/trial_balance.py`: one debit and one credit per account). | Zeina's decision. Recommended: accept for now; storing them is a change of the data model. | Code read | none | OPEN |
| F-22 | Opening plus movement equals closing is compared exactly; amounts computed at an exchange rate may differ in the last decimals. | Measure on the real export first (L1). | Not measured | none | OPEN |
| F-23 | The made-up copy of the firm's export (`tests/workbooks.py`, `FIRM_TITLES`) does not match the real one as described: no "Accounts Tree" title, no `Cur`, no `Bal LL`, whole-number codes, no `*`. | Rebuild it after L1. | Code read against Zeina's description of 30 Nov | none | OPEN |
| F-24 | `taxonomies/charts/lebanese.yaml` is `0.1.0-draft`, says itself it is not reviewed and not checked against an official text, and holds first-digit classes only: no source per class, no hierarchy below the first digit, no code format, no account descriptions. | K1: the same file is extended (no second file). Each class and each rule is checked against Decree 4665/1981 and Decision 111/1982 with their amendments, and carries its source and a verification status. Nothing is added from memory. | Code read | none | OPEN |
| F-32 | The class rules of that unverified file are already enforced: its own header says a mapping outside a class's allowed set is a hard violation at triage. | **Decided by Zeina, 1 Dec:** a rule that is not `VERIFIED_OFFICIAL` is never enforced as official. A mapping that departs from an unverified class rule is shown for the accountant's own decision with the reason in words; it is never a hard violation and never decides a classification by itself. When such a rule touches a material balance, the accountant's review is required. Done in K1.2a, after the demo of 2 Dec; not implemented yet. | Read in the file's header, not run | none | OPEN |
| F-33 | The chart layer holds no accounting terms in Arabic, English and French for the classes and accounts. | K1.3: terms taken from the official texts only, each with its source and language; a term the texts do not give is left empty. | Code read | none | OPEN |
| F-34 | Official rules and one company's own account codes are not kept apart: there is one chart file and no place for a client's extensions. | K1.4: the official reference stays in `taxonomies/charts/lebanese.yaml`; a client's own codes go in a separate file in the private folder, never committed, never merged into the reference, each entry marked as confirmed by the firm's accountant or only observed in a file. | Code read | none | OPEN |
| F-35 | Company M's chart has not been investigated: its code levels, which rows are summary rows and which are posted to, and how its codes extend the official chart. | K1.5: the shape-only output, then a written list of questions for the firm's accountant; each answer recorded with who gave it and when. Nothing is concluded from the figures alone. | Not started; the file not opened | none | OPEN |
| F-25 | The fixtures are small and written by the author of the code. | Layouts written by an accountant and kept apart; generated layouts. | — | none | OPEN |
| F-26 | `auditor-ai reconcile` knew only the prefix rule for summary accounts and left a row out on its own evidence, so it failed a correct import of a padded file (`all`: 3 rows "left out, no reason") and counted 0 summary rows read as accounts with `none`. | Done 1 Dec (Fable's milestone 1): `reconcile/check.py` has its own copy of the candidate rule, `Claim.summary_answer` carries the reviewer's answer, and a row is left out only by that answer (ADR 0019, consequences). Tests: `tests/unit/test_reconcile.py::test_padded_summary_accounts_follow_the_answer`, `::test_a_summary_account_is_left_out_by_the_answer_alone`, `::test_the_command_follows_the_answer_on_the_padded_and_the_prefix_files`, `::test_the_check_finds_the_same_candidates_as_the_import`, `::test_the_synthetic_fixtures_reconcile` (every fixture that imports, with its truth file's options and answer), `::test_a_totals_row_that_disagrees_with_the_answer_is_said`, `::test_a_subtotal_row_is_left_out_as_one`, `::test_a_heading_set_aside_is_said_to_have_no_balance` (pass). After Fable's review (PASS WITH FIXES, 2 Dec): a file with candidates and no answer is `asked_summary_rows`, apart from `figures_not_proven`; a totals row that equals the lowest-level accounts while the answer made candidates accounts is `totals_row_disagrees_with_the_answer`; a subtotal row has its own reason. The command line already prints the account count and the totals per currency after every import (`cli.py`, `_report_ingest`); nothing approves them there. | Reproduced on 1 Dec (`padded all` → FAIL, exit 1; `padded none` → 0 read as accounts); independent read-only reviews by Fable, 2 Dec: PASS WITH FIXES (`claude-fable-5-1`; the two copies of the rule agree on 20,000 random code sets), then FAIL on one hole in a fix (`claude-fable-5-2`: a labelled totals row taken as a subtotal row), fixed with a test, then PASS for F-26 as a whole (`claude-fable-5-2`, with a probe of five cases on the padded sheet) | none: in the working tree, not committed | IN_PROGRESS |
| F-27 | The playbook's ledger shows stages 00 and 01 with no accepted PASS; this work belongs to stage 02. | Zeina's ruling. | `ENGINEERING_PLAYBOOK.md`, section 3 | none | OPEN |
| F-28 | The test run takes about 410 s; `CLAUDE.md` sets about 5 s for the local suite. | `pytest --durations=20`, then decide. | One run, 30 Nov | none | OPEN |
| F-29 | The import wizard (Upload, Configure, Map, Validate, Review, Import) is not built. | Steps W1 to W3. | — | none | OPEN |
| F-31 | What the `*` beside some accounts of the firm's export means is not known. | Unverified until the firm's accountant says. Nothing reads it or relies on it. The answer, who gave it and when go in `taxonomies/charts/lebanese.yaml`. | Zeina's description of 30 Nov; the file not opened | none | OPEN |
| F-30 | If a model is ever proposed for the import: rows above the titles can hold the client's name, and "local" includes private-network addresses (`netguard.py`). | Stays open until a model is proposed; none is. | Code read | none | OPEN |
| F-37 | Four lists say what to work on next and nothing says which one rules: the playbook's ledger (stages 00 to 09), `docs/plan.md` (Steps 0 to 8), this register's steps (R0 to B1) and the overnight directive (P0 to P5). `CLAUDE.md` names three of them in three places, and its "Layout" still says to work on the next step of `docs/roadmap.md`, which `docs/plan.md` calls history. | Zeina's ruling, with F-27. Recommended: the ledger records the gates only; `docs/plan.md` orders the product's steps; this register orders the import work; the directive orders its own night and nothing after. One line in `CLAUDE.md` then says so. | Documents read, 1 Dec | none | OPEN |
| F-38 | Commit and push. `CLAUDE.md` ("Git workflow"; "Rules before you write code", 3) and `docs/plan.md` say to commit and push each finished behaviour without asking. The overnight directive (section 3) says no commit, merge or push without Zeina's approval. | Zeina's ruling. Until then the stricter rule is followed: nothing is committed or pushed without her yes. | Documents read, 1 Dec | none | OPEN |
| F-39 | The API budget. The playbook sets a `$5` total approved cap for hosted experiments. The overnight directive sets a `$50` ceiling with `$5` for the first experiment. `CLAUDE.md` says no paid call during a build. | Zeina's ruling, then her edit of the playbook (only she changes it). Until then nothing is spent. | Documents read, 1 Dec | none | OPEN |
| F-40 | Wait or go. `CLAUDE.md` ("Rules before you write code", 2) says to hand over the goal, the questions, the assumptions and the plan, then wait. The overnight directive (section 0) says not to wait for routine reversible coding decisions. | Zeina says whether the directive sets rule 2 aside for its night only. Recommended: yes, for that night, and never for the list the directive itself stops at (deleting, sending data out, paid calls, migrations, push, merge, a change of architecture). | Documents read, 1 Dec | none | OPEN |
| F-41 | Who builds. The playbook's table gives planning to Fable or Opus and building to Sonnet or Codex. `docs/plan.md` says builds are Fable 5.2 and documents are Opus 5.5. The directive has one session build after a short Fable review. | Zeina's ruling. Recommended: keep the playbook's table as the one place and take the line out of `docs/plan.md`. | Documents read, 1 Dec | none | OPEN |
| F-42 | A hosted model and the firm's files. `docs/plan.md` records Zeina's decision of 22 Nov that a hosted model may read them; ADR 0017 is still Proposed; `CLAUDE.md` (principle 8, "Working rules"), the playbook and the directive say no client data goes to a hosted model. | No conflict in effect while ADR 0017 is Proposed: the stricter rule holds and no client data leaves the computer. Stays open until Zeina accepts or rejects ADR 0017. | Documents read, 1 Dec | none | OPEN |
| F-43 | `docs/architecture.md` is dated 9 Nov: it has no assistant, reconcile, engagement, period, engagement-file or `ingest/validate.py`; it lists eight principles where `CLAUDE.md` has nine; it says "Nothing is auto-final" where `CLAUDE.md`, principle 3, counts `AUTO_PASSED` as final. The module map is kept twice (`CLAUDE.md` "Layout", about 100 lines read by every session, and `docs/architecture.md`). | One module map, in `docs/architecture.md`, brought up to date; `CLAUDE.md` keeps a short one and points to it. No `docs/architecture/` folder: one file does not need one, and a move breaks the links in `README.md` and `docs/project-brief.md`. Needs Zeina's yes: it changes what every session reads. | Documents read, 1 Dec | none | OPEN |
| F-44 | Graphify. `AGENTS.md` tells agents to ask the graph before any search when `graphify-out/graph.json` exists. The tool is installed, but this folder has no graph (the folder is ignored by git, so each working folder needs its own), nothing rebuilds it, and `CLAUDE.md` does not carry the rule, so a Claude Code session never sees it. | Zeina decides whether the graph is used. If yes: `graphify update .` once in each working folder (no model, no cost) and one line in `CLAUDE.md`. If no: the rule stays as it is, and does nothing. | Checked 1 Dec: `graphify 0.9.115` on the path; no `graphify-out/`; no hook | none | OPEN |
| F-46 | A remembered one-balance-column layout asks the sign again at the next import: `ReadingOut.balance_sign` (`web/reading.py`) is never set by `reading_out`, so the page's `sheetChoice` has no sign to keep. | Set it from the remembered layout in `reading_out`; a test that a remembered signed layout is stated as one line with no question. Found by Fable's verification of F-04, 1 Dec; not caused by it. | Code read by the reviewer; not run | none | OPEN |
| F-49 | Two places where `reconcile/check.py` and the import read a subtotal row differently, each a decision (Fable, 2 Dec). (a) A row labelled like a subtotal is left out on its label alone, by the import and by the check: its amounts are checked against nothing, so a blank-code row "Total divers" with equal debit and credit is dropped by both. (b) A row whose code cell reads "Total classe 5" and that has a name is skipped by the import and is an account to the check, which fails loudly. A third difference is closed: the check now reads the label as the import does (compatibility forms folded, marks that do not print removed); `tests/unit/test_reconcile.py::test_a_subtotal_row_is_left_out_as_one`. | Zeina's decisions: (a) whether a labelled row must also add up, in the import and in the check; (b) whether the import should skip such a row only when its name is blank. Fable advises against making the check copy the import in (b): the check is the only alarm. | Reproduced by the reviewer on made-up sheets | none | OPEN |
| F-47 | `docs/demo.md` is stale: it says the New engagement dialog asks the currency; the dialog asks a year end and no currency, and the currency is read from the file (ADR 0016). | Rewrite the demo script against the screen before the rehearsal; each sentence checked against `index.html` and the import screen. Named in Fable's assessment of 1 Dec, section 2. | Documents read by the reviewer | none | OPEN |
| F-48 | `ingest/loader.py` (`_compare_balance`) skips a balance cell that is not an amount, and the note still says the column agrees "on every account row". Listed as not done in the log of C1; no finding until now. | Count the skipped cells and say so in the note ("on 40 of 42 account rows; 2 cells could not be read"); a test with one unreadable balance cell. Named in Fable's assessment of 1 Dec, section 2. | Code read by the reviewer | none | OPEN |
| F-45 | Where the firm's data is kept, and Supabase. The decision (the firm's own files stay; Supabase is not approved to replace them; it may be assessed later for sign-in, roles or data that is not sensitive) is written only in the overnight directive, section 2. No ADR records it. | A short ADR, Proposed, for Zeina to accept. | Documents read, 1 Dec; a search of every Markdown file | none | OPEN |

## Steps and what each closes

| Step | Work | Findings | State |
|---|---|---|---|
| R0 | Branch `ingesting-agent` in its own folder from `3619bca`; this register | — | Done 30 Nov, not committed |
| R1 | Failing tests for the P0 findings; a test that checks this register | F-01 to F-07 | Written 30 Nov and 1 Dec, not committed; P1 tests still to write |
| L1 | Shape-only look at the real export | F-22, F-23; feeds F-01, F-09, F-24 | Script approved in principle; waits for the workbook's path and Zeina's go |
| C1 | Loader and `ingest/validate.py`; the summary-rows question and the control totals on the existing import screen, also for columns chosen by hand | F-01, F-02, F-03, F-04, F-05, F-36 | Implemented 1 Dec in the working tree, checks green, not committed. The columns check was reviewed read-only by Fable (FAIL, PASS WITH FIXES, PASS); the rest is not independently verified. F-26 done 1 Dec in the working tree, review pending |
| C2 | Candidates and questions | F-06, F-07, F-14, F-17 | Not started (outside the scope approved for the demo) |
| C3 | Reading breadth | F-08 to F-13 | Not started |
| W1 | Validate call, control totals, approval tied to them | F-04, F-15, F-16 | Not started |
| W2 | Wizard steps 1 to 3 | F-19, F-20, part of F-29 | Not started |
| W3 | Wizard steps 4 and 5, browser test | F-29 | Not started |
| K1 | Chart knowledge: the Lebanese reference verified against its texts, terms in three languages, a client's own codes kept apart, Company M's chart with the accountant; and the firm's vocabulary of side words | F-18, F-24, F-31 to F-35 | Not started; plan below |
| B1 | Measurement on layouts kept apart and on generated ones | F-25 | Not started |

## Step K1 in detail: the Lebanese chart reference

The existing `taxonomies/charts/lebanese.yaml` is extended. No second chart file is made, and
no classification is written before its source has been read.

| Part | Work | Done when |
|---|---|---|
| K1.1 | Obtain the texts of the references listed below. Record for each: its number and date, where the copy came from, its language, who read it, and what it amends or is amended by. | The copies are in hand and listed. Until then each is "named by Zeina, not yet read". The list is not said to be complete until someone qualified confirms it. |
| K1.2a | F-32: a departure from a class rule that is not `VERIFIED_OFFICIAL` becomes a reason for the accountant's own decision, not a hard violation (`mapping/rules.py`, `mapping/triage.py`). | A test shows an unverified rule never blocks and never passes an account by itself, and that a material balance under such a rule always goes to the accountant. |
| K1.2 | Check each class, the levels of a code and what a parent is against those texts. Every statement gets a source (text, article or page) and one status. | Each of the classes now in the file is either confirmed with its reference or marked as not found in the texts. |
| K1.3 | Add the terms in Arabic, English and French as the texts give them. | Each term names its source; a missing term is left empty, not translated by the program's author. |
| K1.4 | A place for one client's own codes, apart from the reference, in the private folder. | A test shows nothing under the committed chart folder holds a client's code, and the reference loads without any client file. |
| K1.5 | Company M's chart: the shape-only output, then questions to the firm's accountant (the `*`, the levels, which rows are posted to, the ledger program). | Each answer is recorded with who gave it and the date. |
| K1.6 | Tests. | A classification marked official without a source is refused by the loader; the existing chart tests pass unchanged. |

**Statuses of a classification** (one per entry, in the file):
`VERIFIED_OFFICIAL` (read in the text, with the reference and who checked),
`UNVERIFIED` (believed, the text not yet checked: where every entry starts),
`CONFIRMED_BY_FIRM` (said by the firm's accountant, with name and date),
`OBSERVED` (seen in a file, nothing more), `NOT_FOUND` (looked for in the texts, not there).
Only the first may be called official anywhere in the program or on a screen.

**What K1 changes in the code.** The chart loader refuses unknown fields
(`mapping/rules.py`), so the new fields need its models extended; the file's version is
raised. Until those fields exist, the file says in its header that every class in it is
`UNVERIFIED`.

**K1 is kept apart from the work for the demo of 2 Dec.** Nothing in K1 is needed for C1,
the import of Company M's file or the control totals.

### References to obtain (K1.1)

| Reference | What it is said to be | Read? | Where a copy was found |
|---|---|---|---|
| Decree 4665/1981 | Named by Zeina as the text of the Lebanese general chart of accounts | No | Not in a primary source. One secondary page (a 2024 notice) cites "4665 dated December 26, 1981" as establishing a general accounting design; that page was not opened and proves nothing by itself. |
| Decision 111/1982 | Named by Zeina | No | Not found |
| Decision 4779/1993 | Named by Zeina | No | Not found |
| Decree 12408/1998 | Named by Zeina | No | Not found |
| Decree 667/1999 | Named by Zeina | No | Not found |
| Decision 788/2012 | Named by Zeina | No | Not found |

Four web searches on 1 Dec 2026 (English, French and Arabic wording) found none of the six
in an official source. The same secondary page describes a 2024 decision on converting
currencies in financial statements that changes earlier accounting-design texts: a possible
further amendment, not on the list above, not verified. Which text amends which, and
whether the list is complete, is unknown. Next: the firm's accountant, then the Official
Gazette.

### Outstanding questions for the firm's accountant

1. May we have the firm's official chart of accounts, as the firm applies it, with the
   company's own additions marked?
2. What does the `*` beside some accounts of the export mean, and which ledger program
   writes it?
3. Which rows of the export are summary rows and which are accounts that are posted to? Is
   an account that has sub-accounts ever posted to?
4. How many levels does a code have, and how many digits each?
5. Which legal texts does the firm follow for the chart (the six above, others), and may we
   have copies?
6. In the export, are `DB LL` and `CR LL` the period's movement or the totals since the
   start of the year, and is `Bal LL` debit minus credit?

Each answer is recorded with who gave it and the date, in `taxonomies/charts/lebanese.yaml`
for what is general and in the client's own file for what is the company's.

## Log

The dated log (what was changed, what was run, what it printed) is in
`IMPLEMENTATION_LOG.md`, beside this file. It was moved there on 1 Dec 2026, unchanged.
