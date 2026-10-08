# ADR 0003: Reporting framework is full IFRS

- Status: Accepted
- Date: 2026-10-08

## Context

Auditor AI produces draft financial statements for clients of small
accounting and audit firms in Lebanon. Every statement line, subtotal and sign
convention comes from a taxonomy YAML file (principle 5), so the first
taxonomy we build determines which statements the system can produce.

The IASB publishes two frameworks that could serve small entities: full IFRS
and IFRS for SMEs. They differ in presentation and disclosure as well as in
recognition and measurement, so statements built against the wrong one would
have to be redone. Being a small client does not by itself make IFRS for SMEs
acceptable. What counts is the framework the jurisdiction requires.

## Decision

Auditor AI targets **full IFRS**, not IFRS for SMEs, because full IFRS is the
framework required in Lebanon. The first taxonomy is
`taxonomies/ifrs_full.yaml` (`framework: ifrs_full`). No IFRS for SMEs
taxonomy is planned.

A Lebanese presentation format, if needed later, is added as another taxonomy
file under the same rules. It is not a code change.

## Consequences

- Taxonomy lines, ordering and subtotals follow full IFRS presentation
  requirements, which an accountant must review before any real use.
- Clients whose statements must follow a different framework are out of scope
  until a taxonomy for that framework exists.
- If the regulatory position in Lebanon changes, this ADR is superseded by a
  new one and a new taxonomy file. Existing statements stay reproducible
  against the taxonomy version they used.

## Sources

> **TODO (owner: Zeina):** add the authoritative sources for "full IFRS is
> required in Lebanon" before this ADR is relied on, e.g. the IFRS Foundation
> jurisdiction profile for Lebanon and/or LACPA guidance. Give the title, URL
> and the date accessed for each. No sources have been verified yet.
