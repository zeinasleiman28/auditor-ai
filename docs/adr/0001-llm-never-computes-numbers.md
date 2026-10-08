# ADR 0001: The LLM never computes numbers

- Status: Accepted
- Date: 2026-10-06

## Context

Draft financial statements must be exactly right and auditable. LLMs are
useful for the fuzzy part of the job: recognising that "مصاريف إدارية",
"Frais généraux" and "G&A exp." belong on the same line. But they are not
reliable at arithmetic, can be steered by prompt injection hidden in account
names, and cannot explain a figure in a way an auditor can verify.

## Decision

The LLM's only output is a `MappingDecision`: an account reference, a target
taxonomy line id, a confidence in [0, 1], a short rationale, its source and
its review status. The contract has no field that can hold an amount, and it
rejects unknown fields, so a model cannot smuggle a number into the pipeline.

All arithmetic (aggregation, sign conventions, subtotals, currency handling,
tie-out checks) is deterministic Python operating on `Decimal`, driven by
taxonomy YAML and by mappings a human has approved.

## Consequences

- Every statement figure is reproducible from (TB rows, approved mappings,
  taxonomy version) without calling a model.
- The worst-case effect of a wrong or manipulated LLM answer is a wrong
  *proposed mapping*, which is visible, has a rationale, and goes through
  human review. It cannot be a silently wrong number.
- Evaluation can measure mapping quality separately from assembly correctness.
- We give up "let the model just write the statements", which is faster to
  prototype but not auditable.
