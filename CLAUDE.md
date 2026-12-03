# CLAUDE.md

## Engineering playbook (read first, since 30 Nov 2026)

Auditor AI is Zeina's startup, not only a course project. Security, privacy, reliability,
financial accuracy and usability are non-negotiable.

- Before any coding work, read `ENGINEERING_PLAYBOOK.md` at the repository root, in full.
- Work only on the first stage of its ledger (section 3) that has no accepted PASS. Never
  skip a gate, and never mark a stage PASS yourself: a separate reviewer verifies it and
  Zeina accepts it.
- Follow its security rules (section 2), its budget and API policy, and each stage's
  acceptance criteria. Evidence goes in `docs/engineering/evidence/`, sanitized.
- Everything below still applies. Where this file or `docs/plan.md` disagrees with the
  playbook, follow the stricter rule and tell Zeina; do not settle the conflict yourself.
- Only Zeina changes the playbook's gates or its ledger.

## Where things are

Read what the task needs, not all of it. Nothing below is loaded by itself.

| For | Read |
|---|---|
| The gates, the security rules, the budget | `ENGINEERING_PLAYBOOK.md` |
| The orders for the overnight run (Zeina, 1 Dec 2026) | `docs/engineering/OVERNIGHT_IMPLEMENTATION_DIRECTIVE.md` |
| What is wrong, each finding's status, the steps and their order | `docs/engineering/REVIEW_FINDINGS.md` |
| What was changed and run, by date | `docs/engineering/IMPLEMENTATION_LOG.md` |
| A stage's or a run's report, for review and acceptance | `docs/engineering/evidence/` |
| Fable's technical assessment of the whole product (1 Dec 2026), its critical path and milestones | `docs/engineering/FABLE_ASSESSMENT_2026-12-01.md` |
| The product's steps and their order | `docs/plan.md` |
| Why a design is as it is | the ADR named in "Layout" below, in `docs/adr/` |
| The design, the threats, the known failures | `docs/architecture.md`, `docs/threat-model.md`, `docs/failure-matrix.md` |
| History, not instructions | `docs/roadmap.md`, `docs/week-plan.md`, `docs/increments/`, `docs/project-brief.md` |

- Every session that changes anything adds one entry at the end of the implementation log.
  A finding's status changes only in the register, under the register's own rules.
- Where these documents disagree, the register lists it (F-27, F-37 to F-42). Until Zeina
  rules, the stricter rule applies.

## Project context

Read `docs/project-brief.md` for background and decision history; where it
disagrees with the repo, the repo wins.

**Auditor AI** is an agentic system that turns a client's trial balance (TB)
into draft **full IFRS** financial statements for small accounting/audit firms
in Lebanon (full IFRS is the framework adopted there). TBs arrive as Excel/CSV
exports; account names are Arabic, French, English or mixed; charts of accounts
are client-specific; amounts are often dual currency (LBP/USD). The system
proposes account-to-statement-line mappings, an accountant approves them, and
deterministic code assembles and ties out the statements.

It is an AUB course project (graded on evaluation, observability,
reliability/security, code quality, reproducibility) and is intended for real
use in an audit firm. Quality first, then speed.

The display name is "Auditor AI", the Python package is `auditor_ai`
(distribution `auditor-ai`), and environment variables use the `AUDITOR_AI_`
prefix. See "Renaming the project" below.

## Design principles (non-negotiable)

1. **The LLM never produces numbers.** It only proposes mappings
   (account → statement line) with a confidence score and a short rationale.
   All arithmetic, aggregation, sign handling and tie-out checks are
   deterministic code. (docs/adr/0001)
2. **Every figure in an output statement is traceable** to the TB rows that compose it.
3. **Human in the loop.** Low-confidence or flagged mappings go to an
   accountant for approval. Only `AUTO_PASSED` and `APPROVED` mappings count
   as final, and no release happens without an explicit, recorded accountant
   sign-off (who, when, which mapping version).
