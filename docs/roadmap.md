# Roadmap

Ordered steps. Each step ends with something measurable. A step is done only
when its "Done when" line is true and `uv run poe check` passes.

Steps 2 and 3 port the Step 1 reference implementation (deterministic core,
loader, sample TB), adapted to `auditor_ai.domain`, to taxonomy line ids and
to the input policy in [ADR 0002](adr/0002-amount-input-policy.md). The
reference is never copied without review.

| # | Step | Status |
|---|---|---|
| 1 | Taxonomy loader and validation | Done |
| 2 | Port the deterministic core | Done |
| 3 | Port ingest | Done |
| 4 | Synthetic fixtures | Done |
| 5 | Saved per-client mappings | Done |
| 6 | LLM mapping agent | Done |
| 7 | Evals on the synthetic set | Done |
| 8 | Export | Done (Excel; PDF planned) |
| 9 | Accountant review UI | Done (terminal and web) |
| 10 | AgentOps | Done without a platform (6 Nov 2026) |
| 11 | Security and reliability | Planned |

## 1. Taxonomy loader and validation

- **Goal:** load framework YAML from `get_settings().taxonomy_dir` into
  frozen Pydantic models (`Taxonomy`, `Statement`, `Line`).
- **Done when:**
  - `taxonomies/ifrs_full.yaml` loads.
  - YAML is read with a safe loader that rejects duplicate keys.
  - `status` is one of `PLACEHOLDER`, `DRAFT`, `REVIEWED`.
  - Each of these rules fails with its own error and has a test:
    - line ids are unique;
    - a line has exactly one of `sign` and `subtotal_of`;
    - `subtotal_of` references existing lines in the same statement;
    - subtotals contain no cycles;
    - all children of a subtotal share one sign;
    - `framework`, `version` and `status` are present.

## 2. Port the deterministic core

- **Goal:** port the reference implementation, adapted to `auditor_ai.domain`
  and taxonomy line ids:
  - `to_cents` (since replaced by `to_minor_unit`, see step 3 follow-ups);
  - Lebanese chart-class rules and triage;
  - the statement builder, with every figure traceable to its account codes;
  - the six release gates;
  - the release pipeline and the `MappingProposer` protocol.
- **Design notes:**
  - **Sections are subtotal lines in the YAML.** For example,
    `sofp.non_current_assets` is a subtotal line. A leaf line's section is
    the subtotal that lists it directly.
  - **Mixed-sign figures are computed figures, declared in the YAML** (each
    is a list of lines and figures to add and to subtract) and evaluated by
    the builder; they are never subtotals. These are gross profit, operating
    profit, profit before tax and profit for the period. `profit_to_equity`
    names the profit added to equity. Keeping the definitions in data means
    the IFRS 18 change (a mandatory operating profit subtotal from 2027) is a
    YAML change, not a code change.
  - **`TrialBalance` keeps rejecting unbalanced TBs at construction.**
    `tb_balanced` still recomputes on its own as a second line of defence.
  - **One statement set per single-currency TB.** A mixed LBP/USD TB fails
    with a build error that points to
    [ADR 0004](adr/0004-hyperinflation-and-fx-rates.md), until translation
    exists.
  - **`account_code` becomes required on `TrialBalanceRow`.** Gates and chart
    rules key on it.
  - **Auto-passed mappings count as final for the gates.** No statements are
    released without an accountant's recorded sign-off (step 9).
- **Done when:**
  - `ifrs_full.yaml` holds the 35 IAS 1 line items, with `status: DRAFT`.
  - The sample TB releases with exact figures.
  - Each gate has a test showing it blocks release:
    - `tb_balanced`
    - `mapping_coverage`
    - `mappings_final`
    - `ties_to_tb`
    - `assets_eq_liabilities_plus_equity`
    - `yoy_changes`
  - A Hypothesis property test passes: any balanced TB with complete,
    approved mappings releases.
  - Coverage is at least 95%.
