# ADR 0002: Amount input policy (floats and negative numbers)

- Status: Accepted
- Date: 2026-10-06

## Context

Amounts enter the system from spreadsheets. Two input shapes are risky:

1. **Floats.** Excel stores numbers as binary doubles; `0.1 + 0.2 != 0.3`.
   A silent float-to-Decimal conversion can make a balanced TB fail (or an
   unbalanced one pass) by fractions of a unit.
2. **Negative numbers in a debit or credit column.** A `-500` in the debit
   column may mean a credit balance, a reversal, or an export bug.

## Decision

The domain model (`auditor_ai.domain.money.ColumnAmount`) accepts only `Decimal`,
`int` and numeric `str`. It **rejects** `float`, `bool`, NaN and infinity, and
it **rejects negative numbers inside the debit and credit columns**.

**The negative-number rule is about input format, not account balances.**
Accounts whose balance sits on the "unusual" side are perfectly valid. A
contra asset such as accumulated depreciation carries a credit balance and is
represented as a *positive* amount in the `credit` column. What is rejected is
only a minus sign inside a column, because its meaning is ambiguous.

Converting floats (`Decimal(str(cell))` plus an explicit quantisation rule) and
re-signing negative column values are **ingest** responsibilities. They must be
explicit, logged and tested, never done silently by the domain model.

## Consequences

- The domain never contains a rounding artefact or a guessed sign.
- The ingest layer needs explicit conversion rules per file layout; they are
  testable and reviewable in one place.
- Some real exports will be rejected until an ingest rule covers them. That is
  preferable to a silently wrong statement.

## Implementation

Implemented in `auditor_ai.ingest` (roadmap step 3). Floats are converted
to the currency's ISO 4217 minor unit, with a note, when they sit within a
relative tolerance of a clean amount (1e-12 of the amount, at least 1e-9,
at most a tenth of the minor unit), and are rejected otherwise. Negative column values are moved to the other
column, with a note per row. See `docs/failure-matrix.md`, rows 3 and 13.
