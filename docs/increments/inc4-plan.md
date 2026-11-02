# Increment 4 — the local model becomes the production path

Date: 2026-10-26. Status: PLAN, for Zeina to check before the build prompt runs.

## Why this increment, and why now

- The firm cannot approve sending client data to a cloud API (decided 26 Oct). So today the product **cannot run on a real TB at all**: `auditor-ai run --agent` only works through the Anthropic adapter, which needs the cloud switch.
- A local client already exists, but only in the **eval** package (`evals/clients.py::OpenAICompatibleClient`), and production code may never import `evals`. So the work is mostly *promotion*, not invention: move the local client into `mapping/`, wire it into the CLI, guard it, measure it.
- The review-queue web UI (mockups done 26 Oct) comes **after** this. Reason: a UI over an agent the firm is not allowed to run is a demo, not a product. Local model first, then the UI on top. Both fit in the "1–2 weeks to the firm using it" target.

## What is true in the repo right now (checked 26 Oct, 23:30 Beirut)

- `main` = PR 25 (abstention + prompt version). 971 tests, 100 % coverage, `poe check` clean.
- Branch `fix/increment-3-prereqs` (unpushed, 3 commits ahead of main): must-fixes 1–3 from `AUDIT-haiku.md` are done. Must-fix 4 (abstentions as their own eval bucket) is **red**: the tests are written in `tests/unit/test_evals.py` (uncommitted, +84 lines), the code is not.
- Must-fixes 5–8 are open: 5 budget guard (cloud only), 6 abstention through the CLI, 7 prompt version pinned to text + schema, 8 `PromptError` caught in CLI/eval and settings passed through.
- Settings today: `cloud_llm_enabled`, `llm_api_key`, `llm_model`, `llm_effort`, timeouts, batch size. **No backend selector, no local URL, no local model name.**
- `auditor-ai-eval --client local --base-url … --model …` already exists for evals.

## Scope (in) — one branch `inc4-local-model`, one PR

### Part A — close the prerequisite branch (first, small)
- A1. Make must-fix 4 green (the tests already exist). Commit on `fix/increment-3-prereqs`, push, PR, then branch `inc4-local-model` off it.
- A2. Must-fix 8 (catch `PromptError` in CLI and eval runner; pass `Settings` through). Needed because a firm machine will hit config errors more than our dev box does; a traceback is not an error message an accountant can act on.
- A3. Must-fix 6 (one abstention through `run` and `review`) and 7 (prompt version pinned to prompt text **and** schema). Cheap, both backends benefit.
- A4. **Deferred, recorded, not built:** must-fix 5 (budget guard). It only protects paid calls; the production path is now free. Build it in the increment that runs the cloud comparison on synthetic data.

