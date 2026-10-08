# Evaluation plan

Status: **planned, not implemented.** No evaluation code exists yet.

## What we evaluate

The system's job is to map TB accounts to statement lines so that the
deterministic assembly produces correct draft statements. The evaluation
measures the mapping step and its end-to-end effect on the statements.

## Dataset

- Trial balances paired with **ground-truth financial statements and
  account-to-line mappings written by accountants**.
- Coverage targets: Arabic, French, English and mixed account names;
  single- and dual-currency (LBP/USD) TBs; client-specific charts that only
  loosely follow the Lebanese chart of accounts; deliberately tricky cases
  (contra accounts, suspense accounts, injection-style names).
- Committed eval data must be **synthetic** (`data/synthetic/`). Evaluation
  on real client TBs runs locally from `data/private/` and only aggregate
  metrics are recorded, never rows.
- Split into a development set (for prompt/rule iteration) and a held-out
  test set (touched only for reported results).

## Metrics

| Metric | Definition |
|---|---|
| Mapping accuracy | Share of accounts whose proposed line equals the ground-truth line (also reported weighted by absolute balance). |
| Statement-line error rate | Share of statement lines whose amount differs from ground truth. |
| % escalated to a human | Share of accounts routed to review (low confidence or flagged). Reported together with accuracy on the non-escalated accounts. |
| Calibration | Accuracy per confidence bucket; does confidence predict correctness? |
| Latency | Wall-clock time per TB (p50 / p95), split by pipeline stage. |
| Cost per TB | LLM tokens and currency cost per TB. |

## Baseline

A **rule-based keyword mapper** (account-code prefixes plus Arabic/French/English
keyword lists, no LLM). Every agent result is reported against this baseline;
an agent that does not beat it on accuracy-at-equal-escalation is not worth its cost.

## Reproducibility

Each run records: git commit, taxonomy version, model id and parameters,
prompt version, dataset version and random seeds.
