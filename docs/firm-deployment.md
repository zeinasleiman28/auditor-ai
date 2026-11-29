# Running Auditor AI in the firm (Windows, one machine)

An executable checklist: one numbered step, one command, the line you should see. Commands
are for PowerShell, typed in the project folder unless the step says otherwise. Dates and
names in angle brackets are yours to replace; the dates shown are the 2025 financial year.

## What never leaves the machine

- The trial balance, the account names and amounts, the saved mappings, the signed
  statements and the sign-off records. They live under `data\private\` and nowhere else.
- The model runs on this machine (Ollama). The tool refuses any model address that is not
  `localhost`, `127.0.0.0/8`, `::1`, `10/8`, `172.16/12` or `192.168/16`, before a single
  request is sent, and there is no setting that overrides that (`src/auditor_ai/netguard.py`).
- Amounts never reach the model at all, local or not: it sees `{code, name, balance_side,
  currency}` per account and may only answer with a statement line, a confidence and a
  reason. Every number in the statements is computed by plain code from the TB rows.
- Nothing is logged about an account: the only log is a metrics log whose keys are an
  allow-list (`docs/observability.md`), and the review server keeps no access log.

## Install (once, about 20 minutes plus the model download)

1. **Install uv** (it installs Python itself). In PowerShell:
   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
   Close and reopen PowerShell, then:
   ```powershell
   uv --version
   ```
   Expect: `uv 0.12.23 (...)` or newer.

2. **Install Ollama** from <https://ollama.com/download> (the Windows installer). It runs in
   the background and listens on `127.0.0.1:11434` only.
   ```powershell
   ollama --version
   ```
   Expect: `ollama version is 0.23.2` or newer.

3. **Pull the model** measured in `docs/eval-results.md` (about 4.7 GB, once):
   ```powershell
   ollama pull qwen2.5:7b-instruct
   ollama list
   ```
   Expect: `pull` ends with `success`; `list` shows a row starting `qwen2.5:7b-instruct`.
   That exact tag goes into `.env` in step 5.

4. **Get the code** (the repository URL comes from Zeina):
   ```powershell
   git clone <repo-url> auditor-ai
   cd auditor-ai
   uv sync --locked
   uv run auditor-ai --help
   ```
   Expect: `uv sync` ends with `Installed ... packages`; the help starts with
   `usage: auditor-ai [-h] {ingest,run,review,serve} ...`.

5. **Create `.env`** in that folder: copy `.env.example` to `.env` and set these lines (keep
   `AUDITOR_AI_CLOUD_LLM_ENABLED=false` and `AUDITOR_AI_LLM_API_KEY` empty):
   ```
   AUDITOR_AI_LLM_BACKEND=local
   AUDITOR_AI_LOCAL_LLM_BASE_URL=http://127.0.0.1:11434/v1
   AUDITOR_AI_LOCAL_LLM_API=openai
   AUDITOR_AI_LOCAL_LLM_MODEL=qwen2.5:7b-instruct
   AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=900
   AUDITOR_AI_LLM_BATCH_SIZE=10
   AUDITOR_AI_LOG_LEVEL=WARNING
   AUDITOR_AI_EVAL_MACHINE=<CPU, RAM, GPU or "no GPU">
   ```
   `.env` is ignored by git. On a machine without a dedicated GPU a batch of 10 accounts
   takes one to four minutes; that is expected (`docs/eval-results.md`, reading note 6).
   The two run settings above (900 seconds, 10 accounts per request) are also what the tool
   uses for the local model when the lines are left out. Both stay yours to change: lower
   the batch size or raise the timeout on a slower machine; `AUDITOR_AI_LOCAL_LLM_BATCH_SIZE`
   sets the batch size for the local model only.

6. **Check the model answers in the required format** (two invented accounts, no client
   data):
   ```powershell
   uv run auditor-ai-eval --client local --smoke
   ```
   Expect the line `  schema accepted     yes`. If it says `no (...)`, set
   `AUDITOR_AI_LOCAL_LLM_API=ollama` in `.env` and run it again.

7. **Dry run on the fabricated sample** (committed, not client data):
   ```powershell
   uv run auditor-ai ingest data\synthetic\tb_small_usd.csv --entity "Sample Trading SAL" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD
   ```
   Expect the first line `Read 19 account rows for Sample Trading SAL, 2025-01-01 to
   2025-12-31.` and `  USD: debits 228500.00, credits 228500.00`.

## Start without a terminal (the desktop shortcut)

Once steps 1 to 6 are done, nobody needs PowerShell again. `scripts\Start Auditor AI.cmd`
starts the review program with the model on this machine and opens the browser on the start
screen, where the trial balance is chosen and uploaded.

The launcher uses the installed `.venv` directly. If the standard local Ollama service is
stopped, it starts the already-installed program hidden and bound to `127.0.0.1:11434`, then
checks that the configured model is installed. It never installs software or pulls models.
Custom LAN endpoints must already be running. The launcher explicitly uses 10 accounts per
request and a 900-second timeout, overriding older `.env` batch/timeout values for that run.
These choices are printed in its window. No external provider is used.

If AI review is unavailable, `scripts\Start Auditor AI Manual.cmd` opens the same upload,
review, recovery, checks and sign-off workflow with manual account mapping.

1. In the project folder, open `scripts`, right-click **Start Auditor AI.cmd**, choose
   **Send to → Desktop (create shortcut)**. Rename the shortcut if you like.
2. Double-click the shortcut. A black window opens and says `Keep this window open while you
   work`; the browser opens on **Home**, where **New engagement** starts a client's period. If `uv` (step 1) or `.env`
   (step 5) is missing, the window says which one and which step fixes it, and waits for a
   key before it closes. If the page says **Before you start**, it names what is missing
   (Ollama not running: step 2; the model not downloaded: step 3; the private folder not
   writable: step 8); fix it and press **Check again**. If the window says the program is
   already open on this computer, use the browser tab that is already open.
3. Press **New engagement**: the client's name and code (or a client signed off before,
   picked from the list, whose code cannot be changed), the period, the currency and your
   name under **Prepared by**. Press **Create engagement**. The engagement opens in **Data**:
   drop the export there (or click *choose a file*), press **Check the file**, check the
   worksheet and the columns, press **Import trial balance**. The page says
   `Classifying accounts, N of M` while the model works (minutes, see step 5), then the
   review opens.
4. Every decision is saved as you make it (`data\private\review-in-progress.json`; the
   engagement itself is `data\private\open-engagement.json`). If the window or the computer
   closes, double-click the shortcut again: Home shows the **Open engagement** with
   **Continue** (your decisions are back) and **Discard** (asks first).
5. **Financial statements** shows the draft statements and the checks; read them, then
   sign. After the sign-off press **Download Excel** to save the signed statements where you
   keep the client's files. **Download run summary** saves a small text file of counts and
   times (no account, amount or client name): that is the file to send to Zeina.
   **Go to Home** lists the signed period and starts the next engagement; close the tab and
   the black window when done.

If the page says the AI could not suggest a line for some accounts, press **Try again**
(after starting Ollama, step 2) or choose their lines yourself under **No suggestion yet**.
If it says last period's choices could not be read, **Stop** and call Zeina, or **Continue
without them** to check every account as a new one.

The model address, the model tag and the run settings still come from `.env` (step 5); the
shortcut only selects the local backend. One window reviews one trial balance at a time,
several one after the other. The file you upload is read into
memory and written only to a temporary file that is deleted at once; the saved mappings, the
signed statements and the sign-off records go under `data\private\` exactly as in step 11.

## Each client, each period

8. **Put the client's export** under `data\private\` (for example
   `data\private\<client-id>.xlsx`). The folder is ignored by git; the tool writes the saved
   mappings, the signed statements and the sign-off records there too, one folder per client
   id (`data\private\mappings\<client-id>\`, `data\private\releases\<client-id>\`). Back it
   up like any client file. `<client-id>` is a short id in lowercase letters, digits, `_`
   and `-` (`acme_sal`), the same every period: last period's approved mappings are proposed
   first and only new or changed accounts reach the model.

9. **Read the file first**, nothing else happens:
   ```powershell
   uv run auditor-ai ingest data\private\<client-id>.xlsx --entity "<Client name>" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD
   ```
   Expect `Read N account rows ...` and a list of notes (header row found, totals row skipped,
   parent accounts skipped). An error names the row and the kind of problem (`row 12: debit:
   not an amount in format 1,234.50`) and exits with code 2; fix the export and run again.
   Add `--number-format "1 234,50"` for French numbers, `--sheet <name>` when a workbook has
   two sheets that look like a trial balance, `--balance-sign debit_positive` (or
   `credit_positive`) for a file with one signed balance column, and drop `--currency` when
   the file has a currency column. In the browser none of this is typed: after Start, the
   "Check the file before importing" screen lists the worksheets and the columns to confirm.

10. **Review in the browser**, under your own name. The desktop shortcut (section above) does
    this with no command: it opens Home, and the file is imported inside an engagement. The
    command below is the same review started from PowerShell with the file as an argument:
    ```powershell
    uv run auditor-ai serve data\private\<client-id>.xlsx --client <client-id> --reviewer "<Your full name>" --entity "<Client name>" --period-start 2025-01-01 --period-end 2025-12-31 --currency USD --agent --export data\private\<client-id>-signed.xlsx
    ```
    Expect, after the model has answered (minutes, see step 5):
    `Review queue: http://127.0.0.1:8765/#token=...` and
    `One process, one trial balance, one reviewer. Stop it with Ctrl+C.` The browser opens
    on that address; it works on this machine only and only while the command runs.
    Keys: ↑ ↓ move, A approve, R reject, E edit (pick a line, type why), S skip. A line the
    chart rules forbid is greyed with the reason; choosing it anyway is allowed but recorded
    as an override on the mapping. The Release view shows the gates; the sign-off form opens
    when every gate passes. (`uv run auditor-ai review` with the same options is the
    terminal version.)

