# Auditor AI

Small accounting and audit firms in Lebanon receive clients' trial balances as
Excel/CSV exports with account names in Arabic, French, English or a mix,
client-specific charts of accounts that only loosely follow the Lebanese chart,
and amounts often in both LBP and USD. Today an accountant maps every account to
a statement line by hand, builds subtotals and ties out the statements, which
takes hours per client and is error-prone. Auditor AI turns a trial balance
into **draft** full IFRS financial statements: deterministic rules and an LLM agent
*propose* account-to-line mappings, an accountant approves them, and plain code
does all the arithmetic, so every figure traces back to its TB rows.

## Open the workbook review app

From the project directory run `uv run auditor-ai`. Your browser opens the upload
screen. Download the sample there, then drop it onto the page or choose it with
the file picker. The sample uses USD and calendar year 2025. Other files use the
current calendar year and their currency column. Choose one or more worksheets,
check the preview and adjust Excel column selections if needed, then click
Import selected sheets. Each sheet gets its own review. Workbook settings lets
you change the year or provide a missing currency.
Account Mapping assigns the main category from the first digit and uses the
longest matching [Lebanese chart code](taxonomies/charts/lebanese.accounts.yaml)
for the subcategory. Name differences and unusual balances appear as warnings.
Missing chart matches need mapping review. If a valid match leaves the
statement section open, choose **Review statement placement** and set the
section in **Edit mapping**. Classes 8 and 9 remain unassigned by default.

Use **Edit mapping** to choose a category or detailed line and change the
subcategory. **Reset to automatic** restores the chart mapping. Overrides save
for the company. Reuse the same **Company ID** across uploads if filenames
change or companies share a display name.

**Balance Sheet** and **Income Statement** unlock when all nonzero posting
accounts have complete mappings. Expand a category to see its subcategories
and expand a subcategory to see its accounts.
Changes are reflected in both statements. This workflow uses local rules and
works without a Claude key. It requires a single reporting currency. An
upload that combines a booked current-year result with open income or expense
balances needs a pre-closing or fully closed trial balance.

Choose **Export to Excel** from either statement to download both draft statements
in one workbook. Expand the grouped rows in Excel to see the accounts.

Stop with Ctrl+C.

## Sign in with Google (optional)

Off by default. When it is on, `uv run auditor-ai` opens a **Continue with Google** page.
Anyone can sign in, but only members of an audit firm can upload to it. The creator of a firm
is its owner and invites colleagues by email address (no email is sent: they see the
invitation when they sign in with that Google account). Each review records the signed-in
email as the reviewer, and each firm's files are kept in `data/private/orgs/<firm id>/`.
Firms, members and invitations are stored in Supabase; trial balances never are
([ADR 0009](docs/adr/0009-sign-in-and-audit-firms.md)).

One-time setup:

1. Create a free project at supabase.com.
2. In Google Cloud Console, create an OAuth client ID (Web application) with the authorized
   redirect URI `https://<project-ref>.supabase.co/auth/v1/callback`.
3. In Supabase, open Authentication, then Sign In / Providers. Enable Google with that client
   ID and secret, and turn off email sign-up.
4. In Authentication, then URL Configuration, set the Site URL to `http://127.0.0.1:8765`
   and add `http://127.0.0.1:8765/auth/callback` to the redirect URLs.
5. In the SQL Editor, paste all of [supabase/firms.sql](supabase/firms.sql) and run it.
6. Add these lines to `.env`. The anon key is under Project Settings, then API. Never use
   the service-role key.

```dotenv
AUDITOR_AI_AUTH_PROVIDER=supabase
AUDITOR_AI_SUPABASE_URL=https://<project-ref>.supabase.co
AUDITOR_AI_SUPABASE_ANON_KEY=your-anon-key
```

Then run `uv run auditor-ai` and open the printed address with `127.0.0.1`, not `localhost`.
While sign-in is on, `auditor-ai serve` refuses to start.

Manual check of the database rules, with three Google accounts A, B and C:

1. A creates a firm and invites B.
2. B accepts and uploads the sample workbook.
3. C sees no firm and no invitation, and cannot open B's review link.
4. A removes B; within a minute B's open review answers "You are not a member of this firm."

