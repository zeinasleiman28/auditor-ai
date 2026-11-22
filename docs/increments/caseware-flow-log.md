# Caseware flow: run log (22 Nov 2026)

Branch `feat/caseware-flow`, cut from `fix/excel-multi-sheet-import` at `273dd60`.
The run was unattended: every choice that was Zeina's is listed under "Decisions taken".

## Steps

| Step | What | Status |
|---|---|---|
| 0 | Make today's work safe | DONE |
| 1 | The firm's home is the first screen | in progress |
| 2 | An engagement is created once, then opened | planned |
| 3 | The trial balance is imported inside the engagement | planned |
| 4 | The engagement file the firm owns | planned |
| 5 | Proof and honest roadmap | planned |

## Step 0

- `uv run poe check` on the uncommitted work: `1860 passed, 27 deselected in 189.63s`, coverage
  99.93%, ruff, format and mypy clean. Nothing under `data/private`, `out/`, `evals/results`
  or `.env` was staged (all four are ignored).
- One commit, `273dd60 feat(ingest): the worksheet and the columns are confirmed before import`.
- Pushed with `-u`: `fix/excel-multi-sheet-import` (first try dropped the connection, second
  succeeded) and `feat/increment-8-deterministic-first` (`c8fff41`).
- Tag `demo-fallback-22nov` on `273dd60`, pushed.
- Browser suite before any change of this run: see "Browser runs".

## Decisions taken

1. **One primary button on Home.** "New engagement" is the primary button. When an engagement
   is already open (unfinished), "Continue" is the primary button instead and "New engagement"
   is shown switched off with the reason, because only one engagement is open at a time
   (ADR 0010) and the screen keeps one primary button (UI rule 5).

## Browser runs

(filled in step 5)
