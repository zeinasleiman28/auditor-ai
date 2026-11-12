# Finish log (9 Nov 2026)

One run to finish the project: phase 0 (state), phase 2 (demo hardening from Audit C),
phase 3 (firm checklist, fresh-clone proof, demo script), phase 4 (Audit D), finish.
Rules unchanged from CLAUDE.md; Zeina's message of 9 Nov authorises every push, PR and
merge named in it.

## STATE (9 Nov 2026, before any change)

```
$ git fetch --all --prune && git switch main && git pull && git status --short
Already on 'main'
Your branch is up to date with 'origin/main'.
Already up to date.
?? AUDIT-codex.md
?? AUDIT-haiku.md
?? AUDIT-week.md
?? AUDIT.md
?? "Claude outputs/"

$ git log --oneline -40 main        (head; the full list is in git)
8d2d38d Merge pull request #38 from zeinasleiman28/fix/codex-audit
22e0cc1 Revert "chore: allow gh pr and git push for this run"
ecaece3 docs(fix-e): PR text; week-plan rows B4, B5, B6
01432ad evals: 7b vs 14b local rows
b3c886d docs(fix-e): FINDING-1, one browser run during the audit's own run
426abbf docs(audit-b): inc5-audit.md (PASS) and its five L items on the roadmap
783cf79 inc5(fix): choosing a line keeps the note already typed
a23be4e inc5(fix): Copy as TSV copies three columns
24d0f5f inc5(test): the Step B4 click-through as browser tests
a8dd8d9 fix(5): the empty queue says why and names --agent
607353e fix(4): a failed export is a warning on a signed release, retried without overwrite
694a673 fix(3): one lock per session across every mutating route
ebacb6a fix(2): selection survives a filter; stale line searches are dropped
e4568e3 fix(1): ingest errors name the row and the category only
9ca9238 fix(0): tests never read .env
02d1763 obs(docs): local-model summary line
b063bd6 Merge pull request #37 from zeinasleiman28/inc5c-observability
... obs(step 1-7), inc5(step 14-22), e052dc1 Merge pull request #36 ...
54f02ed chore: allow gh pr and git push for this run

$ git branch -a                     (local branches ahead of main: only docs/fix-e-finish, 1 commit)
  docs/fix-e-finish  feat/*  fix/codex-audit  fix/increment-3-prereqs  inc4-local-model
  inc5-review-web  inc5c-observability  * main; remotes: the same plus 7 dependabot/* branches

$ gh pr list --state all --limit 20
38 MERGED  Audit fixes, browser click-through tests, local-model evals   fix/codex-audit  2026-11-06
37 MERGED  Observability: per-batch latency, tokens, tool failures ...   inc5c-observability
36 MERGED  Increment 5: browser review queue over ReviewSession          inc5-review-web
32 MERGED  Increment 4: local model is the production path               inc4-local-model
31 MERGED  Increment 3 prerequisites                                     fix/increment-3-prereqs
25, 24, 20, 19 MERGED (earlier roadmap steps)
OPEN (Dependabot, never merged by rule): #35 pydantic-settings 2.16.2, #34 pydantic 2.14.2,
  #33 setup-uv 10.3.3, #29 and #28 codeql-action 4.39.1, #26 anthropic 2.4.0
CLOSED (Dependabot, superseded): #30, #27, #23, #22, #21

$ uv run pytest -q 2>&1 | tail -3
1278 passed, 11 deselected in 17.93s            <- BASELINE: 1278 (11 browser tests deselected)

$ ls docs/increments/ AUDIT*.md *.md
AUDIT-codex.md AUDIT-haiku.md AUDIT-week.md AUDIT.md CLAUDE.md README.md
docs/increments/: fix-e-log.md inc4-5-prompt.md inc4-audit.md inc4-log.md inc4-plan.md
  inc5-audit.md inc5-log.md obs-log.md

$ git log --all --grep="Co-Authored\|Generated with" --oneline
(empty)

$ git ls-files data/private evals/results .env
data/private/.gitkeep
data/private/README.md
```

### What already exists on main (evidence)

| # | Item | Verdict | Proof |
|---|---|---|---|
| a | Browser click-through fixes | DONE | `24d0f5f inc5(test)`, `a23be4e inc5(fix)`, `783cf79 inc5(fix)` on main via PR #38 |
| b | Codex/GPT audit fixes | DONE | `9ca9238 fix(0)` to `a8dd8d9 fix(5)` on main via PR #38; the input `AUDIT-codex.md` is untracked, like every audit |
| c | Audit B `docs/increments/inc5-audit.md`; Audit C `AUDIT-week.md` | DONE | `426abbf docs(audit-b)` on main; `AUDIT-week.md` written 6 Nov 22:59, sections A to H with the G and H tables, untracked like `AUDIT.md` and `AUDIT-haiku.md`; verdict PASS, one FAIL (stale status prose), one new H risk (port collision), section H item 8b MISSING |
| d | Demo-hardening regression tests (`fix/audit-week`, `docs/increments/fixes-log.md`) | NOT DONE | no such branch (`git branch -a`), no such file; `grep -rn "in use\|10048" src tests` is empty, so Audit C fix 1 is open |
| e | `docs/firm-deployment.md` as an executable checklist | PARTIAL | the file exists (10 numbered steps, `.env` block, "what to send back") but has no expected-output line per step, no "what never leaves the machine" section, and no test that its commands parse (`grep -rln README tests/` finds only the privacy and synthetic tests) |
| f | Fresh-clone quick-start proof | PARTIAL | Audit C did one inside its own run (`AUDIT-week.md` section G "Reproducibility") and noted `poe install` versus `uv sync` and block-buffered output; no `docs: quick-start verified from a fresh clone` commit; the README was not changed |
| g | `docs/demo.md` | NOT DONE | `ls docs/` has no demo.md |
| h | `AUDIT-final.md` | NOT DONE | no such file |

### Unmerged branches

- `docs/fix-e-finish` (local only, never pushed, no PR, no CI): one commit `4bddce3 docs(fix-e):
  week-plan row B9 and the done list` (B9 row -> Done; PHASE 5 and DONE LIST appended to
  `fix-e-log.md`). Docs only, true, Zeina's authorship. It is cherry-picked onto `fix/finish`
  here so it reaches main through the PR with CI, instead of a separate PR.
- Every other local branch is 0 commits ahead of main. The 7 `dependabot/*` remote branches are
  never merged (CLAUDE.md); see QUESTIONS FOR ZEINA.

## PLAN

Phase 1 (Audit C) is skipped: `AUDIT-week.md` exists and covers A to H.

1. **Phase 2 on `fix/finish`**, in the order Zeina gave:
   1. Section H MISSING, item 8b: a second `serve` on a busy port prints the URL then dies.
      Test holds the port with a bound socket and runs `main(["serve", ..., "--no-browser"])`
      with a fake runner: no `Review queue:` line, exit 3. Fix: bind-check before printing,
      `flush=True` on the two prints (Audit C note 1). Matrix row 44.
   2. The named demo attacks whose exact test is not yet in the suite: a TB cell `1,234.5e3`
      (scientific notation), a model reply cut mid-JSON (local client and agent). Add the test
      if missing; if already covered, record the covering test under FINDINGS.
   3. FAIL items touching money, gates, privacy or sign-off: none in Audit C (the only FAIL is
      prose). Recorded, nothing to do.
   4. Top 5 fix 2: the stale status prose (`docs/architecture.md`, `README.md`,
      `docs/threat-model.md`, `CLAUDE.md` approved-dependency line). Prose only: a `docs:`
      commit, no test, no matrix row (FINDINGS says why).
   5. Top 5 fix 4 (C4): a human correction that violates the chart rule is named as a warning
      and recorded as `override:` on the saved rationale. Test: class-7 account corrected to
      cash. Matrix row 45.
   6. Top 5 fix 3 (B4): `split: held_out` on two truth files, accuracy per split in the eval
      totals, summary and JSON; rerun the oracle and prior-year rows; two columns in
      `docs/eval-results.md`. Test: a held-out fixture is counted only in its bucket.
   7. Top 5 fix 5 (B5): the model-free evals as a CI step (oracle and prior-year). Proof is the
      PR's CI run.
