# Evaluation results

Aggregate numbers only; raw reports stay in `evals/results/` (gitignored). Every row is
reproduced by one command (`src/auditor_ai/evals/runner.py`). Taxonomy `ifrs_full 0.1.0-draft`,
synthetic set of 10 evaluable fixtures, 109 mapped accounts (the prior-year row uses the
two-year pair only: 11 accounts).

| Row | Accuracy | Rare-line acc. | Undetected errors | Abstention | Review load | Unproposed | Latency per batch p50 / p95 (s) | Tokens in / out | Cost (USD) | PROMPT_VERSION | Model tag | `local_llm_api` | Date | Machine |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| oracle (harness check) | 100.0% (109/109) | 100.0% (3/3) | 0 | 0.0% | 100.0% | 0 | 0.00 / 0.00 | 0 / 0 | 0.00 | 3 | oracle | n/a | 2026-11-02 | n/a (in process) |
| prior-year (two-year fixture) | 90.9% (10/11) | n/a (0 rare) | 0 | 0.0% | 90.9% | 1 | n/a (no requests) | 0 / 0 | 0.00 | none | prior-year | n/a | 2026-11-02 | n/a (in process) |
| local: qwen2.5:7b-instruct | pending | pending | pending | pending | pending | pending | pending | pending | 0.00 (local) | 3 | pending: run the commands in `docs/increments/inc4-log.md` | pending | — | Intel Core Ultra 7 155H (16c/22t), 31.4 GB RAM, Intel Arc iGPU (CPU inference) |

Commands: `uv run poe eval` (oracle), `uv run auditor-ai-eval --client prior-year`,
and for a local model the block under COMMANDS FOR ZEINA in `docs/increments/inc4-log.md`
(`--smoke` first, then the full run).

## Reading the table

1. The oracle row proves the harness: a perfect model scores 100% with zero undetected errors,
   and its 100% review load is by design (every agent proposal is reviewed on first sight).
2. The prior-year row is the deterministic baseline a model must beat on a second period: 10 of
   11 accounts reused with no model call; the one unproposed account is the new bank loan, which
   nothing but a human or the agent can map.
3. Review load is the number that becomes accountant time. At 20 seconds per reviewed item (an
   assumption until the firm times it), a load of 100% is about 33 minutes per 100 accounts and
   the prior-year load of 90.9% about 30 minutes.
4. Which local model is good enough for the firm to review from is not known yet: no model was
   pulled when this table was written. The local row is filled by the commands above once
   `ollama list` shows a tag; `--smoke` says first whether the model honours the schema.
5. Local rows cost nothing in money; they cost latency on a CPU-only machine, which the p50/p95
   columns and the machine column make comparable between runs.
