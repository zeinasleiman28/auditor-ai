# Architecture

Auditor AI turns a client's trial balance into draft full IFRS financial
statements (the framework adopted in Lebanon).

Status (9 Nov 2026): roadmap steps 1 to 9 and increments 4, 5 and 5c are built:
domain contracts, configuration, the taxonomy loader, CSV/Excel ingest, chart rules
and triage, the statement builder, six release gates and the release pipeline, the
LLM mapping agent with a local model as the production path, Excel export, the
terminal and browser review with a recorded sign-off, and observability without a
platform (per-batch metrics, an allow-listed JSON log, one trace id per run). Not
built: PDF export, the roadmap's later increments. The status table in
[roadmap](roadmap.md) is the one place that is kept current.

## Design principles (non-negotiable)

1. **The LLM never produces numbers.** It only proposes mappings
   (account → statement line) with a confidence score and a short rationale.
   All arithmetic, aggregation, sign handling and tie-out checks are
   deterministic code. See [ADR 0001](adr/0001-llm-never-computes-numbers.md).
2. **Traceability.** Every figure in an output statement must be traceable to
   the TB rows that compose it.
3. **Human in the loop.** Low-confidence or flagged mappings go to an
   accountant for approval. Nothing is auto-final.
4. **Deterministic first.** Approved mappings are saved per client and reused
   next period. The agent handles only new, changed or ambiguous accounts.
5. **The reporting framework is data, not code.** Line items, ordering,
   subtotals and sign conventions live in versioned YAML taxonomy files
   (full IFRS first, Lebanese format later). Adding a framework must not
   require code changes. See
   [ADR 0003](adr/0003-reporting-framework-full-ifrs.md).
6. **Money is `Decimal`, never `float`.** Every amount carries an explicit
   currency. See [ADR 0002](adr/0002-amount-input-policy.md). Exchange rates
   and price indices are data with a source and effective date, applied by
   deterministic code only; see
   [ADR 0004](adr/0004-hyperinflation-and-fx-rates.md) (proposed).
7. **TB content is untrusted input.** Account names may contain prompt
   injection. Everything is validated at boundaries with Pydantic.
8. **Client data is confidential.** Real TBs are never committed, secrets live
   only in `.env`, and nothing sensitive is logged.

## Pipeline

```mermaid
flowchart LR
    A[TB file<br/>Excel / CSV] --> B[Ingest<br/>parse]
    B --> C{Validate<br/>Pydantic contracts}
    C -- invalid --> X[Reject with<br/>typed error]
    C -- valid --> D[Rule mapping<br/>saved client mappings,<br/>codes, keywords]
    D -- unmapped / changed /<br/>ambiguous --> E[Agent mapping<br/>LLM proposes line +<br/>confidence + rationale]
    D -- mapped --> F
    E --> F[Human review<br/>accountant approves /<br/>rejects / edits]
    F -- approved mappings --> G[(Client mapping<br/>store)]
    F --> H[Deterministic assembly<br/>taxonomy YAML drives<br/>lines, subtotals, signs]
    H --> I{Tie-out checks}
    I -- fail --> F
    I -- pass --> J[Export<br/>draft statements +<br/>row-level trace]
    G -. reused next period .-> D
```

Only box **E** calls an LLM, and its output type (`MappingDecision`) has no
field that can carry an amount.

## Module map

| Module | Responsibility |
|---|---|
| `auditor_ai.domain` | Pydantic contracts: `TrialBalanceRow`, `TrialBalance`, `MappingDecision`. |
| `auditor_ai.config` | All configuration (pydantic-settings, `AUDITOR_AI_` env vars). |
| `auditor_ai.ingest` | Read client CSV/Excel exports safely into a validated `TrialBalance`, with row-numbered errors and reviewer notes (implemented). |
| `auditor_ai.mapping` | Chart rules (data in `taxonomies/charts/`), triage, saved per-client mappings and their reuse as `prior_year` proposals, the LLM mapping agent behind the `LLMClient` seam; `LocalClient` (Ollama or any OpenAI-compatible server on loopback or the LAN) is the production path, the Anthropic adapter is for synthetic data and evals only (implemented). |
| `auditor_ai.netguard` | `host_kind(url)`: loopback, private, public, name or invalid, from the URL text alone; the guard the local client and `serve` apply. |
| `auditor_ai.statements` | Builder, six release gates, release pipeline (implemented). |
| `auditor_ai.export` | Excel workbook of released statements with formula-injection defence (implemented); PDF (planned). |
| `auditor_ai.evals` | Mapping-quality metrics, oracle and local-model clients, and the `auditor-ai-eval` runner (tests and evaluations only). |
| `auditor_ai.review` | Review session, terminal review screen, sign-off record and the release store of signed statements (the next period's prior year); `finalize_sign_off` is the only path that writes a release. |
| `auditor_ai.web` | The browser review queue over `ReviewSession` (ADR 0007): FastAPI routes behind a per-run token and an origin check, loopback only, access log off, a framework-free page. |
| `auditor_ai.cli` | `auditor-ai ingest`, `run`, `review` and `serve`: from a file to a reviewer report, a review with recorded sign-off (terminal or browser), saved mappings and an export. |
| `auditor_ai.taxonomy` | Load and validate framework YAML from `taxonomies/`. |
| `auditor_ai.observability` | `BatchMetrics` per model request and `RunMetrics` per run (p50/p95 latency, tokens, tool failures, `Decimal` cost) under one trace id; the `auditor_ai` JSON logger whose formatter drops every key outside `ALLOWED_KEYS` (ADR 0008). |
| `auditor_ai.synthetic` | Fabricated fixtures and their ground truth (tests and evals only). |

## Taxonomy line ids

Line ids follow the pattern `<statement>.<name>` (lowercase letters, digits,
`_` and `.`, as enforced by `LineId`), for example `sofp.cash_and_cash_equivalents`.

Where the IFRS Accounting Taxonomy has an element for the line, `<name>` is
that element's name converted to snake_case. For example,
`CashAndCashEquivalents` becomes `cash_and_cash_equivalents`. This keeps
mappings defensible ("this account maps to the IFRS element X") and keeps a
later XBRL export possible. If the conversion is ever ambiguous, an explicit
element-name field can be added to `Line` without changing ids.

Lines with no matching element, such as section subtotals or presentation
groupings, use a descriptive snake_case name. They are listed as such in the
taxonomy file's header comment.

> **TODO (owner: Zeina):** choose the IFRS Accounting Taxonomy version the ids
> are aligned with, and record it in the taxonomy YAML. Verify each element name
> against that version before `ifrs_full.yaml` moves to `REVIEWED`.

## Domain invariants (enforced today)

- Every TB row has an account code. A `TrialBalance` has at least one row, `period_start <= period_end`, no
  duplicate (account code, currency) pair, and balances **exactly** per
  currency. A rounding tolerance for LBP is deliberately deferred: it is a
  business decision and, if adopted, will live in config.
- Every currency is an ISO 4217 code with a configured minor unit
  (`auditor_ai.domain.money.MINOR_UNITS`); release gates compare figures at
  that precision (2 places for USD and LBP, 3 for KWD, 0 for JPY).
- Amounts follow [ADR 0002](adr/0002-amount-input-policy.md): no floats, no
  negative numbers inside debit/credit columns, no NaN/infinity.
- Text from TB files is NFC-normalised and trimmed, control characters are
  rejected, and everything else, including injection attempts, is stored
  verbatim as data.
- All models are immutable (`frozen`) and reject unknown fields.
