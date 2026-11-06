# Audit B: `fix/codex-audit` against `main` (6 Nov 2026)

Fresh-context, read-only audit of branch `fix/codex-audit` (Phase 1 Codex fixes, Phase 2
browser tests) against `main` at `b063bd6`. Nothing was changed except the question-8
mutation, reverted and proven reverted below. Nothing under `data/private/`, `evals/results/`
or `.env` was read.

## Verdict

**PASS, no FAIL item.** Every `/api` route sits behind one guard (token, then origin) and the
test `test_the_route_list_covers_every_api_route` pins the parametrised route list to the served
set, so the per-route token and origin tests cannot drift; removing the origin check made all
11 origin tests fail and nothing else. Every status change, release and file write in `web/app.py`
goes through `ReviewSession.apply` / `correct` / `release`, `finalize_sign_off` or
`retry_export`; the four mutating routes hold `AppState.lock`. No amount is a JSON number, no
`float()` or `round()` touches a `Decimal`, the web layer never logs, the access log is off and
asserted by two tests, and the Phase 1 redaction holds: no ingest error f-string echoes a cell
value. The new tests are real: the race test asserts a digest equality, the export tests assert
the three saved files are byte-identical after the retry, the JS tests run the extracted
functions under node, and the 11 browser tests pass in 14 s. The residual findings are all
L-rated: a `GET /api/release` that writes a cache dict outside the lock, a dead-defence line in
the loader that would echo values if ever reached, and three tests that check source text rather
than behaviour.

## Baseline output

`uv run poe check` (exit 0):
```
Poe => ruff check .                All checks passed!
Poe => ruff format --check .       (clean)
Poe => mypy                        Success: no issues found in 58 source files
Poe => pytest --cov ...            TOTAL 4399 0 964 0 100%
                                   1278 passed, 11 deselected in 31.24s
```
`git diff main...fix/codex-audit --stat`: 30 files changed, 1661 insertions(+), 153 deletions(-)
(src: `cli.py` +39, `ingest/amounts.py`, `ingest/loader.py`, `review/signoff.py` +77,
`web/app.py` +121, `web/queue.py` +26, `web/static/app.js` +72; tests: `tests/browser/*` +553,
`test_cli.py` +104, `test_web_app.py` +135, `test_web_static.py` +71, `test_web_queue.py` +48,
`test_review.py` +57; plus `pyproject.toml`, `uv.lock`, four truth files, docs).

`git ls-files data/private evals/results .env`:
```
data/private/.gitkeep
data/private/README.md
```

## The nine questions

