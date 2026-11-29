# Accountant demonstration, 18 November 2026

Follow-up: the stopped Ollama service has since been diagnosed and local AI launch repaired.
See [the live AI demonstration record](local-ai-demo.md) for current evidence and instructions.
The assessment below records the earlier manual-workflow investigation.

Verdict: usable for a synthetic accountant demonstration using manual mapping. Not approved
for issuing real client financial statements. The framework file explicitly remains DRAFT
and says NOT FOR REAL USE pending accountant review. No release gate or sign-off requirement
was relaxed. The configured local model failed its two-synthetic-account smoke check with
`schema accepted no (connection)` during this investigation.

## Launch and demonstrate

Double-click `scripts\Start Auditor AI Manual.cmd`. It uses the installed project environment,
opens the browser, and does not require Ollama, uv on PATH, or a cloud service. Keep the window
open. Equivalent PowerShell from the repository:

```powershell
.venv\Scripts\python.exe -m auditor_ai.cli serve
```

Do not add `--agent` for the manual demonstration. For an isolated synthetic rehearsal,
set `$env:AUDITOR_AI_PRIVATE_DATA_DIR="$PWD\out\accountant-demo-state"` before that command.
Use the same folder on restart to recover the review. Do not run two copies concurrently.

The program opens on **Home** (ADR 0013). The steps, in order:

1. **New engagement**: choose **New client**, enter Sample Trading SAL, the code
   `accountant-demo`, the currency USD and your name under **Prepared by**. Press **Create
   engagement**. These details are entered once. No date is asked (ADR 0015).
2. The engagement opens in **Data**; the top bar says **Period not set yet**. Choose
   `data\synthetic\tb_small_usd.csv` (19 fabricated accounts) and press **Check the file**.
   On the next screen check the worksheet, the period and the columns: **Period** already
   holds 01/01/2025 and 31/12/2025, **Found in the file's heading**, with each date in words
   beside it. Then press **Import trial balance**. For a file that does not say its period,
   type the year (`2025`) in **To**; the fields take a typed date such as `31122025` and
   never open a calendar.
3. Choose **No suggestion yet**. For each account choose **Change line**, select a line,
   write the accounting reason, and save. Saving a correction records an approved accountant
   decision.

| Codes | Statement line to choose |
|---|---|
| 101 | Share capital |
| 120 | Retained earnings brought forward |
| 164 | Non-current borrowings |
| 213, 2813 | Property, plant and equipment |
| 370 | Inventories |
| 401 | Trade and other payables |
| 411 | Trade and other receivables |
| 444 | Current tax liabilities |
| 512, 531 | Cash and cash equivalents |
| 601 | Cost of sales |
| 622, 641 | Administrative expenses |
| 625 | Distribution costs |
| 661 | Finance costs |
| 695 | Income tax expense |
| 701 | Revenue |
| 758 | Other income |

The exact reference identifiers are in `data/synthetic/tb_small_usd.truth.yaml`. The picker
uses the framework's labels. To demonstrate a correction, change 622 from administrative
expense to Other expenses with a reason; this changes presentation, not profit.

Close the program midway. Relaunch with the same private-data folder: Home shows the **Open
engagement**; choose **Continue**. Finish the mappings, open **Financial statements**, expand
lines to inspect contributing accounts, read every required check, enter the same name as
under Prepared by, confirm, and sign off. Download Excel. **Go to Home** then lists the client
with its signed period, and **Start next period** opens the next engagement for it: it asks
for no date, and the next file is checked against the period expected. Importing the 2025
file again there names both periods and imports nothing until one is chosen; the period
already signed is refused.

A wrong file can be replaced before the sign-off: **Replace the trial balance** in Data asks
once and says that every decision made on the current file is lost.

