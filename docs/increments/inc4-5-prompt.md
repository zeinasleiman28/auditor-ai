# Increments 4 and 5: the build prompt (increment sections)

Copied from `Claude outputs/increment-4-5-master-build-prompt.md` (PROMPT_VERSION inc4-5-master-v1, 2026-10-29), from `<decisions_already_made>` to `</definition_of_done>`, so the repo carries its own spec. The logs in this folder record how it was carried out.

```
<decisions_already_made>
Do not reopen these. If one is impossible, write why under QUESTIONS FOR ZEINA and continue.

INCREMENT 4
- Settings (config.py, all AUDITOR_AI_-prefixed, .env allowed for these — they are not secrets; the
  API key stays environment-only as today):
    llm_backend: Literal["none", "local", "anthropic"] = "none"
    local_llm_base_url: str = "http://127.0.0.1:11434/v1"
    local_llm_model: str | None = None            # NO default; fail closed
    local_llm_timeout_seconds: float = Field(default=300.0, gt=0)
    local_llm_api: Literal["openai", "ollama"] = "openai"
    eval_machine: str = "unspecified"             # free text, recorded in eval reports
  `--agent` with backend none is a usage error (exit 3) whose message names AUDITOR_AI_LLM_BACKEND.
  Backend local with no model name: exit 3 naming AUDITOR_AI_LOCAL_LLM_MODEL.
- The local client makes exactly one HTTP request per batch. No retry loop exists today and none is
  added (a slow model must not be billed in time twice).
- Host guard: new module src/auditor_ai/netguard.py (standard library: ipaddress, urllib.parse).
    def host_kind(url: str) -> Literal["loopback", "private", "public", "name", "invalid"]
  loopback = "localhost", 127.0.0.0/8, ::1; private = 10/8, 172.16/12, 192.168/16, fc00::/7;
  any other hostname (a name can resolve anywhere) = "name"; link-local 169.254/16 = "public".
  The local client refuses anything but loopback/private at construction with
  LLMError(CLIENT_ERROR, "<host> is not local; allowed: localhost, 127.0.0.0/8, ::1, 10/8,
  172.16/12, 192.168/16"), before any socket is opened. No override setting.
  Increment 5 reuses host_kind for the web server's bind address.
- The local client lives in src/auditor_ai/mapping/local_client.py as `LocalClient` (frozen
  dataclass). evals/clients.py imports it and keeps `OpenAICompatibleClient = LocalClient` as an
  alias for one release, with a comment saying so. `_http_only_opener`, `_reply`, `_usage` move with it.
- One factory, src/auditor_ai/mapping/factory.py:
    def make_llm_client(settings: Settings | None = None) -> LLMClient
  none → raise LLMError(DISABLED, "no model backend selected; set AUDITOR_AI_LLM_BACKEND=local (or
  anthropic for synthetic data only)"); local → LocalClient.from_settings(settings); anthropic →
  AnthropicClient.from_settings(settings) (imported inside the branch). cli._agent_decisions and the
  eval runner's --client local use it.
- Structured output: keep the OpenAI response_format json_schema shape as default (local_llm_api=
  openai). Implement Ollama's native shape as local_llm_api=ollama in the same class: POST
  {base}/api/chat where base is the base URL with a trailing "/v1" removed, body
  {model, messages, stream: false, format: <schema>, options: {temperature: 0, num_predict:
  <max_output_tokens>}}; text from message.content; usage from prompt_eval_count / eval_count;
  done_reason "length" → TRUNCATED. Which shape a given model honours is a FINDING in the log, not a
  decision you make.
- Budget guard (AUDIT must-fix 5): deferred, not built; recorded in docs/roadmap.md as increment 6.
- Eval results: aggregate numbers only in docs/eval-results.md. Raw reports stay in evals/results/
  (gitignored; the existing test proves it). Table columns: accuracy, rare-line accuracy, undetected
  errors, abstention rate, review load, unproposed, p50/p95 latency per batch (s), tokens in/out,
  cost "0.00 (local)", PROMPT_VERSION, model tag, local_llm_api used, date, machine. Rows: oracle,
  prior-year (two-year fixture), one per local model.

INCREMENT 5
- Dependencies: fastapi, uvicorn (runtime), httpx (dev). Added in STEP 13 and nowhere else.
- New package src/auditor_ai/web/ : __init__.py, queue.py (view models, pure Python, no FastAPI
  import), events.py (in-memory audit log), app.py (FastAPI app factory), server.py (uvicorn
  runner), static/index.html + static/app.css + static/app.js (vanilla JS, no framework, no build
  step, no CDN, no inline scripts; the page must work with Content-Security-Policy
  "default-src 'self'").
- The web UI is a layer over ReviewSession. It never computes amounts, never changes a status
  except through ReviewSession.apply, never releases except through ReviewSession.release, never
  signs except through the shared finalize function below. If the UI needs something the session
  cannot give, add a method to ReviewSession with a test; do not reimplement.
- Shared sign-off: extract the saving half of cli._review (Approval, save_final_mappings,
  session.sign_off, store.save, releases.save, export_excel) into
    src/auditor_ai/review/signoff.py::finalize_sign_off(session, released, *, taxonomy, store,
      releases, now, export_path=None, notes=()) -> SignOffResult
  SignOffResult(frozen dataclass): mappings_version, mappings_path, statements_path, signoff_path,
  export_path. The terminal path (cli._review) and the web path both call it. The existing CLI test
  tests/unit/test_cli.py::test_review_signs_off_saves_and_exports must keep passing unchanged: it is
  the proof the refactor changed nothing.
- New CLI command: `auditor-ai serve FILE --client ID --reviewer NAME [--entity ... --period-start
  ... --period-end ... and the other file options] [--mappings PATH --agent --export OUT.xlsx]
  [--port 8765] [--host 127.0.0.1] [--no-browser]`. It runs the same pipeline as `review` up to the
  session, then serves it. One process = one TB = one reviewer = one session. --host is refused
  (exit 3) unless netguard.host_kind says loopback. Exit codes as today.
- Security of the local server:
  (a) bind loopback only;
  (b) a per-run token: 32 bytes from secrets.token_urlsafe, printed once in the start URL as
      http://127.0.0.1:<port>/#token=<t>; the page reads it from the fragment (never sent to the
      server in a URL) and sends it as header X-Review-Token on every /api request; a missing or
      wrong token → 401 with no body detail; compare with secrets.compare_digest;
  (c) every /api response carries Cache-Control: no-store; every response carries
      Content-Security-Policy: default-src 'self'; frame-ancestors 'none', X-Content-Type-Options:
      nosniff, Referrer-Policy: no-referrer;
  (d) requests with an Origin header that is not the server's own origin → 403 (defeats a hostile
      page in the same browser; CSRF);
  (e) uvicorn runs with access_log=False and log_level="warning"; the app installs no logger. Account
      codes appear in /api/accounts/{code} paths, so the access log must be off and a test proves the
      runner config says so;
  (f) sign-off requires the reviewer's name typed exactly (body field `reviewer` ==
      session.reviewer) and `confirm: true`.
- Status model for the queue (view, not domain): every TB account appears once (dual-currency
  accounts have one row with two amounts). Status is the decision's MappingStatus, or the view-only
  value "unproposed" for an account with no decision that is not dormant (debit ≠ credit in some
  currency). Dormant accounts (all currencies debit == credit, no decision) are excluded, exactly as
  ReviewSession.items() excludes them. Tabs: needs_review (landing), proposed, auto_passed,
  approved, rejected, unproposed, all. Default sort: rows with a hard flag (prefix RULE_PREFIX)
  first, then confidence ascending, then code.
- Correction (the mockup's "Edit") requires a note (1–500 chars); the note is stored by appending
  " — note: <note>" to the human decision's rationale produced by ReviewSession._human, within the
  1000-char Rationale limit (truncate the note, never the "mapped by" prefix). Rationale validation
  (control characters, bidi) applies as everywhere else.
- The audit log (events.py) is in memory for this increment: ReviewEvent(at, who, action, code,
  old_line_id, new_line_id, note). Shown in the panel's History. Persisting it to the release store is
  increment 5b, listed in the roadmap, not built now.
- Scoped OUT of increment 5 (list in the log's PLAN so you do not drift): "Approve all auto-passed";
  "Re-run proposers"; Export menu; Metrics and Audit-trail pages; raw-cell provenance (sheet/row/raw
  text; needs TrialBalanceRow.source — increment 5b); multi-client or multi-user; authentication
  beyond the token; HTTPS; any JavaScript framework or bundler; PDF; UAE; IAS 29/21.
</decisions_already_made>

<how_to_work>
- Logs: docs/increments/inc4-log.md and docs/increments/inc5-log.md, each with the fixed sections
  PLAN · STEP LOG · ASSUMPTIONS · FINDINGS · QUESTIONS FOR ZEINA · COMMANDS FOR ZEINA · PR TEXT.
  Append after every step; commit the log with the step. This is my window into the run.
- Plan first, once, for BOTH increments: for every step below, the ordered list of files you will
  touch, the signatures you will add, the test you will write for each, your numbered assumptions,
  and which steps you can finish without a live server. Write it to both logs (the inc5 part may be
  shorter and refined later in STEP 13). Then STOP ONCE (STOP 1) and wait for my OK. After my OK you
  do not stop again except STOP 2, STOP 3 and the cases in <stop_only_if>.
- Red → green for every change: write the test, run it, paste the failing line into the log, make
  it pass, paste the passing line. A change with no test that fails without it is not done.
- Smallest diff that works. No refactors of code you did not need to touch. No renames beyond the
  ones in <decisions_already_made>. No "while I was here".
- Ask by writing, not by waiting: when something is unknown (a model tag, whether Ollama honours
  response_format, the machine spec, whether uv_build ships package data), write the question under
  QUESTIONS FOR ZEINA, make the safest assumption, tag it ASSUMPTION-n in the log and in a code
  comment where it lands, and continue with the next step that does not depend on it. Safest means:
  fail closed, send nothing, add no dependency.
- One commit per step, message `inc4(step N): <what>` / `inc5(step N): <what>`. Before each commit:
  `uv run poe check` and `git ls-files data/private evals/results .env`.
- If a step fails three times in a row, write what you tried under QUESTIONS FOR ZEINA, revert that
  step's working-tree changes (git checkout -- <files you touched in this step>; never the log), and
  move on.
- When an increment's steps are done, run its fresh-context review (below), merge findings as
  `incN(review): <what>` commits, write PR TEXT, print "READY FOR PR" and stop.
- Keep every doc short. Dr. Mohanna reads these.
</how_to_work>

<stop_only_if>
- A non-negotiable cannot be met without my decision (a dependency beyond the three, a paid call,
  a push).
- You are about to touch data/private/ or anything under it, for any reason.
- The plan and the repo disagree in a way that changes what "done" means (not a detail — a goal).
- STEP 0 finds the repo in a state other than the one described there.
Everything else: log it, assume safely, continue.
</stop_only_if>

<increment_4>
STEP 0 — setup and state check.
  Confirm: branch fix/increment-3-prereqs, `git log --oneline main..HEAD` shows exactly 3 commits
  (e85cc9f, 9ffd716, 9eabb2d), `git status --short` shows ` M tests/unit/test_evals.py` plus the
  untracked AUDIT.md, AUDIT-haiku.md, "Claude outputs/". Paste both. If different, STOP and say what
  differs. Create docs/increments/inc4-log.md and inc5-log.md. Copy
  "Claude outputs/increment-4-local-model-plan.md" to docs/increments/inc4-plan.md and this prompt's
  increment sections (from <decisions_already_made> to <definition_of_done>) to
  docs/increments/inc4-5-prompt.md so the repo carries its own spec. Commit `inc4(step 0): add the
  increment logs and plan`.

STEP 1 — AUDIT must-fix 4: abstentions as their own eval bucket. The tests exist and are red
  (the uncommitted +84 lines in tests/unit/test_evals.py). Make them green:
  - evals/metrics.py: `score_fixture(..., abstained: AbstractSet[str] = frozenset())`;
    FixtureScore gains `abstained: int` and properties `abstention_rate` (abstained / accounts) and
    `review_load` ((needs_review + abstained + unproposed) / accounts); `unproposed` means failed
    batches only; a code both decided and abstained raises ValueError("... buckets ..."); an
    abstention outside the truth is ignored. Totals gains the same three (None when accounts == 0).
  - evals/runner.py: run_fixture passes {a.code for a in result.abstained} to score_fixture;
    EvalReport.to_dict adds "abstained", "abstention_rate", "review_load"; print_summary prints the
    three lines the test expects, exactly.
  Run: `uv run pytest tests/unit/test_evals.py -q` red line pasted, then green. Commit on
  fix/increment-3-prereqs as `inc4(step 1): count abstentions in the eval`. Then
  `git switch -c inc4-local-model`. Write under COMMANDS FOR ZEINA: push fix/increment-3-prereqs and
  open its PR first; inc4-local-model is based on it.

STEP 2 — AUDIT must-fix 8: PromptError is caught, settings are passed through.
  - cli.py main(): add PromptError (from auditor_ai.mapping.prompts) to the except tuple → exit 3,
    "error: ...". evals/runner.py main(): same, exit 3.
  - AgentProposer.create already accepts `settings`; what is missing is that it does not use them
    for the prompt: `system_prompt()` calls `default_prompt(taxonomy)` which re-reads get_settings().
    Fix: create() loads the PromptSpec once with `default_prompt(taxonomy, s)` and stores it on the
    proposer; propose_accounts passes it as `system_prompt(self.taxonomy, self.rules, self.prompt)`.
    evals/runner.py: `system_prompt(taxonomy, rules, default_prompt(taxonomy, settings))` at the
    prompt_sha256 line too. run_evals passes its Settings down.
  Tests: tests/unit/test_cli.py: a taxonomy dir whose prompts/mapping.yaml is broken makes
  `auditor-ai run --agent` exit 3 with "error:" on stderr and no "Traceback" anywhere;
  tests/unit/test_evals.py: same for `auditor-ai-eval`; run_evals with a custom taxonomy_dir reads
  the prompt file from that directory (prove it with a prompt file that differs in one visible way).

STEP 3 — AUDIT must-fixes 6 and 7.
  (6) tests/unit/test_cli.py: `review` with a fake agent that abstains on one account prints
      "the model abstained: <reason>" and exits EXIT_BLOCKED; `run` with the same fake prints
      "1 abstention(s)". Inject the fake the way test_agent_runs_when_enabled does today
      (monkeypatch adapter_module.AnthropicClient.from_settings); STEP 9 moves every such test to
      the factory seam in one edit.
  (7) tests/unit/test_prompts.py: a committed table PROMPT_DIGESTS = {PROMPT_VERSION: "<sha256>"} where
      the digest is sha256 over system_prompt(taxonomy, rules) + "\n" + json.dumps(response_schema(
      ["1000", "2000"], sorted(leaf_ids)), sort_keys=True) with the committed ifrs_full taxonomy and
      lebanese rules. The test fails with a message that says "bump PROMPT_VERSION" when either input
      changes without a new version. Compute the digest once, paste it into the test, and paste the
      command you used into the log.

STEP 4 — settings. Add the six fields from <decisions_already_made> to config.py with docstrings.
  Tests (tests/unit/test_config.py): defaults (backend none, url, timeout 300.0, api openai, model
  None, eval_machine "unspecified"); a .env file supplies the local fields but NOT the key (the
  existing env-only-key test keeps passing); AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=12 overrides;
  an unknown backend value is a ValidationError.

STEP 5 — netguard. src/auditor_ai/netguard.py::host_kind(url) per the decision.
  Tests (tests/unit/test_netguard.py, parametrised): loopback — http://localhost:11434/v1,
  http://127.0.0.1:11434/v1, http://127.4.5.6/v1, http://[::1]:11434/v1; private —
  http://192.168.1.20:11434/v1, http://10.0.0.5:8000/v1, http://172.16.0.1/v1, http://172.31.255.254/v1;
  public — http://8.8.8.8/v1, http://172.32.0.1/v1, http://169.254.1.1/v1, https://api.openai.com/v1
  is "name"; http://ollama.example.com/v1 is "name"; "not a url", "", "file:///etc/passwd" are
  "invalid". No network call is made (the function never resolves names).

STEP 6 — move the client. Create mapping/local_client.py with LocalClient = today's
  OpenAICompatibleClient, behaviour identical, plus:
    @dataclass(frozen=True) class LocalClient:
        base_url: str; model: str; timeout_seconds: float = 300.0; max_output_tokens: int = 8000
        api: Literal["openai", "ollama"] = "openai"
        def __post_init__(self) -> None   # host guard (STEP 7 adds it; here only the http(s) check)
        @classmethod def from_settings(cls, settings: Settings | None = None) -> "LocalClient"
            # model None → LLMError(CLIENT_ERROR, "no local model configured; set AUDITOR_AI_LOCAL_LLM_MODEL")
        def complete(self, request: LLMRequest) -> LLMReply
  evals/clients.py: `from auditor_ai.mapping.local_client import LocalClient` and
  `OpenAICompatibleClient = LocalClient  # alias kept for one release`. Export LocalClient from
  mapping/__init__.py.
  Tests: the existing local-client tests in tests/unit/test_evals.py keep passing unchanged (they
  import the alias); copy them to tests/unit/test_local_client.py against LocalClient (this is the
  one allowed duplication: the alias goes away next release and its tests with it);
  from_settings with model None raises CLIENT_ERROR naming the variable; the static import-direction
  test passes; `grep -rn "evals" src/auditor_ai/mapping` prints nothing — paste it.

