# AI Auditor --- Overnight Implementation Directive

**Target worktree:** `C:\Desktop\auditor-ai-ingesting-agent`\
**Expected branch:** `ingesting-agent`\
**API ceiling:** USD 50 total; paid calls require verified billing route
and safe spending controls.\
**Goal:** A working, tested demo slice by morning---not another
planning-only exercise.

## 0. Mission

We have already spent substantial time discussing architecture. Do not
return with another roadmap as the only deliverable.

Inspect the actual repository, obtain a short independent Fable 5.2
review (20--30 minutes maximum), resolve only genuinely blocking
disagreements, and then implement the highest-priority safe work
immediately.

Do not wait for approval for routine reversible coding decisions. Stop
before destructive actions, external data transfers, unapproved paid
calls, database migrations, deployments, pushes, merges or architectural
replacements. If one task is blocked, continue with the next independent
safe task.

## 1. Product context

AI Auditor is an AI-assisted accounting and audit workflow product
initially aimed at accounting firms in Lebanon, with potential expansion
into the Gulf. The long-term direction is a professional accountant
workspace inspired by the workflow depth of established audit platforms
such as Caseware---not a generic chatbot or an autonomous auditor.

### Target workflow

1.  Create/open a client engagement.
2.  Upload a trial balance and supporting documents.
3.  Inspect and parse the workbook.
4.  Identify account codes, descriptions, currencies, debit/credit
    columns and balance columns.
5.  Propose financial-statement mappings.
6.  Run deterministic accounting validation and reconciliation.
7.  Show exceptions and ambiguities with evidence.
8.  Let the accountant accept, edit or reject suggestions.
9.  Prepare financial statements and working papers.
10. Review, sign off and export approved outputs.

### Principles

-   AI proposes; accountants decide.
-   Deterministic code performs official arithmetic and validation.
-   Use exact decimal arithmetic for financial values.
-   Preserve source evidence and lineage.
-   Never silently guess ambiguous columns, account classifications or
    summary-row treatment.
-   Manual workflows must work if AI is unavailable.
-   Client data stays within approved privacy boundaries.
-   Preserve existing working code; improve incrementally.

## 2. Architecture direction

The established direction is a **local-first modular Python/FastAPI
application**, with bounded AI-provider integration and human review.

  -----------------------------------------------------------------------
  Layer                               Responsibility
  ----------------------------------- -----------------------------------
  Frontend                            Accountant workspace, import
                                      review, mapping, exceptions,
                                      statements, approvals

  API/application                     Workflow orchestration and business
                                      rules

  Ingestion                           Workbook inspection, parsing,
                                      normalization, source lineage

  Accounting engine                   Deterministic calculations,
                                      reconciliation, validation

  Mapping                             Approved rules, firm/client
                                      overrides, AI suggestions

  AI provider layer                   Bounded model calls and structured
                                      outputs

  Storage                             Firm-controlled engagement files
                                      and local persistence

  Evidence/audit                      Provenance, review history and
                                      approvals
  -----------------------------------------------------------------------

These are boundaries, not permission to create duplicate modules.
Discover the existing implementation first.

Do not replace the architecture or introduce a new framework. Supabase
is not approved as a replacement for local engagement storage or for an
overnight migration. It may be assessed for a possible future role in
authentication, roles or non-sensitive metadata.

Do not add a second agent if an existing agent can be improved. Never
make deterministic accounting depend on an LLM. Never treat model
confidence as proof of accounting correctness.

## 3. Repository safety

Target: `C:\Desktop\auditor-ai-ingesting-agent`\
Expected branch: `ingesting-agent`\
Original worktree: `C:\Desktop\Ai Auditor` --- **must remain
untouched**.

Before editing: 1. Print working directory. 2. Run
`git status --short --branch`. 3. Run `git branch --show-current` and
inspect HEAD. 4. Run `git worktree list`. 5. Inspect all uncommitted and
untracked changes. 6. Read `CLAUDE.md`, `AGENTS.md`,
`ENGINEERING_PLAYBOOK.md`, relevant ADRs and project instructions. 7.
Identify any other agent/process editing this worktree. 8. Establish
which test results are current and which are historical.