- **Result:**
  - All of the above hold (318 tests, 100% coverage).
  - `ties_to_tb` independently recomputes every computed figure and equity
    including profit, with a tampering test for each.
  - Mutation score on the builder, gates, rules and triage is **98.9%**
    (630/637). The 7 survivors are reviewed equivalent mutants, so every
    killable mutant is killed; see [mutation-testing.md](mutation-testing.md).
    It runs weekly and on demand in CI.
  - The gates compare at the currency's ISO 4217 minor unit
    (`to_minor_unit`), so a 0.001 KWD difference blocks release, and the
    domain `Currency` type accepts only currencies with a configured minor
    unit (failure matrix row 15).
  - Follow-up (closed in step 5): the chart-class rule table lived in code;
    it is now data in `taxonomies/charts/lebanese.yaml`, still checked
    against the taxonomy at startup.

## 3. Port ingest

- **Goal:** turn a CSV or XLSX file into a validated `TrialBalance`. The
  ported loader:
  - accepts EN/FR/AR headers and finds the header row;
  - caps file size and row count;
  - never evaluates formulas;
  - reports every bad row with its row number.
- **Done when:**
  - The reference loader tests are ported.
  - The ADR 0002 conversions are explicit and recorded per row, never
    silent. These cover floats, `(500)`-style negatives and negative column
    values.
  - A formula cell without a cached value is a row error, not a silent 0,
    and has a test.
  - Bidi override and isolate characters (U+202A–U+202E, U+2066–U+2069) are
    stripped from names, and a note is recorded for each row affected.
    Legitimate marks (RLM, LRM, ZWNJ) are kept. Overlong names are rejected,
    not truncated.
  - New dependencies (`openpyxl`, `defusedxml`) are approved before they are
    added.
- **Result:**
  - **Formats and safety:** CSV, XLSX and XLSM; `.xls` is refused with advice.
    Caps of 10 MB, 20,000 rows and 100 columns; 100 MB uncompressed for Excel
    (zip-bomb guard). Excel XML is parsed only while defusedxml is active, and
    a test proves an XML entity declaration is refused.
  - **Nothing guessed:** the number format (`1,234.50`, `1 234,50`, `1.234,50`)
    and encoding (UTF-8 or cp1256) are explicit. The CSV delimiter must be
    the only one, among comma, semicolon and tab, that yields a header row.
    The currency comes from a column or an option. In a workbook with several
    sheets, the one whose header row is recognised is read and a note names the
    others; two candidates, or none, must name the sheet (I7, revised by ADR
    0012: the import screen lists the worksheets and the columns to confirm).
  - **Amounts (I1):** decimals are checked against the currency's ISO 4217
    minor unit. A float within a relative tolerance of a clean amount (1e-12,
    at least 1e-9, at most a tenth of the minor unit) is rounded with a note;
    a genuine extra decimal is an error.
  - **Rows that are not accounts:** a subtotal row ("Total classe 5",
    "مجموع الصنف 5") is an error until the firm's export layout is known. A
    parent account of a hierarchical chart (5 above 51 and 512) is skipped
    with a note once its net balance equals the sum of its sub-accounts, or
    it is an empty heading; otherwise it is an error.
    `detect_parent_accounts=False` turns this off, with a note (failure
    matrix rows 16 and 17).
  - **Notes for the reviewer:** every conversion, skipped row (above the
    header, blank, a matching totals row, a checked parent account), hidden
    row or column, formula result used, and invisible character removed from
    a name (zero-width space, word joiner, zero-width no-break space, soft
    hyphen; any other format character outside the Arabic marks is a row
    error, failure matrix row 18). A totals row that does not match the
    account rows is an error.
  - **Tests:** the synthetic sample `data/synthetic/tb_small_usd.csv` ingests
    to exactly the step 2 fixture and is ready for sign-off with the same
    figures. 530 tests, 100% coverage.

## 4. Synthetic fixtures

- **Goal:** cover the cases the ported sample TB (`tb_small_usd.csv`) does
  not.
- **Done when:** fixtures exist in `data/synthetic/` for:
  - Arabic, French and mixed account names;
  - an LBP plus USD TB;
  - an unbalanced TB, which must fail at ingest;
  - a prior-year TB that exercises `yoy_changes`.

  Each fixture has ground-truth mappings and an expected outcome.
