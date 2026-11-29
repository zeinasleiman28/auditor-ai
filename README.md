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

Optional dev tool: [graphify](https://github.com/Graphify-Labs/graphify) builds a local code map for coding agents (`uv tool install graphifyy`, then `graphify update .`); nothing in the project needs it. If you re-run `graphify install --project --platform codex`, delete the `.codex/hooks.json` it writes: its hook does nothing and fails where graphify is not installed.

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

`serve` runs the same pipeline as `review` and then opens the review queue in
your browser ([ADR 0007](docs/adr/0007-web-review-ui-is-a-thin-layer.md)):

```sh
uv run auditor-ai serve data/synthetic/tb_small_usd.csv \
  --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 \
  --currency USD --client demo --reviewer "Your Name" --export out/signed.xlsx
```

It prints one line, `Review queue: http://127.0.0.1:8765/#token=...`, and opens
it (`--no-browser` to only print it). The token after `#` is this run's key: the
page sends it with every request, nothing without it is answered, and the server
listens on this machine only. Keys: ↑ ↓ move, A approve, R reject, E edit (pick a
line, type a note), S skip, Shift+↑/↓ select several, Esc close. The Release
view shows every gate, lists large year-over-year moves to acknowledge, and
enables the sign-off form once everything passes. Signing off saves the
mappings, the statements and the sign-off record exactly as the terminal
`review` does, exports the workbook when `--export` was given, and locks the
session. Stop the server with Ctrl+C; one process serves one trial balance for
one reviewer.

Without a file (`uv run auditor-ai serve`, which is what the desktop launchers under
`scripts/` run) the browser opens on **Home** instead: the firm's clients and signed
periods. **New engagement** creates a client's period once, the trial balance is imported
inside the open engagement, and after the sign-off **Start next period** opens the following
year ([ADR 0013](docs/adr/0013-an-engagement-is-opened-first.md)). A signed period can be
saved as one file and opened on another computer
([ADR 0014](docs/adr/0014-the-engagement-file.md)). The steps are in
[docs/demo.md](docs/demo.md).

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