## Setup

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 itself.

```sh
git clone <repo-url> auditor-ai
cd auditor-ai
uv run poe install   # sync the locked environment + install git hooks
uv run poe check     # lint, format check, mypy --strict, tests + coverage
```

To run the tool without the git hooks (a firm machine, a fresh clone), `uv sync --locked`
alone is enough: every command below then works with no `.env` present (the agent stays
off until `AUDITOR_AI_LLM_BACKEND` is set). Verified from a fresh clone on 9 Nov 2026
(`docs/increments/finish-log.md`).

## Excel files and Claude setup

The same commands accept Excel 97–2003 (`.xls`), modern workbooks (`.xlsx`),
macro-enabled workbooks (`.xlsm`), and CSV. Supply a trial balance with account
code, account name, debit and credit columns. Use `--currency USD` (or the
applicable currency) if the export has no currency column. For workbooks with
several populated sheets, add `--sheet "Trial Balance"` using the actual tab
name. Recalculate and save formula-based exports in Excel before import.
The reader uses saved values and never runs workbook macros.

To review a workbook from PowerShell, run this from the project folder,
substituting your file, entity, reporting dates, currency and reviewer:

```powershell
uv run auditor-ai serve "data/private/trial-balance.xls" --entity "Sample Trading" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD --client sample --reviewer "Your Name"
```

Workbook checks and manual review work without a key. For the browser's
**AI Review** tab, edit `.env` beside `pyproject.toml` (copy `.env.example` if
needed):

```dotenv
AUDITOR_AI_LLM_API_KEY=your-anthropic-api-key
AUDITOR_AI_CLOUD_LLM_ENABLED=true
```

AI Review uses Claude Haiku 5.5 by default. Nothing is sent just by opening the
tab. Before the first request, the page lists the exact data sent and asks for
consent. It sends up to 200 active account codes, names, balances, mappings,
warnings, reporting period, deterministic totals and chat messages. It does not
send the workbook file, entity name, file name or reviewer name. The chat is
temporary; mapping suggestions are applied only when you click **Apply
suggestion**. The mapping agent's `--agent` cloud path remains a separate
feature and is intended for synthetic data and evals only.

## Checks

| Command | What it does |
|---|---|
| `uv run poe lint` | `ruff check` |
| `uv run poe format` | auto-fix lint issues and format |
| `uv run poe typecheck` | `mypy --strict` on `src/` |
| `uv run poe test` | `pytest` with coverage (fails under 95%) |
| `uv run poe check` | all of the above (what CI runs) |
| `uv run pytest -m browser tests/browser -q` | the Step B4 click-through in a real browser (playwright, chromium); not part of `poe check` or CI. Once: `uv run playwright install chromium` |

The same checks run on every commit (pre-commit, plus a gitleaks secret scan)
and on every push/PR (GitHub Actions, which also runs a Semgrep security scan).

## Usage

```sh
# Read a file and see what was read: rows, totals, every note or error.
uv run auditor-ai ingest data/synthetic/tb_small_usd.csv \
  --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 \
  --currency USD

# Map, triage, gate and report; export a DRAFT when the gates pass. Never signs off.
uv run auditor-ai run data/synthetic/tb_small_usd.csv \
  --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 \
  --currency USD --client sample_sal \
  --mappings my_mappings.yaml --approved-by "Your Name" --export out/draft.xlsx

# The same, then the review screen: decide each flagged mapping, acknowledge
# year-over-year moves, sign off. Saves the mappings, the statements and the
# sign-off record for next period and exports the signed workbook.
uv run auditor-ai review data/synthetic/tb_small_usd.csv \
  --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 \
  --currency USD --client sample_sal --reviewer "Your Name" \
  --mappings my_mappings.yaml --export out/signed.xlsx
```

`my_mappings.yaml` lists quoted `"code": "line id"` pairs; its lines are
recorded as your decisions. Next period the saved mappings propose
themselves, the last signed statements are the prior year for the
year-over-year gate, and `--agent` asks the model about what is left (see
"Run with a local model"). Exit codes: 0 ready or signed, 1 blocked or not
signed, 2 the file could not be read, 3 usage.