- **Result:**
  - 14 hand-written fixtures in `data/synthetic/`, each a CSV or XLSX file
    plus a `<name>.truth.yaml` sidecar (provenance, ingest options, mappings,
    expected outcome). Beyond the four cases above: a truncated export,
    duplicate codes, subtotal rows, parent accounts, a wrong proposal that
    triage must flag, adversarial names (prompt injection, a formula, a
    script tag, a Trojan Source override), a `;`-delimited French file with
    `1 234,50` numbers, title rows, and an Excel file with numeric codes and
    a floating-point artefact.
  - The sidecar is a frozen Pydantic model (`auditor_ai.synthetic`). Codes,
    dates and amounts must be quoted strings: a bare `701` or `1.5` is
    rejected, never coerced. Mappings must be leaf lines of the loaded
    taxonomy; every account in the file must be mapped or listed as
    deliberately unmapped; a `blocked` outcome names its gates exactly. An
    optional `acceptable` field lists other lines an evaluation may count as
    correct (step 7). A test proves no production module imports the package.
  - One parametrised integration test discovers every sidecar and runs it
    through ingest, triage and the gates; the two-year pair also runs with
    acknowledgements withheld and must be blocked on exactly the recorded
    lines. The xlsx is rebuilt by `data/synthetic/build_xlsx.py` with pinned
    timestamps and compared byte for byte.
  - The `statements_built` gate now carries the builder's reason (for a
    two-currency TB, the ADR 0004 message), which `try_release` used to drop.
  - Known limitation, recorded in `docs/open-questions.md`: a code stored as
    a whole number in Excel gets no note, so a leading zero lost at export is
    invisible to the reviewer.
  - Finding recorded in the `tb_wrong_mapping` fixture: the balance sheet
    identity cannot catch a misclassified account (moving a credit from
    revenue to an asset lowers assets and profit equally); triage and the
    chart rules are what catch it.

## 5. Saved per-client mappings

- **Goal:** persist approved mappings per client and reuse them next period
  (`source: prior_year`). This sits alongside the chart rules ported in
  step 2.
- **Done when:** in a second period, only new, changed, ambiguous or material
  accounts reach the accountant; everything else is reused from the saved set.
- **Result:**
  - **Storage** ([ADR 0005](adr/0005-saved-mappings-are-files.md)): one
    append-only YAML file per client and period under
    `data/private/mappings/<client_id>/<period_end>.yaml`, written
    atomically with every string quoted, never overwritten. `version` is a
    digest of the entries, recomputed at load, so a hand edit fails to load
    (failure matrix row 21). The client id is a slug that names the folder,
    so it cannot escape the root.
  - **Data model** (`auditor_ai.mapping.saved`): per account the code, the
    name at release, the target line, the side of the net balance, the
    status and source at release, and who approved it and when
    (timezone-aware). Only `auto_passed` and `approved` decisions are saved,
    each tagged with its status. `save_final_mappings` refuses non-final,
    duplicate or unknown-account decisions.
  - **Reuse** (`auditor_ai.mapping.prior_year`): `PriorYearProposer`
    implements `MappingProposer`. Every saved account present in the new TB
    gets a `prior_year` proposal at confidence 1.0. A changed name, a flipped
    balance side or a target that is no longer a leaf of the loaded taxonomy
    becomes a flag (rows 19 and 20); a different framework is an error.
    Triage now keeps proposer flags, so a flagged proposal always reaches
    review: a proposer can push a mapping toward review, never away.
    `unproposed_codes` lists what is left for the agent (row 2). The reuse
    report holds counts only.
  - **Two-year fixture**: 2024 releases, its mappings are saved, and the
    saved set alone proposes all ten 2024 accounts for 2025; only the new
    bank loan is left. Under the current policy the material accounts and
    the contra account (accumulated depreciation) still go to review; with
    materiality set aside, every reused account auto-passes and 2025
    releases with its recorded figures.
  - **Chart rules as data** (`taxonomies/charts/lebanese.yaml`, principle
    5): per chart class, the taxonomy subtotals an account may map into and
    the exact leaf lines where the chart is unambiguous. `ChartRules.load`
    reads the file named by `Settings.chart_rules` and binds it to the
    taxonomy, checking that every id exists, that sections are subtotals and
    that narrow lines are leaves under the class's sections, each with its
    own message. Class keys are quoted so `1` is not read as a number. A test
    proves the file reproduces the former code table exactly. Adding a chart
    (for example for a UAE client) is a new YAML file, not a code change.
