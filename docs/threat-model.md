# Threat model

Status: **current for the code on main (9 Nov 2026)**: the LLM boundary, the local web UI and
the existing controls below are the ones the tests enforce (`docs/failure-matrix.md` names
the test per row). It is revisited before the first real client TB is processed.

## Assets

- Client trial balances and derived statements (confidential financial data).
- Approved per-client mappings.
- API keys and other secrets.

## Trust boundaries (initial list)

- TB files → ingest (untrusted content).
- Application → LLM provider (data leaves the machine).
- Reviewer → mapping store and release store (who may approve and sign). Today
  the reviewer is a name typed on the command line; every decision and the
  sign-off carry it, but nothing authenticates it. Authentication is open.
- Browser → local review server (increment 5): a per-run token and an origin
  check, loopback only; see "Local web UI" below.

## Threats to analyse

- Prompt injection via account names or other cell content.
- Leakage of client data via logs, exceptions, eval artifacts, commits or the LLM provider.
- Secret leakage (committed `.env`, logged keys).
- Tampering with approved mappings or taxonomy files.
- Supply-chain risk in dependencies and CI actions.

## The mapping-agent LLM boundary (roadmap step 6)

- **What leaves the machine:** per account, the code, the name, the side of
  the net balance and the currency; never amounts, never the entity name, and
  nothing at all while `AUDITOR_AI_CLOUD_LLM_ENABLED` is false (the default).
- **Prompt injection:** names travel inside a JSON payload in the user
  message; the system prompt is frozen and says names are data. The answer is
  constrained by a JSON schema of taxonomy leaf ids and re-checked. The model
  has no tools and no way to approve: every proposal is `PROPOSED` with a
  first-sight flag, and a human decides.
- **Leakage through errors and logs:** `LLMError` carries a kind, a count and
  a detail that names fields and error kinds in our own wording, never the
  request, the response, or a key the model wrote; a refusal category is
  passed on only when it is a plain identifier; the API key is a `SecretStr`;
  the adapter and the agent log nothing. Everything the model writes that a
  human will read (a rationale, an abstention reason) is a `Rationale`,
  which rejects control characters and bidirectional overrides.
- **Open:** whether the firm accepts any cloud model for client data, or only
  a local one (step 7 measures both); provider data retention; the heuristic
  flag for instruction-like names (failure matrix row 4).

## Explicit AI Review chat

The browser's AI Review chat is a separate, user-invoked cloud feature. Opening
the tab makes no provider request. Before starting, the reviewer sees and
accepts the data scope. A request sends the reporting period, deterministic
debit/credit totals, up to 200 active accounts with codes, names, balances,
mappings and warnings, and the reviewer's chat messages. The workbook file,
entity name, source filename and reviewer name are omitted. Account data and
messages are untrusted prompt content; the model has no tools. It can explain
findings and suggest category mappings, but cannot post journals, change
amounts, reporting dates or accounting policy. Suggestions are validated and
only persisted after an explicit **Apply suggestion** action. Chat history is
in memory only and is discarded when the review process exits. Use the feature
only where sending this limited data to Anthropic is permitted.

## Local web UI (increment 5)

`auditor-ai serve` runs a FastAPI server on this machine for one trial balance, one
reviewer and one session, and the reviewer works in a browser. What can go wrong,
and what each control stops:

- **Attacker in the same browser** (a hostile page in another tab, a phishing
  link, an extension). It can make the browser send requests to
  `http://127.0.0.1:8765`. Two controls: it does not know the per-run token
  (32 random bytes, in the URL fragment, which the browser never sends to a
  server and which the page sends as a header; 401 without it, failure matrix
  row 32), and its requests carry its own `Origin`, which the server refuses
  (403, row 31). `Content-Security-Policy: default-src 'self'; frame-ancestors
  'none'` stops the page from being framed or from loading anything that is
  not ours; `Referrer-Policy: no-referrer` keeps the URL (and so the fragment)
  out of any referrer; `Cache-Control: no-store` keeps API answers out of the
  disk cache; `X-Content-Type-Options: nosniff` stops type confusion.
- **Attacker on the LAN.** The server binds loopback only and refuses any
  other `--host` before it starts (row 33); nothing listens on a LAN address.
  The local model, if any, is reached by the application, not by the browser,
  and only on loopback or RFC 1918 addresses (ADR 0006).
- **Another user of the same machine.** Can connect to loopback but not without
  the token, which was printed once to the reviewer's terminal. The token is
  not persisted anywhere.
- **The log.** Account codes appear in request paths, so the access log is off
  and the log level is `warning`, asserted by a test (row 37); the app module
  never logs.
- **The reviewer's own mistakes.** A correction needs a note (row 34); a
  sign-off needs the reviewer's name typed exactly and an explicit confirmation,
  and only happens through `finalize_sign_off`; a second sign-off and any
  decision after sign-off are refused (rows 35 and 36).

What these controls do **not** stop: a compromised machine (malware with the
reviewer's privileges can read the terminal, the token and the private data
folder), a reviewer who shares the printed URL, and anything on the path
between the browser and a server that is not this one (there is no HTTPS,
because nothing leaves the loopback interface). Authentication beyond the token
and HTTPS are deliberately out of scope for this increment (ADR 0007).

## Existing controls

- Pydantic validation at boundaries; immutable models; unknown fields rejected.
- `.env` and `data/private/` gitignored; spreadsheet/CSV files ignored outside `data/synthetic/`.
- gitleaks in pre-commit and CI (full history).
- Semgrep SAST in CI (`p/python`, `p/security-audit`, `p/github-actions`), failing on any finding.
- CI actions pinned by commit SHA; Dependabot for actions and dependencies;
  CodeQL (runs once the repo is public or Code Security is enabled).
