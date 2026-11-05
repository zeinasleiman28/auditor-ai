# Audit A: increment 4 (`inc4-local-model` against `main`), 5 November 2026

Read-only. The only file written is this one. The mutation in item 8 was made
and reverted; `git hash-object src/auditor_ai/netguard.py` is identical before
and after (`5626db27`). The three untracked paths in `git status` (`AUDIT.md`,
`AUDIT-haiku.md`, `Claude outputs/`) predate this session and were not touched.

## Verdict

The privacy claim holds in code, not just in prose: every path that can carry an
account name to a model goes through `make_llm_client` or the eval runner's
`_local_client`, both of which construct `LocalClient`, whose `__post_init__`
refuses any host that is not loopback or RFC 1918 before a socket exists, and
the opener it uses has no redirect, proxy, file or ftp handler. Breaking the
guard kills 29 tests. The default backend refuses to run the agent at all
(exit 3, names the variable), and `local` without a model tag refuses the same
way. No money or cost figure is a float. Nothing in `mapping/` imports `evals`
or `synthetic`. All eight items pass; two carry notes worth a decision from
Zeina (the eval runner's cloud path ignores `AUDITOR_AI_LLM_BACKEND` by design,
and `localhost` is trusted as a name). The one thing still missing is not code:
the local eval row has no numbers because no model is pulled yet.

## Baseline (run 5 Nov 2026, this tree)

```
$ uv run poe check
All checks passed!                      (ruff check)
97 files already formatted              (ruff format --check)
Success: no issues found in 45 source files   (mypy --strict)
1145 passed in 72.42s  Total coverage: 100.00%

$ git diff main...inc4-local-model --stat | tail -1
26 files changed, 2146 insertions(+), 237 deletions(-)

$ git ls-files data/private evals/results .env
data/private/.gitkeep
data/private/README.md                  (the two tracked placeholders; nothing else)
```

## Table

| # | Item | Result | Evidence | Risk |
|---|---|---|---|---|
| 1 | Privacy path | PASS | Every entry point reaches the socket only through `LocalClient.__post_init__` (`src/auditor_ai/mapping/local_client.py:59-67`), which calls `host_kind` (`src/auditor_ai/netguard.py:28-59`); the opener (`local_client.py:28-46`) has no redirect, proxy, file or ftp handler. Traces below. | L |
| 2 | Fail-closed | PASS, note | Backend `none`: exit 3, `the agent cannot run: disabled: no model backend selected; set AUDITOR_AI_LLM_BACKEND=local (...)`. Backend `local`, no tag: exit 3, `no local model configured; set AUDITOR_AI_LOCAL_LLM_MODEL`. Eval `--client local` without a tag: exit 3. Note: `auditor-ai-eval --client anthropic` does not read the backend (ADR 0006 says so); it still needs the cloud switch. | L |
| 3 | Floats | PASS | 24 hits in `src/`; every one is a confidence, a timeout, a latency, a metric ratio, or an ingest conversion that rounds an Excel double into a `Decimal` with a recorded note. Zero money or cost hits. Classification below. | L |
| 4 | Hollow tests | PASS | For each new module one test fails on deletion of the feature's logic, not just on an import error; assertions quoted below. | L |
| 5 | Layering | PASS | The grep hits only docstrings and the `synthetic_dir` setting; no import. Pasted below. | L |
| 6 | One request only | PASS | `tests/unit/test_local_client.py:378-386`, parametrised over 7 outcomes x 2 wire shapes, asserts `len(calls) == 1`. | L |
| 7 | Behaviour change | PASS, note | ADR 0006 "Behaviour change" records it. Eight old `test_cli.py` tests gained exactly the one `setenv` line each; one of them (`test_agent_off_by_default_is_a_clear_usage_error`) also gained the `monkeypatch` parameter it needed (3 lines of signature). Two import lines added at the top. | L |
| 8 | Mutation | PASS | `host_kind` forced to `"loopback"`: 29 failed, 61 passed in the two files; reverted; blob hash unchanged; `git status --short` shows only the pre-existing untracked paths. | L |

## 1. Privacy path: every entry point to the socket

Socket: `_HTTP_ONLY.open(http, timeout)` at `src/auditor_ai/mapping/local_client.py:123`
is the only place in `src/` that opens a network connection for a local model
(`grep -rn "urlopen\|httpx\|requests\.\|socket\.\|build_opener" src/auditor_ai`
hits nothing outside `local_client.py` and `netguard.py`). The URL it opens is
built from `self.base_url` (lines 92, 101), which was checked at construction.