| # | item | PASS/FAIL | evidence | risk |
|---|---|---|---|---|
| 1 | Bypass | PASS | `grep -nE "state\.session\.\|finalize_sign_off\|retry_export\|\.save(\|open(\|write_text" src/auditor_ai/web/app.py`: session calls at app.py:288, 293, 297 (`release()`), 322, 328-329, 369 (`correct`), 371 and 390 (`apply`), 382, 423 (`acknowledge`), 437; `finalize_sign_off` at 446 (store/releases only passed as arguments, 450-451); `retry_export` at 471. No `.save(`, `open(` or `write_text` anywhere; the only file reads are the static assets (308, 316). Status changes: 369, 371, 390 only. In-memory writes: `state.events.append` (287), `state.move_details` (301), `state.signed` (465, 478). | L |
| 2 | Auth | PASS | `APIRouter(prefix="/api", dependencies=[Depends(guard)])` app.py:266; `guard` 257-264 checks the token (`secrets.compare_digest`, 401 empty body) then the origin (403). Table below. Lock held by all four mutating routes (361, 379, 420, 431). | L |
| 3 | Amounts | PASS | `grep -rnE "float(\|round(\|Decimal\|\.quantize\|: float\|int(" src/auditor_ai/web/`: only `confidence: float \| None` (app.py:116, queue.py:50), `_text(amount: Decimal) -> str` = `format(amount, "f")` (queue.py:68-69), and `toFixed`/`Math.round` on `r.confidence` in app.js:129,199. No `float()`, no `round()`. `test_no_amount_in_any_json_response_is_a_number` (test_web_app.py:571) walks five bodies: every `debit`/`credit` leaf is a `str`, the only float is `confidence`. | L |
| 4 | Leakage | PASS | Logs: `grep -rnE "logging\|get_logger\|print(\|logger" src/auditor_ai/web/ src/auditor_ai/review/signoff.py` returns nothing. Access log: `server.py:32` `access_log=False, log_level="warning"`, asserted by `test_web_server.py:18` and `:31` (exact kwargs) and `test_cli.py:875` (through `serve`). Client-facing details: `decide` returns the session's message for the code the client named (session.py:121,163); `bulk` returns the bad codes the client sent (app.py:386); `SavedMappingsError` (path with client id) is replaced by a constant 409 (app.py:458-464, test at test_web_app.py:541). Ingest stderr after Phase 1: every `AmountError` and `_CellError` names a label, a row, a count, a currency or a type (amounts.py:85,99,128-131,134,144,147,153,160; loader.py:230-243,248,268,279,286,296,372,377,381-383,419-423,447,454,463,469,486,514). Values appear only in `state.note(...)` lines (loader.py:239,284,344-346; amounts.py:133), which are stdout notes for the reviewer (fix-e-log ASSUMPTION-1). `test_ingest_errors_never_echo_a_code_name_or_amount` (test_cli.py:151) runs five sentinels through `ingest` and `serve` and asserts each category line is present (so nothing hides behind `MAX_REPORTED_ERRORS = 50`). Committed files: none (ls-files above). Residual: loader.py:544 `[e["msg"] for e in exc.errors()]` passes `TrialBalance` validator text through, and `trial_balance.py:92,103` echo codes and totals; unreachable today because the per-row duplicate check (379-384) and `_check_balanced` (498-499, only with no row error) raise first, and the only reachable case is the period check (dates). | L |
| 5 | CSRF/CSP | PASS | Headers test pasted below. `index.html`: one `<script src="/static/app.js">` (line 73), no inline script, no `on*=` attribute (the `grep -i "on[a-z]+="` hit on line 5 is `content=` inside `<meta name="viewport">`, not a handler; `test_index_has_no_inline_handlers_or_styles` uses `\son[a-z]+=` and passes), no `http://` or `https://` in any of the three files (`grep -c` = 0 for app.js and app.css; `test_no_external_url_in_any_file`). | L |
| 6 | Hollow tests | PASS (none hollow) | See "Hollow tests" below. | L |
| 7 | Layering | PASS | `grep -rnE "^(from\|import) .*(evals\|synthetic)" src/auditor_ai/web/`: nothing. `grep -rnE "auditor_ai\.web" src/auditor_ai/ \| grep -v web/`: only `cli.py:87-89` (the allowed importer) and a docstring in `observability/log.py:11`. `observability/` imports: `json, logging, sys, datetime, typing, auditor_ai.config, auditor_ai.observability.*, math, collections.abc, dataclasses, decimal` (no `mapping`). | L |
| 8 | Mutation | PASS | Output below: `11 failed, 31 passed in 4.43s`, exactly the 11 origin tests; reverted; `git status --short` shows only the pre-existing untracked baseline. | L |
| 9 | Refactor proof | PASS | `git diff main...fix/codex-audit -- tests/unit/test_agent.py \| wc -c` = `0`. `test_cli.py` hunks: `@@ -109,6 +109,68` (adds `test_ingest_errors_never_echo...`), `@@ -271,6 +333,32` (adds `test_review_with_a_failed_export_is_signed_and_warns`), `@@ -334,7 +422,8` (inside `test_unknown_code_in_hand_mappings_is_a_usage_error`), `@@ -1035,6 +1124,19` (adds `test_serve_tells_the_app_whether...`). `test_review_signs_off_saves_and_exports` (line 249) is in no hunk; its md5 is `25b9b7cf...` on both `main` and the branch. | L |

