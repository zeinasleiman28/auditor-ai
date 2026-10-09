# Mutation testing

Line coverage shows that code ran during the tests, not that the tests would
notice if it were wrong. Mutation testing checks the second: mutmut makes small
changes ("mutants") to the code, such as `<` to `<=`, `+=` to `=` or a changed
string, and runs the suite against each one. A mutant the suite still passes
on has **survived**: either a test is missing, or the change makes no
difference (an **equivalent** mutant).

## Scope and how it runs

- **Targets:** the code whose mistakes would reach a statement:
  `statements/builder.py`, `statements/gates.py`, `mapping/rules.py`,
  `mapping/triage.py`. Configured in `[tool.mutmut]` in `pyproject.toml`.
- **Where:** `.github/workflows/mutation.yml` on Ubuntu, weekly and on demand
  (Actions → Mutation testing → Run workflow). mutmut does not run natively on
  Windows, and a full run is too slow for pre-commit or every PR. Locally, run
  it in WSL with `uv run mutmut run`.
- **Pass rule:** the job fails if any mutant is not killed, unless it is listed
  in `.github/mutmut-equivalent.txt` as reviewed equivalent. The job summary
  shows the score, and the full results are uploaded as an artifact.

## Current score

| Date | Mutants | Killed | Survived | Of which equivalent | Score | Score on killable mutants |
|---|---|---|---|---|---|---|
| 2026-10-09 (first run) | 637 | 604 | 33 | 7 | 94.8% | 95.9% |
| 2026-10-09 (after new tests) | 637 | 630 | 7 | 7 | **98.9%** | **100%** |

## What the first run found

26 surviving mutants were not equivalent and now have killing tests
(`test: kill surviving mutants in builder, gates and rules`).

- **A real defect in the tests' reach.** Changing `continue` to `break` in the
  `ties_to_tb` recompute survived. With that change, a mapping for an unknown
  account listed *first* would make the gate skip every later mapping and fail
  a correct statement set. Tests had only put the unknown account last.
- **Thresholds never really exercised:**
  - The YoY tests always passed 0.25, the same as the default, so ignoring the
    argument went unnoticed.
  - The contra-balance check survived `< 0` → `<= 0` / `< 1` and `> 0` → `> 1`
    (zero and sub-unit balances).
  - The materiality check survived `> 0` → `> 1` on the total.
- **Output the accountant or code depends on, asserted only partly:**
  - gate names and details for "no profit link" and "statements not built";
  - the ADR 0004 pointer in the mixed-currency error;
  - account lists joined with ", " and the "-" placeholder in tie-out messages;
  - the exact rule-violation and contra-flag texts.

## Equivalent mutants (reviewed)

| Mutant | Change | Why it cannot be killed |
|---|---|---|
| `builder._Evaluator.amount` 7, 13, 21; `gates._Recompute.amount` 4; `gates.gate_balance_sheet_balances` 21, 29 | `sum(..., ZERO)` → `sum(...)` | The start value becomes `int` 0. It equals `Decimal(0)`, and `Decimal` arithmetic with it gives the same `Decimal` results. |
| `triage.triage` 12 | `flags += [...]` → `flags = [...]` | On that branch `flags` is always the empty list, so both forms give the same list. |

Mutant numbers shift when a function changes. When the job reports an
unexpected survivor, review it: add a test, or record it here **and** in
`.github/mutmut-equivalent.txt` with the reason.
