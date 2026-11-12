# Auditor AI: trial balance to IFRS statements, with an accountant signing off

**Principle:** The math can't be wrong, and the AI can't be wrong silently.

**0 undetected errors** on 109 synthetic accounts, with a 7B model on a CPU.
Accuracy: held-out 83.3% (20/24), dev 91.8% (78/85), from the 11 Nov rerun.

EECE 503P/798S Agentic Systems, AUB, Fall 2026. Zeina.

## 1. Problem

- Small Lebanese firms build full IFRS statements from each client's trial balance (TB) by
  hand: map every account, subtotal, tie out.
- The input is messy: Excel or CSV, names in Arabic, French or English, a different chart
  per client, LBP and USD.
- A wrong mapping can still balance, so arithmetic alone misses it.

## 2. Users & Current Workflow

**User:** the accountant who prepares the statements and signs them.

| | Steps |
|---|---|
| Today | TB export → map by hand → subtotals → tie-out → statements |
| With Auditor AI | load the TB → review proposed mappings in a queue → gates → sign off by name → Excel |

A keyboard review queue, in the browser or the terminal. Not a chat.

## 3. Agentic Justification

- **Why an agent.** The chart rules limit which lines an account class may map to; choosing
  one of 35 statement lines from a free-text name is left to a model or a human. On the synthetic
  two-year fixture, saved mappings reuse 10 of 11 accounts; the new one needs the model or
  a human.
- **Why it only proposes.** A proposal can be checked, flagged and overruled.

| The model | Deterministic code | The accountant |
|---|---|---|
| proposes account → line, with a confidence and a reason; may abstain | every sum, in `Decimal`; triage; 6 release gates | approves, corrects, signs off |
| sees `{code, name, balance_side, currency}`, never an amount | recomputes every figure along a second path | sees every model proposal once ("first sight") |

Answers are limited to the taxonomy's line ids, then re-checked.

## 4. Architecture

**file → ingest → mapping → triage → review → statements → 6 gates → sign-off**

| Stage | Who | What |
|---|---|---|
| ingest | code | CSV or Excel to a validated TB; every conversion or skipped row is an error or a note |
| mapping | code, then model | saved per-client mappings first; the local model for the rest |
| triage | code | chart rules, confidence, contra balance, materiality: auto-pass or review |
| review | human | approve, correct with a note, reject |
| statements | code | every figure traceable to its TB accounts |
| 6 gates | code | `tb_balanced`, `mapping_coverage`, `mappings_final`, `ties_to_tb`, `assets_eq_liabilities_plus_equity`, `yoy_changes` |
| sign-off | human | who, when, mapping version, SHA-256 of the statements |

The reporting framework is a YAML file, not code.

## 5. Success Criteria & Eval Plan

**Target: 0 undetected errors.** An undetected error is a wrong proposal that only the
first-sight flag would stop.

| Row | Accuracy | Dev / held-out | Undetected errors | Abstention | Review load | Latency per batch, p50 / p95 |
|---|---|---|---|---|---|---|
| Oracle (checks the harness) | 100.0% (109/109) | 100.0% (85/85) / 100.0% (24/24) | 0 | 0.0% | 100.0% | 0.00 / 0.00 s |
| Prior-year mappings, no model | 90.9% (10/11) | 90.9% (10/11) / n/a | 0 | 0.0% | 90.9% | n/a |
| Local qwen2.5:7b-instruct, 5 Nov | 89.9% (98/109) | 91.8% (78/85) / **83.3% (20/24)** | **0** | 1.8% (2/109) | 100.0% | 81 / 124 s (fixture seconds / batches) |
| Local qwen2.5:7b-instruct, 6 Nov rerun | 89.9% (98/109) | 91.8% (78/85) / 83.3% (20/24) | 0 | 1.8% (2/109) | 100.0% | 110.56 / 236.92 s |
| Local qwen2.5:14b-instruct | not run | n/a | n/a | n/a | n/a | 247 s / n/a (partial) |

- 14B: the run exceeded the 40-minute cap (9 of 14 batches done in 2,154 s) and was
  stopped; not scored.
- Set: 10 synthetic fixtures, 109 accounts; 2 fixtures (24 accounts) held out. The split was
  added on 9 Nov, after the 7B rows; its figures come from the 11 Nov rerun. One account
  moves the held-out figure by 4.2 points.
- Review load 100% is by design: about 33 accountant-minutes per 100 accounts, assuming 20 s
  each.
- Confidence is usable for triage: 95.6% right on the 91 proposals rated 0.9 or above.
- Oracle and prior-year rows run in CI. Not yet: a rules-only baseline, a cloud row.

## 6. Real-World Constraints

