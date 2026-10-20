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

## Status

**Deterministic core, ingest and synthetic fixtures done (roadmap steps 2
to 4).** Implemented: domain contracts, centralised configuration, CSV/Excel
ingest, the taxonomy loader, Lebanese chart rules and triage, the statement
builder, six release gates, the release pipeline, and a set of fabricated
trial balances with validated ground truth in
[data/synthetic/](data/synthetic/README.md) that one test runs end to end.
Tested with 100% coverage, Hypothesis property tests and mutation testing.
Not implemented yet: the LLM mapping agent, export, review UI, observability. See
[docs/roadmap.md](docs/roadmap.md) for the build order,
[docs/architecture.md](docs/architecture.md) for the design and
[evals/README.md](evals/README.md) for the evaluation plan.

Never commit client data. See [data/private/README.md](data/private/README.md).
