# Integration test: `slymanosky-version` into `ingesting-agent`

- **Date:** 3 Dec 2026. **Stage:** none (an integration for testing, asked by Zeina; not a
  playbook stage, and nothing here is offered as a stage PASS).
- **Branch:** `integration/test-merge`, worktree `C:\Desktop\auditor-ai-integration`, made from
  `ingesting-agent` at `3619bca` plus a copy of its uncommitted work. `main` was not touched.
- **Collaborator branch reviewed:** `origin/slymanosky-version` at `998d6ee` (15 commits over
  `main`, 53 files, +5,886/−645). The local `slymanosky-version` is one commit behind it.
- **Model:** Claude Opus 5.5 (`claude-opus-5-5`), one session. **Cost:** none (no paid call).
- **Independent review:** not done. **Zeina's acceptance:** not given.

## 1. What was preserved

`ingesting-agent` had 24 changed and 10 untracked files (`docs/engineering/` counted per
file). Each was copied into the worktree and compared byte for byte (`cmp`): 34 files, 0
differences. The `ingesting-agent` working tree was only read; it still shows the same 30
entries.

## 2. Why so little was merged

Both branches start at `main` (`73e3d60`). `ingesting-agent` is 75 commits and +38.9k lines
past `main` (Home, engagements, the period from the file, content reading, ADR 0019, the
engagement file). The collaborator built on `main` and redesigned the same review, statement
and import flow in another direction. A trial merge (`git merge-tree`, in memory) conflicts in
22 files against the committed branch alone. The design conflicts are worse than the text
conflicts: most of the work weakens a control or contradicts a decision already in the
register. The table says which.

## 3. Merged

| From | What | Why it is safe | Test |
|---|---|---|---|
| `998d6ee`, one line of `anthropic_client.py` | A blank or whitespace-only API key is refused at start, like a missing key. | It only refuses more. The rest of that commit is excluded (E1). | `test_adapter_refuses_to_start_with_a_blank_key` (3 cases), red then green; failure-matrix row 133 |

## 4. Excluded