STEP 7 — host guard in the client. LocalClient.__post_init__ calls host_kind and raises
  LLMError(CLIENT_ERROR, <message from the decision>) unless loopback or private.
  Tests (tests/unit/test_local_client.py, parametrised with the STEP 5 URLs): allowed ones
  construct; refused ones raise at construction and a fake opener asserts zero calls were made.

STEP 8 — native Ollama shape. api="ollama" per the decision; base URL "/v1" suffix stripped;
  POST {base}/api/chat. Tests with a fake HTTP layer (monkeypatch the opener) for BOTH shapes:
  request URL and body exact (assert the whole dict); reply parsed; usage mapped (prompt_tokens/
  completion_tokens vs prompt_eval_count/eval_count); done_reason/finish_reason "length" →
  TRUNCATED carrying usage; HTTP 404 → CLIENT_ERROR whose message contains the model name
  ("model <tag> not found; run `ollama pull <tag>`"); connection refused → CONNECTION; timeout →
  TIMEOUT; body not JSON → INVALID_JSON; exactly one request per complete() in every case.

STEP 9 — factory and CLI. mapping/factory.py::make_llm_client per the decision.
  cli._agent_decisions: replace the direct AnthropicClient import with make_llm_client; an LLMError
  here is still a UsageError (exit 3). Keep the anthropic import lazy inside the factory's branch so
  tests/unit/test_synthetic_isolation.py::test_only_the_adapter_imports_the_llm_sdk and
  ::test_the_mapping_package_does_not_import_the_adapter keep passing.
  DELIBERATE BEHAVIOUR CHANGE, record it in ADR 0006: today `--agent` + AUDITOR_AI_CLOUD_LLM_ENABLED
  =true reaches the cloud adapter; after this step it also needs AUDITOR_AI_LLM_BACKEND=anthropic
  (default none → exit 3). The existing CLI agent tests (test_agent_runs_when_enabled and the
  others that monkeypatch AnthropicClient.from_settings) therefore gain
  monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic"). That is the only edit allowed to them;
  if any of them needs more, write why under QUESTIONS FOR ZEINA.
  Tests (tests/unit/test_cli.py and tests/unit/test_factory.py): backend none + --agent → exit 3,
  stderr names AUDITOR_AI_LLM_BACKEND; backend local, no model → exit 3 naming
  AUDITOR_AI_LOCAL_LLM_MODEL; backend local with a fake server (monkeypatched opener returning a
  valid mapping for the synthetic fixture) → proposals appear in `run` output and on the `review`
  screen; backend anthropic without the cloud switch → the existing refusal text, unchanged; the
  SDK is not loaded by importing the factory (assert "anthropic" not in sys.modules after
  `import auditor_ai.mapping.factory` in a fresh subprocess).