| Constraint | What the system does |
|---|---|
| Client data cannot go to a cloud API | the local model is the path for client data; the cloud adapter is for synthetic data and evals only, off unless two settings are on |
| A wrong setting must not leak data | the host guard refuses any model URL that is not loopback or a private address, before a request (exit 3); the default backend is `none` |
| The review runs in a browser | loopback only, a per-run token, an origin check |
| Cost | 0.00 USD; the price is time, about 12 to 14 s per account on this CPU |

## 7. AgentOps, Reliability & Security

| Area | Evidence |
|---|---|
| Traces | one record per model request under a trace id: latency, tokens, outcome, retries, model, prompt version |
| Metrics | per run: p50 and p95 latency, tokens, tool failures, cost; in the summary line, a metrics file, the JSON log, `GET /api/metrics`, the eval report |
| No account field in a log line | any key outside an allow-list is dropped |
| Prompt versioning | `PROMPT_VERSION` 3 in every record; eval reports keep the prompt's SHA-256 |
| Failure matrix | 49 rows, each naming its test |
| Threat model | 6 sections, including the LLM boundary and the local web UI |
| Mutation proofs | mutmut 98.9% (630/637, the 7 survivors reviewed as equivalent) on builder, gates, rules, triage, run of 9 Oct; final audit, 11 Nov: 11 hand mutations across its 8 safety rules, each turned a named test red |
| Tests | 1,294, plus 11 in a real browser; 100% line and branch coverage |
| CI | lint, types, tests on Ubuntu and Windows, model-free evals, gitleaks, Semgrep; mutation testing weekly |

## 8. Pilot Evidence

**Every result here is on synthetic data. The firm's real TBs are received; the real-data
run is not done yet.**

| What | True today |
|---|---|
| Data | 14 fabricated TBs with ground truth, one of them adversarial names (prompt injection, a formula, a script tag, a Trojan Source override) |
| Local 7B model | 98 of 109 right, 9 wrong proposals, 2 abstentions, 0 undetected; reproduced on 6 and 11 Nov |
| Dress rehearsal, 12 Nov | 19 accounts proposed in 2 requests of 10 and 9; queue ready in 213 s and 234 s; five refusals reproduced: exit 3 three times (non-local model URL, backend none, busy port), 403 (foreign origin), 401 (no token) |
| Real data | no number on this poster comes from client data |
| Taxonomy | `DRAFT`: no accountant has reviewed the line items yet |

## 9. Roadmap

1. Run the firm's TBs end to end, on the local model only.
2. Accountant review of the taxonomy: `DRAFT` to `REVIEWED`.
3. Rules-only baseline; budget guard and the cloud comparison row.
4. Raw-cell provenance, a persisted review audit log, PDF export.
5. LBP and USD in one set of statements (IAS 21, IAS 29).

---

## Sources

Every number above, with the file and line or the command behind it. Branch
`docs/presentation-day`, 12 Nov 2026. `AUDIT-final.md` is untracked (on Zeina's disk, not in
the repository). The rehearsal numbers are in the PRESENTATION DAY section of
`docs/increments/finish-log.md`, committed on the same branch. The claims were checked
against the repo by a separate read-only pass (`AUDIT-final.md`, "Item 9"): 15 flags, all
corrected here.

