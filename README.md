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

## Checks

| Command | What it does |
|---|---|
| `uv run poe lint` | `ruff check` |
| `uv run poe format` | auto-fix lint issues and format |
| `uv run poe typecheck` | `mypy --strict` on `src/` |
| `uv run poe test` | `pytest` with coverage (fails under 95%) |
| `uv run poe check` | all of the above (what CI runs) |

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
year-over-year gate, and `--agent` asks the LLM about what is left (it
needs `AUDITOR_AI_CLOUD_LLM_ENABLED=true` and a key in `.env`; keep it off
for client data until the privacy design allows it). Exit codes: 0 ready or
signed, 1 blocked or not signed, 2 the file could not be read, 3 usage.

## Status

**Roadmap steps 1 to 9 done.** Implemented: domain contracts,
centralised configuration, CSV/Excel ingest, the taxonomy loader, chart rules
as data, triage, the statement builder, six release gates, the release
pipeline, fabricated trial balances with validated ground truth in
[data/synthetic/](data/synthetic/README.md), saved per-client mappings reused
next period, the LLM mapping agent behind a provider seam (cloud switch off by
default), Excel export, the `auditor-ai` command and the review screen with a
recorded sign-off. Tested with 100%
coverage, Hypothesis property tests and mutation testing. Not implemented
yet: PDF export, a web review screen, observability. Run `uv run poe eval` for the
evaluation harness on the synthetic set. See
[docs/roadmap.md](docs/roadmap.md) for the build order,
[docs/architecture.md](docs/architecture.md) for the design and
[evals/README.md](evals/README.md) for the evaluation plan.

Never commit client data. See [data/private/README.md](data/private/README.md).