Preserve all uncommitted work. Do not reset, clean, discard, overwrite,
switch branches, force-push, commit, merge or push without explicit
approval. Do not run two implementation agents against the same
worktree.

Do not access, expose, transmit or upload confidential Company M data.
Use synthetic fixtures that reproduce its structural problems. Do not
send client data to hosted AI.

## 4. Fable 5.2 review --- time-boxed

Ask Fable 5.2 to inspect the actual repository and challenge:

1.  Architecture and module boundaries.
2.  Trial-balance ingestion and normalization.
3.  Accounting calculations and validation.
4.  Mapping rules, overrides and AI suggestions.
5.  Existing agents and whether they perform useful work.
6.  AI provider strategy and privacy.
7.  Frontend workflow and accountant usability.
8.  Upload security and tool/model access.
9.  Test quality and end-to-end coverage.
10. Graphify's actual installation and usefulness.
11. Whether Supabase has a justified future role.
12. Highest-value implementation achievable overnight.

Fable must inspect code and evidence, not merely this document. The
established architecture remains the default. A proposed change must
state evidence, benefits, migration cost and risks.

Request a concise report: verified existing functionality, critical
defects, decisions to preserve/reconsider, exact files, implementation
priorities, acceptance tests, security implications and estimated API
cost.

**After the review, begin implementation. Do not let this become another
multi-hour planning exercise.**

## 5. Implementation priorities

Work in order. If a priority is already correctly implemented, verify it
and move on; do not rebuild it.

### P0 --- Reliable trial-balance ingestion

Trace:

`Upload → workbook inspection → parsing → normalization → column detection → mapping → validation → review UI`

Use synthetic fixtures to test: - Different header names/positions and
debit/credit order. - Movement versus closing-balance columns. -
Opening, movement and closing balances. - Multiple worksheets,
merged/multi-row headers and repeated headers. - Numeric/text account
codes and leading zeros. - Blank rows, totals/subtotals and parent/child
accounts. - Duplicates, negative values and signed balances. -
Locale-specific separators and currency columns. - Hidden rows/columns
and formulas where relevant.

Implement the smallest correct fix; do not replace the importer
wholesale.

**Acceptance:** supported fixtures import correctly; exact amounts are
preserved; no silent row loss or double counting; ambiguity triggers
review; source lineage is retained where feasible; reconciliation is
deterministic; invalid inputs fail safely and clearly.

### P1 --- Mapping and accountant review

Inspect the existing mapping implementation and agent first.

Target workflow: 1. Explicit client/firm overrides and approved
mappings. 2. Trusted chart rules with provenance. 3. AI only for
unresolved cases where useful. 4. Structured, schema-validated model
output. 5. Rationale and uncertainty shown. 6. Accountant accepts, edits
or rejects. 7. Decision and provenance recorded. 8. Reuse only within
the correct scope.

Never invent account codes or classifications. Unverified Lebanese
taxonomy rules must not silently determine official classifications.

**Acceptance:** approved mappings remain stable; AI suggestions are
distinguishable; accountants can inspect/change them; invalid model
output is rejected; material ambiguity is escalated; manual mapping
works without a model.

### P2 --- Accounting integrity

Verify and test: - Debit/credit interpretation. - Opening, movement and
closing balances. - Exact decimal arithmetic. - Currency handling. -
Trial-balance control totals. - Duplicate-account treatment. -
Summary/subtotal-row treatment. - Parent/child accounts. - Statement
recomputation. - Balance-sheet equation where applicable. - Export
consistency with approved values.

An LLM must never calculate official financial values. Mixed currencies
without an approved conversion policy must not be combined silently.

### P3 --- Accountant workflow and UI

Preserve existing screens and improve:

`Client → Engagement → Import → Preview → Mapping → Exceptions → Financial statements → Review → Approval → Export`

Prioritize a clear import preview; visible debit/credit and
balance-column interpretation; mapping inspection/editing;
search/filtering; exception explanations; source evidence; approval
states; review history; sign-off; reliable export.

Design direction: professional navy/white, document-first workspace,
clear financial tables, persistent engagement navigation, contextual AI
assistance and minimal clutter. Do not build non-functional decorative
controls.

### P4 --- Genuine agentic capability

Inspect the existing coordinator and agents. Improve an existing agent
if possible; do not add agents merely to appear agentic.