- **Questions for the firm raised by this step** (also listed under the open
  domain questions):
  - should an unchanged account that a human approved last period still go
    to review this period because its balance is material, or because it is
    a contra account (a credit balance on a debit line)?
  - do clients ever reuse an account code for a different account? That
    decides how hard a rename flag should be;
  - should a per-account balance jump be flagged, and at what threshold
    (today only line-level moves are, in `yoy_changes`)?

## 6. LLM mapping agent

- **Goal:** implement `MappingProposer`. The agent proposes mappings only,
  never numbers, and only to line ids that exist in the loaded taxonomy.
- **Done when:**
  - The agent's output is `MappingDecision` only.
  - Timeouts, API errors and malformed responses route the affected accounts
    to review (failure matrix row 5).
  - Tests use a fake client.
- **Result:**
  - **Two layers.** `LLMClient` (`mapping.llm`) is a one-method seam: a
    frozen system prompt, a user message and a JSON schema in, text and token
    counts out, or an `LLMError` with a kind. `AgentProposer` (`mapping.agent`)
    implements `MappingProposer` over it: prompt, batching, parsing,
    validation and failure routing, all tested with a fake client.
    `AnthropicClient` (`mapping.anthropic_client`) is the first adapter; a
    local model is step 7's second one.
  - **What the model sees.** A deterministic system prompt (leaf lines with
    titles, chart-class hints from the rules file, and the rule that names
    are data) sent with a cache breakpoint, and the batch of accounts as JSON:
    code, name, balance side, currency. No amounts.
  - **What it may answer.** Structured output against a JSON schema whose
    `line_id` is an enum of the taxonomy's leaf ids and whose `code` is an
    enum of the batch; the code re-checks every field and the coverage of the
    batch anyway. Default model `claude-opus-5-5`, effort `medium`, both
    settings.
  - **Every agent proposal carries the flag "first sight: no saved mapping
    for this account"** and triage keeps it, so a human looks at it once
    whatever its confidence; saved next period, it becomes a `prior_year`
    proposal.
  - **Failures cost one batch** (default 40 accounts): the SDK retries 429 and
    5xx, then the batch's accounts stay unproposed and `mapping_coverage`
    blocks. The result reports kinds, counts and token usage only.
  - **The cloud switch.** `AUDITOR_AI_CLOUD_LLM_ENABLED` is off by default and
    the adapter refuses to start without it and a key, so no client data
    leaves the machine until the privacy design allows it (principle 8). CI
    never calls the network.
  - **Tests:** fake-client unit tests for every failure kind, batching, the
    request shape, the property that decisions cover exactly the asked
    accounts with leaf lines; the adversarial-names fixture through the agent
    with a scripted model (names verbatim in the payload, injection text
    stored as a rationale, nothing approved, release blocked on
    `mappings_final` until the accountant approves); the 2025 fixture where
    the agent is asked only about the one account saved mappings left.

## 7. Evals on the synthetic set

- **Goal:** measure mapping quality and gate outcomes.
- **Done when:** one command reproduces these metrics from the synthetic
  set: mapping accuracy (overall and on rare categories), review rate, gate
  outcomes, and undetected errors (target 0).
- **Local vs cloud (the privacy constraint):** the same metrics, plus cost,
  tokens and latency per TB, for a local model and a cloud model, so the
  privacy trade-off is measured rather than assumed.
- **Result:**
  - `uv run poe eval` (the oracle) and `auditor-ai-eval --client
    anthropic|local` reproduce, for every evaluable fixture: accuracy overall
    and on rare lines, review rate and review rate for cause, undetected
    errors, unproposed accounts, calibration per confidence bucket, the
    truth's gate outcome, tokens, cost and latency. The JSON report records
    the git commit, taxonomy version, model, prompt hash and dataset hash.
    See [evals/README.md](../evals/README.md).
  - The oracle scores 100% with zero undetected errors; a deliberately wrong
    model is scored below 50% with undetected errors above zero, and the
    command exits 1. Both are tests.
  - The local client (`mapping/local_client.py`, increment 4) speaks the
    OpenAI chat-completions format or Ollama's native one through the
    standard library, so a local model needs no new dependency. Prices are
    `Decimal` data in `evals/clients.py`; an unknown model gets no cost, a
    local model costs 0. `--client prior-year` is the no-model baseline and
    `--smoke` checks a model honours the schema. Results: `docs/eval-results.md`.
  - Held-out split (9 Nov 2026): `split: "held_out"` on two truth files; the
    runner reports accuracy per bucket (`accuracy_by_split`).
  - Follow-ups: the rule-based keyword baseline from the original plan; a run
    against real TBs from `data/private/` once they arrive.