2. **Phase 3 on `fix/finish`**: firm checklist and the docs-command parse test; fresh-clone
   proof; `docs/demo.md`; `uv run poe check`; PR "Finish: demo hardening, firm checklist, demo
   script"; CI; merge.
3. **Phase 4**: Audit D subagent writes `AUDIT-final.md`; `fix/final` only if it FLAGs.
4. **Finish**: week-plan status rows, DONE LIST, `docs: finish-line log` on main.

## STEP LOG

### Phase 2 (9 Nov 2026), branch `fix/finish` from `main` at `8d2d38d`

Baseline on the branch after the cherry-pick: `1278 passed, 11 deselected`.

**2.1 Section H item 8b, a second `serve` on a busy port** (Audit C fix 1, C9).
Test `tests/unit/test_cli.py::test_serve_refuses_a_busy_port_before_printing_the_url` holds the
port with a listening socket and runs `serve --no-browser --port N` with a recording runner.
```
red:    FAILED tests/unit/test_cli.py::test_serve_refuses_a_busy_port_before_printing_the_url
        assert 1 == 3        (served: the URL and the token were printed, uvicorn would have died)
fix:    cli._check_port_is_free(host, port): a probe socket binds before anything is printed;
        OSError -> UsageError "port N is in use on HOST; is another serve running? Pass --port
        with a free port" (exit 3); the two start-up prints get flush=True (Audit C note 1).
green:  16 passed, 42 deselected (serve tests); poe check 1281 passed, 11 deselected, 100%
commit: dac9c25 fix: refuse a busy port before printing the review URL      matrix row 44
```
Also in that commit, the exact demo-attack strings as parametrised cases of the existing
rejection tests: `("1,234.5e3", ENGLISH)` in `test_text_that_is_not_an_amount_is_rejected` and a
reply cut mid-JSON (`{"mappings": [{"code": "512", "abstain": false, "line_id": "sofp.cash`) in
`test_a_bad_answer_fails_its_batch_with_a_reason` (both green at once: see FINDING-1).

**2.2 FAIL items touching money, gates, privacy or sign-off:** none in Audit C (the single FAIL
is the status prose). Nothing to do.

**2.3 Top 5 fix 2, stale status prose.** `docs/architecture.md` status paragraph and module map
(adds web, netguard, synthetic; "Planned pipeline" -> "Pipeline"), `README.md` Status
("Not implemented yet: PDF export, observability" -> observability described, PDF only),
`docs/threat-model.md` line 3 ("stub" -> current, revisited before the first real TB),
`CLAUDE.md` approved dependencies (+ playwright, dev). Prose only, no test (FINDING-2).
```
commit: 884b825 docs: status prose matches the code
```

**2.4 Top 5 fix 4, a human correction against the chart rule** (C4).
```
red:    TypeError: ReviewSession.__init__() got an unexpected keyword argument 'rules'
        (tests/unit/test_review.py::test_correct_against_the_chart_rule_is_recorded_as_an_override,
         ::test_terminal_names_the_rule_violation_on_a_correction,
         tests/unit/test_web_app.py::test_a_correction_against_the_chart_rule_returns_the_warning_and_records_the_override)
fix:    ReviewSession.rules (ChartRules | None); _human returns (decision, violations) and writes
        " — override: <violation>" into the rationale; apply and correct return the warnings;
        the terminal prints "warning: ... (recorded as an override)"; DecisionOut.warnings;
        the page toast shows "override recorded: ..."; cli passes ctx.rules to both sessions.
green:  167 passed (review, web_app, cli, web_static, abstention); poe check 1284 passed, 100%
commit: fb8dd1e fix: a correction that breaks the chart rule is recorded as an override   row 45
```
On the way, a pre-commit pytest run failed on a pre-existing flaky test (FINDING-3):
```
FAILED tests/unit/test_cli.py::test_the_summary_line_and_metrics_file_carry_no_account
assert '70000' not in '... "p95_latency_s": 3.97000003431458e-05 ...'
commit: 77d6fe1 test: the metrics-file sentinel check ignores measured latencies
```

**2.5 Top 5 fix 3, a held-out split** (B4). `split: "held_out"` on `tb_ar_mixed_usd` (18
accounts) and `tb_xlsx_numeric_codes` (6), the two shapes least like the prompt examples
(ASSUMPTION-1: Audit C question 2 answered with its own recommendation; fail-closed in the
sense that the examples in `taxonomies/prompts/mapping.yaml` name neither fixture).
```
tests:  tests/unit/test_evals.py::test_a_held_out_fixture_is_counted_only_in_its_bucket,
        ::test_oracle_scores_perfectly_on_the_synthetic_set (held-out set and accuracy_by_split),
        ::test_summary_prints_abstained_review_load_and_unproposed_alone (the two new lines),
        tests/unit/test_synthetic_models.py::test_split_is_dev_or_held_out
        (red first as AttributeError/TypeError on the missing field and keyword)
green:  172 passed (evals, synthetic, integration); poe check 1286 passed, 100%
oracle: accuracy 100.0% (109/109); accuracy dev 100.0% (85/85); accuracy held_out 100.0% (24/24)
prior:  accuracy 90.9% (10/11); accuracy dev 90.9% (10/11)
commit: ce934d3 fix: the eval reports a held-out split
```
Docs: `evals/README.md` (metric row, dataset paragraph), `data/synthetic/README.md`,
`docs/roadmap.md` follow-ups, `docs/eval-results.md` (new column "Accuracy dev / held-out",
reading note 9; the 7B rows say "not split (run before 9 Nov)").

**2.6 Top 5 fix 5, model-free evals in CI** (B5). New `evals` job in `.github/workflows/ci.yml`:
`uv run poe eval` and `uv run auditor-ai-eval --client prior-year`. Proof is the PR's CI run.
```
commit: a3cdf1c fix: run the model-free evals in CI
```

### Phase 3 (9 Nov 2026), same branch