## Review in the browser

`serve` runs the same pipeline as `review` and then opens Account Mapping in
your browser ([ADR 0007](docs/adr/0007-web-review-ui-is-a-thin-layer.md)):

```sh
uv run auditor-ai serve data/synthetic/tb_small_usd.csv \
  --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 \
  --currency USD --client demo --reviewer "Your Name"
```

It prints one line, `Review queue: http://127.0.0.1:8765/#token=...`, and opens
it (`--no-browser` to only print it). The token after `#` is this run's key: the
page sends it with every request, nothing without it is answered, and the server
listens on this machine only. Use ↑ and ↓ to move, A to confirm, E to edit,
S to skip, Shift+↑/↓ to select several, and Esc to close.
Use **Export to Excel** on either statement to download the draft workbook. Stop the server
with Ctrl+C. One process serves one trial balance for one reviewer.

The **AI Review** tab can explain mapping and accounting warnings and ask for
missing context. It cannot post journals, change balances or decide accounting
policy. Any mapping suggestion must be explicitly applied by the reviewer.

## Run with a local model

The agent's production path is a model on this machine or the firm's LAN
([ADR 0006](docs/adr/0006-local-model-is-the-production-path.md)); the cloud
adapter is for synthetic data and evals only.

```sh
# Once: install Ollama (https://ollama.com), then pull a model and note its tag.
ollama pull qwen2.5:7b-instruct

# In .env (copy .env.example): select the backend and the tag. No default tag: the
# agent refuses to run without one.
AUDITOR_AI_LLM_BACKEND=local
AUDITOR_AI_LOCAL_LLM_MODEL=qwen2.5:7b-instruct

# Does this model honour the answer schema? Two invented accounts, one request.
uv run auditor-ai-eval --client local --smoke

# Then review with the agent as above:
uv run auditor-ai review ... --agent
```

What never leaves the machine: the model address must be `localhost`,
127.0.0.0/8, ::1, 10/8, 172.16/12 or 192.168/16, checked before any request is
sent, with no override. Account names travel to the local model as data;
amounts never do. The firm's step-by-step page is
[docs/firm-deployment.md](docs/firm-deployment.md); measured quality per model is
in [docs/eval-results.md](docs/eval-results.md).

## What a run measures

When the agent ran, every command ends with one line on stderr:

```
agent: 19 accounts, 18 proposed, 1 abstained, 0 unproposed, p50 0.42s, p95 0.42s, tokens 700/120, tool failures 0, cost 0.0000, trace 3f2a...
```

`--metrics-out PATH` writes the same run as JSON (one record per model request under the
trace id); `AUDITOR_AI_LOG_LEVEL=INFO` shows the records as JSON log lines; the eval report
and `GET /api/metrics` carry the same numbers. No account code, name, amount or client id can
appear in any of them: the log's keys are allow-listed and the records have no field for one.
See [docs/observability.md](docs/observability.md) and
[ADR 0008](docs/adr/0008-observability-without-a-platform.md).

## Status

**Roadmap steps 1 to 9 done.** Implemented: domain contracts,
centralised configuration, CSV/Excel ingest, the taxonomy loader, chart rules
as data, triage, the statement builder, six release gates, the release
pipeline, fabricated trial balances with validated ground truth in
[data/synthetic/](data/synthetic/README.md), saved per-client mappings reused
next period, the LLM mapping agent behind a provider seam with a local model as
the production path (cloud switch off by default), Excel export, the
`auditor-ai` command and the review screen, in the terminal and in the browser, with a recorded sign-off. Tested with 100%
coverage, Hypothesis property tests and mutation testing. Observability is
built without a platform (the summary line, `--metrics-out`, the allow-listed
JSON log, `GET /api/metrics`; see "What a run measures"). Not implemented
yet: PDF export. Run `uv run poe eval` for the
evaluation harness on the synthetic set. See
[docs/roadmap.md](docs/roadmap.md) for the build order,
[docs/architecture.md](docs/architecture.md) for the design and
[evals/README.md](evals/README.md) for the evaluation plan.

Never commit client data. See [data/private/README.md](data/private/README.md).
