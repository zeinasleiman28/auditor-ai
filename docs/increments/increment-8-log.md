# Increment 8 log: deterministic-first mapping

Branch `feat/increment-8-deterministic-first`, created from `feat/increment-7-pilot-ready`.
Run file: `Claude outputs/overnight-run-7-and-8.md`, steps 9 to 11. Unattended: nobody was
asked anything; the PR is the review point.

## Goal

Today every new account goes to the AI, which takes about 12 seconds per account on this
machine and is right about 9 times in 10. Many accounts do not need it: the chart of accounts
already says where they go, or the firm has approved the same account before for another
client. This increment asks the cheap, certain sources first and the AI last:

1. this client's saved mapping (exists since increment 3),
2. a **chart rule**: a table of 2- and 3-digit code prefixes with exactly one possible line,
3. the **firm-wide memory**: lines approved at earlier sign-offs, across clients,
4. the AI, now shown the approved mappings most similar to the account instead of 4 fixed
   examples (when the embedding model is installed).

Nothing is accepted automatically because of this: every suggestion for an account the client
has no saved mapping for is still checked once by the accountant. The bar: the evaluation is
run before and after with the same settings, the table says plainly what got better and what
got worse, and no gate, validator or existing test is weakened.

## Assumptions (each with its fail-closed default)

- ASSUMPTION-1. A dataset "declares itself synthetic" with a small file `dataset.yaml`
  (`synthetic: true`) in its folder. A folder without it, or with anything else in it, gets no
  error file and the run says so. Why a file and not a field in every truth file: the truth
  files are hashed into every eval report, and a new field would change that hash for a
  reason that has nothing to do with the data.
- ASSUMPTION-2. The error file lists the accounts the run got wrong or gave nothing for, with
  exactly the seven fields the run file names. No fixture name (not in the list); the code
  and the name find the account in `data/synthetic/`.
- ASSUMPTION-3. The baseline is run with `AUDITOR_AI_LLM_BATCH_SIZE=10` written in front of
  the command, as one command of the `uv run poe` family (`uv run poe eval --client local
  ...`; `poe` passes the options on and the last `--client` wins). The timeout is already
  900 s by default. Its report is written to the scratch folder, not `evals/results/`, so
  it can be read. If this is not what Zeina meant by the allowed commands: the numbers below
  are still reproducible with the block in `docs/increments/inc4-log.md`.
- ASSUMPTION-4. `ollama list` (14 Nov, 14:00) shows `qwen2.5:7b-instruct` and
  `qwen2.5:14b-instruct`, and **no `bge-m3`**. Installing a model is not allowed in this run.
  So the similar-examples step is built and tested against a faked embedding server, and in
  the live evaluation it takes its fallback (the 4 fixed examples), recorded as such. It is
  therefore **not measured** tonight. QUESTION FOR ZEINA in the morning report.
- ASSUMPTION-5. The prefix table is conservative on purpose. The fixtures follow the French
  plan in places (213 buildings, 641 salaries, 661 interest) and the Lebanese plan in others
  (120 results carried forward). From memory, without the official text, the two plans number
  classes 1, 2, 6 and 7 differently (fixed assets 20/21 against 21/22, staff costs 64 against
  63, finance costs 66 against 67, finance income 76 against 77). A row is in the table only
  where both plans, as far as I can tell, give the prefix the same single line. Everything
  else has no rule and is listed as an open question in
  `docs/prefix-table-for-the-firm.md`. Fail-closed: no rule means the next source is asked.
- ASSUMPTION-6. Every row of the table has status DRAFT until the firm confirms it. A
  suggestion from a DRAFT row carries the reason "Chart rule not confirmed by your firm yet"
  and, like every new account, waits for the accountant.
- ASSUMPTION-7. Firm memory does not store which client approved a line (the run file: no
  client name). So "two clients disagree" is read as "the same code and name has been approved
  to two different lines", whoever approved them. Stricter than asked, never looser.
- ASSUMPTION-8. Agreement is recorded between the sources that actually gave a line. In a real
  run the AI is not asked about an account a rule or the memory resolved (that is the saving),
  so there the recorded agreement is rule against memory. In the evaluation the AI is asked
  about every account anyway, so agreement with the AI is measured there.
- ASSUMPTION-9. The flag for automatic acceptance on agreement exists, is OFF, and is not
  turned on anywhere. With it OFF nothing changes for the accountant.

## Plan

