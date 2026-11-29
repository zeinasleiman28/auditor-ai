# Local AI demonstration: 18 November 2026

## Launch

From `C:\Desktop\Ai Auditor`, double-click `scripts\Start Auditor AI.cmd`, or in PowerShell:

```powershell
& ".\scripts\Start Auditor AI.cmd"
```

The installed Python environment and configured `qwen2.5:7b-instruct` are used. The launcher
starts installed Ollama if the standard loopback service is stopped, checks the model tag,
and opens the browser. It explicitly sets the local backend, disables the cloud backend,
and uses 10 accounts per request with a 900-second timeout. The private-data folder and
other firm settings are preserved. Keep the application window open and the computer awake.

The manual fallback remains `scripts\Start Auditor AI Manual.cmd`.

## Observed diagnosis

The initial effective settings were local backend, `http://127.0.0.1:11434/v1`, OpenAI wire
format, `qwen2.5:7b-instruct`, 300-second timeout, batch size 40, output limit 8,000 tokens,
and cloud disabled. Only these non-secret fields were inspected; .env contents were not
printed. The model probe returned connection failure. There was no Ollama process or listener.

Ollama was already installed. Starting its service bound to loopback exposed the existing
7B model (tag `qwen2.5:7b-instruct`, ID `845dbda0ea48`, displayed size 4.7 GB) and the 14B
model (9.0 GB). No model or software download was needed or performed. Ollama version 0.23.2
reported the loaded 7B model on CPU (`size_vram: 0`), with a 4,096-token context.

The application's real two-account smoke check then returned `schema accepted yes`, served
model `qwen2.5:7b-instruct`, latency 139.35 seconds, 1,511 input / 124 output tokens. This
establishes that the configured endpoint, structured request, response extraction and domain
schema parsing work. No endpoint or provider change was needed. The old batch/timeout values
were stale overrides of the repository's newer CPU defaults; they did not cause the initial
connection refusal, but the launcher now explicitly applies 10 / 900.

One first full browser attempt was interrupted overnight. Windows Kernel-Power events show
Modern Standby entry at 00:34:45 and resume at 11:49:57; Ollama logged cancellation on resume.
That attempt is excluded from accuracy and timing results. It is not evidence of a schema
failure or a completed model response.

## Demo sequence

1. Upload `data\synthetic\tb_small_usd.csv`. Enter Sample Trading SAL, an unused client code,
   USD, 2025-01-01 through 2025-12-31, and the reviewer name. A fresh client measures the model
   rather than last period's saved choices.
2. Start, then wait for both batches. The page displays classification progress in accounts.
3. Review the suggested statement-line groups and the reasons each account needs a check.
   New accounts always need accountant review, even when the model says Sure; material,
   contrary-side, rule-breaking or unsure items carry additional reasons.
4. Select a proposal requiring correction, choose Change line, select the reviewed line,
   write a reason, and save. Review the remaining proposals individually or in eligible groups.
5. Open Statements and sign-off. Inspect contributing accounts and every required check,
   enter the reviewer name exactly, confirm and sign off. Download Excel before starting a
   new trial balance.
6. For the additional mixed-language example use `data\synthetic\tb_ar_mixed_usd.csv` and a
   different unused client code. The reference key stays outside the model's input.

English control totals: debit = credit 228,500; assets 135,000; liabilities 31,000; profit
44,000; equity including profit 104,000. Mixed-language control totals: debit = credit
310,000; assets 169,000; liabilities 47,000; profit 30,000; equity including profit 122,000.

## Reproduce the live verification

```powershell
.venv\Scripts\python.exe scripts\verify_live_ai_demo.py
```

This opt-in script starts the ordinary application CLI in separate processes with fresh,
isolated state under ignored `out/live-ai-demo/`, and drives installed Chromium through the
browser forms. It uses actual loopback Ollama HTTP with no transport substitution or fake
responses. Both upload and decisions/sign-off are browser actions; authenticated API reads
observe proposals, metrics and checks. Answer keys are opened by the observer only after
the proposals have arrived; the separate application never imports the keys.

References were checked independently against account descriptions and the framework,
including the negative asset contribution of accumulated depreciation. Direct CSV sums
using Decimal independently confirm both debit/credit totals. The mixed Arabic/French/English
fixture is marked held_out in the repository and is not a worked prompt example. The normal
version-3 prompt still includes its existing four general worked examples and chart-class
hints; this is not a claim of a newly designed blind evaluation or accountant certification.

The script records unedited proposals and their source, strict and acceptable-reference
accuracy, unresolved accounts, invalid batch responses, batch/request timing, corrections,
checks and final workbook totals. It opens each downloaded workbook and compares all mapping
IDs and the statement totals with the reference. Synthetic screenshots, isolated saved work,
results JSON and signed Excel files remain under `out/live-ai-demo/`.

