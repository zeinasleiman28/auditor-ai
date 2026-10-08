# data/private — NEVER COMMIT CLIENT DATA

This folder is for real client trial balances on your own machine only.
Everything here except this README and `.gitkeep` is gitignored.

- Do not copy files from here into `data/synthetic/`, `tests/` or `evals/`.
- Do not paste client data into issues, PRs, commit messages or logs.
- If client data is ever committed by mistake: stop, do not push, and rewrite
  history (e.g. `git filter-repo`) before the commit leaves your machine. If it
  was pushed, treat it as a data breach and inform the firm.