| # | Section | Claim | Value | Source |
|---|---|---|---|---|
| 1 | Header, 5, 8 | Undetected errors, local 7B | 0 | `docs/eval-results.md:12` and `:13` |
| 2 | Header, 5 | Accounts in the eval set | 109, in 10 fixtures | `docs/eval-results.md:5`; `uv run poe eval` prints `on 10 fixtures, 109 accounts` |
| 3 | Header, 5 | Held-out accuracy, 7B | 83.3% (20/24), measured on the 11 Nov rerun | `docs/eval-results.md:12`, `:13`, note at `:45-52` (the 7B rows predate the split) |
| 4 | Header, 5 | Dev accuracy, 7B | 91.8% (78/85), measured on the 11 Nov rerun | `docs/eval-results.md:12`, `:13`, note at `:45-52` |
| 5 | Header | The model ran on a CPU | "CPU inference", "no GPU" | `docs/eval-results.md:12`, `:13` (Machine column) |
| 6 | Header | Course and term | EECE 503P/798S, AUB, Fall 2026 | `docs/project-brief.md:31` |
| 7 | 1, 2 | Hand workflow; Excel/CSV; three languages; own charts; LBP and USD | text | `CLAUDE.md` "Project context"; `docs/project-brief.md:27` |
| 8 | 1 | A wrong mapping can keep the balance sheet balanced | text | `docs/roadmap.md:190-193` |
| 9 | 2 | Review queue in the browser and the terminal | text | `docs/roadmap.md:21`; `CLAUDE.md` "Layout" (`web/`, `review/`) |
| 10 | 3 | Statement lines the model chooses from | 35 leaf lines | `uv run python -c "from auditor_ai.taxonomy import load_framework; t=load_framework('ifrs_full'); print(sum(1 for s in t.statements for l in s.lines if l.sign is not None))"` prints 35; `docs/roadmap.md:72` |
| 11 | 3, 5 | Prior-year reuse | 10 of 11 accounts, 90.9%, on the one synthetic two-year fixture | `docs/eval-results.md:11`, note at `:24-26`; `uv run auditor-ai-eval --client prior-year` |
| 12 | 3 | Model payload | `{code, name, balance_side, currency}` | `src/auditor_ai/mapping/agent.py:499-519`; `tests/unit/test_agent.py::test_amounts_never_reach_the_model` |
| 13 | 3 | Answer limited to taxonomy line ids and re-checked; may abstain | text | `docs/threat-model.md:36-40`; `docs/failure-matrix.md` rows 24 and 28 |
| 14 | 3 | First-sight flag on every model proposal | text | `src/auditor_ai/mapping/agent.py:79`; `tests/unit/test_agent.py::test_first_sight_flag_sends_even_a_confident_clean_proposal_to_review` |
| 15 | 3 | Figures recomputed along a second path | text | `docs/failure-matrix.md` row 10 (gate `ties_to_tb`) |
| 16 | 3, 4 | Release gates | 6, named | `src/auditor_ai/statements/gates.py:63`, `:79`, `:101`, `:230`, `:249`, `:281` |
| 17 | 4 | Triage reasons | chart rules, confidence, contra, materiality | `docs/failure-matrix.md` row 8 |
| 18 | 4 | Sign-off record | who, when, mapping version, SHA-256 | `docs/roadmap.md:374-376` |
| 19 | 5 | Definition of an undetected error | text | `evals/README.md:43` |
| 20 | 5 | Oracle row | 100.0% (109/109); 100.0% (85/85) / 100.0% (24/24); 0; 0.0%; 100.0%; 0.00 / 0.00 | `docs/eval-results.md:10`; reproduced 12 Nov by `uv run poe eval` |
| 21 | 5 | Prior-year row | 90.9% (10/11); 0; 0.0%; 90.9% | `docs/eval-results.md:11`; reproduced 12 Nov by `uv run auditor-ai-eval --client prior-year` |
| 22 | 5, 8 | 7B row, 5 Nov | 89.9% (98/109); 0; 1.8% (2/109); 100.0%; 81 / 124 s, computed as per-fixture seconds over batches | `docs/eval-results.md:12` |
| 23 | 5 | 7B row, 6 Nov | same quality; 110.56 / 236.92 s | `docs/eval-results.md:13` |
| 24 | 5 | 14B row | not run; 40-minute cap; 9 of 14 batches in 2,154 s; p50 247 s partial | `docs/eval-results.md:14` |
| 25 | 5 | Held-out split | 2 fixtures, 24 accounts | `docs/eval-results.md:45-46`; `evals/README.md:67-69` |
| 26 | 5 | One account moves held-out by | 4.2 points | `docs/eval-results.md:52-53` (1/24) |
| 27 | 5 | Review load in minutes | about 33 per 100 accounts at an assumed 20 s | `docs/eval-results.md:27-29` |
| 28 | 5 | Calibration | 95.6% on 91 proposals rated 0.9 or above | `docs/eval-results.md:32` |
| 29 | 5, 7 | Evals in CI without a model | oracle, prior-year | `.github/workflows/ci.yml:34-48` |
| 30 | 5, 9 | No rules-only baseline, no cloud row | text | `docs/roadmap.md:323-324`, `:444` |
| 31 | 6 | Local model is the path for client data | text | `docs/adr/0006-local-model-is-the-production-path.md`; `CLAUDE.md` "Working rules" |
| 32 | 6 | Cloud adapter needs two settings | `AUDITOR_AI_CLOUD_LLM_ENABLED=true` and `AUDITOR_AI_LLM_BACKEND=anthropic` | `src/auditor_ai/config.py:47`, `:61-64` |
| 33 | 6 | Host guard, exit 3 | exit 3 | `src/auditor_ai/netguard.py:28`; `docs/failure-matrix.md` row 29; rehearsal of 12 Nov (`docs/increments/finish-log.md`, REHEARSAL TABLE, part c) |
| 34 | 6 | Default backend none | `none` | `src/auditor_ai/config.py:61` |
| 35 | 6 | Loopback, token, origin check | text | `docs/failure-matrix.md` rows 31, 32, 33 |
| 36 | 6 | Cost | 0.00 USD (local) | `docs/eval-results.md:12` |
| 37 | 6 | Seconds per account | about 12 to 14 | `docs/eval-results.md:38-39` (1,353 s for 109 accounts on 5 Nov: 12.4) and `:43` (1,522 s on 6 Nov: 14.0) |
| 38 | 7 | Fields of one trace record | text | `docs/observability.md:11-20` |
| 39 | 7 | Run metrics and where they go | 5 places | `docs/observability.md:22-47` |
| 40 | 7 | Allow-list drops other keys of a log record | text | `src/auditor_ai/observability/log.py:26`; `docs/failure-matrix.md` row 39 |
| 41 | 7 | Prompt version | 3 | `src/auditor_ai/mapping/agent.py:81`; SHA-256 in reports: `evals/README.md:22` |
| 42 | 7 | Failure-matrix rows, each naming a test | 49 | `(Select-String -Path docs\failure-matrix.md -Pattern '^\| *[0-9]+ *\|').Count` prints 49; with `.*test_` added to the pattern, 49 |
| 43 | 7 | Threat-model sections | 6 | `docs/threat-model.md:7`, `:13`, `:23`, `:31`, `:52`, `:91` |
| 44 | 7 | Mutation score | 98.9% (630/637), 7 equivalent, run of 9 Oct; the four files have changed in 4 commits since (11 to 20 Oct) and the document records no later run | `docs/mutation-testing.md:28`, targets at `:12-14`; `git log --since=2026-10-10 -- src/auditor_ai/statements/builder.py src/auditor_ai/statements/gates.py src/auditor_ai/mapping/rules.py src/auditor_ai/mapping/triage.py` |
| 45 | 7 | Final-audit mutations | 11 mutation runs over 8 rules, each red (the audit's verdict line says "ten"; its evidence sections hold 11) | `AUDIT-final.md:117`, `:134`, `:151`, `:162`, `:174`, `:192`, `:203`, `:218`, `:234`, `:253`, `:265` (untracked); the 8 rules: `docs/week-plan.md:936-943` |
| 46 | 7 | Tests | 1,294 passed, 11 deselected | `uv run poe check` on `docs/presentation-day`, 12 Nov |
| 47 | 7 | Browser tests | 11 passed | `uv run pytest -m browser`, 12 Nov |
| 48 | 7 | Coverage | 100.00% (4,435 statements, 968 branches, 0 missed) | `uv run poe check`, the `TOTAL` line |
| 49 | 7 | CI jobs | lint and types, tests on 2 systems, evals, gitleaks, Semgrep; weekly mutation | `.github/workflows/ci.yml:19`, `:34`, `:50-56`, `:80`, `:99`; `.github/workflows/mutation.yml:8` |
| 50 | 8 | Synthetic fixtures; the adversarial one | 14; 4 kinds of name | `(Get-ChildItem data\synthetic -Filter *.truth.yaml).Count` prints 14; `docs/roadmap.md:165-172` |
| 51 | 8 | 7B: right, wrong proposals, abstained | 98, 9, 2 | `docs/eval-results.md:12` (109 − 98 = 11 not right; 2 of them are abstentions, so 9 wrong proposals); accuracy divides by all accounts and an abstained account is not scored as a proposal: `src/auditor_ai/evals/metrics.py:92`, `:144-147`; 91 + 16 = 107 proposals: `docs/increments/finish-log.md:391-392` |
| 52 | 8 | Reproduced | 6 Nov and 11 Nov | `docs/eval-results.md:42-51` |
| 53 | 8 | Rehearsal | 19 accounts, 2 requests (10 and 9), 213 s and 234 s with batches of 10 and a 900 s timeout (the first run, on the defaults, timed out with 0 proposals); five refusals, run by a script with nobody watching | `docs/increments/finish-log.md`, PRESENTATION DAY, Step 2 and REHEARSAL TABLE, part (c) |
| 54 | 8 | The firm's TBs are received | Zeina's statement of 12 Nov | not checked against the disk: `data/private` is never listed; `docs/roadmap.md:324` still says "once they arrive" |
| 55 | 8, 9 | The real-data run is not done | Step C4 "Planned" | `docs/week-plan.md` Status table, row C4 |
| 56 | 8, 9 | Taxonomy status | `DRAFT` | `taxonomies/ifrs_full.yaml:27` |
| 57 | Header | The principle | a design principle, not a measured result | `docs/project-brief.md:35-37` |
| 58 | 3 | What the chart rules do | per chart class: the sections an account may map into, and the exact line only where the chart is unambiguous | `docs/roadmap.md:231-233`; no rules-only baseline is measured (`:323`) |
| 59 | 9 | Roadmap lines | 5 | `docs/roadmap.md:324` (real TBs), `:485-486` (taxonomy review), `:323` and `:444` (baseline, budget guard, cloud row), `:443` and `:352` (provenance, audit log, PDF), `:63-66` and `:473-479` (IAS 21, IAS 29) |