## 8. Export

- **Goal:** Excel and PDF output of released statements.
- **Done when:**
  - Every text cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage
    return is escaped against formula injection.
  - A test exports a malicious account name and passes.
- **Result:**
  - **Excel** (`auditor_ai.export.excel`): one workbook with a cover sheet, a
    sheet per statement (line title, line id, amount, the account codes behind
    the line), the computed figures, the mappings the statements were built
    from (status, source, confidence, flags, rationale) and the ingest notes.
    Every text cell goes through `safe_text` (failure matrix row 22); amounts
    are numbers with the currency's decimal places. The workbook is a
    presentation copy; the `FinancialStatements` object stays authoritative.
    Written with openpyxl, already a dependency.
  - **Command line** (`auditor_ai.cli`, installed as `auditor-ai`):
    `ingest FILE` reads a file and prints rows, totals and every note or
    error; `run FILE --client ID` adds the client's saved mappings, an
    optional hand-written mappings file (`--mappings`, recorded as the
    approver's decisions), the agent on request (`--agent`, which needs the
    cloud switch), then triage, the gates, the headline figures, an export
    (`--export OUT.xlsx`) and a save of the final mappings for next period
    (`--save --approved-by NAME`). Exit codes: 0 ready, 1 blocked, 2 the
    file could not be read, 3 usage or configuration. The report is the
    review surface until step 9.
  - **PDF** is still planned; it needs a new dependency and a decision on
    layout.

## 9. Accountant review UI

- **Goal:** a review screen, not a chat. It lists flagged mappings with their
  reason and confidence and lets the accountant approve or correct each one.
- **Done when:**
  - Release is possible only when all gates pass and the accountant signs off.
  - The sign-off is recorded as an audit trail: who, when, and which mapping
    version.
- **Result:**
  - **A review screen in the terminal**, `auditor-ai review FILE --client ID
    --reviewer NAME`, built on a screen-free `ReviewSession`
    (`auditor_ai.review`). Every mapping that is not final, and every account
    with a balance and no proposal, is shown with its name, balance side,
    proposed line, confidence, flags and rationale; the accountant answers
    `a` (approve), `m LINE` (map it, recorded as their own decision), `r`
    (reject; blocks), `s` (skip; blocks), `? text` (search leaf lines) or `q`.
    Then the gates run; each large year-over-year move is offered for
    acknowledgement; and the session ends with an explicit "Sign off as
    NAME?" question.
  - **The sign-off is a record** (`SignOff`): who, when (timezone-aware), the
    mapping version saved with it, a SHA-256 of the statements, the taxonomy,
    the acknowledged lines and the gates that passed. It is written with the
    statements as JSON under `data/private/releases/<client>/<period_end>.*`,
    append-only; a period cannot be signed twice. On load the statements are
    checked against the digest, so an edited file fails (failure matrix
    row 23).
  - **The signed statements are next period's prior year.** `run` and
    `review` load the client's latest signed period automatically for the
    `yoy_changes` gate; acknowledgements are made in the review and recorded
    in the sign-off.
  - `run` never signs or saves: it reports and can export a workbook whose
    cover says DRAFT. `review` is the only path that saves mappings, and its
    export's cover names the signer, the time, the mapping version and the
    statements digest.
  - A web front end was not built: it would need a dependency and a decision
    on hosting. The session logic is screen-independent, so a web screen is a
    second thin layer when wanted. Reviewer identity is a name the reviewer
    types until authentication exists (threat model).

## 10. AgentOps

- **Goal:** traces and metrics for every run, without a platform first
  ([ADR 0008](adr/0008-observability-without-a-platform.md), `docs/observability.md`).
- **Status:** Done without a platform (6 Nov 2026): one `BatchMetrics` per model
  request under a trace id, `RunMetrics` (p50/p95 latency, tokens, tool failures,
  retries, cost in `Decimal`), the summary line, the `--metrics-out` file, the JSON log
  with an allow-list of keys, the eval report and `GET /api/metrics`.