STEP 10 — eval runner. `auditor-ai-eval --client local` reads settings when --base-url/--model are
  omitted and still accepts them explicitly; adds `--smoke` for the local client: two synthetic
  accounts, prints served model, PROMPT_VERSION, local_llm_api, "schema accepted: yes/no", latency
  in seconds; exit 1 on a schema failure and the eval does not run. EvalReport records
  local_llm_api and machine (settings.eval_machine); to_dict has both keys.
  Tests: smoke stops on a schema failure with a fake client (the eval loop is never entered: fake
  counts one request); the report dict has the two new keys; --client local with no model and no
  --model exits 3 naming the variable.

STEP 11 — failure-matrix rows (docs/failure-matrix.md), one row each, every row naming an existing
  test from steps 5–10: local server down (CONNECTION → batch unproposed → mapping_coverage blocks);
  model not pulled (404 → message names the model); schema ignored or rejected (re-validation fails
  the batch; smoke catches it first); non-local URL refused at construction; slow model (TIMEOUT,
  exactly one request, no retry). If a named test does not exist yet, write it now.

STEP 12 — live smoke and eval (only if LOCAL_SERVER_IS_RUNNING_NOW is yes and the host guard allows
  the URL). For each tag in LOCAL_MODELS_TO_EVALUATE: `--smoke` with local_llm_api=openai; if the
  schema is ignored or rejected, again with local_llm_api=ollama; write which worked as FINDING-n.
  Then the full eval per model with AUDITOR_AI_EVAL_MACHINE="<MACHINE>". Write docs/eval-results.md
  with the table from <decisions_already_made> and a 5-line plain-words reading: which model is good
  enough for the firm to review from, and the review load in accountant minutes per 100 accounts
  (assume 20 s per reviewed item; say so). If the server is not running: write the exact commands
  under COMMANDS FOR ZEINA, create docs/eval-results.md with the oracle and prior-year rows filled
  (run those now; they are offline) and the local rows marked "pending: run the commands in
  docs/increments/inc4-log.md", and continue.