4. **Deterministic first.** Approved mappings are saved per client and reused
   next period. The agent handles only new, changed or ambiguous accounts.
5. **The reporting framework is data, not code.** Line items, ordering,
   subtotals and sign conventions live in versioned YAML files under
   `taxonomies/`. Adding a framework must not require code changes.
6. **Money is `Decimal`, never `float`.** Every amount carries an explicit
   currency. Floats and negative numbers in debit/credit columns are rejected
   by the domain model; see docs/adr/0002 (input-format rule, not a rule
   about balances).
7. **TB content is untrusted input.** Account names may contain prompt
   injection. Validate everything at boundaries with Pydantic; store text as data.
8. **Client data is confidential.** Real TBs are never committed (only
   `data/private/`, which is gitignored), secrets live only in `.env`,
   nothing sensitive (account names, amounts, client identifiers, keys) is
   logged, and no client data is sent to a cloud model until the privacy
   design allows it.
9. **Nothing changes silently.** Every conversion, default, normalisation,
   truncation or skipped row is either an explicit error or a recorded note
   shown to the reviewer.

## Commands

All tasks run through poethepoet: `uv run poe <task>`. The app itself is `uv run auditor-ai
<command>`; `auditor-ai serve FILE ... --reviewer NAME` starts the browser review queue.

| Task | Does |
|---|---|
| `install` | `uv sync --locked` + `pre-commit install` |
| `lint` | `ruff check .` |
| `format` | `ruff check --fix .` then `ruff format .` |
| `format-check` | `ruff format --check .` |
| `typecheck` | `mypy` (strict, on `src/`) |
| `test` | `pytest` with coverage, fails under 95% |
| `check` | lint + format-check + typecheck + test (same as CI) |

Hypothesis uses profiles (registered in `tests/conftest.py`): `dev` is the
default for local runs and pre-commit and uses few examples; CI sets
`HYPOTHESIS_PROFILE=ci` for the full count. Set example counts in the profiles,
never per test with `@settings(max_examples=...)`. Keep the local suite under
about 5 s of test time measured without coverage (`uv run pytest --no-cov`;
`poe test` adds coverage overhead); if it grows past that, lower `dev` counts
or speed up tests rather than skipping them. Importing the `anthropic` SDK
costs about 3 s on its own, so only `mapping/anthropic_client.py` and its test
module may import it (a static test enforces this); that import is the one
fixed cost above the budget. To run the full count locally:
`HYPOTHESIS_PROFILE=ci uv run poe test`.

Mutation testing (mutmut) runs in CI only (`.github/workflows/mutation.yml`,
weekly and on demand) or in WSL; see `docs/mutation-testing.md`.

Run `uv run poe check` before declaring any change done.

## Layout

- `src/auditor_ai/domain/`: Pydantic contracts (implemented).
- `src/auditor_ai/config.py`: all configuration (implemented). Read settings via `get_settings()` only.
  `AUDITOR_AI_LLM_BACKEND` (`none` default, `local`, `anthropic`) selects the model backend;
  the `AUDITOR_AI_LOCAL_LLM_*` settings describe the local server (ADR 0006).
- `src/auditor_ai/netguard.py`: `host_kind(url)`, the host guard (loopback, private, public,
  name, invalid) from the URL text alone; never resolves a name.
- `src/auditor_ai/taxonomy/`: taxonomy models and YAML loader (implemented).
- `src/auditor_ai/mapping/`: chart rules (loaded from `taxonomies/charts/`), triage,
  `MappingProposer`, saved per-client mappings and their `prior_year` reuse,
  the LLM agent (`agent.py` over the `LLMClient` seam in `llm.py`), the local
  model client `local_client.py` (`LocalClient`: the production path, standard
  library, one request per batch, refuses non-local hosts), the backend factory
  `factory.py` (`make_llm_client`, the only place that picks a client; imports the
  adapter lazily), and the Anthropic adapter `anthropic_client.py` (synthetic data
  and evals only; off unless `AUDITOR_AI_CLOUD_LLM_ENABLED=true` and
  `AUDITOR_AI_LLM_BACKEND=anthropic`) (implemented).