- **Done when:**
  - These are recorded: latency, tokens, cost, tool failures and retries. Done.
    Cost per successful TB: open (needs the budget guard, increment 9).
  - Nothing sensitive is recorded: no account names, amounts, client
    identifiers or keys. Done; failure-matrix row 39.
  - Later, if wanted: a Langfuse or OpenTelemetry exporter as a second handler on the
    `auditor_ai` logger or a callback after `AgentProposer._measure` (the hook point).

## 11. Security and reliability

- **Done when:**
  - `docs/threat-model.md` is filled in.
  - Red-team tests cover prompt injection in account names, malformed files
    and API failures.
  - Every row in `docs/failure-matrix.md` names a test.
  - The eval gate runs in CI.
- **Audit B of 6 Nov 2026 (`docs/increments/inc5-audit.md`, verdict PASS), five L items,
  each with the proving test it needs:**
  1. `GET /api/release` writes `state.move_details` outside the session lock: hold the lock or
     make the route read-only (test: a thread holding the lock delays the reply).
  2. `ingest/loader.py` still passes `TrialBalance` validator text through as a last resort
     (unreachable today, the loader's own checks raise first): map it to category text (test: a
     stub validator raising a sentinel; the `IngestError` text has no sentinel).
  3. Strengthen `test_the_app_module_never_logs`: also forbid `get_logger` and
     `observability.log` in `web/`, and drive every route under `caplog` asserting no record.
  4. Turn the two source-grep static tests (filter resets the anchor; the empty-state reason)
     into node runs like `moveFocus` and `fetchLines`.
  5. One threat-model sentence on DNS rebinding: the origin check derives from `Host`, so the
     fragment token is the real defence.

## Increments after step 9

Numbered build increments on top of the nine steps, each with its own log under
`docs/increments/`:

| Increment | What | Status |
|---|---|---|
| 1–3 | Abstention, prompt versioning, the audit's must-fix items (eval buckets, `PromptError`, settings reach the prompt, the prompt digest) | Done |
| 4 | **The local model is the production path**: backend selector, host guard, `LocalClient` (OpenAI and Ollama shapes), one factory, eval runner on the settings with `--smoke` and the prior-year row, Decimal cost. [ADR 0006](adr/0006-local-model-is-the-production-path.md), `docs/eval-results.md`, `docs/firm-deployment.md` | Done (2 Nov 2026); local eval rows pending a pulled model |
| 5 | **Web review queue**: `auditor-ai serve`, a browser form over `ReviewSession` on loopback with a per-run token and an origin check, corrections with a note, the shared `finalize_sign_off`. [ADR 0007](adr/0007-web-review-ui-is-a-thin-layer.md), failure-matrix rows 31 to 37, threat model "Local web UI" | Done (5 Nov 2026) |
| 5c | **Observability-lite**: per-batch latency, tokens, outcome and retries under a trace id; the summary line, `--metrics-out`, the allow-listed JSON log, eval p50/p95 and tool failures, `GET /api/metrics`. [ADR 0008](adr/0008-observability-without-a-platform.md), `docs/observability.md`, failure-matrix rows 39 and 40 | Done (6 Nov 2026) |
| 6 | **Accountant-ready UI**: upload in the browser (`serve` with no file, the desktop launcher), plain words derived on the server, the forbidden-words test, review grouped by statement line with group approval as its own event, the explanation check, the Excel download. [ADR 0009](adr/0009-upload-in-the-browser-and-group-approval.md), failure-matrix rows 50 to 58, threat model "The upload endpoint", `docs/increments/increment-6-log.md` | Done (13 Nov 2026) |
| 7 | **Pilot-ready**: the Change line picker has no default; the log carries no machine path; the review is saved after every decision and can be continued or discarded; the statements are shown before the sign-off and the results after, with the Excel download and a run summary built from an allow-list; a new trial balance starts without a restart, a known client is offered and rows say what changed since last period; first-run checks, a plain message and "Try again" when the AI is not available, local defaults that work on a CPU. [ADR 0010](adr/0010-one-trial-balance-at-a-time-several-per-run.md), failure-matrix rows 59 to 74, threat model "The saved review" and "The downloads and the run summary", `docs/pilot-run.md`, `docs/increments/increment-7-log.md` | Done (14 Nov 2026) |
| 8 | **Deterministic-first mapping**: chart-prefix rules from a data table, firm-wide memory of approved lines, prompt examples chosen by similarity, agreement between sources recorded (automatic acceptance on agreement stays off), a committed per-account error file for synthetic evals. `docs/increments/increment-8-log.md` | Done (14 Nov 2026) |
| 9 | Budget guard (a per-run token and cost ceiling; AUDIT must-fix 5) and the paid cloud comparison row | Planned |
| 10 | Several clients at once: more than one review open per server, with isolation between them (ADR 0010 keeps one review at a time, several per run) | Planned |
| Engagement flow | **The program opens the way Caseware does**: Home lists the firm's clients and signed periods; an engagement is created once (client, period, currency, prepared by) and the trial balance is imported inside it; "Start next period"; "Replace the trial balance"; one signed period saved as one engagement file and opened on another computer after six checks. The accounting engine is unchanged. [ADR 0013](adr/0013-an-engagement-is-opened-first.md), [ADR 0014](adr/0014-the-engagement-file.md), failure-matrix rows 99 to 109, threat model "The open engagement" and "The engagement file", `docs/increments/caseware-flow-log.md` | Done (22 Nov 2026) |
| Period from the file | **The period comes from the trial balance**: "New engagement" asks for no date; the period is read from the heading, the worksheet name or the file name by plain code and shown filled in on the check screen; typed fast when the file does not say (a year alone, no calendar); the wrong year's file is named on "Start next period". [ADR 0015](adr/0015-the-period-comes-from-the-trial-balance.md), failure-matrix rows 116 to 119, `docs/increments/period-from-file-log.md` | Done (29 Nov 2026) |
| Plan step 1 | **The import reads the file by itself**: columns by what they hold, titles by their parts ("DB Bal LL"), the closing pair, the worksheet and the currency, all proven by the unchanged import before the accountant sees them; the check screen states them with "Change" and asks only what could not be proven. [ADR 0016](adr/0016-the-import-reads-the-file-by-itself.md), failure-matrix rows 120 to 125 | Built (29 Nov 2026); waits for Zeina's real file |