STEP 13 — docs. docs/adr/0006-local-model-is-the-production-path.md (context: the firm's
  constraint; decision: backend selector, host guard, cloud for synthetic only; consequences:
  quality measured per model, latency, the trade-off table). README section "Run with a local
  model" (install Ollama, pull a model, the env vars, the review command, what never leaves the
  machine). docs/roadmap.md: section "Increments after step 9" listing increments 1–6 with status
  (4 = this, 5 = web review UI next, 5b = raw-cell provenance + persisted audit log, 6 = budget
  guard + paid comparison, planned). docs/firm-deployment.md: one page, numbered, for the firm's
  Windows machine (install uv and Ollama, pull the model, clone, .env contents, where data/private
  lives, who runs `auditor-ai review`, what to send back to me — the aggregate report only).
  Update CLAUDE.md's Layout lines for netguard.py, mapping/local_client.py, mapping/factory.py and
  the new settings. Then the increment-4 review below; then READY FOR PR → STOP 2.
</increment_4>

<review_before_pr_increment_4>
Spawn a subagent with fresh context. Give it `git diff main...inc4-local-model` and ONLY these:
1. Can client data (account names) reach a host that is not loopback or RFC 1918 through any code
   path when llm_backend=local? Show the path or say none.
2. Can any code path call a model when llm_backend=none? Show it or say none.
3. Does any float touch money or cost? grep and paste.
4. Name one test per new module that would still pass if its feature were deleted, or say none.
5. Does any production module import auditor_ai.evals or auditor_ai.synthetic? grep and paste.
Fix what it finds as `inc4(review): …` commits. PR TEXT in the log: what changed, test count
before/after, the eval table (or pending rows), the list of things I must do myself (PR the prereq
branch, run the live commands, approve the firm checklist). Print "READY FOR PR". STOP 2.
After my "continue": `git switch -c inc5-review-web` from inc4-local-model.
</review_before_pr_increment_4>