| Entry point | Path to `LocalClient` | Guard |
|---|---|---|
| `auditor-ai run --agent` | `cli.py:256 make_llm_client()` -> `factory.py:76-77 LocalClient.from_settings(s)` -> `local_client.py:69-83` -> `__post_init__` | `local_client.py:59-67` |
| `auditor-ai review --agent` | `cli.py:309 _agent_decisions(...)`, the same function as `run` | same |
| `auditor-ai-eval --client local` | `runner.py:563-576 _local_client`: `settings.model_copy(update=...)` (flags win) -> `make_llm_client(derived)` -> as above | same; `--base-url https://api.openai.com/v1` exits 3 with `api.openai.com is not local` and zero opener calls (`test_evals.py::test_local_refuses_a_non_local_base_url`) |
| `auditor-ai-eval --client local --smoke` | `runner.py:596-603`: `_choose` builds the client the same way, then `run_smoke` | same; the smoke TB is two invented accounts (`runner.py:405`), not client data |
| `auditor-ai-eval --client anthropic` | `runner.py:586-593 AnthropicClient.from_settings` | the cloud switch (`anthropic_client.py:47`); reads `settings.synthetic_dir` only, there is no `--dir` flag |

Guard behaviour on the awkward spellings (run with `uv run python -c`):

```
http://127.0.0.1@8.8.8.8/v1      public     (userinfo trick: hostname is 8.8.8.8)
http://[::ffff:8.8.8.8]/v1       public
http://[::ffff:127.0.0.1]/v1     public     (fails closed; IPv4-mapped loopback is refused)
http://0.0.0.0/v1                public
http://127.1/v1                  name       (short dotted form: refused)
http://2130706433/v1             name       (decimal IP: refused)
http://localhost.evil.com/v1     name
http://localhost./v1             name
http://100.64.0.1/v1             public     (carrier-grade NAT: refused, as ADR 0006 says)
http://127.0.0.1:11434/v1#@8.8.8.8  loopback (fragment; urllib sends to 127.0.0.1)
```

`test_netguard.py:43-50` monkeypatches `socket.getaddrinfo` and `gethostbyname`
to raise, then calls `host_kind` on a name and on `localhost`: no resolution.
`test_local_client.py:389-394` asserts the real opener has no
`HTTPRedirectHandler` and no `ProxyHandler`, so a 3xx to a public host is an
`HTTPError` (-> `CLIENT_ERROR`, one request) and `HTTP_PROXY` is ignored;
`:397-399` asserts `file://` raises `unknown url type`.

**No path found** from an account name to a non-loopback, non-RFC-1918 host
with `AUDITOR_AI_LLM_BACKEND=local`.

## 2. Fail-closed, real output

```
$ uv run auditor-ai run data/synthetic/tb_small_usd.csv --entity Smoke --period-start 2025-01-01 \
    --period-end 2025-12-31 --currency USD --client sample_sal --agent        # backend unset
error: the agent cannot run: disabled: no model backend selected; set AUDITOR_AI_LLM_BACKEND=local (or anthropic for synthetic data only)
exit=3

$ AUDITOR_AI_LLM_BACKEND=local uv run auditor-ai run ... --agent               # no model tag
error: the agent cannot run: client_error: no local model configured; set AUDITOR_AI_LOCAL_LLM_MODEL
exit=3

$ AUDITOR_AI_LLM_BACKEND=local uv run auditor-ai-eval --client local
error: --client local needs --model or AUDITOR_AI_LOCAL_LLM_MODEL             (exit 3)
$ AUDITOR_AI_LLM_BACKEND=local uv run auditor-ai-eval --client local --smoke
error: --client local needs --model or AUDITOR_AI_LOCAL_LLM_MODEL             (exit 3)
```

With backend `none` the only code path that can call a model is
`auditor-ai-eval --client anthropic`, and only with
`AUDITOR_AI_CLOUD_LLM_ENABLED=true` and a key (`anthropic_client.py:47-54`;
`test_evals.py:429-432` proves the refusal). ADR 0006 records this as the
deliberate exception for the evals-only command. Tests pinning the CLI:
`test_cli.py::test_backend_none_names_the_variable`,
`::test_backend_local_without_a_model_names_the_variable`;
factory: `test_factory.py:19-24, 41-43`.

## 3. Floats, classified

`grep -rn "float" src/auditor_ai --include=*.py` (binary `.pyc` hits dropped):