| # | Commits | What | Why excluded |
|---|---|---|---|
| E1 | `998d6ee` | Browser "AI Review" chat: sends account codes, names, **balances**, totals and the period to Anthropic after one click; new `ai_review_*` settings, `make_ai_review_client`, `review/assistant.py`, routes and page. Rewrites CLAUDE.md principle 8 and the working rules, ADR 0006 and the threat model to allow it. | Client data to a hosted model needs the firm's authorization first (playbook §2); a click per session is not that. Only Zeina changes CLAUDE.md. `ingesting-agent` already has a local, read-only assistant (ADR 0011). |
| E2 | `56b5ed2` | Removes the sign-off page from the browser. | Principle 3: no release without a recorded sign-off. `finalize_sign_off` is the only path that writes a release. |
| E3 | `fe6a7b8` | Triage: a material balance no longer goes to review when a code rule matched with confidence 1; the rule's "expected balance" can replace the line's normal side. | Weakens a gate ("material balances always go to review"). F-32 (Zeina, 1 Dec): a rule not `VERIFIED_OFFICIAL` never passes an account by itself, and a material balance under it always goes to the accountant. |
| E4 | `9e24051`, `6a01f8f`, `fc3f816`, `c18304e`, `7b92b82` | 46 Lebanese code-to-line rules (`reference:`), an English names catalog of 555 codes (`lebanese.accounts.yaml`) and `propose_reference`, which proposes with confidence 1. | Those proposals would be accepted automatically from an unverified chart. Contradicts F-32 and Fable's assessment §5 (no claim of prefix rules). Candidate for K1 once each row has a status and a source. |
| E5 | `efbcd67`, `867d4cd`, `823e9f0` | `OverrideStore` (SQLite): each approve or correction is saved per company at once, before sign-off, and reused; a correction to a "category" deletes the account's mapping decision. | Saved mappings must come from a signed release (principle 4, `finalize_sign_off`). This creates a second, unsigned mapping store, and an account can leave the decision list without a recorded decision. |
| E6 | `efbcd67`, `fe6a7b8`, `867d4cd`, `823e9f0` | `statements/categories.py`, `presentation.py`, `chart_placement.py`: a second statement engine with categories in code, built from mappings that include unapproved proposals. | Principle 5 (the framework is data); the figures would not be the ones the release gates check. Only one engine may produce figures. |
| E7 | `1be9493` | Excel export of the presentation engine's statements. | Built on E6. Its own code is careful (`safe_text` on text, amounts as numbers, marked "Draft"). Its layout (indented rows, bold subtotals, grouped accounts) matches Fable's §6 recommendation and is worth redoing over the builder's figures. |
| E8 | `fe6a7b8` | `period_result.py`: refuse to build when a "current-year result" code (13, 138, 139, 197) holds a balance next to income or expense balances. | Stricter, but it hardcodes code meanings from the unverified chart in the builder (F-32, principle 5). A good check to bring back as data after K1. Needs Zeina's and the accountant's decision. |
| E9 | `5098678`, `301d837` | .xls reading, "LL account tree" import: rows marked `*` left out as rollups, LBP forced, three decimals. | `ingesting-agent` already reads .xls (xlrd, approved) and this layout by content (ADR 0016). F-31: nothing may rely on `*`. ADR 0019: only the reviewer's answer leaves a summary row out. |
| E10 | `8cec433`, `301d837` | A separate upload page (`upload.py`, `upload.html/js/css`) and a sample workbook (synthetic; checked). | Superseded by the engagement flow's import screen (ADR 0013, UI rule 6). |
| E11 | `56b5ed2` | Windows event loop for the browser-test servers. | The same problem is already fixed another way (failure-matrix row 110). |
| E12 | all | README, `.gitignore`, `cli.py`, `web/*`, `app.js` and test changes that serve E1 to E10. | Follow from the rows above. |

Nothing in the collaborator's branch was found to hold real client data: the two binary
files say "fabricated" and "synthetic fixture" (read locally, not executed).

## 5. Regressions

None known from the merged change. Results are in section 6.

## 6. Commands and results

All in the worktree, on 3 Dec 2026 (a first run was cut off at 88% when the session ended,
with no failure until then, and was run again in full).

- Red: `uv run pytest --no-cov -q tests/unit/test_anthropic_client.py -k blank`:
  `3 failed, 33 deselected`. Green, whole module: `36 passed`.
- `uv run poe check`, 16:12 to 16:21: ruff `All checks passed!`,
  `272 files already formatted`, mypy `Success: no issues found in 89 source files`,
  `2478 passed, 43 deselected, 2 xfailed in 487.16s (0:08:07)`, coverage 99.54%.
- `uv run poe check-browser`: `43 passed, 2480 deselected in 130.26s (0:02:10)`.
- `git merge-tree --write-tree --name-only ingesting-agent origin/slymanosky-version`:
  22 files in conflict: `.gitignore`, `CLAUDE.md`, `README.md`, `pyproject.toml`, `uv.lock`,
  `cli.py`, `ingest/headers.py`, `ingest/loader.py`, `ingest/reader.py`, `mapping/triage.py`,
  `web/app.py`, `web/queue.py`, `static/app.css`, `static/app.js`, `static/index.html`,
  `tests/browser/conftest.py`, `tests/browser/test_click_through.py`, and the unit tests
  `test_ingest_headers`, `test_ingest_loader`, `test_ingest_reader`, `test_web_app`,
  `test_web_static`.

## 7. Open points for Zeina

1. E7 and E8 are worth bringing back over the builder's figures and as chart data; each is
   a new task with its own plan.
2. E4's table could feed K1 as `UNVERIFIED` rows with their source, if the collaborator can
   say where it comes from.
3. The collaborator should know why E1, E2, E3 and E5 cannot be merged.