<increment_5>
Branch inc5-review-web off inc4-local-model. Log: docs/increments/inc5-log.md. Refine the PLAN
section first (the file list below is the skeleton; add signatures you discover you need), paste it
to the log, and continue without stopping.

STEP 14 — dependencies, once. `uv add fastapi uvicorn` and `uv add --dev httpx`. Paste the
  resolved versions from uv.lock into the log. Add a static test (tests/unit/test_dependencies.py)
  that reads pyproject.toml and asserts the runtime dependency set is exactly the six existing plus
  fastapi and uvicorn, so a future `uv add` fails a test until it is deliberate. Commit
  `inc5(step 14): add fastapi, uvicorn and httpx (approved 29 Oct)`.

STEP 15 — shared sign-off. src/auditor_ai/review/signoff.py::finalize_sign_off per the decision;
  cli._review calls it; export to review/__init__.py.
  Tests: tests/unit/test_review.py: finalize writes mappings, statements and sign-off files, returns
  their paths and the mapping version, exports when export_path is given and not otherwise, and
  raises ReviewError when released.statements is None (nothing written — assert the folder is empty
  after). tests/unit/test_cli.py::test_review_signs_off_saves_and_exports passes UNCHANGED (paste
  its line).

STEP 16 — queue view models. src/auditor_ai/web/queue.py (pure; imports domain, review, mapping,
  taxonomy only):
    class QueueStatus(StrEnum): the five MappingStatus values + UNPROPOSED = "unproposed"
    @dataclass(frozen=True) class AmountView: currency: str; debit: str; credit: str   # Decimal → str
    @dataclass(frozen=True) class QueueRow:
        code: str; name: str; chart_class: str | None; balance_side: str
        amounts: tuple[AmountView, ...]
        line_id: str | None; line_title: str | None
        confidence: float | None; source: str | None; status: QueueStatus
        flags: tuple[str, ...]; hard_flags: int; rationale: str | None; abstain_reason: str | None
    def build_queue(session: ReviewSession, rules: ChartRules) -> list[QueueRow]
    def sort_rows(rows) -> list[QueueRow]          # hard flags first, confidence asc, code
    def counts(rows) -> dict[QueueStatus, int]
    @dataclass(frozen=True) class LineOption: line_id: str; title: str; violates: tuple[str, ...]
    def line_options(session, rules, code: str, q: str = "") -> list[LineOption]
        # every leaf line matching q; violates = rules.violations(code, line_id)
  chart_class comes from the existing `ChartRules.chart_class(account_code) -> str | None`; never
  from a "first character" guess in the web layer. Line titles come from
  `session.taxonomy.lines_by_id()[line_id].title`.
  Tests (tests/unit/test_web_queue.py), on the synthetic fixtures: every non-dormant TB code appears
  exactly once; a dual-currency code has two amounts; statuses and counts match
  session.decisions; dormant accounts are excluded; a REJECTED decision shows REJECTED (not
  unproposed); sort order on a hand-built list is exactly [RULE-flagged 0.95, plain 0.41, plain
  0.77, plain 1.00 by code]; line_options marks a subtotal/ wrong-class target as violating and the
  right one as not; no float formatting of amounts (every amount string round-trips through
  Decimal equal to the TB row).

