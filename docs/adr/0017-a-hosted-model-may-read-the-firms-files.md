# ADR 0017: A hosted model may read the firm's files

- Status: **Proposed.** Waiting for Zeina to confirm what the firm agreed to (the line marked
  below). Until it is Accepted, the rules of `CLAUDE.md` stand: real client trial balances go
  through a local model only.
- Date: 2026-11-29
- Would supersede: in [ADR 0006](0006-local-model-is-the-production-path.md), that the local
  model is the only path for the firm's files.

## Context

On 22 Nov Zeina decided that a hosted model may be used, the firm's files included. No ADR
records it, and `CLAUDE.md` still says the opposite. The local 7B model maps 98 of 109
synthetic accounts (`docs/eval-results.md`, 29 Nov); the hosted row is not measured yet.

## What each part of the program sends to a model (checked in the repository, 29 Nov)

| Part | Sends | Never sends |
|---|---|---|
| Mapping agent (`mapping/agent.py`) | per account: code, name, balance side, currency | an amount, a client identifier, the file |
| Question assistant (`assistant/coordinator.py`) | the question, and the results of its read-only lookups, which hold amounts | anything it did not look up; it cannot write |
| Import (`ingest/content.py`, `ingest/period.py`) | nothing: plain code | — |

The question assistant reads amounts. It uses a hosted model only when
`AUDITOR_AI_ASSISTANT_CLOUD_ALLOWED` is set as well as the cloud switch (`connect` in
`assistant/coordinator.py`).

## Decision (proposed)

1. A hosted model may read the firm's trial balances for the mapping agent, with the payload
   above and nothing more.
2. The default stays off: `AUDITOR_AI_CLOUD_LLM_ENABLED=false` and
   `AUDITOR_AI_LLM_BACKEND=local` in the launchers. Turning it on is a setting on the firm's
   computer, never a code change.
3. The question assistant keeps its own switch, because it sends amounts.
4. **What the firm agreed to: _to be written by Zeina_** (which provider, which data, any
   retention or region terms).

## Consequences

- When accepted: `CLAUDE.md`'s "real client TBs go through a local model (Ollama) only" and
  the host guard's role are rewritten to match, and the threat model gains a row for the
  provider.
- Until then nothing changes in the code or in the launchers.
