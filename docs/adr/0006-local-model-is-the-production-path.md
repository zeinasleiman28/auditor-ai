# ADR 0006: The local model is the production path

- Status: Accepted
- Date: 2026-11-02

## Context

The firm cannot send client data (account names are client data, principle 8)
to a cloud API: there is no agreement that allows it, and the TB of a Lebanese
client names its banks, suppliers and shareholders. Until increment 4 the only
real client was the Anthropic adapter, behind a switch that is off by default,
so the agent could not run in the firm at all. A model served on the firm's own
machine or LAN (Ollama, llama.cpp, vLLM) keeps every byte local.

## Decision

- **A backend selector**, `AUDITOR_AI_LLM_BACKEND`: `none` (default) refuses to
  run the agent; `local` is the production path; `anthropic` stays for synthetic
  data and evals only and still needs `AUDITOR_AI_CLOUD_LLM_ENABLED=true`. One
  factory (`mapping/factory.py::make_llm_client`) reads it; the CLI asks the
  factory, never an adapter directly. `auditor-ai-eval --client local|anthropic`
  is the explicit choice for that evals-only command and does not read the
  setting (its local path still goes through the factory and the host guard;
  its cloud path still needs the cloud switch).
- **A host guard with no override** (`netguard.host_kind`): the local client
  refuses, at construction and before any socket is opened, every base URL whose
  host is not `localhost`, 127.0.0.0/8, ::1, 10/8, 172.16/12 or 192.168/16. A
  hostname other than `localhost` is refused too, because a name can resolve
  anywhere. Link-local and carrier-grade NAT ranges are not the firm's LAN.
- **Standard library only** for the local client, so the production path adds
  no dependency. One HTTP request per batch, no retry: a slow model is never
  billed in time twice, and a failed batch costs exactly that batch.
- **Two wire shapes in one class** (`local_llm_api`): OpenAI `response_format`
  (default) and Ollama's native `format`. Which one a model honours is measured
  by `auditor-ai-eval --smoke` and recorded per model, not assumed.
- **No default model tag.** `AUDITOR_AI_LOCAL_LLM_MODEL` unset is an error that
  names the variable (fail closed, principle 9).

## Explicit browser AI Review

The mapping agent remains local for real client files. Separately, the browser
offers an opt-in AI Review chat for explanations and proposed mapping edits.
It sends a bounded review context and the reviewer's messages to Anthropic only
after the reviewer reads the disclosure and clicks **Start AI Review**. The
context is limited to 200 active accounts and omits the workbook file, entity,
file name and reviewer name. The app performs all arithmetic; the model cannot
change figures, post entries or decide accounting policy. Mapping proposals
are validated and saved only after the reviewer presses **Apply suggestion**.
The chat is held in memory for this process and is not persisted.

## Behaviour change

Before this increment `--agent` with `AUDITOR_AI_CLOUD_LLM_ENABLED=true`
reached the cloud adapter. Now it also needs `AUDITOR_AI_LLM_BACKEND=anthropic`;
with the default backend it exits 3 and names the variable. The cloud path is
therefore two explicit switches away from a real client file.

## Consequences

- Quality is measured per local model on the synthetic set
  (`docs/eval-results.md`): accuracy, review load, latency per batch on a
  named machine, cost 0. The firm chooses a model from that table.
- The mapping-agent trade-off, measured rather than assumed:

  | | Local model (production) | Cloud model (synthetic data, evals) |
  |---|---|---|
  | Client data leaves the machine | Never (host guard, no override) | Yes; forbidden for client files |
  | Cost per TB | 0 | Priced per token (`evals/clients.py`) |
  | Latency per batch | Minutes on a CPU-only machine | Seconds |
  | Mapping quality | Per model, `docs/eval-results.md` | Per model, same table |
  | Dependencies | None beyond the standard library | The `anthropic` SDK |
  | Operations | Ollama installed and running on the firm's machine | An API key and a network |
- Latency on a CPU-only machine is minutes per batch, so the timeout is 300 s
  by default and a run can lower `AUDITOR_AI_LLM_BATCH_SIZE`.
- The eval's cost figures are `Decimal` (principle 6); the local rows are
  `0.00`.
- `OpenAICompatibleClient` in `auditor_ai.evals.clients` is an alias of
  `LocalClient` for one release.