Independent sample reconciliation: debits = credits = 228,500. Assets are
60,000 - 12,000 + 15,000 + 18,000 + 14,000 + 40,000 = 135,000. Liabilities are
20,000 + 9,000 + 2,000 = 31,000. Income 125,500 less expenses 81,500 gives profit 44,000.
Equity is 50,000 + 10,000 + 44,000 = 104,000; liabilities plus equity = 135,000.
Excel contains numeric amounts, mapping decisions, ingest notes, and sign-off metadata.

## Evidence and changes

- Baseline: `1604 passed, 22 deselected` non-browser; `22 passed` browser.
- Found and reproduced an Excel presentation defect: profit and equity including profit
  were absent from the exported balance sheet even though present in the browser.
  Regression: `1 failed, 15 passed`; after correction: `16 passed`.
- Export now includes the builder's existing Decimal profit and equity including profit.
  No financial calculation, mapping validator, release gate, or sign-off logic changed.
- Strengthened browser coverage checks a changed mapping after restart, then opens the
  actual signed download and checks its mappings and independently known amounts.
- Added a browser path without a model: invalid amount with row error, corrected upload,
  all 19 manual mappings, eight decisions followed by restart/recovery, sign-off and export.
- Final complete browser suite: `23 passed in 65.22s`.
- Final `.venv\Scripts\poe.exe check` (same tasks as `uv run poe check`): lint and
  format checks passed; strict mypy found no issues in 65 source files;
  `1605 passed, 23 deselected in 118.25s`; coverage 100.00%.
- Added manual launcher because the existing desktop launcher always requests the unavailable
  local model. Existing AI launcher is retained. Formatting-only fixes in the pre-existing
  untracked `tests/unit/test_eval_errors.py` let repository lint proceed.
- All pre-existing increment-8 edits retained. No private data or .env contents inspected.
  Tests used temporary synthetic storage; no client data sent to an external service.
- Browser evidence uses installed Chromium through Playwright. AI-assisted tests substitute
  model responses; the manual test does not call a model. Windows double-click itself is
  not automated; the same CLI entry and browser workflow are exercised.

## Documentation discrepancies and remaining limits

README's command-line example still requires a file and says one process serves one TB;
since 22 November the program opens on Home, an engagement is created once, and the trial
balance is imported inside it (ADR 0013), with recovery of an open engagement and the next
engagement after sign-off. Its status claim of completed roadmap steps does not establish production
readiness. The newer increment logs and deployment guide describe more of the actual UI.
The increment-8 log is a plan: prefix mapping, firm memory and similarity lookup are not
integrated in the current `_propose` pipeline, which uses saved mappings, supplied mappings,
then optional AI. Do not present those planned features as working.

Remaining priorities: firm review of the DRAFT framework and real-file layout acceptance;
restore local-model connectivity for AI-assisted demonstrations; validate the firm's actual
single-currency exports privately at the firm. Mixed currencies, FX conversion and inflation
restatement are outside this workflow. PDF export is not implemented. Only one engagement
can be open at a time. Signed periods are listed on Home and open read-only; they show
account codes per line, not account names, so download the signed workbook as well.

## Why the project took time

The visible Git history starts 8 October 2026; it does not substantiate three months of
repository development. It does show a progression from contracts and tooling to ingest,
statements, CLI (20 October), sign-off (23 October), web review, then browser upload
(13 November) and recovery/results/repeated reviews (14 November). Those last integrations
are essential accountant workflow, although earlier milestone status already said done.

There is substantial rigor work: property/mutation tests, privacy defenses, evaluation,
observability, multiple independent audits and fixes. `docs/project-brief.md` explicitly
prioritizes course evaluation and engineering rigor. `docs/week-plan.md` repeatedly schedules
plan/approval/build/audit/PR stages, and its real Company A end-to-end step C4 remains Planned.
These are evidenced process costs, not proof of how much wall time approvals consumed.
Recent fixes include a preselected mapping picker, CPU model defaults, hidden error messages,
disk-write recovery and unavailable-model recovery. The unfinished branch next expands into
prefix rules, cross-client memory and embeddings while real-firm acceptance is still open.
Recommendation: complete a private firm acceptance run before resuming those enhancements.
