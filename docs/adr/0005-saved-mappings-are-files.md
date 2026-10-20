# ADR 0005: Saved per-client mappings are versioned files, not a database

- Status: Accepted
- Date: 2026-10-20

## Context

Principle 4 (deterministic first) says approved mappings are saved per client
and reused next period, so the agent and the accountant only see accounts that
are new, changed or ambiguous. Something has to hold those mappings between
periods. They contain client account names (principle 8), they must be
traceable to who approved them and when (principle 3), and the accountant's
sign-off must be able to name the exact set that was used.

## Decision

- **One YAML file per client and period** under the gitignored private data
  folder: `data/private/mappings/<client_id>/<period_end>.yaml`.
- **Append only.** A file is never overwritten. Saving the same client and
  period twice is an error. "Latest" is the highest period end.
- **Versioned by content.** Each file carries `version`, the first 16 hex
  digits of the SHA-256 of its canonical entries. It is recomputed at load,
  so a hand edit or a damaged file fails to load instead of changing a
  mapping silently (principle 9). The sign-off (step 9) records this version.
- **Every entry records** the account code, the account name at release, the
  target line, the side of the net balance, the status and source at release,
  and who approved it and when (timezone-aware). Name, side and target line
  are what the next period compares against to detect a change.
- **Scalars are quoted** in the file, as in the taxonomy and fixture files, so
  `0401` stays text. The file is written by the application with every string
  double-quoted and read with the duplicate-key-rejecting safe loader.
- **Writes are atomic**: temp file in the same folder, then `os.replace`.
- **The client id is a slug** (`^[a-z0-9][a-z0-9_-]{0,63}$`) chosen by the
  firm. It names a folder, so the pattern also rules out path traversal.
- **Errors name the file and the entry position**, never an account name or
  code, so an exception that reaches a log carries no client data.

## Why not a database

- A client's set is a few hundred rows, written once per period by one
  person on one machine. There is no concurrency and no query need that a
  dictionary keyed by account code does not meet.
- The firm must be able to keep the files out of git, back them up, and open
  one to see what was approved. A text file does that; a database file does
  not, and a server adds an operational dependency to a desktop tool.
- A database would add a runtime dependency and schema migrations with
  nothing to test in this step.

Revisit when step 9 (review UI) shows that several accountants edit the same
client at once, or when the number of clients makes a folder scan slow.

## Why YAML and not JSON

Consistency: taxonomies and fixture truth files are YAML, and the safe,
duplicate-key-rejecting loader already exists. YAML's scalar guessing is the
known cost; the quoted-scalar rule removes it on read, and the writer quotes
every string.

## Consequences

- Superseding a period's set (re-approval after a correction) is not a save;
  it is a review-flow decision for step 9, which will decide whether that is
  a new file or a new period.
- Saving is only valid after every release gate passed and the accountant
  signed off; the code checks what it can (only final statuses, no
  duplicates, every account in the TB) and step 9 wires the rest.
