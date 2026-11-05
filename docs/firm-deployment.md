# Running Auditor AI in the firm (Windows, one machine)

Nothing in this setup sends client data off the machine: the model runs locally and the
tool refuses any model address outside the firm's own network.

1. **Install uv** (manages Python for you): in PowerShell,
   `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`,
   then close and reopen PowerShell.
2. **Install Ollama** from <https://ollama.com/download> (the Windows installer). It runs in
   the background and listens on `127.0.0.1:11434` only.
3. **Pull the model** chosen in `docs/eval-results.md`: `ollama pull qwen2.5:7b-instruct`
   (about 4.7 GB, once). `ollama list` shows the exact tag to use below.
4. **Get the code**: `git clone <repo-url> auditor-ai`, `cd auditor-ai`, `uv run poe install`.
5. **Create `.env`** in that folder (copy `.env.example`) and set at least:
   ```
   AUDITOR_AI_LLM_BACKEND=local
   AUDITOR_AI_LOCAL_LLM_MODEL=qwen2.5:7b-instruct
   AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=900
   AUDITOR_AI_LLM_BATCH_SIZE=10
   ```
   Leave `AUDITOR_AI_CLOUD_LLM_ENABLED=false` and `AUDITOR_AI_LLM_API_KEY` empty. On a machine
   without a dedicated GPU a batch of 10 accounts takes a few minutes; that is expected.
6. **Where client files live**: `data/private/` inside the folder. It is ignored by git, and
   the tool writes the saved mappings, the signed statements and the sign-off records there,
   one folder per client id (`data/private/mappings/<client>/`, `data/private/releases/<client>/`).
   Back that folder up like any client file. Never copy it into the repository.
7. **Who runs it**: the accountant reviewing the client, under their own name:
   ```
   uv run auditor-ai serve data\private\<client>.xlsx --client <client-id> --reviewer "Full Name" ^
     --entity "<Client name>" --period-start 2025-01-01 --period-end 2025-12-31 --agent --export data\private\<client>-signed.xlsx
   ```
   It prints one address (`http://127.0.0.1:8765/#token=...`) and opens it in the browser;
   the review happens there and ends with the sign-off form. The address works on this
   machine only and only while the command runs; close the terminal to stop it.
   (`auditor-ai review` with the same options is the terminal version of the same thing.)
   `--client` is a short id (`acme_sal`), the same every period, so last period's approved
   mappings are proposed first and only new or changed accounts reach the model.
8. **First run of a new model**: `uv run auditor-ai-eval --client local --smoke` checks that the
   model answers in the required format before any client file is touched. "schema accepted:
   yes" means go; "no" means set `AUDITOR_AI_LOCAL_LLM_API=ollama` in `.env` and try again.
9. **What to send back for the project**: only the aggregate evaluation output of
   `uv run auditor-ai-eval --client local` (the summary block it prints and the JSON under
   `evals/results/`): counts, rates, tokens and timings. It contains no account names, amounts
   or client ids. Never send a file from `data/private/`.
10. **If something refuses to run**: the message names the setting to fix
    (`AUDITOR_AI_LLM_BACKEND`, `AUDITOR_AI_LOCAL_LLM_MODEL`, "is not local", "run `ollama pull`").
    Exit code 3 is always configuration, never data.