STEP 17 — audit events. src/auditor_ai/web/events.py:
    @dataclass(frozen=True) class ReviewEvent: at: datetime; who: str; action: str; code: str
        old_line_id: str | None; new_line_id: str | None; note: str | None
    class EventLog: append(event) ; for_code(code) -> tuple[ReviewEvent, ...] ; all() -> tuple
  Append-only (no remove, no clear). Tests: append then read; for_code filters; the tuple returned
  is not the internal list (mutating it changes nothing).

STEP 18 — the app. src/auditor_ai/web/app.py:
    @dataclass class AppState: session: ReviewSession; rules: ChartRules; taxonomy: Taxonomy
        store: MappingStore; releases: ReleaseStore; events: EventLog; token: str
        file_name: str; notes: tuple[IngestNote, ...]; export_path: Path | None
        propose_summary: str      # the lines _propose printed (saved mappings, agent counts)
        signed: SignOffResult | None = None
    def create_app(state: AppState) -> FastAPI
  Routes (all JSON; Pydantic request/response models in app.py; every /api route depends on a
  token check; responses never include amounts as floats — AmountView strings only):
    GET  /                                → static/index.html (no token; the page needs the fragment)
    GET  /static/{path}                   → the two assets, Content-Type by extension
    GET  /api/engagement                  → entity, period_start, period_end, currencies, client_id,
                                            reviewer, file_name, counts, propose_summary, signed (bool)
    GET  /api/queue                       → rows (all statuses; the page filters)
    GET  /api/accounts/{code}             → row + events for the code + the file's notes count
    GET  /api/accounts/{code}/lines?q=    → LineOption list
    POST /api/accounts/{code}/decision    → {action: approve|reject|correct|skip, line_id?, note?}
                                            correct needs line_id and note (422 otherwise);
                                            ReviewError → 400 {detail}; unknown code → 404;
                                            appends an event; returns the updated row + counts
    POST /api/decisions/bulk              → {codes: [...], action: approve|reject}; all codes must
                                            exist and have a proposal, checked before any is applied
                                            (400 lists the offending codes, nothing applied)
    GET  /api/release                     → gates [{gate, passed, details}], moves [{line_id, detail,
                                            acknowledged}], ready: bool, signed: bool
    POST /api/release/acknowledge         → {line_id}; ReviewError → 400
    POST /api/sign-off                    → {reviewer, confirm}; 409 if already signed; 409 if gates
                                            fail; 403 if reviewer != session.reviewer; on success
                                            calls finalize_sign_off, stores the result in state,
                                            returns the paths and mapping version
    GET  /api/events                      → every event
  After sign-off every mutating route returns 409 "already signed off".
  Tests (tests/unit/test_web_app.py, TestClient, a small synthetic TB with one needs_review, one
  auto_passed, one unproposed account):
  - no token → 401 on every /api route; wrong token → 401; right token → 200;
  - Origin: http://evil.example → 403 even with the right token; Origin equal to the server's own →
    200; no Origin → 200 (same-origin fetches from older browsers);
  - every response has the four security headers; /api responses have Cache-Control: no-store;
  - approve moves the row to approved and counts change by exactly one;
  - correct without a note → 422; with a note → status approved, source human, rationale contains
    "note:", event has old and new line ids;
  - correct to a non-leaf line → 400 with the session's message;
  - reject then release → mapping_coverage fails, ready false;
  - bulk with one unknown code applies nothing (counts unchanged) and names it;
  - release with a prior year (reuse the two-year fixtures) lists moves; acknowledge one; ready
    flips only when all are acknowledged;
  - sign-off with the wrong name → 403; with confirm false → 422; success writes the three files
    (tmp private dir) and a second sign-off → 409; a decision after sign-off → 409;
  - no amount in any JSON response is a JSON number (walk the parsed body; every amount is a string);
  - the app has no handler that logs (grep the module for "logging" → none).

