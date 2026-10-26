# Evaluation

Status: **implemented for the synthetic set** (roadmap step 7). Code lives in
`src/auditor_ai/evals/`; like `auditor_ai.synthetic`, production code never
imports it (a static test enforces this).

## One command

```sh
uv run poe eval                                   # oracle: harness check, no model, zero cost
uv run auditor-ai-eval --client anthropic         # cloud model (needs AUDITOR_AI_CLOUD_LLM_ENABLED=true)
uv run auditor-ai-eval --client local --base-url http://localhost:11434/v1 --model <name>
```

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
| Rare-line accuracy | The same on lines that two or fewer accounts map to across the whole set, where errors concentrate. |
| Review rate | Share of proposals a human must act on: `NEEDS_REVIEW`, or still `PROPOSED` because triage could not match the account. Every agent proposal carries the first-sight flag, so this is 100% by policy. |
| Review rate for cause | Share flagged for a reason other than first sight: a rule violation, low confidence, a contra balance, a material balance. This is what the policy would send to review if first-sight review were dropped. |
| Undetected errors | Wrong proposals nothing but the first-sight flag would stop: triage found no other reason and the gates cannot catch a misclassification that keeps the balance sheet balanced. Target 0. |
| Unproposed | Accounts the proposer gave nothing for (a failed batch). |
| Calibration | Accuracy per confidence bucket (0-0.5, 0.5-0.7, 0.7-0.9, 0.9-1.0). |
| Truth through gates | How many fixtures release from their own truth; the two-currency fixture is blocked by design (ADR 0004). |
| Tokens, cost, latency | Per fixture and in total. Every request that left the process is charged: the usage the provider reported (recorded before the answer is judged, so a refused, truncated or malformed answer still counts), or, when nothing came back, the worst case of the output limit plus a generous input estimate; `estimated_requests` says how many were charged that way. `thinking_tokens` is the reasoning share of the billed output. Cost uses `PRICES_PER_MILLION` in `evals/clients.py`; an unknown model gets no cost, never a guess. |

## Clients

- **oracle**: answers from the truth. Validates the harness (100%, zero
  undetected errors) and gives the cost floor.
- **anthropic**: the cloud adapter behind the cloud switch.
- **local**: any OpenAI-compatible endpoint (Ollama, llama.cpp, vLLM) through
  the standard library; nothing leaves the machine when the URL is local.
  This is the privacy comparison: the same metrics, plus cost, tokens and
  latency, for a local and a cloud model.

## Dataset

The committed fixtures in `data/synthetic/` with their `.truth.yaml`
sidecars. Evaluation on real client TBs would run locally from
`data/private/` and keep aggregate numbers only. A development/test split
and the rule-based keyword baseline from the original plan are follow-ups.