| Step | What | Files | Expected lines |
|---|---|---|---|
| 9 | Error file for synthetic runs; baseline | `evals/errors.py` (new), `evals/runner.py`, `data/synthetic/dataset.yaml`, `evals/errors/` | 120 |
| 10a | Prefix rules from a data table | `taxonomies/charts/lebanese.yaml`, `mapping/rules.py`, `mapping/prefix.py` (new), `cli.py`, `web/wording.py`, `docs/prefix-table-for-the-firm.md` | 160 |
| 10b | Firm-wide memory | `mapping/firm_memory.py` (new), `review/signoff.py`, `cli.py`, `domain/mapping.py` (one new source), `web/wording.py` | 220 |
| 10c | Examples chosen by similarity | `mapping/embeddings.py` (new), `mapping/examples.py` (new), `mapping/agent.py`, `config.py`, `web/summary.py` | 260 |
| 10d, 10e | Agreement recorded; no leakage in the eval | `mapping/agreement.py` (new), `config.py`, `evals/runner.py` | 150 |
| 11 | Measure, documents, self-check, PR 2 | `docs/eval-results.md`, threat model, failure matrix, ADR 0011, roadmap | docs |

Order: 9 first, then the baseline, which must measure the code of step 9 and nothing newer.
Python loads a module when it is first imported, so **no source file is edited while the
baseline runs**; only new test files and documents are written meanwhile.

### The eval error file (step 9)

- Where: `evals/errors/<client>.json`, committed. One file per client name (`local`,
  `oracle`), overwritten by each run, no timestamp, so the diff of the file is the change
  in the errors.
- Header: client, model, prompt version, dataset hash, number of rows.
- Each row, exactly these fields: `account_code`, `account_name`, `true_line_id`,
  `proposed_line_id` (or `"none"`), `source` (`rule`, `memory` or `model`), `confidence`
  (empty when nothing was proposed), `triage_flags`.
- No amounts: the row type has no field that could hold one, and a test puts a sentinel
  amount in a fixture and looks for it in the file.
- Guard: written only when the dataset folder holds `dataset.yaml` with `synthetic: true`.
  Otherwise nothing is written and the run prints "No error file: this dataset is not marked
  synthetic."
- Not in the JSON report: the report (which may be kept for a private dataset) still holds
  no account name.

### The draft prefix table (step 10a)

Stored in `taxonomies/charts/lebanese.yaml` under `prefixes:` (data, not code). Longest
matching prefix wins. Source of every row: the Lebanese general chart of accounts (decree
4665 of 1981) and the French plan it is modelled on, **from memory, not checked against the
official text**; status DRAFT.

| Prefix | Account in the chart | Goes to | Source |
|---|---|---|---|
| 101 | Capital | Share capital | Class 1, account 10 "Capital" in both plans |
| 30 to 39 (ten rows) | Stocks: materials, work in progress, products, goods, write-downs | Inventories | Class 3 is stocks in both plans; one line exists for it |
| 401 | Suppliers | Trade and other payables | Account 40 "Fournisseurs" in both plans |
| 411 | Customers | Trade and other receivables | Account 41 "Clients" in both plans |
| 512 | Banks, current accounts | Cash and cash equivalents | Account 51 "Banques" in both plans; a credit balance is flagged by the existing "unusual side" check |
| 53 | Cash on hand | Cash and cash equivalents | Account 53 "Caisse" in both plans |
| 601 | Purchases (goods or raw materials) | Cost of sales | Account 60 "Achats" in both plans |
| 701, 707 | Sales of goods and products | Revenue | Account 70 "Ventes" in both plans |
| 695 | Tax on profit | Income tax expense | Account 69 in both plans |

No rule on purpose (ambiguous, or the two plans differ): 11, 12, 13 (reserves, results
carried forward, result of the year), 15 (provisions: current, non-current or staff), 16
(loans: deposits received sit there too), all of class 2, 409 and 419 (advances), 42 to 47
(either side), 444 and 445 (tax: asset or liability by side), 519, 61 to 68, 71 to 79.

A rule never overrides the class check: a rule line the class forbids still goes through
triage, which adds "Breaks a rule" and pins the account for an individual decision, with the
chart rule shown as the source.

### Firm-wide memory (step 10b)

- File: `<private folder>/firm-memory.yaml`, written at sign-off by the one function that
  saves a release, with the same atomic write as the saved mappings.
- Key: account code and account name, normalised (Unicode form NFKC, case folded, spaces
  collapsed). Value: each line approved for that key with its number of approvals. No
  amount, no client name, no period.
- One line under a key: proposed, source "Approved before at this firm". Two or more lines:
  no proposal, and the account carries the reason "Approved to different lines before at this
  firm" on whatever the next source suggests.

### Similar examples (step 10c)

- Pool: the firm memory (approved mappings). Never the synthetic fixtures in production.
- Vectors: `<private folder>/firm-memory-vectors.json` (key, model name, vector). Client
  data: private folder only, never logged, rebuilt when the embedding model name changes.
- The embedding request goes to the same local server as the AI, through the same host
  guard, and carries account codes and names only.
- Cosine similarity in plain Python; the k (default 4) nearest approved mappings per request.
- Not installed, not answering, or an empty pool: the 4 fixed examples, and the run summary
  says "Examples shown to the AI: the fixed ones (similar ones were not available)".
- `PROMPT_VERSION` 3 → 4.

### Step log
