# ADR 0007: The web review UI is a thin layer over the session

- Status: Accepted; sign-in for the workbook app added by ADR 0009
- Date: 2026-11-05

## Context

The firm needs a form, not a terminal: an accountant reviews a few hundred
mappings per client, wants to see the account, its amounts, the proposed line,
why it was flagged and what was decided before, and wants to approve, correct
or reject with one key. The terminal screen of step 9 proved the review logic
(`ReviewSession`); it is slow to use and shows one account at a time.

## Decision

- **FastAPI over `ReviewSession`, nothing else.** The web layer
  (`src/auditor_ai/web/`) never computes an amount, never changes a status
  except through `ReviewSession.apply` and `ReviewSession.correct`, never
  releases except through `ReviewSession.release`, and never writes a file
  except through `finalize_sign_off`, the function the terminal screen now
  calls too (`review/signoff.py`). When the page needs something the session
  cannot give, the session gains a tested method; the web layer does not
  reimplement it. Amounts travel as strings (`AmountView`), never as JSON
  numbers.
- **Localhost plus a per-run token.** `auditor-ai serve` binds loopback only
  (refused otherwise, through `netguard`), prints one URL whose fragment holds
  32 random bytes, and the page sends them as `X-Review-Token` on every API
  call. Every `/api` route also refuses a foreign `Origin`. The access log is
  off because account codes appear in paths. One process serves one trial
  balance for one reviewer; there is no login, no HTTPS, no multi-user.
- **No framework, no build step, no CDN.** Three static files, plain
  JavaScript, served by the application under
  `Content-Security-Policy: default-src 'self'`. The look is the agreed mockup
  (layout B: grid plus an always-on detail panel).
- **Corrections carry a note.** A correction in the browser needs a reason of
  1 to 500 characters, kept on the decision's rationale, so next period's
  reviewer knows why the line changed.
- **Why "Approve all auto-passed" is not built.** Auto-passed mappings are
  already final for release (principle 3 counts `AUTO_PASSED` and `APPROVED`);
  a button that stamps them "approved by a human" would record a review that
  did not happen. The reviewer approves what they looked at; the bulk action
  works on a selection they made.

## Consequences

- One process per trial balance, started by the reviewing accountant under
  their own name; the firm's page says `serve` instead of `review`.
- The audit log of the browser session (who did what, old and new line, note)
  is in memory this increment; persisting it with the release, and showing the
  raw cell text and row of each account (`TrialBalanceRow.source`), is
  increment 5b.
- Two runtime dependencies (`fastapi`, `uvicorn`) and one for tests (`httpx`);
  a test pins the runtime set so the next `uv add` is a decision, not a drift.
- The JavaScript has no automated tests; the API behind it has one per route
  for the token, one per route for the origin, and one for every decision
  path. Browser behaviour is checked by a click-through before each release.
