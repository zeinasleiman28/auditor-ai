# Increment 5 log: the review-queue web UI

Spec: [inc4-5-prompt.md](inc4-5-prompt.md) (steps 14 to 22). Branch `inc5-review-web`, based on
`inc4-local-model`. Commits `inc5(step N): <what>`, one per step, after `uv run poe check` and
`git ls-files data/private evals/results .env` (must print nothing). Mockup: `Claude outputs/
ui-mockup-review-queue.html?layout=B` (grid plus always-on detail panel).

## PLAN

Skeleton written 30 Oct 2026 with increment 4's plan; refined in step 14 before any inc5 code.
Every step is offline (no model call). The web layer never computes an amount, never changes a
status except through `ReviewSession.apply`, never releases except through
`ReviewSession.release`, never writes a file except through `finalize_sign_off`.

### STEP 14: dependencies, once
- `uv add fastapi uvicorn`; `uv add --dev httpx`. Resolved versions pasted.
- `tests/unit/test_dependencies.py::test_runtime_dependencies_are_exactly_the_approved_set` reads
  `pyproject.toml`: the six existing names plus `fastapi` and `uvicorn`, nothing else.

### STEP 15: shared sign-off
- `src/auditor_ai/review/signoff.py`: `SignOffResult` (frozen: `mappings_version`, `mappings_path`,
  `statements_path`, `signoff_path`, `export_path`) and
  `finalize_sign_off(session, released, *, taxonomy, store, releases, now, export_path=None,
  notes=()) -> SignOffResult`, lifted from `cli._review` lines 376 to 395; raises `ReviewError`
  when `released.statements is None` before anything is written. `cli._review` calls it. Exported
  from `review/__init__.py`.
- Tests: `tests/unit/test_review.py::test_finalize_writes_the_three_files_and_returns_their_paths`,
  `::test_finalize_exports_only_when_asked`, `::test_finalize_refuses_when_gates_failed_and_writes_nothing`;
  `tests/unit/test_cli.py::test_review_signs_off_saves_and_exports` unchanged (its line pasted).

### STEP 16: queue view models
- `src/auditor_ai/web/queue.py`: `QueueStatus`, `AmountView` (strings via `format(d, "f")`),
  `QueueRow`, `build_queue(session, rules)`, `sort_rows(rows)`, `counts(rows)`, `LineOption`,
  `line_options(session, rules, code, q="")`. Class from `ChartRules.chart_class`; titles from
  `session.taxonomy.lines_by_id()`. Dormant accounts excluded exactly as `ReviewSession.items()`.
- Tests: `tests/unit/test_web_queue.py`, every case listed in the spec, on the synthetic fixtures
  (including the dual-currency one) and one hand-built list for the sort order.

### STEP 17: audit events
- `src/auditor_ai/web/events.py`: `ReviewEvent`, `EventLog` (`append`, `for_code`, `all`), append-only.
- Tests: `tests/unit/test_web_events.py`.

### STEP 18: the app
- `src/auditor_ai/web/app.py`: `AppState`, `create_app(state) -> FastAPI`; one middleware adds the
  four security headers to every response and `Cache-Control: no-store` to `/api`; one dependency
  checks `X-Review-Token` with `secrets.compare_digest` (401, no detail) and refuses a foreign
  `Origin` (403), where "own origin" is `http://` plus the request's `Host` header (ASSUMPTION-6);
  the routes in the spec with Pydantic request and response models (amounts as `AmountView`
  strings); every mutating route returns 409 after sign-off.
- Tests: `tests/unit/test_web_app.py` with `TestClient`, every case in the spec, including the walk
  of every JSON body asserting no amount is a JSON number, and a grep of the module for `logging`.

### STEP 19: the server and the CLI
- `src/auditor_ai/web/server.py`: `ServeConfig`, `start_url`, `run(app, config, *, runner=uvicorn.run)`
  calling `runner(app, host=..., port=..., access_log=False, log_level="warning")`.
- `cli.py`: `serve` subcommand; builds the session with `_propose` and `_prior_year` as `review`
  does; refuses a non-loopback `--host` (exit 3); prints the start URL once; opens the browser
  unless `--no-browser`.
- Tests: `tests/unit/test_cli.py::test_serve_*` and `tests/unit/test_web_server.py` as in the spec
  (injected runner records kwargs; `webbrowser.open` monkeypatched; same decisions as `review`).

### STEP 20: the page
- `src/auditor_ai/web/static/index.html`, `app.css`, `app.js`: tokens, grid, chips, flags,
  confidence bar, panel sections and keyboard legend lifted from the mockup's layout B; data from
  the API; token from `location.hash`; no inline scripts or handlers, no external URL; dark theme
  via `prefers-color-scheme`. Served by explicit routes reading `importlib.resources`
  (ASSUMPTION-7).
- Tests: `tests/unit/test_web_static.py` as in the spec, including the wheel check after `uv build`
  (a package-data line for `uv_build` is logged as a FINDING if needed). The JavaScript has no
  automated tests; Zeina clicks through at STOP 3.

### STEP 21: failure-matrix rows and threat model
- Rows 30 to 36 (foreign origin, token, bind, note required, second sign-off, action after sign-off,
  access log off), each naming a step 18 or 19 test. `docs/threat-model.md` gains "Local web UI".

### STEP 22: docs, review, STOP 3
- ADR 0007; README "Review in the browser"; roadmap (step 9 "Done (terminal and web)", increments
  list); `docs/firm-deployment.md` uses `serve`; CLAUDE.md Layout and Commands. Then the
  fresh-context review, `inc5(review)` commits, PR TEXT, "READY FOR PR".

### Scoped out (do not drift)
"Approve all auto-passed"; "Re-run proposers"; Export menu; Metrics and Audit-trail pages;
raw-cell provenance (needs `TrialBalanceRow.source`, increment 5b); multi-client or multi-user;
authentication beyond the token; HTTPS; any JavaScript framework or bundler; PDF; UAE; IAS 29/21.

## STEP LOG

(starts at step 14)

## ASSUMPTIONS

- ASSUMPTION-6: the server's own origin for the CSRF check is `http://` + the request's `Host`
  header; no extra `AppState` field. A request without `Origin` passes (same-origin fetches from
  older browsers), as the spec says.
- ASSUMPTION-7: the three static files are served by explicit routes that read the package data
  with `importlib.resources`, with the content type set by extension; Starlette's `StaticFiles`
  mount is not used, so the wheel check and the CSP test cover exactly what is served.
- ASSUMPTION-8: `GET /api/accounts/{code}` answers 404 for a code that is not in the TB; account
  codes in that path are the reason the access log is off (decision (e)).

## FINDINGS

(none yet)

## QUESTIONS FOR ZEINA

(none yet)

## COMMANDS FOR ZEINA

(the `serve` command appears here at step 19)

## PR TEXT

(written at STOP 3)