### Part B — the local adapter in production code
- B1. New module `src/auditor_ai/mapping/local_client.py`: `LocalClient` (the current `OpenAICompatibleClient`, moved, same behaviour, standard library only). `evals/clients.py` imports it from `mapping` (direction allowed: evals → production, never the reverse; the existing static test keeps proving that).
- B2. Settings (all `AUDITOR_AI_` prefixed, `.env` allowed for these — they are not secrets):
  - `LLM_BACKEND`: `none` (default) | `local` | `anthropic`. **Default is none** so nothing calls any model unless chosen.
  - `LOCAL_LLM_BASE_URL`: default `http://127.0.0.1:11434/v1` (Ollama's OpenAI-compatible endpoint).
  - `LOCAL_LLM_MODEL`: **no default**. Fail closed: `--agent` with backend `local` and no model name is a usage error (exit 3). Why: a default model name would silently pick whatever is installed and we would not know what produced a mapping.
  - `LOCAL_LLM_TIMEOUT_SECONDS`: default 300. A 7B model on CPU can take minutes per batch of 40; the cloud default of 60 s would retry and double the wait.
- B3. **Privacy guard, in code, with a test:** the local adapter refuses any base URL whose host is not loopback (`localhost`, `127.0.0.0/8`, `::1`) or an RFC 1918 private address (`10/8`, `172.16/12`, `192.168/16`). No override flag. Why: principle 8 says nothing leaves the machine; the host check makes "local" mean local, not "whatever URL was in `.env`". A firm-LAN GPU box is still allowed.
- B4. The agent factory: one function `make_llm_client(settings) -> LLMClient` that returns `LocalClient` or `AnthropicClient` by backend, and raises a usage error for `none`. The CLI's `--agent` (both `run` and `review`) uses it. The eval runner's `--client` keeps working and gains `--client local` reading the same settings when `--base-url/--model` are omitted.
- B5. **Structured output on Ollama — verify, do not assume.** The request today sends OpenAI `response_format: {type: json_schema, strict: true}`. Ollama's OpenAI-compatible endpoint may ignore or reject that (it documents a `format` field on its native `/api/chat`). The adapter already re-validates every answer, so a wrong assumption cannot corrupt a mapping — it can only fail the batch. Plan: smoke test first (B6); if the schema is ignored, add a second, native-Ollama request shape behind the same `LocalClient` (selected by `LOCAL_LLM_API: openai|ollama`), with a test for each shape. Nothing else changes.
- B6. Smoke mode for local: `auditor-ai-eval --client local --smoke` sends two synthetic accounts and prints: served model, PROMPT_VERSION, schema accepted yes/no, the parse result, latency. Exit non-zero if the answer fails the schema. Zero cost, so Claude Code may run it **only if** Zeina says a server is up; otherwise it stops and prints the command.
- B7. The eval on the local model: `auditor-ai-eval --client local` over the full synthetic set, one run per candidate model. Results table in `docs/eval-results.md`: rows `oracle`, `prior-year (two-year fixture)`, one per local model; columns accuracy, rare-line accuracy, undetected errors, abstention rate, review load, unproposed, p50/p95 latency per batch, tokens, PROMPT_VERSION, model tag, date, machine (CPU/GPU, RAM). Cost column reads `0.00 (local)`.
- B8. Reliability rows in `docs/failure-matrix.md`, each with a test: local server down (connection error → batch unproposed, release blocked on `mapping_coverage`), model not pulled (HTTP 404 → clear message naming the model), schema rejected/ignored, non-local URL refused, timeout on a slow model (no retry storm: `max_retries` for local defaults to 0).
- B9. Docs: `docs/adr/0006-local-model-is-the-production-path.md` (cloud = synthetic data and evals only; the reason, the guard, the trade-off measured in B7); README section "Run with a local model" (install Ollama, `ollama pull <model>`, the four env vars, `auditor-ai review FILE --client ID --reviewer NAME --agent`); `docs/roadmap.md` gets the "Increments after step 9" section (AUDIT question 6) with increments 1–4 and their status; `docs/firm-deployment.md`: a one-page checklist for the firm's machine (Windows, Ollama, Python/uv, where `data/private/` lives, who has the folder).
- B10. Fresh-context review before the PR (four questions: can client data reach a non-local host? can a `none` backend ever call a model? does any float touch money? which test still passes if its feature is deleted?).

## Scope (out) — named so the agent does not drift
- The web review UI (next increment, mockups in `claude/ui-mockup-*`).
- Budget guard and the paid Sonnet/Opus comparison (must-fix 5; the inc3 prompt still applies, later).
- Bank reconciliation, deadline tracker, templates (AuditAI spec).
- PDF export, UAE chart, IAS 29/21 translation.
- Any new dependency. The local client stays standard-library.

## Decisions Zeina makes before the run (the prompt asks for these up front)
1. **Which local models to evaluate.** Depends on the machine. Rule of thumb: a 7–9B model in 4-bit quantisation needs about 6 GB of RAM/VRAM; 14B about 10 GB; 30B+ needs a real GPU. Recommendation: pick **two** — one small (7–9B) and one mid (12–14B) — from `ollama list` on the machine that will run them, and give the exact tags. The agent must not guess tags.
2. **Where the first eval runs:** Zeina's PC now, the firm's machine later. The results table records the machine, so both can be compared.
3. **Confirm A4** (budget guard deferred) and **B3** (private LAN allowed, no override).

## Acceptance — the increment is done when all of these are pasted, not described
- `uv run poe check` clean at every commit; final test count ≥ 971 + new tests, 100 % coverage kept.
- `auditor-ai run data/synthetic/<fixture>.csv --client demo --agent` with `LLM_BACKEND=local` produces proposals on the synthetic fixture with no network outside the machine (the privacy test proves the host check; the smoke shows the live call).
- `docs/eval-results.md` has at least one local-model row with every column filled.
- `git ls-files data/private evals/results .env` prints nothing.
- The failure-matrix rows in B8 each name a test that exists.
- ADR 0006, README section, roadmap section and firm checklist exist.

## Risks, and what we do about them
- **Ollama ignores the JSON schema** → B5 fallback shape; the re-validation already protects correctness.
- **Small local models map badly** → that is a *finding*, not a failure: the review policy (every first-sight proposal is reviewed) means a bad model costs accountant time, never a wrong figure. The eval table is what tells the firm which model is worth it — and is exactly the "local vs cloud, measured not assumed" evidence the course grades.
- **Slow batches** → timeout 300 s, retries 0, batch size configurable; the eval records p95 so the firm can plan.
- **Agent drifts into the UI or refactors** → the prompt's scope-out list and "smallest diff" rule; the fresh-context reviewer checks the diff against the plan.

## After this increment (so the sequence is visible)
- Increment 5: review-queue web UI (choose Option A or B from the mockups; thin layer over `ReviewSession`; dependency decision needed — the only new dependency so far).
- Increment 6: budget guard + paid Sonnet/Opus comparison on synthetic data (inc3 prompt), giving the local-vs-cloud row the poster needs.
- Then: real TBs from the firm through the local path, aggregate numbers only.