STEP 19 — the server and the CLI. src/auditor_ai/web/server.py:
    @dataclass(frozen=True) class ServeConfig: host: str; port: int; open_browser: bool
    def start_url(config, token) -> str                     # http://127.0.0.1:<port>/#token=<t>
    def run(app, config, *, runner: Callable[..., None] = uvicorn.run) -> None
        # runner(app, host=..., port=..., access_log=False, log_level="warning")
  cli.py: the `serve` subcommand per the decision; builds the session exactly as _review does
  (reuse _propose and _prior_year), prints the start URL once on stdout, opens the browser with
  webbrowser.open unless --no-browser, then calls server.run. --host not loopback → UsageError.
  Tests: build the serve app through the CLI with an injected runner that records its kwargs:
  access_log is False and log_level "warning"; --host 0.0.0.0 and --host 192.168.1.5 → exit 3 with
  a message naming loopback; the printed URL contains the token and the port; --no-browser means
  webbrowser.open is not called (monkeypatch); the session built by serve has the same decisions as
  the one built by review for the same args (compare sorted (code, status, line_id)).

STEP 20 — the page. static/index.html, static/app.css, static/app.js. Lift the tokens, grid
  columns, chips, flags, confidence bar, panel sections and keyboard legend from the mockup's
  layout B; replace the fake data with fetches. Behaviour:
  - token from location.hash; if missing, show "open the URL printed by auditor-ai serve" and stop;
  - tabs = status counts; landing tab needs_review; "all" tab too;
  - grid rows; ↑/↓ move focus and the panel follows; A approve, R reject, E opens the edit section
    (line picker fed by /lines?q=, violating lines greyed with their reason, note textarea required,
    preview "who · CORRECT · old → new"), S skip, Esc closes edit; Shift+↑/↓ extends selection;
    selection bar with Approve / Reject / Copy as TSV (tab-separated code, name, line, status);
  - panel: header (code, name, status chip, class, side, amounts per currency with currency code
    after the number, proposed line); Source (file name, amounts exactly as ingested, "N file
    notes"); Why? (source/proposer, confidence vs threshold bar, rationale, flags with hard ones in
    red, abstain reason when present); History (events for the code);
  - Release view (nav "Release"): gates with PASS/FAIL and details, moves with an Acknowledge
    button each, sign-off form (type your name + checkbox) enabled only when ready; after success
    show the saved paths and lock the UI;
  - errors from the API shown in a toast with the server's detail, never swallowed;
  - dark theme via prefers-color-scheme using the mockup's dark tokens;
  - no inline event handlers or inline scripts (CSP); no external URLs.
  Tests (tests/unit/test_web_static.py): index.html references only /static/app.css and
  /static/app.js; no "http://" or "https://" in any of the three files; no "on[a-z]+=" attribute in
  index.html; the files ship in the wheel (importlib.resources.files("auditor_ai.web") / "static" /
  "index.html" exists after `uv build`; if uv_build needs a config line for package data, add it and
  log it as FINDING-n). Browser automation is out of scope; I click through it at STOP 3.