- `src/auditor_ai/statements/`: builder, release gates, release pipeline (implemented).
- `src/auditor_ai/assistant/`: questions about one engagement's figures (ADR 0011).
  `tools.py` the five read-only lookups (all arithmetic is here, in `Decimal`), `grounding.py`
  the check that every figure in an answer was looked up, `coordinator.py` the three
  specialists, the routing, the handoff and the action log, `engagement.py` the frozen
  snapshot they read. Nothing in it writes; `ACCOUNTANT_ONLY` names what stays with the
  accountant. `web/asking.py` is its page side (`POST /api/ask`, `GET /api/ask/record`).
  `poe eval-assistant` runs the ten scenarios of `evals/assistant.py` (implemented).
- `src/auditor_ai/web/history.py`: the firm's signed periods and one of them read back from
  the release store (`GET /api/history`, `GET /api/history/{client}/{period_end}`), read-only,
  with or without an open review; drawn by the same statement renderer as the open review.
  Also Home's listing (`GET /api/home`: clients newest activity first, the folder of the
  firm's files) and the two sides of the engagement file (below).
- The engagement flow (ADR 0013): the page opens on **Home**, an engagement is created once
  (`POST /api/engagement/open`), and the trial balance is imported inside it.
  `src/auditor_ai/web/engagements.py` holds the open engagement (`open-engagement.json` in the
  private folder), its rules (a known client keeps its code; a new code is lowercased and
  refused when it belongs to another client; the period starts before it ends and is not
  already signed), `next_period` for "Start next period", and the remembered "Prepared by"
  (`prepared-by.txt`). `Workspace.engagement` is the one open in this run; one left open by
  an earlier run waits on Home (`Workspace.waiting`). `POST /api/upload` reads an
  `ImportForm` (the file's options, and the period and the currency confirmed on the import
  screen) and takes the client and the preparer from the open engagement, never from the
  request.
- The period (ADR 0015): `src/auditor_ai/ingest/period.py` reads it from the rows above the
  column titles, the worksheet name and the file name, by plain code, and proposes nothing
  when they disagree. `src/auditor_ai/web/period.py` builds what the import screen shows for
  each worksheet (`POST /api/upload/preview`), compares it with the period an engagement
  already has ("Start next period"), and reads and checks again the two typed fields the
  import sends. `tests/typed_dates.json` is the one table of typed dates.
  `POST /api/trial-balance/replace` throws the review away and keeps the engagement;
  `POST /api/engagement/close` is "Home". `serve FILE` is unchanged and has no Home.
- The engagement file (ADR 0014): `src/auditor_ai/review/package.py` packs one signed period
  as `<client code>-<period end>.auditorai` (the three files of the release folder and a
  manifest) and checks one that comes in (`unpack`, then `verify`, six checks in order;
  nothing is written under the private folder before the last one). `ReleaseStore.files` and
  `ReleaseStore.adopt` are the store's two additions; the store stays append-only.
  `GET /api/history/{client}/{period_end}/file` is "Save a copy",
  `POST /api/engagement-file` is "Open an engagement file".
- `src/auditor_ai/ingest/`: safe CSV/Excel reading into a `TrialBalance` with notes (implemented).
  `preview.py` describes every worksheet for the import screen (`POST /api/upload/preview`).
  `content.py` reads a worksheet by what its columns hold and proves the reading with the
  unchanged loader (`loader.load_sheet`); `web/reading.py` turns that into what the screen
  states, chooses the worksheet and proposes the currency (ADR 0016, superseding decisions 1
  and 2 of ADR 0012).
  `validate.py` holds the checks kept apart from finding the columns (ADR 0019): the rows
  that may be summary accounts, which only the reviewer's answer leaves out
  (`IngestOptions.summary_accounts`, `--summary-accounts`), and a balance column compared
  with the debit and credit read beside it. The loader calls them, so every path does.