Still open from the former increment 5b ("save work as you go", delivered in increment 7):
raw-cell provenance (`TrialBalanceRow.source`).

## What Caseware Cloud has that this does not yet

The order in which these are built is in [`plan.md`](plan.md) (steps 4 to 8).

The engagement flow gives the firm the shape it knows from Caseware: Home, a client, an
engagement, the trial balance inside it, a file per client and year. It does not give what
follows. None of these has a button in the program today.

- **Sign-in with preparer and reviewer roles.** "Prepared by" is a typed name; nobody signs
  in, and one person can prepare and sign.
- **Several engagements open at once.** One engagement is open at a time (ADR 0010); the
  next one waits for it to be signed, left on Home or discarded.
- **Adjusting journal entries.** The trial balance is read as it was exported; an
  adjustment means a new export and "Replace the trial balance".
- **Working-paper documents.** There are no lead sheets, memos or attached evidence; the
  engagement holds the trial balance, the mappings, the statements and the sign-off.
- **A review agent over the whole engagement.** The AI suggests a statement line per
  account and words answers about figures that were looked up; nothing reads the engagement
  as a whole and raises points.
- **Risk and disclosure agents.** No risk assessment, no disclosure checklist, no notes to
  the statements.

## Follow-ups from the engagement flow (22 Nov 2026)

1. **The engagement file carries no signature.** Its digests detect damage and a careless
   edit, not a period rebuilt by hand (ADR 0014, "What the checks do not prove"). A signature
   made with a key the firm keeps, and encryption of the file, would close that.
2. **A period kept in the earlier flat layout cannot be saved as one file.** A one-off,
   explicit conversion to the folder layout is not built.
3. **"Before you start" still comes before Home.** When the AI program is not answering, the
   signed periods cannot be read or saved as files until it is. Home could be shown first,
   with the message beside "New engagement".
4. **"Prepared by" is typed, and the sign-off repeats it.** It becomes a choice of the
   signed-in person once there is a sign-in.
5. **Home has no search.** A firm with many clients scrolls; a filter by name or code is one
   input and no new route.

## Follow-ups from the final audit (11 Nov 2026)