Useful bounded capabilities: inspect workbook structure through approved
tools, identify ambiguous layouts, request parsing information, propose
structured mappings, explain uncertainty and route decisions to human
review.

Agents must not access secrets, execute arbitrary code without controls,
make unapproved external requests, alter accounting records without
approval, bypass deterministic validation or sign off accounts.

Demonstrate a real agent action with visible input, action/tool, output
and human-review boundary.

### P5 --- Security and reliability

Review relevant risks: upload type/size/content restrictions; path
traversal; unsafe filenames; spreadsheet formula injection; prompt
injection in uploaded documents; API key exposure; unapproved data
transmission; client/engagement isolation; safe logging;
timeouts/retries; local server binding; backup/recovery; dependency
risks.

Do not claim production security merely because automated checks pass.

## 6. Graphify and existing tools

A `.graphifyignore` file does not prove Graphify is installed or
initialized. Verify installation, configuration, graph/index existence
and usefulness for tracing ingestion/mapping/workflow dependencies. Use
it only if it saves time. Do not spend the sprint installing unnecessary
tools.

Inspect existing skills, scripts, test utilities and dependencies before
adding anything.

## 7. API budget

**Hard ceiling: USD 50 total. Do not exceed it.**

Proposed allocation, not required spending:

  Purpose                            Maximum
  ------------------------------- ----------
  Initial controlled experiment          \$5
  Ingestion/mapping experiments         \$15
  Targeted evaluation                   \$15
  Final tests/improvements              \$10
  Reserve                                \$5
  **Total**                         **\$50**

Before paid calls, identify the provider and billing route, distinguish
subscription usage from API credits, verify the request's billing
source, set provider-side limits where available, enforce
request/token/retry limits, use synthetic data, and record
model/version/cost.

Do not assume Claude Code subscription usage and Anthropic API credits
are interchangeable. Prefer mocks and deterministic tests. No automatic
top-ups. No paid calls merely to run ordinary tests. If the initial \$5
experiment cannot be controlled, do not make paid calls.

## 8. Overnight execution

After Fable's short review, start implementation immediately.

1.  Prioritize P0, P1 and P2.
2.  Complete a coherent feature before starting another.
3.  Make small, reversible changes.
4.  Add regression tests for material fixes.
5.  Run focused tests after each change.
6.  Run relevant full suites at the end.
7.  Run browser/end-to-end tests for the real user workflow.
8.  Update the existing findings register and implementation log if
    present; do not create competing tracking systems.
9.  Record changed files, decisions, test output and actual API cost.
10. Leave the worktree recoverable.

Do not weaken tests, hide failures, mark expected failures as passed
without fixing behaviour, silently change ADRs, create fake demo
functionality or stop after producing a plan.

If blocked, record why and continue with the next safe independent task.

Stop for destructive/irreversible operations, external data transfer,
unapproved paid spending, migrations, deployments, push/merge or
architectural replacement.

## 9. Independent review after implementation

Ask Fable 5.2 to perform a **read-only review** of the actual diff and
test evidence.

Review correctness, architecture fit, regression coverage,
privacy/security, error handling, browser behaviour, maintainability and
remaining demo risks.

The implementation agent must not mark its own work independently
VERIFIED. A finding is VERIFIED only after its stated acceptance test
passes and evidence is recorded.

## 10. Morning handover

Provide: 1. Branch and HEAD. 2. Remaining uncommitted changes. 3. What
was implemented versus merely verified. 4. Exact changed files. 5. Test
commands and actual results. 6. Browser/end-to-end results. 7. Failures
and skipped tests. 8. Actual provider/model/API spending. 9.
Security/privacy findings. 10. Fable's independent verdict and
disagreements. 11. Exact Windows launch instructions. 12. Synthetic-data
demo script. 13. Remaining P0/P1 blockers and next steps.

Final status must be: - **PASS** --- verified for the explicitly stated
demo scope. - **PARTIAL** --- useful work completed, blockers remain. -
**BLOCKED** --- a critical issue prevents a safe working demo.

Do not claim the commercial product is finished.

## Final instruction

Inspect the worktree. Protect existing changes. Get Fable's short
independent review. Then **implement, test, review and prepare the
demo**.

The deliverable is working software with evidence---not another plan.