- `src/auditor_ai/reconcile/`: `auditor-ai reconcile FILE --period-end YYYY-MM-DD` imports a
  file the way the import screen does, then proves the import equals the file. `source.py`
  reads the raw cells a second time and `check.py` compares; neither may import
  `auditor_ai.ingest` (a static test enforces it). `command.py` prints PASS or FAIL, counts
  and failure categories only, and writes the full report under `out/private/` (implemented).
- `src/auditor_ai/export/`: Excel export with formula-injection defence (implemented); PDF planned.
- `src/auditor_ai/web/`: the browser review queue over `ReviewSession` (ADR 0007): `queue.py`
  view models (amounts as strings), `events.py` in-memory audit log, `app.py` the FastAPI
  routes (per-run token + origin check on every `/api` route), `server.py` the uvicorn
  runner (loopback only, access log off), `static/` the page (no framework, CSP-clean).
- `src/auditor_ai/review/`: the review session, the terminal review screen, the sign-off
  record and the release store (statements JSON plus sign-off YAML, append-only).
- `src/auditor_ai/review/signoff.py`: `finalize_sign_off`, the saving half of a sign-off,
  shared by the terminal and the browser; the only path that writes a release.
- `src/auditor_ai/cli.py`: the `auditor-ai` command (`ingest`, `run`, `review`, `serve`). Only
  `review` signs off and saves; `run` reports and exports a DRAFT.
- `src/auditor_ai/observability/`: stdlib only (ADR 0008). `metrics.py` (`BatchMetrics` per
  model request, `RunMetrics` per agent run: p50/p95 latency, tokens, tool failures, cost in
  `Decimal`), `log.py` (`get_logger()`, the `auditor_ai` JSON logger; `ALLOWED_KEYS` is the whole
  vocabulary a line may carry and the formatter drops every other key), `pricing.py` (the token
  price table). The agent records the metrics; the CLI prints the summary line and writes
  `--metrics-out`; the eval runner and `GET /api/metrics` reuse them. Never log through anything
  else, and never add a key that could hold an account (implemented).
- `taxonomies/`: framework YAML (`ifrs_full.yaml`, status `DRAFT` until an
  accountant reviews it). Full IFRS only; see docs/adr/0003. Chart-of-accounts
  rules live in `taxonomies/charts/<name>.yaml` (`lebanese.yaml` first) and
  are loaded by `ChartRules.load`; a new chart is a new file, not code.
- `tests/unit/`, `tests/integration/`: pytest.
- `src/auditor_ai/evals/`: metrics, clients and the `auditor-ai-eval` runner (`poe eval`
  runs the oracle). Tests and evaluations only, like `synthetic`; production never
  imports it. `evals/`: the evaluation README; `evals/results/` is gitignored.
- `data/synthetic/` (committed, fabricated only), `data/private/` (gitignored).
- `docs/`: architecture, ADRs, failure matrix, threat model.
- `docs/roadmap.md`: ordered build steps with "done when" criteria and open
  domain questions. Work on the next planned step; update its status when done.

## Conventions

- Type hints everywhere; `mypy --strict` must pass. `Decimal` for money, always
  with a currency.
- Small, focused functions.
- Every new behaviour ships with tests.
- Every discovered failure becomes a regression test **and** a row in
  `docs/failure-matrix.md`.
- **Ask before adding any dependency** (runtime or dev).
- Domain models are frozen and use `extra="forbid"`.
- Never hardcode the display name; read `get_settings().app_name`.
- Tests use synthetic data only.
- Commits: Conventional Commits, atomic. No AI attribution in commits or PRs.

## Working rules