Audit D (`AUDIT-final.md`, untracked like the earlier audits) passed the eight mutation
proofs. Its two demo-script FLAGs were fixed the same day (failure-matrix rows 46 and 47).
The rest are not defects in money, gates, privacy or sign-off and wait here:

1. **`run --export` into a missing folder ends in a traceback** (FLAG 3, `cli.py`, the DRAFT
   export call). Catch `OSError`, print `error: could not write <path>: <reason>`, exit 3;
   one test and one failure-matrix row. Decide at the same time whether `--export` and
   `--metrics-out` should create the parent folder.
2. **README "every command works from a fresh clone"** (FLAG 4). `ingest` and `serve` do;
   `run` and `review` as written need the reader's own `my_mappings.yaml`. Reword, or ship a
   synthetic mappings file for the quick-start.
3. **Tracked docs cite untracked audit files** (FLAG 5): `docs/demo.md` part (f) names
   `AUDIT.md`, `AUDIT-haiku.md` and `AUDIT-week.md`. Commit the audits after checking them
   for anything private, or drop the references.
4. **An unparsable JSON body is answered 422 before the token and origin guard** (FLAG 6,
   `web/app.py`). Nothing is read, changed or echoed, and a valid body gets 401/403. Move
   the guard into the HTTP middleware so it always answers first, with a test that posts
   garbage without a token and expects 401.
5. **`docs/eval-results.md` reading notes are numbered 1-7, 9, 8** (FLAG 7). Renumber.

## Open domain questions

To answer with primary sources or the firm before the dependent step is
built:

- **IAS 29 (hyperinflation):** does it apply to the client's functional
  currency, and from which period? If it does, restatement is a separate
  deterministic step with its own data (price indices). See
  [ADR 0004](adr/0004-hyperinflation-and-fx-rates.md).
- **IAS 21 (foreign currency):** what is each client's functional currency,
  and which LBP/USD rate applies to which balances and periods? See
  [ADR 0004](adr/0004-hyperinflation-and-fx-rates.md).
- **IFRS 18:** it replaces IAS 1 for annual periods beginning on or after
  1 January 2027, with new P&L categories and a mandatory operating profit
  subtotal. To verify against the standard before FY2027 statements are
  built.
- **Taxonomy review:**
  - An accountant must review `ifrs_full.yaml` (line items, order, signs)
    before its status moves to `REVIEWED`.
  - The IFRS Accounting Taxonomy version for line ids is not chosen yet.
- **Firm thresholds and conventions** (assumptions in the code until
  confirmed):
  - the TB export layout;
  - whether chart classes 8 and 9 appear;
  - the materiality threshold for "always review" (5% of total debits);
  - the YoY flag threshold (25%);
  - the "Fairly sure" threshold of the page (0.70, `AUDITOR_AI_FAIRLY_SURE_CONFIDENCE`; "Sure" is the auto-pass 0.90);
  - whether a human override of a rule violation needs a written reason;
  - whether a prior-year approval of a material or contra account still
    needs review every period (step 5);
  - whether clients reuse account codes for different accounts (step 5);
  - whether a per-account balance jump should be flagged, and at what
    threshold (step 5).

## Follow-ups from the presentation-day rehearsal (12 Nov 2026)

Found while running `docs/demo.md` line by line (`docs/increments/finish-log.md`,
PRESENTATION DAY). The script was corrected the same day (failure-matrix rows 48 and 49); no
code changed. These wait here:

1. **`serve` checks the port after the model has run** (`cli.py`: `_check_port_is_free` is
   called in `_serve_rest`, after `_propose`). A second `serve --agent` on a busy port spends
   the model's minutes before it is refused. Check the port first; one test.
2. **The summary line and `--metrics-out` are written only when `serve` stops**, and a
   sign-off does not stop it. Either write the metrics file when the agent finishes, or say
   so in the page after a sign-off.
3. **`test_reject_then_release_blocks_on_coverage` passes for another reason than its name**
   (`tests/unit/test_web_app.py`): its session has an unproposed account, which is what fails
   `mapping_coverage`; a rejected account fails `mappings_final`. Rename it or seed a session
   in which every account is proposed, as the new
   `test_the_demo_reject_step_fails_the_gate_the_script_names` does.
(Item 4, the local defaults that failed on a CPU, was closed in increment 7: 10 accounts per
request and 900 s for the local model, failure-matrix row 70.)