STEP 21 — failure-matrix rows, each naming a STEP 18–19 test: foreign origin refused (CSRF);
  missing/wrong token refused; non-loopback bind refused; correction without a note refused;
  second sign-off refused; decision after sign-off refused; account data never logged (access log
  off). Threat model (docs/threat-model.md): a "Local web UI" section — attacker in the same
  browser, attacker on the LAN, what the token/origin/bind controls each stop, and what they do
  not (a compromised machine).

STEP 22 — docs. docs/adr/0007-web-review-ui-is-a-thin-layer.md (context: the firm needs a form,
  not a terminal; decision: FastAPI over ReviewSession, localhost + token, no framework; why
  "Approve all auto-passed" is not built; consequences: one process per TB, increment 5b for
  provenance and persisted events). README section "Review in the browser" (the serve command, the
  printed URL, keyboard keys, what happens at sign-off). docs/roadmap.md: step 9 → "Done (terminal
  and web)"; increments list updated (5 done, 5b next). docs/firm-deployment.md: replace the
  `review` line with `serve`. CLAUDE.md Layout: add web/ and review/signoff.py; Commands: note
  `auditor-ai serve`. Then the increment-5 review below.
</increment_5>

<review_before_pr_increment_5>
Spawn a subagent with fresh context. Give it `git diff inc4-local-model...inc5-review-web` and ONLY:
1. Can any /api route change a MappingDecision's status without going through ReviewSession.apply,
   or release without ReviewSession.release, or write a file without finalize_sign_off? Show or none.
2. Can any route be reached without the token, or with a foreign Origin? List the routes and say
   which of the two checks each has.
3. Does any JSON response carry an amount as a number, or any Decimal pass through float()? grep.
4. Can an account code, name, amount or client id reach a log, an exception message returned to the
   client with other accounts' data, or a committed file? Show the path or say none.
5. Name one test per new module that would still pass if its feature were deleted, or say none.
6. Does web/ import evals or synthetic, and does anything outside web/ import web/? grep and paste.
Fix as `inc5(review): …` commits. PR TEXT: what changed, test counts before/after, the exact command
to start the UI on the synthetic fixture, a 6-line "how to review a TB in the browser", and what I
must do myself (open the PRs in order, click through, confirm the dependency bump in the lockfile).
Print "READY FOR PR". STOP 3.
</review_before_pr_increment_5>

<definition_of_done>
Increment 4 (branch inc4-local-model; step 1 on fix/increment-3-prereqs):
- Steps 0–13 committed, each with its poe check summary pasted; final count ≥ 971 + new tests, 100 %
  coverage pasted.
- `git ls-files data/private evals/results .env` empty, pasted.
- The host-guard tests, the backend-none test, the one-request-only test and the import-direction
  test exist and are named in the log.
- docs/eval-results.md exists with oracle and prior-year rows filled; local rows filled or pending
  with exact commands.
- ADR 0006, README section, roadmap section, firm checklist, failure-matrix rows exist.
- QUESTIONS FOR ZEINA and ASSUMPTIONS complete; every ASSUMPTION-n in code has a log line.

Increment 5 (branch inc5-review-web):
- Steps 14–22 committed, each with its poe check summary; coverage still 100 % (the static assets
  are not Python; the JS has no tests and that is stated in the log).
- `uv run auditor-ai serve data/synthetic/tb_small_usd.csv --client demo --reviewer "Zeina"
  --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --no-browser`
  prints a URL and serves; the command is in the log and the README. (You start it to check it
  boots and stop it within 10 s; you do not click anything.)
- Every route in the table has a token test and an origin test; the sign-off test writes files
  into a temporary private dir and never into data/private/.
- ADR 0007, README section, roadmap and firm-deployment updates, failure-matrix rows, threat-model
  section exist.
- Both logs' QUESTIONS FOR ZEINA and ASSUMPTIONS complete.
</definition_of_done>
```