- The LLM never sees amounts either: the payload per account is exactly
  `{code, name, balance_side, currency}`.
- Approved dependencies so far: `fastapi`, `uvicorn`, `xlrd` (runtime), `httpx`, `playwright`,
  `types-xlrd` (dev).
  Anything else still needs Zeina's decision.
- Nothing under `data/private/`, `evals/results/` or `.env` is ever committed,
  read into a prompt, or logged.
- No paid API call during a build. The Anthropic adapter is for synthetic data
  and evals only; real client TBs go through a local model (Ollama) only, and
  the host guard refuses non-loopback, non-RFC-1918 URLs.
- Paste the pytest summary line; never write "tests pass". Red → green: paste
  the failing line, then the passing line.
- Smallest diff that works; no "while I was here" refactors.
- Unknowns become numbered `ASSUMPTION-n` lines with a fail-closed default;
  continue with the steps that don't depend on them.
- If a step fails three times, write what was tried, revert that step's
  files and move on.
- Keep docs short; the professor reads them.
- The plan is `docs/plan.md` (29 Nov; `docs/week-plan.md` is historic). Sessions start with
  "Read CLAUDE.md and docs/plan.md. Do Step N."; a step is done when its "Done when" lines
  hold and `uv run poe check` and `uv run poe check-browser` are green.

## Git workflow

- **Never push to `main`.** Every change goes through a branch, a PR into
  `main`, and green CI before merging. Branch protection is not enforced yet
  (it needs GitHub Pro on a private repo), so this is a convention to follow
  without exception until it is.
- **Commit small, push at once.** One commit per finished behaviour (its test
  and its code together), as soon as `uv run poe check` is green. Push the
  feature branch right after every commit, without asking. The message is a
  Conventional Commit that says what changed and why in plain words
  (`fix(web): change-line picker has no default selection`), never "wip",
  "update" or "fixes". No empty commits and no splitting one change into
  several commits to raise the count.
- **PRs and merging.** Claude may open a PR and merge it, but must ask Zeina
  first every time and wait for her yes; if she says no, it stops. Merge only
  when every CI check is green, using a merge commit
  (`gh pr merge <n> --merge`). Claude still never pushes to `main` directly,
  and never adds an attribution line (no Co-Authored-By, no "Generated with").
- **Dependabot PRs are never merged.** Zeina must be the only commit author.
  For each Dependabot PR:
  1. redo the same version bump in Zeina's own commit, on a branch;
  2. open her own PR for it;
  3. close the Dependabot PR with a comment linking the replacement PR.

## Zeina's machine

- **Ask before installing anything on Zeina's machine.** This includes WSL
  and temporary installs, such as a binary downloaded to `/tmp`, a tool run
  through `uvx`, or a Python fetched by uv outside the project. Project
  dependencies already approved and added with `uv add` are not new installs.

## UI rules: the user is an accountant, not an AI or software person

The person operating the web UI is an accountant at an audit firm. They know debits, credits,
IFRS line items and materiality. They do not know what a model, a confidence score, an agent,
a token or a terminal is. Every screen must be usable by them with no training and no terminal.
Apply these rules to every change under src/auditor_ai/web/ and static/.

1. Words on screen are accounting words, never AI or developer words.
   - Never show: agent, proposer, confidence, conf, triage, flag, unproposed, auto-pass,
     threshold, token, session, increment numbers, command names, file paths, stack traces.
   - Use instead: "Suggested by AI", "Sure / Fairly sure / Unsure", "Why this needs your check",
     "No suggestion yet", "Accepted automatically", "Goes to (statement line)".
   - Never show a raw decimal score (0.90). Map it to the three words above; the number stays
     in the API and the audit trail only.
   - No notes to the developer on screen ("arrives with increment 5b"). If a feature is not
     built, the section is hidden.
   - Why: a reviewer only trusts a suggestion they understand in their own terms. Unclear
     labels lead to approving everything or rejecting everything, and both defeat the review.