### Route x (token, origin, lock)

| route | token | origin | lock | note |
|---|---|---|---|---|
| `GET /` | no | no | no | the page (app.py:306); allowed |
| `GET /static/{name}` | no | no | no | two names only, else 404 (311-316); allowed |
| `GET /api/engagement` | yes | yes | no | read-only |
| `GET /api/queue` | yes | yes | no | read-only |
| `GET /api/accounts/{code}` | yes | yes | no | read-only |
| `GET /api/accounts/{code}/lines` | yes | yes | no | read-only |
| `POST /api/accounts/{code}/decision` | yes | yes | yes (361) | `apply`/`correct` |
| `POST /api/decisions/bulk` | yes | yes | yes (379) | `apply` per code |
| `GET /api/release` | yes | yes | no | writes `state.move_details` (301) outside the lock; see fix 1 |
| `POST /api/release/acknowledge` | yes | yes | yes (420) | `acknowledge` |
| `POST /api/sign-off` | yes | yes | yes (431) | `finalize_sign_off` / `retry_export` |
| `GET /api/events` | yes | yes | no | read-only |
| `GET /api/metrics` | yes | yes | no | read-only |

Token and origin come from the one router dependency (266), so no `/api` route can miss either;
`test_the_route_list_covers_every_api_route` (test_web_app.py:141) asserts the served `/api`
set equals the parametrised `ROUTES`, which feed `test_every_api_route_needs_the_token` (160) and
`test_every_api_route_refuses_a_foreign_origin` (176).

### Q5: the headers test (tests/unit/test_web_app.py:188)
```python
def test_every_response_carries_the_security_headers(client: TestClient) -> None:
    for path in ("/api/queue", "/api/nowhere", "/nowhere"):
        response = client.get(path)
        assert response.headers["Content-Security-Policy"] == (
            "default-src 'self'; frame-ancestors 'none'"
        )
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        if path.startswith("/api"):
            assert response.headers["Cache-Control"] == "no-store"
```

### Q6: hollow tests, module by module

- `web/queue.py`: none. `test_amounts_round_trip_through_decimal` (test_web_queue.py:185)
  compares each string with `format(decimal, "f")` and parses it back; the three
  `empty_queue_reason` tests (249, 262, 281) assert presence and absence of each clause per
  `(agent_ran, saved_found)` case and `None` for a proposed or empty queue. Not hollow.
- `web/events.py`: none; `test_readers_get_copies_and_the_log_is_append_only` (test_web_events.py:32)
  grows the log after a snapshot and checks the snapshot did not.
- `web/app.py`: `test_the_app_module_never_logs` (test_web_app.py:592) greps the source for
  `logging` and `print(`; a `from auditor_ai.observability import get_logger` would pass it.
  Weak, not hollow (the feature is a negative). See fix 3.
- `web/server.py`: none; both runner tests assert the exact kwargs dict.
- `web/static`: `test_the_filter_input_resets_the_selection_anchor` (106) and
  `test_the_empty_state_shows_the_engagement_reason` (131) are source-text greps: they fail if
  the text is deleted but pass if it sits in dead code. Weak. The node tests are real.
- `review/signoff.py`: none; `test_a_failed_export_leaves_a_signed_release_that_can_be_exported_again`
  (test_review.py:568) checks bytes and `st_mtime_ns` of the three files before and after the retry.