11. **After the sign-off**, the terminal prints `agent: N accounts, ... trace <id>` on its
    last line and three files exist under `data\private\`:
    `releases\<client-id>\<period>\` contains `mappings.yaml`, `<period>.statements.json`
    and `<period>.signoff.yaml`. Earlier signed periods can still be read from the old
    layout. If sign-off fails, continue the saved review and retry. A hard stop can leave
    a private `.pending-*` folder which the application ignores. The exported workbook is
    written separately. Check:
    ```powershell
    git status --short
    ```
    Expect: nothing under `data/private/` is listed. If it is, stop and call Zeina.

## What to send back to Zeina (for the project only)

Aggregate numbers only, never a file from `data\private\`:

- the run summary downloaded after a sign-off in the browser (**Download run summary**):
  counts, times and the model name, built from a fixed list of fields that has no place for
  an account, an amount or a client name;
- the one `agent: ...` summary line from the end of a run (counts, latency, tokens, trace id;
  it has no account, amount or client id in it);
- the metrics JSON written by adding `--metrics-out data\metrics.json` to the `serve` or
  `review` command (one record per model request: latency, tokens, outcome; no account
  field exists in it);
- the evaluation summary of `uv run auditor-ai-eval --client local` (it runs on the
  fabricated fixtures only) and its JSON under `evals\results\`.

## If something refuses to run

| You see | Do |
|---|---|
| `error: the agent cannot run: disabled: no model backend selected; set AUDITOR_AI_LLM_BACKEND=local ...` (exit 3) | Step 5: `.env` is missing or not in the project folder. |
| `error: the agent cannot run: client_error: <host> is not local; allowed: localhost, 127.0.0.0/8, ::1, 10/8, 172.16/12, 192.168/16` (exit 3) | Step 5: `AUDITOR_AI_LOCAL_LLM_BASE_URL` points outside the machine; it must be `http://127.0.0.1:11434/v1`. |
| `error: ... AUDITOR_AI_LOCAL_LLM_MODEL` (exit 3) | Step 5: the model tag is missing; copy it from `ollama list`. |
| `error: port 8765 is in use on 127.0.0.1; is another serve running? Pass --port with a free port` (exit 3) | Close the other review, or add `--port 8766`. |
| `agent: ... 19 unproposed ... tool failures 1` and `FAIL  mapping_coverage` | Ollama is not running, the model is not pulled (`ollama pull qwen2.5:7b-instruct`), or the batch timed out: raise `AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS` or lower `AUDITOR_AI_LLM_BATCH_SIZE`. |
| `row N: ...` (exit 2) | The export itself: open row N in Excel. |

Exit codes: 0 signed (or ready), 1 blocked or not signed, 2 the file could not be read,
3 a setting or an argument. Exit 3 is always configuration, never client data.
