# Technical assessment by Fable, 1 Dec 2026

**Who:** an independent Fable session (`claude-fable-5-1`; the agent tool offers no choice of
Fable version), read-only, nothing run, on the working tree of branch `ingesting-agent` at
`3619bca` plus the uncommitted changes of 30 Nov and 1 Dec.
**Asked by:** Zeina, through Claude (Opus 5.5), under the workflow of 1 Dec 2026: Fable is the
primary technical advisor; it recommends before a build and reviews after it.
**Status:** recommendations. Nothing below is a decision until Zeina takes it; her decisions
go in `REVIEW_FINDINGS.md` (a finding's status, `ACCEPTED_RISK`, `REJECTED`) and in the ADRs.
The report is kept as written; Claude's own notes follow it at the end.

---

**Model: claude-fable-5-1**

# Technical assessment of Auditor AI (branch `ingesting-agent`, working tree of 1 Dec 2026)

Legend: **(code)** read and verified in source; **(docs)** stated in a document, not verified by me; **(inf)** my inference; **(rec)** recommendation. Nothing was run.

## 1. Architecture and weaknesses

Layering is clean on paper: `domain` → `ingest` → `mapping` → `statements` → `review` → `web`, with `taxonomy`, `observability`, `netguard` beside them. Money is `Decimal` end to end; the LLM contract has no amount field (`domain/mapping.py`) **(code)**.

Weaknesses **(code)**:
- Orchestration lives in `cli.py` (1119 lines): `CliPipeline`, `_propose`, `_session_for` are the real pipeline; `web/state.py` depends on it through the `Pipeline` protocol. `reconcile/command.py` imports `web.reading` and `web.engagements`, so a CLI tool depends on the web layer.
- Three header readers coexist: `ingest/headers.find_header` (CLI, `serve FILE`), `ingest/layout.detect_layout` (preview, remembered layouts), `ingest/content._by_content` (import screen). `reconcile/source.py` is a fourth by design (witness). Currency-mark tables are duplicated in `content.py` and `reconcile/check.py`; side-word sets in `content.py` and `validate.py`; `_write_atomic` appears four times (`engagements.py`, `store.py`, `progress.py`, `saved.py`).
- Dead or near-dead: `IngestOptions.accept_balance_difference` (no screen sends it; `test_review_findings_p0` asserts it is refused), `reader.read_excel/read_xls` single-sheet entry points, `web/events.py` (in-memory log duplicated into `progress.SavedEvent`).
- Increment 8 is marked "Done" in `docs/roadmap.md` (prefix rules, firm-wide memory, similar examples), but none is in code: `mapping/rules.py` `ChartSpec` has `extra="forbid"` and no `prefixes`, `taxonomies/charts/lebanese.yaml` has no `prefixes:` key, `PROMPT_VERSION` is still `"3"`, no `firm-memory` code exists. `docs/prefix-table-for-the-firm.md` says the table "lives under `prefixes:`"; that is false.
- F-37 is real: playbook ledger (00–09, all NOT STARTED), `docs/plan.md` (Steps 0–8), register steps (R0–B1), directive (P0–P5); `CLAUDE.md` "Layout" still says to work from `docs/roadmap.md`. `docs/architecture.md` is dated 9 Nov (F-43).

## 2. Outstanding findings F-01..F-46

**Blocks the demo**: F-01, F-02, F-03, F-04, F-05, F-36 (implemented in the working tree, uncommitted, not independently verified except F-04); F-38 (nothing committed: the demo state is unreproducible until it is); `docs/demo.md` is stale (says the dialog asks the currency; it asks a year end and no currency, `index.html`) — not in the register.
**Blocks a pilot**: F-06, F-07, F-08–F-13, F-15, F-20, F-21, F-22, F-23, F-24/F-32, F-25, F-26, F-29, F-30, F-42, F-46.
**Housekeeping / decisions**: F-14, F-17, F-18, F-19, F-27, F-28, F-31, F-33–F-35, F-37, F-39–F-41, F-43–F-45.

Corrections **(code)**:
- F-16 is largely closed by C1: `web/reading._read_one` re-proves a remembered layout through `prove()` → `load_sheet`, which now runs every ADR 0019 check (balance column, candidates). Re-evaluate before more work.
- F-32 overstates: a class violation becomes a `RULE:` flag → `NEEDS_REVIEW`, pinned, excluded from group approval; it never decides a line and a human override is accepted with a recorded warning (`triage.py`, `session._human`). It is still enforced as "Breaks a rule" on screen, so the decision to soften stands.
- F-26 is worse than written: `reconcile/check.py` knows only the prefix rule and `Claim` carries no summary answer. With `--summary-accounts all` on a padded-zeros file the set-aside row is `account_row_left_out_no_reason` → FAIL; with `none` on a prefix file a kept parent whose net equals its children is `summary_account_counted_twice` → FAIL. The proof tool now fails correct imports both ways.
- New, not in the register: `loader._compare_balance` skips an unparseable balance cell yet the note says "agrees on every account row" (logged as not done, no finding ID); a padded candidate is only asked about when its net equals its children (`validate._candidates_in`), so a padded summary with a posting difference is imported as an account silently — by ADR 0019 design, but a residual F-01 variant.

## 3. Import and accounting correctness

**(code)** `Decimal` everywhere (`amounts.py`, `loader.py`, `validate.py`, `builder.py`, `gates.py`); floats only at the Excel boundary with a bounded tolerance and a note. Signs: `_signed_columns` moves negatives across columns with a note; `_from_balance` applies the declared sign; builder net = debit − credit, credit leaves present −net; `gate_ties_to_tb` recomputes along `Taxonomy.expand`. Balance is exact per currency, no LBP tolerance (`TrialBalance._check_balanced`). Up to six decimals kept (ADR 0018), rounding only at comparison (`to_minor_unit`).
Summary accounts: candidates are asked, never decided (`validate.summary_candidates`, `loader._settle_summary_accounts`); CLI refuses without `--summary-accounts`. Control totals: `UploadForm.not_as_approved` refuses count/total drift, but only when the page sends them; CLI, `serve FILE` and a direct request are unchecked **(code, admitted in the log)**.
Gaps: a dual-currency TB cannot produce statements (`builder._single_currency` raises; ADR 0004 Proposed) — material for a Lebanese firm. Totals row is not checked in multi-currency files. `content._Sums` still picks the closing pair with the prefix-only parent rule. Reconcile contradicts the loader (section 2).
Docs vs code: ADR 0016's "proven" is honestly replaced by "checked" on screen (`proofHtml`). The F-04 three-review cycle is documented in the log; I did not re-run it.

## 4. Lebanese accounting knowledge

**(code)** `taxonomies/charts/lebanese.yaml`: seven first-digit classes mapped to taxonomy sections, `0.1.0-draft`, header says every class is UNVERIFIED; no prefixes, no code format, no hierarchy, no terms in three languages. `docs/prefix-table-for-the-firm.md` is a draft from memory, unconfirmed, and not loaded by anything. `taxonomies/ifrs_full.yaml` is DRAFT; element names unverified; IFRS 18 flagged. ADR 0003 has an unfilled Sources TODO. None of the six decrees has been read (register K1.1).
What can be claimed: "first-digit classes as commonly described, used only to flag a suggestion for review". What cannot: official chart compliance, prefix rules, IFRS line verification, any "Lebanese format". F-24, F-31–F-35 stand as written.

## 5. Mapping and agent architecture

**(code)** Sources in order: client saved mappings (`PriorYearProposer`, confidence 1.0, change flags), hand-written YAML, then the agent for what remains; zero-balance accounts are set aside first. Chart rules only constrain. `triage.py`: auto-pass needs confidence ≥ 0.90 and no flag; every agent proposal carries `FIRST_SIGHT_FLAG`, so `AUTO_PASSED` is reachable only by unchanged prior-year accounts — the review load of 100% on first sight follows from code, not from the model.
`agent.py`: payload `{code, name, balance_side, currency}`, schema with enum codes/leaf ids, batch-level failure isolation, worst-case token charging, `BatchMetrics`. `local_client.py`: stdlib, one request per batch, `netguard` at construction. `anthropic_client.py`: structured output, cache breakpoint, off unless two switches.
`assistant/coordinator.py`: three specialists, keyword routing with model fallback, max 4 steps, `grounding.py` withholds any figure no lookup returned; `ACCOUNTANT_ONLY` blocked. Live result 6/8 on the 7B **(docs)**.
Do the agents do useful work? The mapping agent: yes on synthetic data (98/109 **(docs)**). The assistant is a wording layer over five deterministic lookups; its guardrails are genuine, its added value over the tables alone is modest **(inf)**.
Demo without a paid call: the local 7B via `Start Auditor AI Demo.cmd` (~2 min per 10 accounts **(docs)**), or the manual launcher with every account hand-mapped. `Start Auditor AI Demo (hosted AI).cmd` sets `claude-sonnet-5-5` with both cloud switches on: do not run it before Wednesday (budget F-39, ADR 0017 Proposed).

## 6. Financial statements and working papers

**(code)** Builder, six gates, `try_release`, comparative column from the last signed period, `SignOff` with statements digest, append-only `ReleaseStore`, engagement file. Statements are two: financial position and profit or loss, 35 minimum IAS 1 lines; expenses by function while the chart records by nature (open question 7 in the prefix doc).
Not built vs plan Steps 5–8: adjusting entries (data model has one debit/credit per account, F-21), roles/sign-in (preparer = reviewer = one typed name), working papers/lead sheets, review/risk/disclosure agents, notes, cash flow, changes in equity, PDF. "Working papers" today = the Excel workbook plus the sign-off YAML.

## 7. Excel import and export

Import **(code)**: caps 10 MB / 20,000 rows / 100 columns, zip-bomb guard, defusedxml, formulas never evaluated, `.xls` via xlrd from memory with magic-byte check; every worksheet read; preview of 30 rows × 26 columns; the multi-sheet chooser with preview table already exists (`sheetsHtml`, `previewHtml` in `app.js`). The parallel branch's "multi-sheet chooser with preview" and ".xls support" are therefore not gaps.
Export **(code)** `export/excel.py`: Cover, one sheet per statement with columns Line / Line id / Amount / Account codes, computed figures, profit and equity rows, a Mappings sheet, an Ingest notes sheet. Weak for a professional workbook: line ids on the face; subtotals undistinguished; no comparative column; account codes only, no names or amounts under a line; sign-off is one text cell; the Mappings sheet shows "agent", `0.90`, `RULE:` flags (developer words a client would read).
Must not change: `safe_text` on every text cell and sheet name; amounts written as numbers from `Decimal` with the currency's places; no formula ever written (`test_malicious_account_name_and_rationale_are_neutralised` asserts `data_type != "f"`); `GET /api/workbook` 409 before sign-off; the export stays outside `statements_sha256`.
(rec) A professional layout should be additive: indented leaf rows, bold subtotal rows, prior-period column from `before`, account name and presented amount under each line (`presented_by_account`), a sign-off block (name, date, mapping version, digest), and a Mappings sheet in the page's words (`wording.py`) with the raw columns on a hidden or last sheet.

## 8. Client and engagement management

**(code)** `web/engagements.py`: one `open-engagement.json`, atomic writes, client code regex and ownership check, `next_period`, remembered preparer. `web/history.py`: Home, archive read-back checked against the digest. `review/package.py`: six ordered checks, nothing written before the last. ADR 0013/0014 match the code; 46 + 18 + 10 tests.
Weaknesses: one engagement at a time; a client exists only once a period is signed (a discarded new engagement leaves no client record); no identity or roles; private folder in clear (threat model says so); `period_start_for` guesses one year back when no prior period — stated on screen, acceptable.

## 9. Security and privacy

**(code)** `netguard.host_kind` text-only, no override; per-run token (`secrets.compare_digest`) and Origin check on every `/api` route; CSP `default-src 'self'`, no-store, nosniff, no-referrer; body counted at the cap regardless of Content-Length; file names never become paths; `ALLOWED_KEYS` formatter; `log_failure` logs class and frames only; gitleaks and Semgrep in CI; actions pinned by SHA.
Gaps: a request with no Origin header passes (by design, curl with the token works); the token is printed to the launcher console; no authentication beyond it; the engagement file has no signature; `threat-model.md` has no section for `POST /api/upload/columns` (new route; failure-matrix row 131 exists); the playbook ledger says stage 01 NOT STARTED although these controls exist and are tested — evidence, not controls, is missing. ADR 0017 is Proposed; the hosted launcher exists and would send names to Anthropic.

## 10. Frontend and accountant experience

**(code)** `app.js` 2207 lines in one IIFE, one state object `S`, no framework, CSP-clean. Words come from the server (`wording.py`), forbidden-words test exists. Group approval with pinned rows, five-column grid, detail panel, Document Map, sign-off by name + checkbox. JS tests: regex-extracted functions run under node (`test_web_static.js_function`) plus 42 browser tests; the import screen (~900 lines, the most complex part) is covered only by browser tests.
Rule breaches: "More options" shows "Skip summary accounts that repeat their sub-accounts" (`f-parents`), whose meaning changed with ADR 0019 (off = read every code as an account and never ask); number format under More options (F-11); `<title>Review</title>`. Sign-off requires the preparer's own name: no second person can sign.

## 11. Testing and deployment

**(code)** 1538 unit, 29 integration, 42 browser test functions in 105 files (grep; pytest counts ~2460 with parametrisation **(docs)**); coverage ≥ 95% enforced, 99.5% **(docs)**; mypy strict; Hypothesis dev profile 10 examples. Suite 209–437 s **(docs)** against the 5 s rule in `CLAUDE.md`: the rule is unmeetable as written; `test_cli.py` (77 tests through full pipelines) and the anthropic import are the likely cost **(inf)**. Mutation testing weekly on `builder`, `gates`, `rules`, `triage` only; `ingest/*` (the money code just rewritten) is excluded (`pyproject.toml`). CI runs on pushes to `main` and PRs; this branch (75 commits since 12 Nov) has had no CI run **(inf from `ci.yml`)**. Windows launch: four `.cmd` scripts, `local_start.py` starts Ollama and frees the port; browser tests failed once only because the machine slept **(docs)**.

## 12. Critical path to the demo

Date check: 1 Dec 2026 is a Tuesday; the register says the demo is 2 Dec, the brief says Wednesday 3 Dec. Confirm.

| # | Change | Hours | Risk | Acceptance |
|---|---|---|---|---|
| 1 | Commit the working tree in three atomic commits (C1 loader/validate; F-04 columns check; docs/register); set F-01–F-05, F-36, F-04 to IMPLEMENTED with hashes | 1 | low | `git status` clean; `poe check` and `check-browser` green; `test_findings_register` passes |
| 2 | Push the branch and open a draft PR so CI runs once on Ubuntu and Windows | 0.5 | low | all four CI jobs green |
| 3 | Rehearse `docs/demo.md` parts (a)–(c) on `Start Auditor AI Demo.cmd` with `out\demo` deleted, sleep disabled, 7B model present | 1.5 | medium (model time) | no summary-rows question on the demo fixtures; sign-off, download, next period, engagement file all work |
| 4 | Fix `docs/demo.md` (dialog asks a year end, not a currency; currency is read from the file) | 0.5 | none | each sentence matches the screen |
| 5 | Add a threat-model row for `/api/upload/columns` | 0.5 | none | row names its tests |
| 6 | Optional: reword or hide the `f-parents` checkbox | 0.5 | low | UI rule 1 holds |

Do **not** attempt before the demo: F-26, F-06/F-07, the Excel layout, K1, the wizard, any paid call, merging `slymanosky-version`, the `CLAUDE.md`/architecture rewrite, suite speed-up.

## 13. Longer-term milestones

1. **Reconcile follows ADR 0019 and every path checks control totals** (F-26; CLI/`serve FILE`). Depends on 12.1. Risk: duplicating the candidate rule in two modules; mitigated by one shared fixture set. Done when `reconcile` PASSes on every synthetic fixture with its truth-file answer and FAILs on the P0 files without one.
2. **Import breadth and evidence** (C2/C3, W1–W2: F-06–F-13, F-15, F-20; accountant-written fixtures F-25; L1 shape-only run on the real file). Alternative: a model reading layouts — rejected by ADR 0016 and F-30. Done when the real export imports with no question and `reconcile` PASSes.
3. **Chart knowledge K1** (verified classes with sources, three languages, client extensions in the private folder, F-32 soft rules, prefix table as `prefixes:` data with per-row status). Blocked on the texts and the firm's accountant. Done when `rules-only` in `evals/runner.py` measures the prefix rows and no unverified rule pins an account as "Breaks a rule".
4. **Professional workbook and lead sheets** (section 7 list; one lead sheet per statement line with accounts, names, amounts, prior year). Alternative: PDF first — rejected, the firm works in Excel. Done when the existing export tests pass unchanged and an accountant reads the workbook without the Mappings sheet.
5. **Adjusting entries and roles** (plan Steps 5–6; F-21 data-model change; preparer and reviewer as two identities; sign-off by the reviewer). Risk: the saved-review format and the engagement file change version. Done when an adjustment is recorded, traced in the statements, and signed by a second name.
6. **Multi-currency statements** (ADR 0004: rates as data with source and date; translation in the builder; gates per currency). Done when `tb_lbp_usd_two_currency` produces statements with every translated figure traceable to a rate record.

## 14. Next milestone after this assessment

**Recommend: milestone 1, "Reconcile follows ADR 0019 and every path checks the totals" (F-26 plus the unchecked paths).**

Why first: `auditor-ai reconcile` is the only independent proof of the import, and it now fails correct imports on exactly the summary-account files C1 was built for. Until it agrees with the loader, "independently verified" for the real file (L1, Company M) rests on tests written by the implementer. It is small, touches no screen, and is the prerequisite for milestone 2.

Rejected: the Excel layout (valuable, no correctness gain, touches the formula-defence surface; schedule it as milestone 4 or as a bounded parallel task); K1 (blocked on texts the firm must supply); F-06/F-07 (the demo files do not hit them).

Approach: add `summary_accounts: SummaryAnswer`-shaped data to `reconcile.check.Claim` (codes or "all", as text; no import from `ingest`); re-derive candidates in `check.py` from source cells with the prefix rule and the padded-zeros rule (its own implementation, by design); a candidate left out is justified only when the answer names it; a candidate counted is `summary_account_counted_twice` only when the answer said it was a summary; a file with candidates and no answer is a new category `asked_summary_rows`. In `command.py`, pass the answer into the claim and print the answer kind. Extend the CLI and `serve FILE` so they print the control totals they read (no approval exists there; printing closes the "unchecked path" gap honestly).

Files: `src/auditor_ai/reconcile/check.py`, `reconcile/command.py`, `cli.py` (totals line), `tests/unit/test_reconcile.py` (padded `all`/`none`/no-answer, prefix file, the static no-ingest-import test kept), `docs/failure-matrix.md` (one row), `docs/adr/0019…` consequences line, register F-26.

Acceptance tests: `PADDED` with `all` → PASS, 4 accounts, 300 a side; `PADDED` with `none` → PASS, 7 accounts, 600; `PADDED` with no answer → FAIL `asked_summary_rows 3`; `PREFIX` with `none` → PASS and `summary accounts read as accounts: 1`; every fixture in `data/synthetic/` with its truth-file answer → PASS; existing 29 reconcile tests unchanged.

Dependencies: 12.1 committed. Risks: rule drift between `validate.py` and `check.py` (mitigate with one parametrised test over both on the same sheets); the static import test must stay green. Effort: 5–7 hours build, 1–2 hours independent review.

---

## Claude's notes (Opus 5.5, 1 Dec 2026, after reading the report)

- **Date.** Zeina's message of 1 Dec says "a working Wednesday demo"; 1 Dec 2026 is a Tuesday, so
  the demo is Wednesday 2 Dec, and the register's "2 Dec" is right. The brief given to Fable
  said "3 Dec" by Claude's mistake.
- **Section 12, row 1 (commit) and row 2 (push, draft PR)** need Zeina's yes: nothing is
  committed or pushed without it (F-38, the directive). Rows 3 to 6 are housekeeping and a
  rehearsal she runs herself.
- **Section 14** names F-26 as the next milestone and says why the Excel layout comes later.
  Zeina had named both; the choice is hers.
- **Two findings the report adds** that were not in the register: `docs/demo.md` is stale
  (section 2) and `loader._compare_balance` skips an unreadable balance cell while the note
  says every row agrees (section 2). Both are now F-47 and F-48 in `REVIEW_FINDINGS.md`.
- **F-16** the report says is largely closed by C1; its status is unchanged until a test shows
  it (the register's rule).