2. Every status says what the user must do and why.
   - Do not repeat one chip ("Needs review") on every row; a column with the same value on
     every row carries no information.
   - Show the reason per row in plain words: "AI unsure", "New account" (no saved mapping),
     "Large balance" (above materiality), "Breaks a rule: <rule in words>".
   - If a sure suggestion was not accepted automatically, say why in one line.
   - Each screen has one sentence at the top saying what to do here.

3. Errors are written for the accountant.
   - Say what happened, whether their work is saved, and the one action to take
     ("Connection lost. Your work is saved. Retry").
   - Never mention commands, servers, ports or exceptions. The technical detail goes to the
     log (without account data), not the screen.

4. Reviewing must be fast without becoming blind approval.
   - Group rows by statement line, with one "Approve group" button per group. Why: accountants
     read by statement line, so a misplaced account stands out inside its group.
   - Rows the AI is unsure about, and rows that break a rule, are pinned at the top and are
     excluded from group approval; each needs an individual decision.
   - A header checkbox selects all visible rows. Bulk actions are visible buttons, not
     keyboard-only.
   - The audit trail records group approval as a different event from individual approval.
   - Do not build "Approve all auto-passed": AUTO_PASSED is already final for the gates
     (see the ADR).

5. Minimal layout.
   - The table has five columns: Code, Account, Amount, Goes to, Why this needs your check.
   - No Class column and no Side column: the code and the Dr/Cr prefix already show both.
   - Certainty is one coloured dot plus its word in the detail panel, not a number and a bar.
   - The keyboard legend lives behind a "?" button, not in the footer.
   - One primary button per screen. No element without a job; when unsure, leave it out.
   - Colour is used for meaning only (unsure, rule broken, done), never decoration.

