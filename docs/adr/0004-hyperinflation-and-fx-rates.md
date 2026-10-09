# ADR 0004: Hyperinflation and FX rates are data, applied deterministically

- Status: Proposed
- Date: 2026-10-08

## Context

Lebanese trial balances often mix LBP and USD balances. Two standards bear on
how such balances become IFRS statements:

- **IAS 21** (foreign currency) requires a functional currency and rules for
  which exchange rate applies to which balances and transactions.
- **IAS 29** (hyperinflationary economies) requires restatement when the
  functional currency is that of a hyperinflationary economy. Lebanon may be
  classified as hyperinflationary.

Several LBP/USD rates have existed side by side, such as an official rate, a
platform rate and a market rate. Which one applies depends on the period, the
balance and the accounting judgement made. A rate chosen wrongly, or silently,
changes every translated figure. That breaks principle 1 (the LLM never
produces numbers) as surely as an arithmetic error would.

This ADR records **how** rates and indices enter the system. It does not
record which rate applies or whether IAS 29 applies. Those are facts to verify
(see Sources) and judgements for the accountant.

## Decision (proposed)

- **Rates and price indices are data, not code.** Each one is stored as a
  record with:
  - the currency pair (or, for an index, the index name);
  - the rate or index value, as `Decimal`;
  - its source;
  - its effective date.
- **They are applied by deterministic code only.** Every translated figure
  records which rate record produced it, extending principle 2
  (traceability).
- **The LLM never chooses, proposes or computes a rate or index.**
- **IAS 29 restatement is a separate deterministic step,** after translation.
  It is out of scope until the statement builder exists (step 2 of the
  [roadmap](../roadmap.md)) and the IAS 21 / IAS 29 open questions are
  answered. Translation and restatement then get their own roadmap step.
  Until then, a TB with more than one currency fails with an explicit error,
  never a silent default rate.

## Consequences

- Rates are reviewable and versioned like taxonomies. A changed rate is a
  data change with a source, not a code change.
- The builder needs one more input (the applicable rate records), and the
  tie-out gates must account for translation.
- Mixed-currency TBs cannot produce statements until translation exists.
  That is preferable to statements built on an assumed rate.
- If IAS 29 turns out not to apply, the restatement step is never built.
  The data-not-code decision for rates still stands.

## Sources

> **TODO (owner: Zeina):** verify the context above against primary sources
> before this ADR moves to Accepted. Record title, URL and date accessed for
> each:
>
> - IFRS Foundation / IPTF (International Practices Task Force) material on
>   hyperinflationary economies, for Lebanon's IAS 29 status;
> - Banque du Liban, for the official and platform LBP/USD rates and their
>   effective dates;
> - LACPA guidance on IAS 21 / IAS 29 for Lebanese entities.
>
> No status or rate in this ADR has been verified, and none is stated as fact.