- The branch's new tests: `test_ingest_errors_never_echo_a_code_name_or_amount`: real (five
  sentinels, two commands, every category asserted present). The race test (test_web_app.py:428):
  real; it asserts one release, one mappings file, and `statements_digest(rebuilt) ==
  release.signoff.statements_sha256`; the log records it red without the lock (not re-verified
  here, the brief allows only the Q8 mutation). The failed-export route test (486): real
  (`export_error` set, three files unchanged byte for byte after the retry, third post 409, event
  order). `test_move_focus_after_the_anchor_is_filtered_out`: real, runs the extracted
  `moveFocus` under node v24.16.0 (present; nothing skipped in the check run) and asserts the full
  state. `tests/browser/test_click_through.py`: ten items, one session, assertions on DOM text,
  counts, clipboard columns, gate chips, the lock and the three files; run here:
  `uv run pytest -m browser tests/browser -q --no-cov` -> `11 passed in 14.48s`;
  `git status --short` unchanged afterwards (the `browser-demo` files were removed).

### Q8: the mutation
Removed app.py:263-264 (`sed -i '263,264d'`); `git diff` showed exactly those two lines gone.
`uv run pytest -q --no-cov tests/unit/test_web_app.py`:
```
FAILED tests/unit/test_web_app.py::test_every_api_route_refuses_a_foreign_origin[/api/engagement]
FAILED ...[/api/queue]  ...[/api/accounts/411]  ...[/api/accounts/411/lines]
FAILED ...[/api/accounts/411/decision]  ...[/api/decisions/bulk]  ...[/api/release]
FAILED ...[/api/release/acknowledge]  ...[/api/sign-off]  ...[/api/events]  ...[/api/metrics]
11 failed, 31 passed in 4.43s        (each: assert 200 == 403)
```
`git checkout -- src/auditor_ai/web/app.py`; `git status --short`:
```
?? AUDIT-codex.md
?? AUDIT-haiku.md
?? AUDIT.md
?? "Claude outputs/"
```
`git diff --stat -- src/auditor_ai/web/app.py` is empty.

## Top fixes (small increments)

1. **L. `GET /api/release` writes `state.move_details` outside the lock** (app.py:296-302 via
   398). Hold `state.lock` in `release_view` (or make the cache write happen only in the locked
   routes). Proving test: a thread holding `state.lock` while the client issues `GET /api/release`;
   the reply must not arrive until the lock is released.
2. **L. loader.py:544 is a dead defence that would echo values.** Map `TrialBalance` validation
   errors to the same category text as `_check_balanced` and the duplicate check (or raise a
   constant message with the row-less category). Proving test: monkeypatch `loader.TrialBalance`
   with a stub whose validator raises `ValueError("SENTINEL 999123")`; assert the `IngestError`
   text has no sentinel.
3. **L. Strengthen `test_the_app_module_never_logs`.** Also assert `get_logger` and
   `observability.log` are absent from `app.py`, `queue.py`, `events.py`, `server.py`, and
   drive every route with `caplog.at_level(logging.DEBUG, logger="auditor_ai")` asserting
   `caplog.records == []`.
4. **L. Turn the two source-grep static tests into node runs.** Extract the filter `input`
   handler and the empty-state branch of `render` the way `moveFocus` and `fetchLines` are, and
   assert `S.anchor === null` and the reason text in the produced markup.
5. **L. Threat-model line for DNS rebinding.** `own` is built from the `Host` header
   (app.py:262), so a rebound origin equals it; the token (fragment, never sent) is the actual
   defence. One sentence in `docs/threat-model.md`; no code change, no test.

## Questions for Zeina

1. Should `GET /api/release` be read-only (compute the move details without caching them in
   `AppState`) rather than taking the lock? Either closes fix 1; read-only is the ADR 0007 shape.
2. Fix 2 touches ingest of untrusted files: do you want it now (it is unreachable today) or as
   a roadmap row with the proving test written first?
3. The browser tests write under `data/private/browser-demo` and `rmtree` it at teardown
   (tests/browser/conftest.py:109). A killed run leaves gitignored files behind. Acceptable, or
   should the seeded server use a `tmp_path` store?