6. The trial balance is uploaded in the browser, never passed in a terminal.
   - The program opens on Home (the firm's clients and signed periods). "New engagement" asks
     once for the client and the preparer (the code is suggested from the name), and for no
     date and no currency. The trial balance is then imported inside the open engagement, in
     Data: drop or choose the file, click "Check the file". The next screen states what was
     read and proven, one line each with "Change": the worksheet, the period, the currency,
     the columns, and what was checked (debits equal credits, summary accounts, the totals
     row). Import is ready; a part opens only for what could not be proven (ADR 0015, ADR
     0016). The file's form never asks for the client or the preparer again.
   - The upload endpoint reuses the existing ingest checks unchanged (10 MB cap, csv/xlsx
     only, zip-bomb check, formulas never evaluated) and keeps the loopback-only bind, the
     per-run token and the CSP. Why: an endpoint that accepts a file is new attack surface.
   - It ships with its own tests, a threat-model section and a failure-matrix row.
   - While the model works, show progress in words ("Classifying accounts, 12 of 19"), never
     an empty table.
   - Ingest errors are shown with the row number and what to fix in the file.

7. The explanation shown to the user must match the data.
   - A rationale must not name a different class, side or code than the row has. A rationale
     that does is not shown, and the row goes to individual review.

8. Check before calling UI work done.
   - Read every string on the changed screen and ask: would an accountant who has never heard
     of AI understand this and know what to do next? If not, rewrite it.
   - A browser test covers the full path with no terminal step: upload, review, approve a
     group, sign off.
   - None of this weakens a gate, validator or existing test.

## Renaming the project

In code, the display name ("Auditor AI") is defined **only** in
`src/auditor_ai/config.py` (`Settings.app_name` default); code reads it via
`get_settings().app_name`. In prose it appears in `README.md` (title and
intro), this file, and `docs/architecture.md`.

Also outside the code: an optional `AUDITOR_AI_APP_NAME` override in your local
`.env`, the GitHub repository name, and the local folder name. Renaming the
package `auditor_ai` or the `AUDITOR_AI_` env prefix is a separate, larger
change (imports, `pyproject.toml`, `uv.lock`, `.env.example`, tests).

## Rules before you write code

Treat rework as money out of your own pocket. A bad assumption costs you, a
pointless question costs me.

### 1. Look it up yourself

Start with the code, the tests, the config and the dependency files. Anything
you could find in sixty seconds of looking isn't a question, it's homework.
Don't ask me which test framework we use, what language version we're on, how
we handle errors, how the folders are laid out, or whether some abstraction
already exists. Do flag it if the codebase disagrees with itself.

### 2. Hand me this, then stop

**Goal.** Restate the job in your own words, one paragraph, including the bar
you'll judge your own work against. If you've misread me, here is the cheapest
place in the project to find that out.

**Blocking questions, 0 to 3.** Only raise something where a wrong answer means
binning work rather than tweaking it. Attach your recommended answer to each
one so I can just say "yes to all". Don't ask open questions when you could
propose something instead. Nothing truly blocking? Say zero.

**Assumptions.** Numbered, concrete, provably wrong. "Inputs stay under 10k
rows and fit in memory" qualifies. "The code should be maintainable" doesn't.
Cover the ones this task actually touches:

- Data: shape, volume, how much you trust it, encoding, what broken input
  looks like
- Failure: timeouts, half-finished writes, a 500 from downstream; retry, crash
  loudly, or degrade
- Boundaries: who calls it, what's public versus internal, what you can't break
- State: concurrency, idempotency, transactions, ordering
- Environment: runtime version, deploy target, what it's allowed to talk to
- Scope: what you're skipping on purpose, what you're leaving as a TODO
- Testing: what gets covered, what doesn't

**Plan.** Which files you'll touch or add, the important signatures, and the
order you'll go in. Where you picked one real option over another, name the
loser and give me a clause on why.

Explain the plan in simple terms. I must be able to defend every line in my
demo.

Now wait. Don't start.

### 3. Match the effort to the damage

A typo, a rename, twenty lines with one obvious right answer: just do it.
"Just do it" means write the code, commit it with a clear message and push
the branch (see Git workflow); no approval needed for the commit message.

A new module, a schema change, deleting things, or anything touching
money/Decimal math, the builder, release gates, triage rules, or ingest of
untrusted files: everything above, and doubt yourself harder than usual. Never
weaken a gate or a test to make something pass.

### 4. Once I say go

Build the plan I approved. If you hit something that proves an assumption
wrong, or the plan doesn't hold up against the real code, stop and say so.
Don't invent a different design on the quiet, and don't keep building
something you've already decided is wrong.

When done, show: `uv run poe check` passing (tests, ruff, mypy, format
check), and a short summary of what changed and why.

## Advise Zeina, never stay silent

Zeina relies on Claude as her advisor for the whole project, not only as the builder of the
current task. Why: a session that only answers the question asked lets known problems and
better methods go unmentioned until the demo.

**Before starting a task.** If a better way exists to reach the same goal than the one asked
for, say so first, in one or two lines, then wait for her choice. "Better" means a measurable
gain: higher accuracy, fewer steps for the accountant, less build time, lower risk.

**At the end of every reply that did work.** Add a section titled "Better ways". Put in it
anything that would make the project substantially better, from two sources:
1. what you saw in the repo while working (a weak design, a risk, a missing test, a slow path);
2. what you know in general, even when nothing in the repo points to it: tools, skills,
   plugins, Claude Code features, libraries, model techniques and engineering practices that
   are widely used and documented to give better results for this kind of work.

For each item give: what is weak or missing, why it matters, the fix, the effort, your
recommendation, and one of "checked in the repo" or "general knowledge, not checked".
Three items at most, the most valuable first.

If nothing clears the bar, write "Better ways: none this time" and name what you checked.
Do not invent an item to fill the section: a weak suggestion costs her time.

Say it, do not do it: the scope rules above still apply, so an item is built only after
Zeina says yes.
