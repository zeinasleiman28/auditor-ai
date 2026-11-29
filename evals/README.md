# Evaluation

Status: **implemented for the synthetic set** (roadmap step 7). Code lives in
`src/auditor_ai/evals/`; like `auditor_ai.synthetic`, production code never
imports it (a static test enforces this).

## One command

```sh
uv run poe eval                                   # oracle: harness check, no model, zero cost
uv run auditor-ai-eval --client prior-year        # saved mappings reused on the two-year fixture, no model
uv run auditor-ai-eval --client rules             # saved mappings, then chart rules with one line; no model
uv run auditor-ai-eval --client local --smoke     # two invented accounts: does the model honour the schema?
uv run auditor-ai-eval --client local             # the local model from .env (or --model TAG --base-url URL)
uv run auditor-ai-eval --client anthropic         # cloud model (needs the cloud switch and AUDITOR_AI_LLM_BACKEND=anthropic)
```

Aggregate results per model are kept in [docs/eval-results.md](../docs/eval-results.md).

Each run prints a summary and writes a JSON report to `evals/results/`
(gitignored). The report holds metrics, counts, tokens, cost and latency per
fixture and in total, and what reproduces it: the git commit, the taxonomy
version, the model, the prompt version (`PROMPT_VERSION`), a SHA-256 of the system prompt and a SHA-256 of the truth
files. It never holds account names or amounts, so a report on private data
is safe to keep. The exit code is 1 when any error went undetected.

## What a run does

For every fixture whose truth maps accounts (ingest-error fixtures are
skipped), the runner ingests the file, asks the client for every mapped
account with no saved mappings (this measures the agent alone), triages the
proposals, scores them against the truth, and runs the truth itself through
the release gates.

## Metrics

| Metric | Definition |
|---|---|
| Accuracy | Share of truth accounts whose proposed line is the truth line or one of the fixture's `acceptable` alternatives. |
| Accuracy per split | The same, per evaluation bucket: `dev` (85 accounts) and `held_out` (24 accounts: `tb_ar_mixed_usd`, `tb_xlsx_numeric_codes`, marked `split: "held_out"` in their truth files). The held-out figure is the one to quote; the prompt examples (`taxonomies/prompts/mapping.yaml`) were written without either fixture. |
| Rare-line accuracy | The same on lines that two or fewer accounts map to across the whole set, where errors concentrate. |
| Review rate | Share of proposals a human must act on: `NEEDS_REVIEW`, or still `PROPOSED` because triage could not match the account. Every agent proposal carries the first-sight flag, so this is 100% by policy. |
| Review rate for cause | Share flagged for a reason other than first sight: a rule violation, low confidence, a contra balance, a material balance. This is what the policy would send to review if first-sight review were dropped. |
| Undetected errors | Wrong proposals nothing but the first-sight flag would stop: triage found no other reason and the gates cannot catch a misclassification that keeps the balance sheet balanced. Target 0. |
| Unproposed | Accounts the proposer gave nothing for (a failed batch). |
| Accept on agreement, off / on | Review load as it is (the flag of increment 8 is off and not built), and what it would be if a proposal were accepted without the accountant's look when a second source gives the same line (a chart rule with exactly one line, or the line approved for this client last period) and triage has nothing against it but first sight. With it: how many proposals would be accepted unseen and how many of those are wrong. Computed from the run's decisions in `evals/agreement.py`; no product code reads it. |
| Calibration | Accuracy per confidence bucket (0-0.5, 0.5-0.7, 0.7-0.9, 0.9-1.0). |
| Truth through gates | How many fixtures release from their own truth; the two-currency fixture is blocked by design (ADR 0004). |
| Tokens, cost, latency | Per fixture and in total. Every request that left the process is charged: the usage the provider reported (recorded before the answer is judged, so a refused, truncated or malformed answer still counts), or, when nothing came back, the worst case of the output limit plus a generous input estimate; `estimated_requests` says how many were charged that way. `thinking_tokens` is the reasoning share of the billed output. Cost is `Decimal` from `PRICES_PER_MILLION` in `evals/clients.py` and is written to the JSON as text; an unknown model gets no cost, never a guess; a local model costs 0. The report also records the wire shape (`local_llm_api`) and the machine (`AUDITOR_AI_EVAL_MACHINE`), so latency is comparable. |

## Clients

- **oracle**: answers from the truth. Validates the harness (100%, zero
  undetected errors) and gives the cost floor.
- **prior-year**: no model. The 2024 truth of the two-year fixture is saved as a
  client's mappings and `PriorYearProposer` proposes 2025; the deterministic
  baseline a model must beat on a second period.
- **rules**: no model. Every fixture through the deterministic sources alone: the
  client's saved mappings (the pair's second year), then a chart rule that allows
  exactly one line for the account's class. What they leave is unproposed: the
  share that needs the model or the accountant. The prefix table and the firm-wide
  memory described in `docs/increments/increment-8-log.md` are not built, so they
  are not in this row.
- **local**: the production client (`auditor_ai.mapping.local_client.LocalClient`),
  an OpenAI-compatible or native Ollama endpoint through the standard library. The
  host guard refuses any address outside loopback and RFC 1918 before a request
  is made. `--smoke` sends two invented accounts first and exits 1 if the schema
  is not honoured. This is the privacy comparison: the same metrics, plus cost,
  tokens and latency, for a local and a cloud model.
- **anthropic**: the cloud adapter, synthetic data only, behind the cloud switch.

## Dataset

The committed fixtures in `data/synthetic/` with their `.truth.yaml`
sidecars. Two of the ten evaluable fixtures are held out (`split: "held_out"`):
`tb_ar_mixed_usd` (Arabic, French and mixed names, 18 accounts) and
`tb_xlsx_numeric_codes` (an Excel export, 6 accounts), the two whose shapes are
least like the prompt examples. The runner prints and records accuracy for `dev`
and `held_out` separately (`accuracy_by_split` in the JSON). The split was added on
9 Nov 2026, after the local-model rows in `docs/eval-results.md` were run; their
split comes from the rerun of 11 Nov 2026 (reading note 9 there). Evaluation on real
client TBs would run locally from `data/private/` and keep aggregate numbers only.
The rule-based keyword baseline from the original plan is still a follow-up.