The opt-in Windows rehearsal temporarily requests that the system stay awake, then releases
that request when it exits. It does not change the machine's power plan. The English run
required reopening the browser after a recorded power transition; its model request timing
comes from the application's per-request metrics rather than the extra browser troubleshooting
time. The additional fixture runs from upload through export in a fresh browser. Routine
repository quality checks also ran during part of that additional CPU run, so timings describe
this development machine under its observed workload, not an isolated performance benchmark.

The ordinary automated tests continue to use controlled responses. Their results are
reported separately from the live-model evidence here. Arithmetic, validation, review and
sign-off controls are unchanged. The framework remains DRAFT pending firm accountant review.

## Completed live results

All figures below are from actual `qwen2.5:7b-instruct` responses through the ordinary local
application, not test doubles. Accuracy was measured before any accountant decisions.

| Fixture | Exact / acceptable reference accuracy | Unresolved | Invalid structured responses | Model request time |
|---|---|---|---|---|
| English `tb_small_usd` | 19/19 (100%) / 19/19 (100%) | 0 | 0 | 366.570 s (batches 161.865 + 204.705 s) |
| Held-out mixed-language `tb_ar_mixed_usd` | 15/18 (83.3%) / 15/18 (83.3%) | 0 | 0 | 627.326 s (batches 443.358 + 183.968 s) |

The mixed-language upload-to-visible-queue time was 630.012 seconds. The English page was
reopened after the power transition, so no clean upload-to-visible-queue timing is claimed
for it. Both trials used new client IDs in separate empty private stores. Source counts were
19 agent / 18 agent: no saved mappings, hand-supplied mappings or standalone rules supplied
proposals. Chart-class hints in the normal prompt and deterministic validation remained active.

Both runs also produced incorrect class explanations for accounts 101, 120, 164 and 370.
Those are not malformed JSON responses and are not counted as wrong target-line mappings.
The existing consistency check hid each bad explanation, pinned its account for individual
review and displayed the reason. All first-sight model proposals required accountant review;
none were automatically accepted.

The held-out target-line errors were corrected through Change line, with a saved reason:

| Account | Model proposal | Reviewed correction |
|---|---|---|
| 2813, accumulated depreciation on buildings | Investment property | Property, plant and equipment (credit contra balance) |
| 401, suppliers | Trade and other receivables | Trade and other payables |
| 444, income tax payable | Current tax assets | Current tax liabilities |

All three wrong proposals had confidence 0.9 (Sure), but remained subject to accountant
review and showed unusual-side balance warnings. These warnings and required review do not
independently prove semantic correctness: a reviewer must read the account description.
The English trial also demonstrated a saved rent reclassification and return to the reference
line; it did not contain a wrong target mapping. An observer initially attempted to edit an
unchanged line on the held-out trial; the UI correctly disabled this no-op. The review was
then resumed through Continue from its saved real proposals, with no new model requests, and
the three actual target changes were saved. Both completed reviews passed every required
check, used the exact reviewer name and confirmation checkbox, and produced signed Excel.

Both downloaded workbooks were reopened independently and all final mapping IDs matched the
reference. English totals: assets 135,000 = liabilities 31,000 + equity including profit
104,000; profit 44,000. Mixed-language totals: assets 169,000 = liabilities 47,000 + equity
including profit 122,000; profit 30,000. Direct input debit/credit controls were also checked.

Evidence files (ignored by git):

- `out/live-ai-demo/live-results.json`: full pre-review proposals, source counts, model metrics,
  review outcomes, and reconciled totals for both fixtures.
- `out/live-ai-demo/english-signed.xlsx` and `mixed-language-signed.xlsx`: actual browser downloads.
- Timestamped fixture folders: screenshots, original result files, and isolated saved state.
- `out/live-ai-demo/launcher-check.json`: stopped-service auto-start, configured model readiness,
  normal loopback application entry and explicit 10/900 settings all verified against real Ollama.

The last check stopped only the service created for this investigation, then started the actual
`auditor_ai.local_start` entry. It started installed Ollama automatically, recognized the 7B
model and served the application successfully. The service is left running for the demo;
the temporary verification application processes were closed.

Release checks: `.venv\Scripts\poe.exe check` ran the same tasks as `uv run poe check`.
Lint and format checks passed; strict mypy found no issues in 66 source files;
`1622 passed, 23 deselected in 295.44s`; coverage 100.00%. Focused launcher checks:
`28 passed in 1.78s`. The ordinary 23 controlled-response browser tests were verified in the
preceding manual-workflow investigation; the two live-model workflows above are separate
evidence, not added to that test count. Final lint/format checks were repeated for the
verification-script changes.

No connection blocker remains for a synthetic AI-assisted demonstration. Practical limits
are CPU latency (allow roughly 6–11 minutes for these files), keeping the computer awake,
and essential accountant review of confident but wrong proposals. Real-client issuance still
requires the firm's framework and layout acceptance; this demonstration does not supply it.
