# Threat model

Status: **current for the code on main (13 Nov 2026)**: the LLM boundary, the local web UI and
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

## The LLM boundary (roadmap step 6)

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

## The upload endpoint (increment 6)

`POST /api/upload` is the one place the server accepts a file from the browser. It reuses
the ingest checks unchanged and adds nothing the terminal path did not have, except the
request itself. What an attacker (a hostile page, a script on the machine, a bad file) can
send, what stops it, and the test that proves it:

| Sent | Stopped by | Test |
|---|---|---|
| A request without the key, or from another origin | The same guard as every `/api` route: 401 without the per-run key, 403 for a foreign `Origin` | `tests/unit/test_web_app.py::test_every_api_route_needs_the_token`, `::test_every_api_route_refuses_a_foreign_origin` (the route is in the list) |
| A body larger than the ingest cap, with a `Content-Length` that lies | The body is read as a stream and counted; reading stops at the cap plus one byte and answers 413; nothing is written | `tests/unit/test_web_upload.py::test_the_body_stops_at_the_cap_whatever_content_length_says` |
| A file name that is a path (`..\\`, `/etc/`, a drive letter, bidi marks) | The name never becomes a path: the bytes are written as `upload.csv` or `upload.xlsx` in a new private temporary folder; only a cleaned display name is kept, and the folder is removed in a `finally` | `::test_the_file_name_never_becomes_a_path`, `::test_the_temporary_file_is_gone_after_success_and_after_failure` |
| A file that is not a trial balance (wrong type, zip bomb, unbalanced, an unreadable cell, XML entities, a macro workbook) | The extension allow-list (`.csv`, `.xlsx`), the media type, then the unchanged ingest: size, row and column caps, the uncompressed-size guard, defusedxml, formulas never evaluated | `::test_a_wrong_extension_is_refused_before_anything_is_written`, `::test_a_wrong_content_type_is_refused`, `::test_a_zip_bomb_is_refused`, `::test_an_unbalanced_tb_is_refused_with_a_plain_message_and_the_row_problems`, `::test_an_unreadable_amount_names_its_row`; the ingest rows of this matrix |
| A second upload while a review is being built or open | 409; one trial balance per run (ADR 0009) | `::test_progress_is_shown_while_working_and_a_second_upload_is_refused`, `::test_upload_is_409_once_a_trial_balance_is_open` |
| Field values that are not valid (a client id with a path, an unknown number format, an extra field) | The `UploadForm` model (extra fields forbidden); a 422 names the field, never the value | `::test_a_bad_form_names_the_field_and_never_the_value` |
| Anything the file holds, reaching the log | Nothing under `web/` names the logger; the one call is `observability.log_failure(event, exc)`, which writes the exception's class and, for an unexpected failure, the frames it passed through (file, line, function: never a value or the message); a refused file logs `ingest_refused: IngestError` | `::test_nothing_from_a_refused_file_reaches_the_log`, `::test_a_failing_review_ends_failed_with_a_plain_message_and_logs_only_the_class`, `tests/unit/test_observability_log.py::test_the_web_layer_never_touches_the_logger` |

The upload changes nothing about the model boundary: the uploaded accounts go to the local
model exactly as a file given on the command line would (same `CliPipeline`), and the host
guard is checked before the URL is printed.

## Existing controls

- Pydantic validation at boundaries; immutable models; unknown fields rejected.
- `.env` and `data/private/` gitignored; spreadsheet/CSV files ignored outside `data/synthetic/`.
- gitleaks in pre-commit and CI (full history).
- Semgrep SAST in CI (`p/python`, `p/security-audit`, `p/github-actions`), failing on any finding.
- CI actions pinned by commit SHA; Dependabot for actions and dependencies;
  CodeQL (runs once the repo is public or Code Security is enabled).
