# ADR 0009: Sign-in with Google, and audit firms

**Status:** Accepted (4 Dec 2026). Amends ADR 0007's "no login, no multi-user" for the workbook
app (`uv run auditor-ai`); `serve` is unchanged and refuses to start while sign-in is on.

## Context

The reviewer was a name typed on the command line or in the upload form, and nothing checked
it (threat model, "Authentication is open"). The team wants a professional front door: anyone
signs in with Google, but only people an audit firm lets in can work with that firm's files.
Firebase was considered and rejected: Supabase is open source, can be self-hosted, issues
standard tokens a Python server can use without an SDK, and stores data in Postgres, where the
database itself can enforce who sees what.

## Decision

- **Off by default.** `AUDITOR_AI_AUTH_PROVIDER=none` keeps the app exactly as it was, so CI and
  anyone reproducing the project need no Supabase project. `supabase` turns everything on; a
  half-configured setup (no key, a URL that is not `https://`, or `http://` off this machine)
  stops the app before it starts.
- **Google only, PKCE on the server.** The browser goes to Supabase and Google; the one-time
  code comes back to `/auth/callback`, and the server swaps it for the user in a direct HTTPS
  call, with a verifier only the server knows, bound to the browser by a ten-minute cookie and
  usable once. Only a verified Google email is accepted. No SDK and no JWT library: the answer
  comes from the issuer itself (standard library `urllib`, as `local_client.py`).
- **Sessions in memory.** A random cookie (`HttpOnly`, `SameSite=Strict`, 8 hours) maps to the
  user; the Supabase tokens stay in the process and are refreshed before they expire. A restart
  signs everyone out. The per-run token and origin check stay in front of every API route.
- **Firms live in Supabase, files stay here.** Firms, members (owner or member) and invitations
  are three tables in a schema the Supabase API does not expose, with row-level security on and
  no policy. The app calls nine database functions (`supabase/firms.sql`) as the user; each
  checks the caller first. The service-role key is never used. A firm's mappings, releases and
  exports are written under `data/private/orgs/<firm id>/`; no trial balance data goes to
  Supabase.
- **Invitations by email address.** The owner types a colleague's address; the colleague sees
  the invitation when they next sign in with that Google account. No email is sent.
- **The signed-in email is the reviewer.** The upload form's Reviewer field is ignored; a
  review is open only to the user who uploaded it, while they are still a member of its firm.
  Membership is re-read at most every 60 seconds, and at once after a change made here.

## Consequences

- Removing a member locks them out of their open reviews within a minute (at once on the same
  machine).
- Two members on different machines share the firm but not its files: the app is still local,
  loopback only. Hosting the app so a firm shares files is a separate decision (HTTPS, storage,
  where client data may live).
- Not built: ownership transfer, several owners, leaving a firm, renaming or deleting a firm,
  sending invitation emails, sign-in for `serve`.
- The SQL rules are not run by pytest (they need Postgres); the README lists a manual check with
  three accounts. The Python side is tested against a fake that applies the same rules.