| Class | Hits |
|---|---|
| Confidence (allowed) | `config.py:77 auto_pass_confidence`; `domain/mapping.py:50-51 Confidence`; `mapping/prompts.py:38, 54`; `mapping/triage.py:27`; `evals/metrics.py:30 bucket(confidence)` |
| Timeout / latency (allowed) | `config.py:49 llm_timeout_seconds`, `:67 local_llm_timeout_seconds`; `mapping/local_client.py:55 timeout_seconds`; `evals/clients.py:98 Timed.seconds`; `evals/runner.py:98 seconds`, `:116 total_seconds` |
| Metric ratios, not money (allowed) | `evals/metrics.py:59, 89, 102, 106, 110, 191, 203, 207, 212, 216, 220` (accuracy, abstention, review load: fractions of counts); `evals/runner.py:476 _percent` |
| Float rejected or converted with a note (allowed, principle 9) | `domain/money.py:1, 5, 28-35, 52 reject_float`; `ingest/amounts.py:11-13, 103-145` (an Excel double is rounded to the nearest clean `Decimal` only within `float_tolerance`, and the row gets the note `Excel value ... rounded to ...`); `ingest/loader.py:231` (dispatch to that path) |
| Docstring only | `evals/clients.py:13`; `evals/runner.py:142` ("never a float"); `synthetic/models.py:5` |
| **Money / cost (violation)** | **none.** `cost_usd` returns `Decimal \| None` (`evals/clients.py:56-66`), prices are `Decimal` (`:46-53`), and `test_evals.py::test_cost_is_decimal_never_float` asserts the dataclass field types contain no `float` and the JSON carries `"0"` as a string. |

## 4. Hollow-test check

| Module | Test that fails if the logic is removed | The assertion |
|---|---|---|
| `netguard` | `test_netguard.py::test_host_kind` (25 cases) and `::test_host_kind_never_resolves_a_name` | item 8: 21 of the 25 cases fail when the function returns a constant; the resolver test monkeypatches `socket.getaddrinfo` to raise |
| `local_client` host guard | `test_local_client.py:136-146 test_non_local_hosts_are_refused_before_any_request` | `with pytest.raises(LLMError)` at construction **and** `assert calls == []` on the fake opener (zero requests); item 8 shows 8 of this file's tests fail with the guard broken |
| `local_client` one request | `:378-386 test_exactly_one_request_per_complete` | `assert len(calls) == 1` for success, 404, 503, timeout, refused, non-JSON body, truncation; both wire shapes |
| `factory` | `test_factory.py:19-24` (none -> `DISABLED`, names the variable), `:46-54` (local + public URL -> `not local`), `:64-80` (anthropic branch receives the very settings object given, `seen == [s]`), `:93-101` (subprocess: importing the factory leaves `anthropic` out of `sys.modules`) | the last one would fail if the lazy import became a top-level import |
| config fields | `test_config.py::test_local_model_defaults` (`local_llm_model is None`, backend `none`), `::test_unknown_backend_is_rejected` (`openai`, `vllm`, timeout `0` -> `ValidationError`) | a default model tag, or a loosened `Literal`, fails these |
| eval `--smoke` | `test_evals.py::test_smoke_stops_on_a_schema_failure` | `code == EXIT_UNDETECTED`, `server.requests == 1`, `schema accepted     no (schema: field error(s): abstain (missing))`, and the report file does not exist; the sibling test asserts the eval loop never ran after a passing smoke (`requests == 1` for two accounts) |

Weakest of the set: `test_the_real_opener_follows_no_redirect_and_uses_no_proxy`
checks the handler *types* on the opener rather than driving a 302 through it.
It still fails if someone swaps in `build_opener()`. Acceptable; a behavioural
version is listed under "Top fixes" as optional.

## 5. Layering

```
$ grep -rn "evals\|synthetic" src/auditor_ai --include=*.py   (excluding evals/ and synthetic/)
src/auditor_ai/config.py:38:    synthetic_dir: Path = Path("data/synthetic")
src/auditor_ai/config.py:46:    """Allow the Anthropic adapter to run. Off: only fake clients in tests and evals."""
src/auditor_ai/config.py:62:    adapter, for synthetic data and evals only, and still needs the cloud switch."""
src/auditor_ai/mapping/factory.py:4:by accident. ``local`` is the production path. ``anthropic`` is for synthetic
src/auditor_ai/mapping/factory.py:5:data and evals only and still needs the cloud switch; its adapter is imported
src/auditor_ai/mapping/factory.py:27:        "synthetic data only)",
```

One setting and five lines of prose; no `import`. The dependency runs the
other way (`evals/clients.py:25` imports `LocalClient` from `mapping`), and
`test_local_client.py:416 test_the_mapping_package_never_imports_evals` pins it.

## 6. One request only

