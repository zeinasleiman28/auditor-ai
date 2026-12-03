# CLAUDE.md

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
   logged. The mapping agent remains local for real client files. The separate
   browser AI Review chat sends a bounded review context to Anthropic only after
   the reviewer accepts the on-screen disclosure and starts the chat.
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
- `src/auditor_ai/ingest/`: safe CSV/Excel reading into a `TrialBalance` with notes (implemented).
- `src/auditor_ai/export/`: Excel export with formula-injection defence (implemented); PDF planned.
- `src/auditor_ai/web/`: the browser review queue over `ReviewSession` (ADR 0007): `queue.py`
  view models (amounts as strings), `events.py` in-memory audit log, `app.py` the FastAPI
  routes (per-run token + origin check on every `/api` route), `server.py` the uvicorn
  runner (loopback only, access log off), `static/` the page (no framework, CSP-clean).
  Sign-in (ADR 0009, off unless `AUDITOR_AI_AUTH_PROVIDER=supabase`): `supabase.py` the
  Supabase wire (standard library, PKCE, firm functions), `auth.py` sessions, the sign-in
  routes and membership, `firms.py` the audit-firm routes; `supabase/firms.sql` is the
  database side (tables, rules, functions), pasted into the Supabase SQL editor.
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

- The mapping LLM never sees amounts: its payload is exactly
  `{code, name, balance_side, currency}`. The opt-in AI Review chat may see the
  disclosed account balances and deterministic totals, but cannot compute or
  change statement figures.
- Approved dependencies so far: `fastapi`, `uvicorn` (runtime), `httpx`, `playwright` (dev).
  Anything else still needs Zeina's decision.
- Nothing under `data/private/`, `evals/results/` or `.env` is ever committed
  or logged. Data from a private workbook may enter a prompt only through the
  disclosed, explicitly started AI Review chat.
- No paid API call during a build. Real client mapping proposals use a local
  model (Ollama) only; the browser AI Review chat may use Anthropic after
  explicit per-session consent. The local model host guard refuses
  non-loopback, non-RFC-1918 URLs.
- Paste the pytest summary line; never write "tests pass". Red → green: paste
  the failing line, then the passing line.
- Smallest diff that works; no "while I was here" refactors.
- Unknowns become numbered `ASSUMPTION-n` lines with a fail-closed default;
  continue with the steps that don't depend on them.
- If a step fails three times, write what was tried, revert that step's
  files and move on.
- Keep docs short; the professor reads them.
- The week plan is `docs/week-plan.md`. Sessions start with "Read CLAUDE.md and
  docs/week-plan.md. Do Step X."; update the step's status when it is done.

## Git workflow

- **Never push to `main`.** Every change goes through a branch, a PR into
  `main`, and green CI before merging. Branch protection is not enforced yet
  (it needs GitHub Pro on a private repo), so this is a convention to follow
  without exception until it is.
- **Pushing, PRs and merging.** Claude may push a branch, open a PR and merge
  it, but must ask Zeina first every time and wait for her yes; if she says
  no, it stops. Merge only when every CI check is green, using a merge commit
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
"Just do it" means write the code; committing still waits for my approval of
the commit message.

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