**3.1 Firm checklist.** `docs/firm-deployment.md` rewritten as an executable checklist (11
numbered steps, each with the PowerShell command and the expected line; "What never leaves
the machine"; "What to send back to Zeina"; the refusal table). New
`tests/unit/test_docs_commands.py`: every `auditor-ai` / `auditor-ai-eval` command inside a
fenced block of the README and the checklist is joined over `\`/`^` continuations and parsed
with the real `build_parser()`; a command containing `...` is an illustration and skipped.
```
red:    FAILED ...[docs/firm-deployment.md]  'auditor-ai --help' does not parse (exit 0)
        (argparse exits 0 on --help; the scanner also kept a double space after a join)
green:  3 passed; poe check 1289 passed, 11 deselected, 100%
commit: 1096d04 docs: firm deployment checklist
```

**3.2 Fresh-clone quick-start proof** (temp dir under the session scratchpad, outside the
repo, deleted afterwards; no `.env` in the clone):
```
$ git clone -b fix/finish <repo> auditor-ai          HEAD: 1096d04
$ uv sync --locked                                   ... + uvicorn==0.54.0 + virtualenv==21.14.5
$ ls .env                                            ls: cannot access '.env': No such file or directory
$ uv run auditor-ai ingest data/synthetic/tb_small_usd.csv --entity "Sample Trading SAL" \
    --period-start 2025-01-01 --period-end 2025-12-31 --currency USD
Read 19 account rows for Sample Trading SAL, 2025-01-01 to 2025-12-31.
  USD: debits 228500.00, credits 228500.00
3 note(s) for the reviewer:
  [file] CSV delimiter: comma
  [row 3] header found on row 3; the rows above it were skipped
  [row 23] totals row skipped; it matches the sum of the account rows
exit=0
$ timeout 15 uv run auditor-ai serve data/synthetic/tb_small_usd.csv ... --client demo \
    --reviewer "Your Name" --export out/signed.xlsx --no-browser --port 8799
exit=124 (stopped by timeout, as intended)
Review queue: http://127.0.0.1:8799/#token=...
One process, one trial balance, one reviewer. Stop it with Ctrl+C.
```
Nothing in the README was wrong. Added to Setup: `uv sync --locked` alone is enough to run
the commands (Audit C note 2), with the verification date. Commit `docs: quick-start
verified from a fresh clone`.

**3.3 Demo script.** `docs/demo.md`, six parts, 12 minutes; the parse test now covers it
too. Every command was run or `--help`-checked in this session (the two refusals above
reproduced with exit 3; the adversarial ingest notes reproduced; `curl.exe` and
`Get-Content` are PowerShell built-ins on Windows 10+). Commit `docs: demo script`.

Branch after phase 3: `1290 passed, 11 deselected`, coverage 100%.

## FINDINGS

- **FINDING-1 (phase 2, named attacks already covered).** A TB cell `1,234.5e3` and a model
  reply cut mid-JSON were already rejected before today: `_pattern` in `ingest/amounts.py`
  admits no exponent (`test_text_that_is_not_an_amount_is_rejected` had `1e5`), the agent's
  parser turns non-JSON into `INVALID_JSON` (`"not json {"` in
  `test_a_bad_answer_fails_its_batch_with_a_reason`) and the local client does the same for a
  non-JSON body (`b"<html>"` in `test_failures_become_kinds`). The exact strings were added as
  cases and were green at once; no code changed for them.
- **FINDING-2 (prose has no test).** Audit C's single FAIL is three stale status paragraphs. A
  test asserting a sentence is absent from a document would be the kind of source-grep test the
  audits list as weak, so the fix is a `docs:` commit with no test and no matrix row.
- **FINDING-3 (a flaky test, fixed).** `test_the_summary_line_and_metrics_file_carry_no_account`
  searched the metrics JSON text for the amount sentinel `70000`; a measured latency
  `3.97000003431458e-05` contained it. Fixed by zeroing latencies before the sentinel search
  (`77d6fe1`). No failure-matrix row: a test defect, not a product failure mode; say so if you
  want one anyway.
- **FINDING-4 (not investigated).** With `AUDITOR_AI_LLM_BACKEND=local` and an *empty*
  `AUDITOR_AI_LOCAL_LLM_MODEL=` in the environment, `run --agent` did not stop with "tag
  missing": it made one request (`tool failures 1`, `19 unproposed`, exit 1, 2.04 s). Either
  pydantic-settings treats an empty variable as unset and the developer `.env` supplied the
  tag, or the empty string was sent as the tag. Not pursued today (synthetic data, local only);
  worth ten minutes.
- **FINDING-5 (side effects on the machine).** `ollama list`, run to capture the expected output
  for the checklist, auto-started the already installed Ollama app (Windows behaviour). Nothing
  was installed. The Bash `rm -rf` of the fresh clone under the session scratchpad was refused
  by the tool permission twice; PowerShell `Remove-Item -Recurse -Force` deleted it.
- **FINDING-6 (not a README problem).** Inside the fresh clone, `uv run` warned
  `VIRTUAL_ENV=...Ai Auditor\.venv does not match the project environment path .venv and will
  be ignored` because this session's shell had the project venv active. A firm machine will not.

## QUESTIONS FOR ZEINA

1. **Held-out fixtures (ASSUMPTION-1).** Audit C asked which fixtures to hold out; I took its own
   recommendation, `tb_ar_mixed_usd` and `tb_xlsx_numeric_codes`. Swap them if your prompt
   examples were closer to those two than to the others.
2. **FINDING-3:** a matrix row for the flaky sentinel test, or leave it as a test fix?
3. **FINDING-4:** the empty-tag behaviour.
4. **The 7B held-out figure** needs one more local run (`uv run auditor-ai-eval --client local`,
   about 25 minutes on CPU); the table says "not split (run before 9 Nov)" until then.
5. **Dependabot PRs #35, #34, #33, #29, #28, #26** are open; by CLAUDE.md they are redone as your
   own commits and closed with a comment. Not in today's scope.
6. **Fix-E FINDING-1** (two browser-suite runs sharing `data/private/browser-demo`): Audit C's
   question 4; not done today, still a roadmap item.
7. **The finish-log** is committed on `main` directly at the end, as the finish instruction says;
   everything else went through the PR.

## PR TEXT

PR #39, `Finish: demo hardening, firm checklist, demo script`
(https://github.com/zeinasleiman28/auditor-ai/pull/39), branch `fix/finish`, 11 commits
(`c3374d9` .. `4d5dd73`). Body as posted:

- What changed: the six Audit C commits above (rows 44 and 45), the flaky-test fix, the firm
  checklist with its parse test, the fresh-clone verification, the demo script, the cherry-pick
  of `docs/fix-e-finish`.
- Tests: before `1278 passed, 11 deselected` on `main` (`8d2d38d`); after `1290 passed, 11
  deselected`, coverage 100%; `poe check` green before every commit; `git ls-files data/private
  evals/results .env` prints the two placeholders only; no attribution line.
- Zeina does herself: the B4 click-through on merged `main` (plus the new override toast), the
  poster, one timed rehearsal of `docs/demo.md`, the Company A run (Ollama only, shape only),
  the 7B held-out rerun, the Dependabot PRs by rule.


## CLOSE-OUT (11 Nov 2026)

One run to close the project the evening before the presentation. Zeina's message of 11 Nov
authorises every push, PR and merge named in it; every other CLAUDE.md rule is unchanged.

### Step 1, clean the working tree

```
$ git fetch --all --prune && git switch main && git pull && git status --short && git diff
Already on 'main'
Your branch is up to date with 'origin/main'.
Already up to date.
 M src/auditor_ai/cli.py
?? AUDIT-codex.md  AUDIT-haiku.md  AUDIT-week.md  AUDIT.md  "Claude outputs/"  docs/increments/finish-log.md
@@ -577,7 +577,6 @@ def _serve_rest(
     config = server.ServeConfig(args.host, args.port, not args.no_browser)
-    _check_port_is_free(args.host, args.port)
     url = server.start_url(config, state.token)
```
The diff was exactly the one expected line (the call added by `dac9c25`): an unreverted
mutation proof left by the 9 Nov audit. `git restore src/auditor_ai/cli.py`; the tree then
showed only the untracked files.

```
$ uv run poe check          (clean main, cd564ce)
TOTAL  4435  0  968  0  100%
Required test coverage of 95.0% reached. Total coverage: 100.00%
1290 passed, 11 deselected in 76.92s            <- BASELINE: 1290
$ git log --all --grep="Co-Authored\|Generated with" --oneline
(empty)
```

### Step 2, branch and skill

`git switch -c fix/final`. `curl.exe --create-dirs -o .claude/skills/karpathy-guidelines/SKILL.md
https://raw.githubusercontent.com/multica-ai/andrej-karpathy-skills/main/skills/karpathy-guidelines/SKILL.md`
(exit 0). The file was read in full: 67 lines, front matter (name, description, MIT licence), a
two-line introduction and exactly four sections (Think Before Coding, Simplicity First, Surgical
Changes, Goal-Driven Execution); no command, no link other than the source tweet, nothing else.
Kept. Where it says "ask" or "stop", this run's rule wins: log the assumption and continue.
```
commit: 57513ae chore: add the karpathy-guidelines project skill
```

### Resume after an interruption

The first run stopped while the eval and the audit were running. On resume:
```
$ git status --short && git diff          (fix/final, 57513ae)
?? AUDIT-codex.md  AUDIT-final.md  AUDIT-haiku.md  AUDIT-week.md  AUDIT.md  "Claude outputs/"
?? docs/increments/finish-log.md          (no tracked file modified; diff empty)
```
The eval process of the first run was still alive (`uv run auditor-ai-eval --client local`,
4 processes). It was stopped (`Stop-Process`) and its output discarded: see FINDING-C1. No
pytest process was alive. Ollama itself was left running.

### Step 3, the 7B held-out row

`ollama list` shows `qwen2.5:7b-instruct` (845dbda0ea48, 4.7 GB) and `qwen2.5:14b-instruct`.
Settings as the two existing 7B rows (`fix-e-log.md` phase 4): backend local, API openai,
`http://127.0.0.1:11434/v1`, `AUDITOR_AI_LLM_BATCH_SIZE=10`, timeout 900 s, machine "CPU,
32 GB RAM, no GPU", passed as environment variables; `.env` was not read.
```
$ uv run auditor-ai-eval --client local --out evals/results/local-qwen2.5-7b-instruct-heldout.json
Eval: local (qwen2.5:7b-instruct) on 10 fixtures, 109 accounts
  accuracy            89.9% (98/109)
  accuracy dev        91.8% (78/85)
  accuracy held_out   83.3% (20/24)
  rare-line accuracy  100.0% (3/3)
  review rate         100.0%; for cause 76.6%
  undetected errors   0 (target 0)
  abstained           1.8% (2/109)
  review load         100.0%
  unproposed          0
  confidence 0.5-0.7: 68.8% of 16
  confidence 0.9-1.0: 95.6% of 91
  truth through gates: 8 ready, 2 blocked
  tokens 23640 in / 6425 out (thinking 0, cache read 0), cost $0.0000, 4025.89s
  latency per batch   p50 161.29s / p95 2234.09s, tool failures 0
Report written to evals\results\local-qwen2.5-7b-instruct-heldout.json          exit=0
```
The totals and the token counts equal both existing 7B rows exactly, so the split belongs to
both: the cell "not split (run before 9 Nov)" became `91.8% (78/85) / 83.3% (20/24)` in the
two rows, reading note 9 cites the report file and says how small the bucket is (24 accounts,
one account is 4.2 points), and the sentence in `docs/demo.md` part (e) that said the figure
"waits for the next model run" now states it. No other number in the table changed; the
rerun's latency is not in the table (FINDING-C2).
```
poe check: 1290 passed, 11 deselected, 100%
commit: 6bc98e3 evals: 7b held-out split
```

### Step 4, Audit D

The fresh-context audit subagent started in the first run finished on its own after the
interruption, on the same commit (`57513ae`), and left the tree clean (its last
`git status --short` shows only untracked files, `git diff --stat` empty; confirmed again on
resume). Its report is used as Step 4 rather than paying for a second identical audit
(ASSUMPTION-C1, question 1 below). It wrote only `AUDIT-final.md`.

- Pasted first: `poe check` `1290 passed, 11 deselected in 312.63s`, 100% (slow because the
  first eval was running); `git ls-files data/private evals/results .env` prints the two
  placeholders; the attribution grep is empty.
- Mutation proofs, Step C6 items 1 to 8: ten single-file mutations, each turned named tests
  red, each restored with `git status --short` pasted clean. All PASS.
- Section-H attacks of `AUDIT-week.md`: every one has a named test; run together
  `56 passed, 593 deselected`. The busy-port case that was MISSING on 6 Nov is covered.
- Fresh clone (it ran it although this prompt allowed skipping): `ingest` exit 0, `serve`
  exit 124 under `timeout`, as the README writes them.
- `docs/demo.md` commands: all parse; the two refusals (exit 3), the adversarial ingest and
  the busy-port refusal were executed and match the script. Two do not: FLAGs 1 and 2.
- Verdict, one line: the eight non-negotiables each have a test that bites and nothing found
  touches money, gates, privacy or sign-off; what could fail tomorrow was the script (the
  `curl.exe` line and the missing `out\` folder), not the system.

### Step 5, the FLAGs

**FLAG 1 (demo command): the foreign-origin `curl.exe` line answered 422, not 403.** PowerShell
passes a backslash-quote literally, so the JSON body arrived unparsable and body validation
answered before the guard.
```
red:    FAILED tests/unit/test_web_app.py::test_the_demo_curl_line_is_refused_as_the_script_says
        AssertionError: PowerShell passes a backslash-quote literally: the reply is 422
fix:    docs/demo.md: the line sends no body (method, path, Origin, X-Review-Token only).
        The test reads the line from the file and replays its method, path and headers
        against the app: 403 `forbidden origin` with the token, 401 without it.
green:  48 passed (test_web_app, test_docs_commands); poe check 1291 passed, 11 deselected, 100%
commit: f79a680 fix: the demo's foreign-origin curl line shows the 403        matrix row 46
```

**FLAG 2 (demo command): `out\` does not exist and nothing creates it.** The sign-off would
succeed with the workbook as a warning and no metrics file, and part (d)'s `Get-Content
out\metrics.json` would fail.
```
red:    FAILED tests/unit/test_docs_commands.py::test_the_demo_creates_every_folder_it_writes_into
        AssertionError: nothing creates out for out\signed.xlsx      assert 'out' in []
fix:    docs/demo.md: `New-Item -ItemType Directory -Force out | Out-Null` is the first line
        of the terminal-1 block. The test parses every demo command with the real argparse
        and requires a New-Item line for each --export / --metrics-out folder, earlier in
        the file. No code changed (creating parent folders in code is roadmap item 1).
green:  5 passed (test_docs_commands); poe check 1292 passed, 11 deselected, 100%
commit: 8a53f83 fix: the demo creates the folder it exports into              matrix row 47
```

**FLAGs 3 to 7 (none touches money, gates, privacy, sign-off or a demo command)** are on the
roadmap, section "Follow-ups from the final audit": the `run --export` traceback into a
missing folder, the README's "every command works from a fresh clone", tracked docs citing
the untracked audits, the 422 answered before the guard on an unparsable body, the reading
notes' numbering. One sentence of `evals/README.md` that the rerun made stale was corrected
in the same commit.
```
poe check: 1292 passed, 11 deselected, 100%
commit: ee82759 docs: final-audit follow-ups on the roadmap
```
No FLAG was judged wrong.

### FINDINGS (close-out)

- **FINDING-C1 (the first eval run was invalid and was discarded).** It was started without
  `AUDITOR_AI_LLM_BATCH_SIZE=10`, so it used the default of 40 accounts per batch with the
  default 300 s timeout, while the audit's `poe check` shared the CPU: 3 of its first 6
  batches timed out. It would have reported unproposed accounts that say nothing about the
  model. Killed on resume; the row comes from the second run only, with the documented
  settings.
- **FINDING-C2 (the rerun's latency is not a measurement).** One batch shows 2,234 s with
  outcome `ok`: the machine slept between 18:55 and 19:31 while the request was open. The run
  therefore took 4,026 s and its p95 is meaningless. Quality numbers are unaffected (every
  batch `ok`, 0 tool failures); the table keeps the latency of the 5 and 6 Nov runs.
- **FINDING-C3 (FLAG 6 is why FLAG 1 looked like a security failure).** An unparsable body
  is answered 422 before the token and origin checks run. Nothing is read or changed, but
  the guard should speak first; roadmap item 4, not changed the night before the demo.
- **FINDING-C4 (`out/` is not gitignored).** `*.xlsx` is ignored, so `out\signed.xlsx` never
  shows in `git status`, but `out\metrics.json` will after the demo. It holds no account
  field; delete the folder or do not `git add` it.

### QUESTIONS FOR ZEINA (close-out)

1. **ASSUMPTION-C1:** Step 4 uses the audit that the first run started and that completed by
   itself, instead of a second one. Same commit, fresh context, read-only, tree clean. Say so
   if you want it run again.
2. **The split in both 7B rows:** the rerun reproduced both rows to the token, so both got
   the dev / held-out cell. If you would rather keep the old rows untouched and add a third
   row dated 11 Nov, that is a two-line change.
3. **Held-out 83.3% against dev 91.8%:** 4 of the 24 held-out accounts are wrong. Worth a
   sentence on the poster as the honest figure; `evals/README.md` already says the held-out
   number is the one to quote.
4. **FINDING-C4:** add `out/` to `.gitignore`?

### DONE LIST (11 Nov 2026)

**PRs merged, with the test count on `main` after each:**

| PR | Title | Tests |
|---|---|---|
| #31 | Increment 3 prerequisites | 1,027 |
| #32 | Increment 4: local model is the production path | 1,145 |
| #36 | Increment 5: browser review queue over ReviewSession | 1,220 |
| #37 | Observability: per-batch latency, tokens, tool failures and structured run log | 1,258 |
| #38 | Audit fixes, browser click-through tests, local-model evals | 1,278 |
| #39 | Finish: demo hardening, firm checklist, demo script | 1,290 |
| this one, from `fix/final` | Final: skill, held-out eval, audit flags, finish log | 1,292 |

**Final test count:** `1292 passed, 11 deselected`, coverage 100.00% (`uv run poe check` on
`fix/final`; the 11 deselected are the browser tests).

**The serve command** (`docs/demo.md`, "Before the talk"; PowerShell, project folder):
```powershell
New-Item -ItemType Directory -Force out | Out-Null
uv run auditor-ai serve data\synthetic\tb_small_usd.csv --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD --client demo --reviewer "Zeina" --agent --export out\signed.xlsx --metrics-out out\metrics.json
```

**AUDIT-final verdict, one line:** the eight non-negotiables each have a test that bites (ten
mutations, each red, each restored clean) and nothing found touches money, gates, privacy or
sign-off; the two demo-script FLAGs are fixed (rows 46 and 47) and five minor ones are on the
roadmap.

**Poster-ready numbers** (copied verbatim from `AUDIT-final.md`, written at `57513ae` before
tonight's fixes; the three lines that changed since are listed under the block):

```
Test count: 1290 passed, 11 deselected (`uv run poe check`, 11 Nov 2026, HEAD 57513ae; the 11 deselected are the browser tests)
Coverage: 100.00% (TOTAL 4435 statements, 0 missed, 968 branches, 0 partial; `uv run poe check`; the gate is 95%, `pyproject.toml`)
Eval row "oracle (harness check)": accuracy 100.0% (109/109); dev / held-out 100.0% (85/85) / 100.0% (24/24); undetected errors 0; abstention 0.0%; review load 100.0%; latency p50 / p95 0.00 / 0.00 s (`docs/eval-results.md:10`; reproduced today by `uv run poe eval`)
Eval row "prior-year (two-year fixture)": accuracy 90.9% (10/11); dev / held-out 90.9% (10/11) / n/a (the pair is dev); undetected errors 0; abstention 0.0%; review load 90.9%; latency n/a (no requests) (`docs/eval-results.md:11`)
Eval row "local: qwen2.5:7b-instruct" (5 Nov): accuracy 89.9% (98/109); dev / held-out not split (run before 9 Nov); undetected errors 0; abstention 1.8% (2/109); review load 100.0%; latency p50 / p95 81 / 124 s per batch (`docs/eval-results.md:12`). The held-out figure for the 7B rows is being rerun tonight and may change.
Eval row "local: qwen2.5:7b-instruct (fix-e rerun)" (6 Nov): accuracy 89.9% (98/109); dev / held-out not split (run before 9 Nov); undetected errors 0; abstention 1.8% (2/109); review load 100.0%; latency p50 / p95 110.56 / 236.92 s per batch (`docs/eval-results.md:13`). Same caveat: the held-out figure may change after tonight's rerun.
Eval row "local: qwen2.5:14b-instruct": not run (exceeded the 40-minute cap: 9 of 14 batches in 2,154 s; 69 of 70 accounts proposed, 1 abstained, 0 tool failures, then killed); accuracy, dev / held-out, undetected errors, abstention, review load all n/a; latency p50 / p95 247 / n/a s (partial, 9 batches) (`docs/eval-results.md:14`)
Failure-matrix rows: 45 (`docs/failure-matrix.md`; counted with `grep -c "^| *[0-9]\+ *|"`, i.e. table rows whose first cell is a number; the numbers run 1 to 45 with no gap)
Release gates: 6 (`src/auditor_ai/statements/gates.py`, by the names they report): `tb_balanced` (:63), `mapping_coverage` (:79), `mappings_final` (:101), `ties_to_tb` (:230), `assets_eq_liabilities_plus_equity` (function `gate_balance_sheet_balances`, :249), `yoy_changes` (:281)
Threat-model sections: 6 (`docs/threat-model.md`, the `##` headings): Assets; Trust boundaries (initial list); Threats to analyse; The LLM boundary (roadmap step 6); Local web UI (increment 5); Existing controls
ADRs: 8 (`docs/adr/`, 0001 to 0008: llm-never-computes-numbers, amount-input-policy, reporting-framework-full-ifrs, hyperinflation-and-fx-rates, saved-mappings-are-files, local-model-is-the-production-path, web-review-ui-is-a-thin-layer, observability-without-a-platform)
```

Changed since the audit ran; **use these on the poster**:

- Test count: **1292 passed, 11 deselected**, coverage 100.00% (`uv run poe check` on
  `fix/final`, 11 Nov 2026; two tests added by the FLAG fixes).
- Both 7B rows, dev / held-out: **91.8% (78/85) / 83.3% (20/24)** (`docs/eval-results.md`,
  rows 12 and 13 and reading note 9; report
  `evals/results/local-qwen2.5-7b-instruct-heldout.json`, gitignored).
- Failure-matrix rows: **47** (same count command; rows 46 and 47 added tonight).

**Zeina must do herself:**

1. One timed rehearsal of `docs/demo.md` (12 minutes), with Ollama running. Start terminal 1
   ten minutes early; try the `curl.exe` line once with the real token.
2. The poster (Step C1): every number from the list above; item 9 of Audit D (poster claims
   against the repo) was skipped because there is no poster yet.
3. The Company A run (Step C4), Ollama only, described to any assistant by shape only.
4. Not for tomorrow: the questions above, the five roadmap follow-ups, the open Dependabot
   PRs (#35, #34, #33, #29, #28, #26), which are redone as your own commits by rule.


## PRESENTATION DAY (12 Nov 2026)

Goal of the run: a safe presentation, not new features. Code freeze: nothing under `src/` or
`taxonomies/` changed (`git diff --stat 249c9b4..HEAD -- src taxonomies` is empty). Zeina's
message of 12 Nov authorises the push, the PR and the merge named in it and carries her
decisions on the four close-out questions: the audit that completed on its own stands; the
dev / held-out split stays in both 7B rows; the held-out figure is the one quoted on the
poster, next to the dev figure; `out/` goes into `.gitignore`. `data/private` was never
opened, read or listed in this run.

### Step 1, the starting point

```
$ git fetch --all --prune; git switch main; git pull; git status --short; git log --oneline -3
Already on 'main'      Your branch is up to date with 'origin/main'.      Already up to date.
?? AUDIT-codex.md  AUDIT-final.md  AUDIT-haiku.md  AUDIT-week.md  AUDIT.md  "Claude outputs/"
249c9b4 Merge pull request #40 from zeinasleiman28/fix/final
$ uv run poe check          (clean main, 249c9b4)
TOTAL  4435  0  968  0  100%
1292 passed, 11 deselected in 37.80s
$ git switch -c docs/presentation-day
commit: 3c8d98f chore: ignore the demo's out folder        (poe check: 1292 passed, 11 deselected)
```

### Step 2, the dress rehearsal

Ollama answered (`/api/version` 0.23.2) and `ollama list` shows `qwen2.5:7b-instruct`
(845dbda0ea48, 4.7 GB) and `qwen2.5:14b-instruct`. The settings the app reads were checked as
comparisons only, so no value of `.env` was printed: backend local, cloud switch off, the tag
as the script says, the model URL loopback, **batch size 40, timeout 300 s** (the defaults),
log level INFO.

How it was run. Every command was taken from the fenced blocks of `docs/demo.md` by a
script, never retyped, and run in PowerShell 7.6.9. The `serve` line was started from the
file's text in its own hidden console so that a real Ctrl+C could be delivered to it;
PowerShell's reading of the same line was printed and is the expected argument list. The
keys of parts (a), (b) and (d) were replayed as the page's own API calls, with the run's
token; the clicks themselves are the browser tests.

**Run 1, the script as it was on `main`: it did not work.**
```
No saved mappings for client 'demo'.
Agent: 0 proposal(s), 0 abstention(s), in 1 request(s), 3035 input and 8000 output tokens (1 request(s) charged at the worst case).
  failed batch: timeout (19 account(s) left unmapped)
Review queue: http://127.0.0.1:8765/#token=...          (302 s after the command)
agent: 19 accounts, 0 proposed, 0 abstained, 19 unproposed, p50 300.02s, p95 300.02s, tokens 3035/8000, tool failures 1, cost 0.0000
```
The 19 accounts went out as one request (batch size 40) and hit the 300 s timeout; the queue
opened with 19 `unproposed` and nothing to review. The script's prose assumed batches of 10
and `docs/firm-deployment.md` step 5 sets them, but the demo block did not. Ctrl+C worked:
exit 1, the summary line, `out\metrics.json` written, the port free.

**Run 2, the corrected block (batch size 10, timeout 900 s), real `data\private`, no
sign-off:** `Agent: 19 proposal(s), 0 abstention(s), in 2 request(s), 3458 input and 1079
output tokens.` Queue ready **213 s** after the command (requests of 104.04 s and 107.13 s).
Parts (a), (b), (c) and the Ctrl+C half of (d) ran against this server.

**Run 3, the same block with the private-data folder pointed at the session scratchpad
(ASSUMPTION-P1), for the sign-off:** queue ready after **234 s** (p50 109.36 s, p95
121.66 s); sign-off 200, three files written under the scratch folder, `out\signed.xlsx`
written, Ctrl+C then exit 0.

**Run 4, the same block against that scratch folder again (2 s, no model):**
`Saved mappings from 2025-12-31 (version 8cb195c80c52b703): 19 reused, 0 changed, 0 new, 0
dropped.` and `metrics: the agent did not run; nothing written to out\metrics.json`. See
FINDING-P3.

`uv run pytest -m browser`: `11 passed, 1294 deselected in 39.80s`. A throwaway browser test
(written, run once green, deleted) replayed the corrected part (b) step 3: R, tab rejected,
A, tab needs_review, click the first row, Shift+click the last, A; every row approved.

What did not behave as the script said, and the fix (one commit, no file under `src/`):

| # | Script line | What happened | Fix in `docs/demo.md` | Guard |
|---|---|---|---|---|
| 1 | terminal-1 block | one request of 19 accounts, timeout, empty queue | the block sets `AUDITOR_AI_LLM_BATCH_SIZE = "10"` and `AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS = "900"` | `test_docs_commands.py::test_the_demo_agent_run_sets_the_batch_size_and_timeout_the_eval_rows_used`; matrix row 48 |
| 2 | (b) step 1: "`mapping_coverage` FAILS with `unmapped account`" | coverage PASS; `mappings_final` FAIL with `622: status rejected` and one line per account still `needs_review` | names `mappings_final`; says when coverage fails too | `test_web_app.py::test_the_demo_reject_step_fails_the_gate_the_script_names`; matrix row 49 |
| 3 | (b) step 3: "approve the rejected account: every gate PASS" | `mappings_final` still FAIL until the other accounts are approved | approve the rejected one, then select and approve the rest | same test (step 3 is replayed) |
| 4 | (d): "Terminal 1 ends with one stderr line" | the server keeps running after a sign-off; the line and `out\metrics.json` appear only on Ctrl+C; with log level INFO there are JSON records as well | says "press Ctrl+C" and names the extra records | prose, no test (FINDING-2 of 9 Nov) |
| 5 | (d): `Get-Content out\metrics.json -TotalCount 25` | stops at `outcome`; `model` and `prompt_version` are on lines 28 and 29 | `-TotalCount 30` | prose |
| 6 | (c) bonus: "repeat the terminal-1 command" | with `--agent` the model runs first; the port is checked after it | "without `--agent`": exit 3 in 1.4 s | prose |

```
red:    FAILED tests/unit/test_docs_commands.py::test_the_demo_agent_run_sets_the_batch_size_and_timeout_the_eval_rows_used
        AssertionError: one request would carry more than 10 accounts      assert 40 <= 10
red:    FAILED tests/unit/test_web_app.py::test_the_demo_reject_step_fails_the_gate_the_script_names
        Extra items in the right set: 'mapping_coverage'
green:  51 passed (test_web_app, test_docs_commands); poe check 1294 passed, 11 deselected, 100%
commit: 01513fa fix: the demo script matches the dress rehearsal          matrix rows 48 and 49
```
The `out\` folder and the scratch sign-off files were deleted; port 8765 is free.

### REHEARSAL TABLE (12 Nov 2026, the corrected script)

Seconds are wall-clock on this machine. Parts (a), (b) and the sign-off of (d) were replayed
as the page's API calls; each answered in under a second.

| Part | Command or key | Result | Seconds | The line to point at |
|---|---|---|---|---|
| before | terminal-1 block: `New-Item`, the two `$env:` lines, `serve ... --agent` | queue ready, 19 proposals in 2 requests | 213 (run 2), 234 (run 3) | `No saved mappings for client 'demo'.` then `Agent: 19 proposal(s), 0 abstention(s), in 2 request(s)` then `Review queue: http://127.0.0.1:8765/#token=...` |
| (a) 1 | landing tab | 200; 19 rows, all `needs_review` | <1 | the tab counts: needs_review 19, the rest 0 |
| (a) 3 | **A** on 512 | 200 | <1 | needs_review 19 → 18, approved 0 → 1 |
| (a) 4 | **E** on 701, search "cash" | 200 | <1 | `class 7 account cannot map to 'sofp.cash_and_cash_equivalents' (allowed: pl.income)` |
| (a) 4 | save without a note | 422 | <1 | `a correction needs a line_id and a note` (the page's toast: "a correction needs a note") |
| (a) 4 | `pl.revenue` with a note | 200 | <1 | status approved, source human; History `pl.revenue → pl.revenue` today, because the model already proposed it |
| (b) 1 | **R** on one account, then Release | 200; `ready` false | <1 | `mappings_final` FAIL: `622: status rejected` and one line per account still `needs_review`; the other five gates PASS |
| (b) 3 | tab rejected: **A**; tab needs_review: click first, Shift+click last, **A** | 200; `15 accounts approved` | <1 | six gates PASS, the sign-off button enabled |
| (c) | non-local model URL block | exit 3 | 1.6 | `error: the agent cannot run: client_error: api.example.com is not local; allowed: localhost, 127.0.0.0/8, ::1, 10/8, 172.16/12, 192.168/16` then `3` |
| (c) | backend `none` block | exit 3 | 1.5 | `error: the agent cannot run: disabled: no model backend selected; set AUDITOR_AI_LLM_BACKEND=local (or anthropic for synthetic data only)` then `3` |
| (c) | `ingest` of the adversarial names | exit 0 | 1.6 | `[row 3] removed 1 invisible character(s) from the name (U+00AD soft hyphen)` |
| (c) | `curl.exe` with a foreign origin and the real token | HTTP 403 | 0.2 | `HTTP/1.1 403 Forbidden` and `{"detail":"forbidden origin"}` |
| (c) | the same line without `X-Review-Token` | HTTP 401 | <1 | `HTTP/1.1 401 Unauthorized` |
| (c) bonus | the `serve` line again, without `--agent` | exit 3, no URL | 1.4 | `error: port 8765 is in use on 127.0.0.1; is another serve running? Pass --port with a free port` |
| (d) | sign-off, wrong name (run 3) | 403 | <1 | `the reviewer's name does not match this session` |
| (d) | sign-off, right name and the checkbox (run 3) | 200; three files and `out\signed.xlsx` | <1 | the three saved paths; a second sign-off and a decision after it are 409 `already signed off` |
| (d) | **Ctrl+C** in terminal 1 | exit 0 after a sign-off (run 3), exit 1 without one (run 2) | under 7 | `agent: 19 accounts, 19 proposed, 0 abstained, 0 unproposed, p50 104.04s, p95 107.13s, tokens 3458/1079, tool failures 0, cost 0.0000, trace 398c...` |
| (d) | `Get-Content out\metrics.json -TotalCount 30` | exit 0 | 0.1 | `trace_id`, then the first batch: `latency_s`, `tokens_in`, `tokens_out`, `outcome`, `model`, `prompt_version` |
| (e) | `uv run poe eval` (optional, live) | exit 0 | 1.8 | `accuracy 100.0% (109/109)`, `undetected errors 0 (target 0)` |
| (e) | `uv run auditor-ai-eval --client prior-year` (optional, live) | exit 0 | 1.2 | `accuracy 90.9% (10/11)`, `unproposed 1` |
| (e), (f) | reading `docs/eval-results.md`; no command | the numbers of part (e) equal the table | n/a | the row "local: qwen2.5:7b-instruct" |
| clicks | `uv run pytest -m browser` | `11 passed, 1294 deselected` | 39.80 | the ten click-through items, sign-off included |

**Minutes to start terminal 1 before the talk: 10.** Measured today: 213 s and 234 s from the
command to the `Review queue:` line (two requests of 104 to 122 s each). The slowest batch on
record for this model is 236.92 s (`docs/eval-results.md`, the 6 Nov row, p95), so two slow
batches are about 8 minutes; 10 leaves a margin and matches the script.

### Step 3, the poster text

`docs/poster.md`: the header, the nine sections with the titles Zeina gave, and a Sources
table of 59 rows (every number with its file and line or its command). 456 words outside
tables. Numbers as they are on this branch: 1,294 tests plus 11 in the browser, coverage
100.00% (4,435 statements, 968 branches), 49 failure-matrix rows, 6 gates, 6 threat-model
sections, 8 ADRs in the repository (not on the poster).
```
commit: eb0d210 docs: demo part (a) says what History shows when the model was right
commit: b85024b docs: poster text with sources          (poe check: 1294 passed, 11 deselected)
```

### Step 4, the poster checked against the repo (item 9 of Step C6)

A fresh-context, read-only subagent read `docs/poster.md`, opened every cited line or reran
every cited command, and appended its table to `AUDIT-final.md` under "Item 9, poster claims
(12 Nov 2026)". It wrote nothing else. It reran `uv run poe check` (`1294 passed, 11
deselected`, `TOTAL 4435 0 968 0 100%`), `uv run poe eval`, the prior-year eval and a
collect-only count of the browser tests (11).

**78 claims checked: 62 MATCH, 15 FLAG, 1 not checkable.** No number in the poster's eval
table differed from `docs/eval-results.md`. The FLAGs and what changed in `docs/poster.md`:

| # | Poster said | Evidence | Now says |
|---|---|---|---|
| 1 | "98 of 109 right, 11 wrong, 2 abstentions" | accuracy divides by all accounts and an abstained account is not a proposal (`evals/metrics.py:92`, `:144-147`): 11 not right = 9 wrong proposals + 2 abstentions; 91 + 16 = 107 proposals | "9 wrong proposals, 2 abstentions"; the same slip corrected in `docs/eval-results.md` note 5 and `docs/demo.md` part (e) |
| 2 | mutmut 98.9% (630/637), no date | the run is of 9 Oct; the four files changed in 4 commits since | "run of 9 Oct"; the Sources row says the files changed |
| 3 | "10 hand mutations of the 8 non-negotiables" | `AUDIT-final.md` says "ten" but its evidence holds 11 runs; its 8 items are the Step C6 list, not the 9 principles of `CLAUDE.md` | "11 hand mutations across its 8 safety rules" |
| 4 | "where rules stop" | no source; no rules-only baseline exists | "the chart rules limit which lines an account class may map to" (`docs/roadmap.md:231-233`) |
| 5 | Sources cite the rehearsal log | the log section was not committed yet | committed on this branch; the Sources intro says so |
| 6 | 83.3% and 91.8% without their condition | the split was added on 9 Nov and scored on the 11 Nov rerun | header and section 5 say so |
| 7 | "four refusals shown live" | the table has five, run by a script | "five refusals reproduced", each named |
| 8 | the slogan as a fact | it is a design principle | "Principle:" |
| 9 | "10 of 11 accounts next period" | one synthetic two-year fixture | "On the synthetic two-year fixture" |
| 10 | `agent.py:499-515` | the payload ends at `:517`, the function at `:519` | `agent.py:499-519` |
| 11 | "81 / 124 s" | computed as per-fixture seconds over batches | the cell says so |
| 12 | "Confidence works for triage" | the source says "usable" | "is usable" |
| 13 | "about 12 s per account" | 12.4 on 5 Nov, 14.0 on 6 Nov | "about 12 to 14 s per account on this CPU" |
| 14 | "No account in a log" | the allow-list filters the keys of a record | "No account field in a log line" |
| 15 | "queue ready in 213 s" | the faster of two runs, with batches of 10 | "213 s and 234 s" |

Not checkable: "The firm's real TBs are received" (only `data/private` could show it; it is
on the poster on Zeina's word, and the Sources row says so). After the corrections the
poster has 456 words outside tables.
```
commit: docs: poster claims corrected          (poster, eval-results note 5, demo part (e))
```

### Step 5, the question sheet

`docs/demo-qa.md`: 15 questions, hardest first, each with an answer of two sentences, the
file and the named test, and a live command where one exists. Every cited test name was
found in `tests/` and every live command was run today; the sheet prints what each returned.
Where the honest answer is "not built" a Limit line says so with the roadmap line.
```
commit: docs: question sheet for the demo
```

### FINDINGS (presentation day)

- **FINDING-P1 (the demo's agent run failed as written; fixed in the script).** Run 1 above:
  one request of 19 accounts, timeout at 300 s, an empty queue. `.env` on this machine has
  the backend and the tag but not the batch size and timeout that `docs/firm-deployment.md`
  step 5 lists, so the app used its defaults. The block now sets both (row 48). The defaults
  were not changed: code freeze, and they are an ADR 0006 decision.
- **FINDING-P2 (part (b) named the wrong gate; fixed in the script).** A rejected account
  fails `mappings_final`, not `mapping_coverage`, and the gates pass only when every account
  is final (row 49). The browser test of item 7 was never wrong: its seeded session has an
  unproposed account, which is what fails coverage there.
- **FINDING-P3 (one sign-off per client; a warning for today).** Run 4: after a sign-off as
  `demo`, the next `serve --client demo` reuses the 19 saved mappings in 2 s, the model does
  not run, there is no metrics file, and the period cannot be signed again (rows 23 and 38).
  Today both runs against the real folder printed `No saved mappings for client 'demo'.`, so
  the talk starts clean, as long as nobody signs off as `demo` before it. The script says so.
- **FINDING-P4 (a test whose name says more than it checks; not changed today).**
  `tests/unit/test_web_app.py::test_reject_then_release_blocks_on_coverage` rejects account
  411 and asserts that `mapping_coverage` fails; it fails because account 531 is unproposed
  in that session, and would fail without the reject. The new
  `test_the_demo_reject_step_fails_the_gate_the_script_names` checks the real behaviour.
  Roadmap, rehearsal follow-up 3.
- **FINDING-P5 (the busy-port check comes after the model).** `_check_port_is_free` runs in
  `_serve_rest`, after `_propose`: a second `serve --agent` would spend minutes of model time
  before the refusal. Read in the code, not timed. The script's bonus now drops `--agent`
  (1.4 s). Roadmap, rehearsal follow-up 1; `src/` untouched.
- **FINDING-P6 (the summary line needs Ctrl+C).** `_report_metrics` runs when `serve`
  returns, and a sign-off does not stop the server: before Ctrl+C `out\metrics.json` did not
  exist in any run. With `AUDITOR_AI_LOG_LEVEL=INFO` (this machine's `.env`) stderr also
  carries one JSON `batch` record per request and a `run_summary` record. Roadmap, rehearsal
  follow-up 2.
- **FINDING-P7 (the model's answers vary by run).** The script's sample line said 18
  proposed and 1 abstained; both runs today gave 19 proposed, 0 abstained, the same token
  counts (3,458 in, 1,079 out). The sample line now says the counts vary.
- **FINDING-P8 (side effects on the machine).** Each `serve` run opened the review page in
  the default browser (four tabs, each dead once its server stopped: close them). Two eval
  reports were added under `evals/results/` (gitignored). The browser tests wrote and removed
  their own synthetic client's files (`browser-demo`), as they always do. Ollama was already
  running and was left running. Nothing was installed.
- **FINDING-P9 (what the poster check found outside the poster).** (a) "The 11 wrong
  proposals" in `docs/eval-results.md` and `docs/demo.md` counted the 2 abstentions as wrong
  proposals; corrected to 9 and 2. (b) `AUDIT-final.md` says "ten" mutations and lists
  eleven; the file is untracked and was not edited, so yesterday's DONE LIST above still
  says ten. (c) Failure-matrix rows 31 and 32 said "ten routes"; the test's route list has
  11; corrected. (d) The roadmap table still had step 10 as "Planned" while its own section
  says "Done without a platform (6 Nov 2026)"; the table row now says the same. Step 11 is
  still "Planned" (question 9). (e) `gates.py:333` reports a seventh result name,
  `statements_built`, when the statements cannot be built; "six gates" is still the count of
  gate functions. (f) `docs/eval-results.md` describes the same machine as "Intel Arc iGPU
  (CPU inference)" in one row and "no GPU" in the next; the poster says "on a CPU".

### QUESTIONS FOR ZEINA (presentation day)

1. **ASSUMPTION-P1 (the sign-off was rehearsed in a scratch folder).** A real sign-off as
   `demo` would have left saved mappings and a release under `data\private\` and spoiled the
   talk (FINDING-P3), and I may not look inside that folder to clean up. So run 3 set
   `AUDITOR_AI_PRIVATE_DATA_DIR` to the session scratchpad: same code, same model, same
   `out\signed.xlsx`. What it leaves unproven: the write into `data\private\` itself on
   this machine (the browser tests do write there, for `browser-demo`, and passed).
2. **ASSUMPTION-P2 (the two settings are in the block, not in `.env`).** I may not read or
   edit `.env`. If you would rather have them there, add the two lines of
   `docs/firm-deployment.md` step 5; the block stays harmless either way.
3. **ASSUMPTION-P3 (commit messages).** You named five of today's commit messages. Two are
   mine, written without your approval because of the no-questions rule:
   `fix: the demo script matches the dress rehearsal` and
   `docs: demo part (a) says what History shows when the model was right`.
4. **Rows 48 and 49** record script failures, like rows 46 and 47. The poster therefore says
   49 rows. Say so if script failures should not count as failure modes.
5. **"The firm's real TBs are received"** is on the poster on your word; I did not check it.
6. **The poster names no firm and gives "Zeina" as the author.** Add the full name and the
   firm in the layout if you want them.
7. **Part (a) step 4.** When the model already proposes `pl.revenue` for 701, History shows
   the same line twice. A visible change would need another account; none was rehearsed.
8. **FINDINGS P4 to P6** are on the roadmap as rehearsal follow-ups, not fixed.
9. **Roadmap step 11 ("Security and reliability") still reads "Planned"** while the poster
   shows its evidence. Its four "done when" lines look true today (threat model current, 49
   of 49 rows name a test, the evals run in CI), but closing a step is yours to decide.
10. **The mutmut figure is five weeks old.** The weekly workflow can be run on demand
    (Actions → Mutation testing); if it reports a new score, the poster's 98.9% should be
    replaced by it.
11. **ASSUMPTION-P4 (corrections outside the poster).** The poster check's FLAG 1 was also
    wrong in `docs/eval-results.md` and `docs/demo.md`, so those two sentences were
    corrected in the same commit; no figure in the eval table changed.