`tests/unit/test_local_client.py:363-386`: `OUTCOMES` holds a success body,
`HTTPError 404`, `HTTPError 503`, `TimeoutError`, `URLError("refused")`, the
bytes `b"<html>"` (invalid JSON) and a `finish_reason`/`done_reason` of
`length` (truncation); the test is parametrised over those seven and over
`api in ("openai", "ollama")`, suppresses `LLMError`, and asserts
`len(calls) == 1`. Fourteen cases, all green in the baseline run.

## 7. The behaviour change

`docs/adr/0006-local-model-is-the-production-path.md`, section "Behaviour
change": `--agent` on the cloud now needs `AUDITOR_AI_LLM_BACKEND=anthropic` as
well as the cloud switch; the default exits 3 naming the variable.

`git diff main...inc4-local-model -- tests/unit/test_cli.py`, old tests:

| Old test | Added |
|---|---|
| `test_agent_off_by_default_is_a_clear_usage_error` | the `setenv` line **plus** the `monkeypatch` fixture in its signature (it had none) |
| `test_agent_runs_when_enabled`, `abstaining_agent` fixture, `test_a_broken_prompt_file_is_a_usage_error`, `test_agent_failures_are_reported_per_batch`, `test_a_schema_failure_names_the_field`, `test_a_failed_batch_is_charged_at_the_worst_case_in_the_agent_line`, `test_no_part_of_a_bad_abstention_reason_reaches_stdout` | exactly one line: `monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")` |

Plus two imports (`urllib.error`, `local_client as local_client_module`) used
by the new tests below line 625. No assertion in an old test changed.

## 8. Mutation check

`host_kind` was given `return "loopback"  # MUTANT` as its first statement:

```
$ uv run pytest -q --no-cov tests/unit/test_local_client.py tests/unit/test_netguard.py
FAILED tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request[http://8.8.8.8/v1]
FAILED tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request[http://172.32.0.1/v1]
FAILED tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request[http://169.254.1.1/v1]
FAILED tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request[https://api.openai.com/v1]
FAILED tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request[http://ollama.example.com/v1]
FAILED tests/unit/test_local_client.py::test_non_local_hosts_are_refused_before_any_request[http://]
FAILED tests/unit/test_local_client.py::test_the_refusal_names_the_host_and_nothing_else
FAILED tests/unit/test_local_client.py::test_from_settings_applies_the_host_guard
FAILED tests/unit/test_netguard.py::test_host_kind[...]            (21 of the 25 cases: every non-loopback one)
FAILED tests/unit/test_netguard.py::test_host_kind_never_resolves_a_name
29 failed, 61 passed in 0.71s

$ git checkout -- src/auditor_ai/netguard.py
blob before=5626db27decb3e07426e2cda04c37c0326a79407 after=5626db27decb3e07426e2cda04c37c0326a79407
$ git status --short
?? AUDIT-haiku.md
?? AUDIT.md
?? "Claude outputs/"            (all three untracked before this audit; this file was not yet written)
```

## Top fixes

Nothing is marked FAIL. Three small, optional increments, in order of value:

1. **Drive a redirect through the real opener** (hardens item 1's weakest
   test). Test: a fake `HTTPHandler` whose `http_open` answers `302 Location:
   http://8.8.8.8/` once; assert `LocalClient.complete` raises
   `LLMError(CLIENT_ERROR)` and the handler was called exactly once. No code
   change expected; if the test fails, the opener is wrong.
2. **Eval runner honours the backend for the cloud path, or says in `--help`
   that it does not.** Today `--client anthropic` runs with
   `AUDITOR_AI_LLM_BACKEND=none` as long as the cloud switch is on. ADR 0006
   chose this. If Zeina wants the two-switch rule everywhere, the fix is one
   line in `runner.py:_choose` (route through `make_llm_client` with
   `llm_backend="anthropic"`) and the test is `run("--client", "anthropic")`
   with the switch on and the backend unset -> exit 3. Otherwise, add the
   sentence to the `--client` help text.
3. **Fill the local eval row.** Not code: `ollama pull qwen2.5:7b-instruct`,
   then the three commands under COMMANDS FOR ZEINA in `inc4-log.md`.

## Questions for Zeina

1. `localhost` is accepted as a name without resolving it. On a machine whose
   hosts file maps `localhost` elsewhere, the request would follow that
   mapping. ADR 0006 accepts this (it is the operator's own machine). Keep?
   My recommendation: keep; document it in one line of `docs/firm-deployment.md`.
2. Top fix 2: should the evals-only cloud path also require the backend
   setting? My recommendation: no, keep ADR 0006 as written; add the help text.
3. The eval runner reads `settings.synthetic_dir`, which `AUDITOR_AI_SYNTHETIC_DIR`
   can point anywhere. It needs `.truth.yaml` files beside the TBs, so a private
   TB cannot be evaluated by accident. Fine as is?
