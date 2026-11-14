# ADR 0009: The trial balance is uploaded in the browser; one per run; group approval is its own event

- Status: Accepted; decision 2 superseded by
  [ADR 0010](0010-one-trial-balance-at-a-time-several-per-run.md) on 14 Nov 2026
- Date: 2026-11-13

## Context

Until increment 6 the only way to open a review was a terminal command with the file as an
argument. The accountant the product is for (CLAUDE.md, "UI rules") does not open terminals.
The page also spoke the developer's words (confidence, flags, agent) and listed every account
flat, so a review was either slow or blind.

## Decisions

1. **The file is uploaded as the raw request body, the fields as query parameters.**
   `POST /api/upload` reads the body as a stream, counts it, and stops at the ingest cap
   whatever `Content-Length` claims; the bytes go to a new private temporary folder under a
   generated name (`upload.csv` or `upload.xlsx`), the unchanged `load_trial_balance` reads
   them, and the folder is removed in a `finally`. The browser's file name never becomes a
   path; only a cleaned display name is kept.
   *Rejected:* a multipart form. It is the conventional shape, but parsing it needs
   `python-multipart`, a new dependency, for no gain: there is one file and a handful of
   fields, and the raw body keeps the whole path inside the standard library and the existing
   ingest checks (10 MB cap, `.csv`/`.xlsx` only, zip-bomb guard, formulas never evaluated).

2. **One trial balance per run of the server.** The `Workspace` holds one review in one of
   four phases (empty, working, ready, failed). A second upload while a review is being
   built or is open is refused (409); the next file means closing the window and starting
   again from the desktop shortcut.
   *Rejected:* several clients at once in one process. It needs sessions, isolation between
   them, a way to pick one, and persistence, and it multiplies the surface the threat model
   has to cover, for a firm where one accountant reviews one file at a time. It stays on the
   roadmap.

3. **Group approval is its own audit event.** `POST /api/lines/{line_id}/approve` approves
   the waiting accounts of one statement line in one request and records each as
   `group-approve` ("Approved with its group"), distinct from `approve`. The server refuses
   the whole request when any account is pinned (no suggestion, the AI unsure, a rule broken,
   a balance that changed side, an explanation that contradicts the account), is on another
   line, or is already decided.
   *Rejected:* reusing the `approve` event. The audit trail could then not tell an account
   someone read from one that rode along with its group, which is exactly what a later
   reader of the trail wants to know. *Also rejected:* enforcing the exclusion only in the
   page; anything the page refuses must be refused by the API, or a direct call bypasses it.

4. **The words on screen are derived on the server, in one module.** `web/wording.py`
   turns the raw score into Sure / Fairly sure / Unsure (the thresholds come from the triage
   policy and `fairly_sure_confidence`), the raw flags into sentences, the gate names into
   titles and every refusal into a message; the page shows those fields and nothing raw. A
   test holds the forbidden words and fails if one reaches the page or an API message.
   *Rejected:* rewording in the page. The same raw strings would then be parsed in two
   languages, and the rule would be enforced by nothing.

5. **The signed statements are downloaded, not written into the project folder.**
   `GET /api/workbook` builds the Excel file in memory from the signed statements; the
   `--export` flag keeps working for the command line.

## Consequences

- `auditor-ai serve` with no file serves the start screen; `scripts/Start Auditor AI.cmd`
  starts it, so the firm never opens a terminal after installation. `serve FILE` is unchanged.
- The upload endpoint is new attack surface: its threat-model section and failure-matrix
  rows name the test that proves each control.
- Decisions still live in memory until the sign-off: a closed window loses them. Saving work
  as you go is the first follow-up on the roadmap (increment 5b).
- `fairly_sure_confidence = 0.70` is a placeholder until the firm confirms it.
