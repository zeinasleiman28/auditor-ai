# Increment 5 log: the review-queue web UI

Spec: [inc4-5-prompt.md](inc4-5-prompt.md) (steps 14 to 22). Branch `inc5-review-web`, based on
`main` (increment 4 merged as PR #32). Commits `inc5(step N): <what>`, one per step, after `uv run poe check` and
`git ls-files data/private evals/results .env` (must print only the two tracked placeholders under `data/private/`). Mockup: `Claude outputs/
ui-mockup-review-queue.html?layout=B` (grid plus always-on detail panel).

## PLAN

Skeleton written 30 Oct 2026 with increment 4's plan; refined 5 Nov 2026 before any inc5 code
(this revision). Baseline on `main` after PR B: `1145 passed`. Every step is offline (no model
call). The web layer never computes an amount, never changes a status except through
`ReviewSession.apply`, never releases except through `ReviewSession.release`, never writes a
file except through `finalize_sign_off`. There is no STOP 1 in this run; the review and PR C
follow step 22 without stopping.

Hard rules this plan satisfies: STEP 14 is the only step that touches `pyproject.toml` (and
`uv.lock`); STEP 15 names `tests/unit/test_cli.py::test_review_signs_off_saves_and_exports` as
"must pass unchanged" and pastes its line; every `/api` route in STEP 18 has a token test and an
origin test; nothing in "Scoped out" is built.

### STEP 14: dependencies, once
- Files: `pyproject.toml`, `uv.lock` (this step only), `tests/unit/test_dependencies.py`.
- `uv add fastapi uvicorn`; `uv add --dev httpx`. Resolved versions pasted in the STEP LOG.
- Test `test_runtime_dependencies_are_exactly_the_approved_set`: (1) the names parsed from
  `[project].dependencies` equal `{anthropic, defusedxml, openpyxl, pydantic, pydantic-settings,
  pyyaml, fastapi, uvicorn}`; (2) `httpx` is in the `dev` group and not a runtime dependency;
  (3) the file is read with `tomllib`, not imported.

### STEP 15: shared sign-off
- Files: `src/auditor_ai/review/signoff.py` (new), `src/auditor_ai/review/__init__.py`,
  `src/auditor_ai/cli.py` (`_review` lines 377 to 396 replaced by one call), `tests/unit/test_review.py`.
- `SignOffResult` (frozen: `mappings_version: str`, `mappings_path`, `statements_path`,
  `signoff_path`, `export_path: Path | None`) and
  `finalize_sign_off(session, released, *, taxonomy, store, releases, now, export_path=None,
  notes=()) -> SignOffResult`: `Approval` -> `save_final_mappings` -> `session.sign_off` ->
  `store.save` -> `releases.save` -> `export_excel` when `export_path` is given. Raises
  `ReviewError` when `released.statements is None` before anything is written.
- Tests (`tests/unit/test_review.py`): `test_finalize_writes_the_three_files_and_returns_their_paths`
  (the three paths exist, `mappings_version` equals the saved file's version, `export_path is None`);
  `test_finalize_exports_only_when_asked` (workbook at `export_path`, cover cell says signed);
  `test_finalize_refuses_when_gates_failed_and_writes_nothing` (`ReviewError`; the private folder
  has no file after). `tests/unit/test_cli.py::test_review_signs_off_saves_and_exports` **must pass
  unchanged**; its line is pasted in the STEP LOG.

### STEP 16: queue view models
- Files: `src/auditor_ai/web/__init__.py`, `src/auditor_ai/web/queue.py`, `tests/unit/test_web_queue.py`.
- `QueueStatus(StrEnum)` = the five `MappingStatus` values + `UNPROPOSED`; `AmountView(currency,
  debit, credit)` with `format(Decimal, "f")`; `QueueRow` exactly as the spec; `build_queue(session,
  rules)`; `sort_rows`; `counts`; `LineOption`; `line_options(session, rules, code, q="")`.
  Class from `ChartRules.chart_class`; titles from `session.taxonomy.lines_by_id()`; dormant
  accounts excluded exactly as `ReviewSession.items()` (no decision and debit == credit in every
  currency); `balance_side` from `mapping.saved.balance_side` as the session does.
- Three most important assertions: every non-dormant code appears exactly once and a dual-currency
  code has two `AmountView`s (`tb_lbp_usd_two_currency`); the hand-built sort is exactly
  [RULE-flagged 0.95, plain 0.41, plain 0.77, plain 1.00 by code]; every amount string
  round-trips through `Decimal` equal to the TB row (no float formatting). Plus: statuses and
  counts match `session.decisions`; a dormant account is excluded; REJECTED shows as REJECTED;
  `line_options` marks a subtotal and a wrong-class target as violating, the right one as not.

### STEP 17: audit events
- Files: `src/auditor_ai/web/events.py`, `tests/unit/test_web_events.py`.
- `ReviewEvent` (frozen) and `EventLog` with `append`, `for_code`, `all`; append-only, no remove or clear.
- Assertions: append then `all()` returns it; `for_code` filters by code; the returned tuple is a copy
  (mutating a list built from it changes nothing, and the class has no `remove`/`clear`).

### STEP 18: the app
- Files: `src/auditor_ai/web/app.py`, `tests/unit/test_web_app.py`.
- `AppState` and `create_app(state) -> FastAPI` as the spec. One `http` middleware adds
  `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'`, `X-Content-Type-Options:
  nosniff`, `Referrer-Policy: no-referrer` to every response and `Cache-Control: no-store` to every
  `/api` response. One dependency `guard` on every `/api` route: `X-Review-Token` compared with
  `secrets.compare_digest` (401, detail "unauthorized"), then `Origin` compared with
  `http://<Host>` (403 "forbidden origin"; no Origin passes; ASSUMPTION-6). Pydantic models for
  every request and response; amounts only as `AmountView` strings. After sign-off every mutating
  route returns 409 "already signed off". `GET /` and `GET /static/{name}` carry the headers but no
  token check (the page needs the fragment first); `{name}` is matched against the two asset names
  only (404 otherwise), so there is no path traversal.
- Routes, each with its two guard checks (T = token test, O = origin test, both parametrised over
  every route in `test_web_app.py::test_every_api_route_needs_the_token` and
  `::test_every_api_route_refuses_a_foreign_origin`):

  | Route | Does | T | O |
  |---|---|---|---|
  | `GET /api/engagement` | entity, period, currencies, client id, reviewer, file name, counts, propose summary, signed | yes | yes |
  | `GET /api/queue` | every `QueueRow`, sorted | yes | yes |
  | `GET /api/accounts/{code}` | the row, its events, the file's notes count; 404 unknown | yes | yes |
  | `GET /api/accounts/{code}/lines?q=` | `LineOption` list | yes | yes |
  | `POST /api/accounts/{code}/decision` | approve, reject, correct (line_id + note, 422 otherwise), skip; `ReviewError` -> 400; 404 unknown; appends an event; returns row + counts | yes | yes |
  | `POST /api/decisions/bulk` | approve or reject many; every code must exist and have a proposal, checked before any is applied (400 names the offenders) | yes | yes |
  | `GET /api/release` | gates, moves (with acknowledged flag), ready, signed | yes | yes |
  | `POST /api/release/acknowledge` | `{line_id}`; `ReviewError` -> 400 | yes | yes |
  | `POST /api/sign-off` | `{reviewer, confirm}`; 409 signed or gates failing; 403 wrong name; 422 confirm false; success calls `finalize_sign_off` | yes | yes |
  | `GET /api/events` | every event | yes | yes |

- Three most important assertions: the token/origin parametrised pair above (401 without or with a
  wrong token; 403 with `Origin: http://evil.example` even with the right token; 200 with the own
  origin and with no Origin); the walk of every JSON body in the test asserting no amount is a JSON
  number; sign-off writes the three files into a temporary private dir, a second sign-off is 409
  and a decision after sign-off is 409. Plus every other case the spec lists, and
  `test_the_app_module_never_logs` (the source text of `app.py` has no `logging`).
- The correction note: a new `ReviewSession.correct(code, line_id, note)` method (tested in
  `test_review.py`) applies the correction through `apply(CORRECT)` and then re-validates the
  decision with `" — note: <note>"` appended to its rationale, truncated to the 1000-char
  `Rationale` limit (never the "mapped by" prefix), because the decision says "add a method to
  ReviewSession with a test; do not reimplement".

### STEP 19: the server and the CLI
- Files: `src/auditor_ai/web/server.py`, `src/auditor_ai/cli.py`, `tests/unit/test_web_server.py`,
  `tests/unit/test_cli.py` (new `test_serve_*` tests only).
- `ServeConfig(host, port, open_browser)`, `start_url(config, token)`, `run(app, config, *,
  runner=uvicorn.run)` calling `runner(app, host=..., port=..., access_log=False, log_level="warning")`.
- `serve` subcommand: file options + pipeline options + `--reviewer`, `--port 8765`, `--host
  127.0.0.1`, `--no-browser`; builds the session with `_propose` and `_prior_year` exactly as
  `_review`; `--host` not loopback -> `UsageError` (exit 3) naming loopback; prints the URL once;
  `webbrowser.open` unless `--no-browser`; then `server.run`. `main` gains an injectable `runner`
  for tests (default `uvicorn.run` through `server.run`).
- Three most important assertions: the injected runner's kwargs have `access_log is False` and
  `log_level == "warning"`; `--host 0.0.0.0` and `--host 192.168.1.5` exit 3 naming loopback and
  the runner is never called; the session built by `serve` has the same sorted `(code, status,
  line_id)` as the one built by `review` for the same args. Plus: the printed URL contains the
  token and the port; `--no-browser` means `webbrowser.open` is not called.

### STEP 20: the page
- Files: `src/auditor_ai/web/static/index.html`, `app.css`, `app.js`, `tests/unit/test_web_static.py`.
- Lifted from the mockup's layout B: the light and dark tokens, the grid columns, chips, flags,
  confidence bar, panel sections (header, Source, Why?, History, Edit), keyboard legend. Fake data
  replaced by fetches with `X-Review-Token` from `location.hash`. Behaviour exactly as the spec
  (tabs, keys, selection bar with TSV copy, edit section with line picker and required note,
  Release view with gates, moves and the sign-off form, toast for API errors, dark theme via
  `prefers-color-scheme`). The "Re-run proposers", "Export", "Approve all auto-passed", "Audit
  trail" and "Metrics" controls of the mockup are not built (scoped out).
- Assertions: `index.html` references only `/static/app.css` and `/static/app.js`; none of the
  three files contains `http://` or `https://`; no `on[a-z]+=` attribute in `index.html`; the
  three files ship in the wheel (`uv build` then inspect the wheel's zip listing).
- **The JavaScript has no unit tests.** Browser automation is out of scope; Zeina clicks through
  after the merge (week plan Step B4).

### STEP 21: failure-matrix rows and threat model
- Rows 31 to 37 (foreign origin, token, bind, note required, second sign-off, action after
  sign-off, access log off), each naming a step 18 or 19 test. `docs/threat-model.md` gains
  "Local web UI": attacker in the same browser, attacker on the LAN, what the token, origin and
  bind controls stop and what they do not (a compromised machine).

### STEP 22: docs, review, PR C
- ADR 0007; README "Review in the browser"; roadmap (step 9 "Done (terminal and web)", increment
  5 done, 5b next); `docs/firm-deployment.md` uses `serve`; CLAUDE.md Layout and Commands. Then
  the fresh-context review (six questions), `inc5(review)` commits, PR TEXT, boot check, PR C.

### Scoped out (do not drift)
"Approve all auto-passed"; "Re-run proposers"; Export menu; Metrics and Audit-trail pages;
raw-cell provenance (sheet/row/raw text; needs `TrialBalanceRow.source`, increment 5b);
multi-client or multi-user; authentication beyond the token; HTTPS; any JavaScript framework or
bundler; PDF; UAE; IAS 29/21.

## STEP LOG

Baseline on `main` after PR B (`e4d7ab5`, 5 Nov 2026): `1145 passed in 11.69s`.

### STEP 14 (5 Nov 2026): inc5(step 14): add fastapi, uvicorn and httpx (approved 29 Oct)
- `uv add fastapi uvicorn` resolved `fastapi==0.162.0`, `starlette==1.10.0`, `uvicorn==0.54.0`;
  `uv add --dev httpx` resolved `httpx==0.28.1`. `pyproject.toml` gains `fastapi>=0.162.0`,
  `uvicorn>=0.54.0` (runtime) and `httpx>=0.28.1` (dev); no other step touches it.
- `tests/unit/test_dependencies.py`: red `2 failed in 0.13s` before the add, green `2 passed in
  0.02s` after. `test_runtime_dependencies_are_exactly_the_approved_set` reads `pyproject.toml` with
  `tomllib` and asserts the runtime names are exactly the six existing plus `fastapi` and `uvicorn`;
  `test_httpx_is_a_dev_dependency_only` asserts `httpx` is in the dev group and not runtime.
- `poe check`: `1147 passed`, coverage 100%, ruff, format, mypy clean.

### STEP 15 (5 Nov 2026): inc5(step 15): shared sign-off
- `src/auditor_ai/review/signoff.py`: `SignOffResult` and `finalize_sign_off(session, released, *,
  taxonomy, store, releases, now, export_path=None, notes=())`, lifted from `cli._review`;
  refuses with `ReviewError` before any write when `released.statements is None`. `cli._review`
  now calls it (the `Approval`, `save_final_mappings` and `export_excel` imports left `cli.py`).
  Exported from `review/__init__.py`.
- FINDING-1 (see FINDINGS): a top-level `from auditor_ai.export import export_excel` in the review
  package is an import cycle; the exporter is imported inside the function.
- Red (collection error, `ImportError` on `SignOffResult`): `1 error in 0.56s`. Green:
  `3 passed, 38 deselected in 0.53s` for `test_finalize_writes_the_three_files_and_returns_their_paths`,
  `test_finalize_exports_only_when_asked`, `test_finalize_refuses_when_gates_failed_and_writes_nothing`.
- `tests/unit/test_cli.py::test_review_signs_off_saves_and_exports` **unchanged** (`git diff --stat`
  on the file is empty): `1 passed in 2.90s`.
- `poe check`: `1150 passed`, coverage 100%.

### STEP 16 (5 Nov 2026): inc5(step 16): queue view models
- `src/auditor_ai/web/__init__.py` (package docstring) and `src/auditor_ai/web/queue.py`:
  `QueueStatus`, `AmountView`, `QueueRow`, `LineOption`, `build_queue`, `sort_rows`, `counts`,
  `line_options`, exactly the signatures in the PLAN. Amounts via `format(Decimal, "f")`; class
  from `ChartRules.chart_class`; titles from the taxonomy; dormant exclusion as the session.
- Red (module absent): `1 error in 0.49s`. Green: `8 passed in 0.35s` in `tests/unit/test_web_queue.py`
  (one row per non-dormant code; statuses and counts match the session; class and side; dormant
  excluded and REJECTED shown; dual-currency fixture has one row with two amounts; every amount
  round-trips through `Decimal`; the hand-built sort is `[100/0.95 hard, 200/0.41, 300/0.77,
  500/1.00]`; `line_options` never offers a subtotal and marks the class-7-to-cash target).
- `poe check`: `1158 passed`, coverage 100%.

### STEP 17 (5 Nov 2026): inc5(step 17): audit events
- `src/auditor_ai/web/events.py`: `ReviewEvent` (frozen) and `EventLog` with `append`, `for_code`,
  `all`; no `remove`, no `clear`; readers get tuples.
- Red (module absent): `1 error in 0.49s`. Green: `3 passed` in `tests/unit/test_web_events.py`
  (append then read; `for_code` filters; copies out and no remove/clear attribute).
- `poe check`: `1161 passed`, coverage 100%.

### STEP 18 (5 Nov 2026): inc5(step 18): the app
- `ReviewSession.correct(code, line_id, note)` (session.py): the correction through `_human`,
  the note appended as `" — note: <note>"` and cut at 1000 characters (never the prefix),
  validated as a `Rationale` before `_set`, so a bad note changes nothing. Tests in
  `test_review.py`: `test_correct_with_a_note_keeps_the_note_on_the_rationale`,
  `test_correct_truncates_the_note_never_the_prefix`, `test_bad_corrections_change_nothing`
  (blank note, non-leaf line, control character): `10 passed` with the existing correct tests.
- `src/auditor_ai/web/app.py`: `AppState`, `create_app`; the ten `/api` routes of the PLAN table
  behind one `guard` dependency (token with `secrets.compare_digest` -> 401 empty body; foreign
  `Origin` -> 403); one middleware for the three security headers and `Cache-Control: no-store`
  on `/api`; docs, redoc and openapi pages off; every mutating route 409 after sign-off; the
  bulk route checks every code before applying any. Year-over-year moves are remembered in
  `AppState.move_details` so an acknowledged move is still listed with `acknowledged: true`.
- Red (module absent): `1 error in 1.17s`. Green: `33 passed in 2.44s` in
  `tests/unit/test_web_app.py`, including `test_every_api_route_needs_the_token` and
  `test_every_api_route_refuses_a_foreign_origin` (both parametrised over the ten routes, and
  `test_the_route_list_covers_every_api_route` proves the list is the app's whole `/api`
  surface), the walk of every JSON body (`debit`/`credit` always strings; the only floats are
  `confidence`), sign-off into a temporary private dir with a second sign-off and every later
  mutation at 409, and `test_the_app_module_never_logs`.
- Found while writing: the sample TB's 101 is material (22% of debits), so the auto-passed
  fixture account is 758 (0.2%); this FastAPI wraps an included router as one route entry, so
  the completeness test reads `original_router.routes`.
- `poe check`: `1199 passed`, coverage 100%.

### STEP 19 (5 Nov 2026): inc5(step 19): the server and the CLI
- `src/auditor_ai/web/server.py`: `ServeConfig`, `start_url` (token in the fragment), `run(app,
  config, *, runner=None)` calling `uvicorn.run` (or the injected runner) with `host`, `port`,
  `access_log=False`, `log_level="warning"` and nothing else.
- `cli.py`: the `serve` subcommand (file and pipeline options, `--reviewer`, `--port 8765`,
  `--host 127.0.0.1`, `--no-browser`); `_serve` refuses a non-loopback host through
  `netguard.host_kind` before anything runs, builds the session with the same `_propose` and
  `_prior_year` calls as `_review` (their output is both printed and kept as the engagement's
  `propose_summary`), prints the start URL once, opens the browser unless `--no-browser`, then
  `server.run`. Exit 0 when the browser session signed off, 1 otherwise (as `review`). `main`
  gains an injectable `runner` for tests. The whole-file ingest notes (delimiter, header row,
  totals row) are the page's "N file notes".
- Also here: the step 18 `release()` helper lost an unreachable branch (the yoy gate is always in
  the results), which had left coverage at 99.98%.
- Green: `tests/unit/test_web_server.py` (3) and `tests/unit/test_cli.py::test_serve_*` (7, hosts
  parametrised): the runner receives exactly `access_log=False, log_level="warning"`;
  `--host 0.0.0.0`, `192.168.1.5`, `ollama`, `8.8.8.8` exit 3 naming loopback with the runner
  never called; the URL contains the token and the port and is printed once; `--no-browser`
  leaves `webbrowser.open` uncalled; the session built by `serve` has the same sorted
  `(code, status, line_id)` as the one `review` builds for the same args (the terminal screen
  is replaced by a spy that records the session). Red lines: the serve tests failed with
  `unrecognized arguments: serve` before the subcommand existed (same run, module written in
  between).
- `poe check`: `1209 passed`, coverage 100%.

### STEP 20 (5 Nov 2026): inc5(step 20): the page
- `src/auditor_ai/web/static/index.html`, `app.css`, `app.js`. Layout B of the mockup: the light
  and dark tokens (dark through `prefers-color-scheme`), the grid columns, chips, flags count,
  confidence bar, the panel's header, Source, Why?, History and Edit sections, the keyboard
  legend, the floating selection bar. Fake data replaced by `fetch` with `X-Review-Token`
  read once from `location.hash`; a missing token shows the "open the URL printed by
  auditor-ai serve" card and stops. Tabs are the status counts (landing `needs_review`, plus
  `all`); keys ↑/↓ (Shift extends the selection), A, R, E, S, Esc, `/` for the filter; the edit
  section fetches `/lines?q=` as you type, greys violating lines with their reason, requires a
  note (1 to 500 characters) and previews "who · CORRECT · old → new"; the selection bar does
  Approve, Reject (bulk route) and Copy as TSV (code, name, line, status); the Release view lists
  gates PASS/FAIL with details, moves with an Acknowledge button each, and the sign-off form
  (name typed exactly plus a checkbox) enabled only when ready; after success the saved paths
  show and every action is disabled. API errors go to a toast with the server's detail. Dark
  theme tokens are the mockup's. No inline script, no inline style attribute (widths are set
  through the CSSOM so the CSP holds), no inline handler, no external URL. The mockup's "Re-run
  proposers", "Export", "Approve all auto-passed", "Audit trail" and "Metrics" are not built.
- `app.py`: `GET /` and `GET /static/{name}` serve the three files from the package with
  `importlib.resources`; `{name}` is looked up in a two-entry dict (404 otherwise), so
  `/static/index.html`, `/static/app.py` and a traversal attempt are 404. No token on these two
  routes (the browser needs the page before it can read the fragment); the security headers
  apply to them too. The docs, redoc and openapi routes are off (404).
- Tests: `tests/unit/test_web_static.py` (8: the page references only the two assets and has no
  inline script or style element; no `http://`/`https://` in any file; no `on*=` or `style=`
  attribute; the script uses `.style.width`, never a `style="` string; `uv build --wheel`
  into a temp dir and the three files are in the wheel's listing) and
  `test_web_app.py::test_the_page_and_its_assets_need_no_token_and_nothing_else_is_served`.
  Red: the static tests failed on missing files before this step's files existed; green:
  `41 passed in 4.79s` for the static and app modules together.
- No `uv_build` package-data line was needed: the wheel already carries the files.
- **The JavaScript has no automated tests.** Browser automation is out of scope; Zeina clicks
  through after the merge (week plan Step B4). `node --check` is run on it when node is present.
- `poe check`: `1217 passed`, coverage 100%.

### STEP 21 (5 Nov 2026): inc5(step 21): failure-matrix rows and threat model
- `docs/failure-matrix.md` rows 31 to 37: foreign origin (CSRF), missing or wrong token,
  non-loopback bind, correction without a note, second sign-off, decision after sign-off,
  account data in a server log; each names its step 18 or 19 test.
- `docs/threat-model.md`: the browser → local server trust boundary and a "Local web UI"
  section (attacker in the same browser, on the LAN, another user of the machine, the log, the
  reviewer's own mistakes; what the controls do not stop: a compromised machine, a shared URL,
  no HTTPS).
- Docs only; `poe check` unchanged at `1217 passed`.

### STEP 22 (5 Nov 2026): inc5(step 22): docs
- `docs/adr/0007-web-review-ui-is-a-thin-layer.md` (context, decision, why "Approve all
  auto-passed" is not built, consequences: one process per TB, 5b for provenance and persisted
  events). README "Review in the browser" (the serve command, the printed URL, the keys, what
  sign-off does) and the Status paragraph. `docs/roadmap.md`: step 9 "Done (terminal and web)",
  increment 5 done, 5b next. `docs/firm-deployment.md`: step 7 uses `serve`. CLAUDE.md: Layout
  lines for `web/` and `review/signoff.py`, the `serve` command in Layout and Commands.
- Docs only; `poe check` unchanged.

## ASSUMPTIONS

- ASSUMPTION-6: the server's own origin for the CSRF check is `http://` + the request's `Host`
  header; no extra `AppState` field. A request without `Origin` passes (same-origin fetches from
  older browsers), as the spec says.
- ASSUMPTION-7: the three static files are served by explicit routes that read the package data
  with `importlib.resources`, with the content type set by extension; Starlette's `StaticFiles`
  mount is not used, so the wheel check and the CSP test cover exactly what is served.
- ASSUMPTION-9: a queue row without a confidence (unproposed) sorts as confidence 0 in
  `sort_rows`: after the hard-flagged rows, before every proposal. The spec orders only proposals.
- ASSUMPTION-10: `--host` is checked as the URL `http://<host>:<port>/` through `host_kind`, so
  only `127.0.0.1`, other 127/8 addresses and `localhost` pass; an IPv6 loopback typed as `::1`
  is refused (fail closed) until someone needs it.
- ASSUMPTION-8: `GET /api/accounts/{code}` answers 404 for a code that is not in the TB; account
  codes in that path are the reason the access log is off (decision (e)).

## FINDINGS

- FINDING-1 (5 Nov, step 15): `cli` imports `export`, `export.excel` imports `review.models`, and
  importing any `review` submodule runs `review/__init__.py`, which imports `signoff`. A top-level
  `from auditor_ai.export import export_excel` in `signoff.py` therefore failed with a partially
  initialised package (`ImportError` at test collection). The exporter is imported inside
  `finalize_sign_off`, with a comment; no other change.

## QUESTIONS FOR ZEINA

(none yet)

## COMMANDS FOR ZEINA

Start the review queue on the synthetic fixture (prints the URL and opens the browser):
```
uv run auditor-ai serve data/synthetic/tb_small_usd.csv --client demo --reviewer "Zeina" --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD
```
Add `--no-browser` to only print the URL, `--port` to change 8765, `--export out/signed.xlsx` to
export at sign-off. Stop it with Ctrl+C. One process serves one TB for one reviewer.

## PR TEXT

(written at STOP 3)
