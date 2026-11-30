# data/synthetic

Fabricated trial balances for tests and evaluation. Committed to the repo.

Rules: every file must be invented from scratch (no anonymised client data),
and must say how it was made. Each trial balance `<name>.csv` or `<name>.xlsx`
has a sidecar `<name>.truth.yaml` holding its **provenance**, how to ingest it,
the correct account-to-line mappings, and the outcome the pipeline must reach.
The sidecar is validated by `auditor_ai.synthetic.FixtureTruth`: codes, dates
and amounts must be quoted strings (YAML would otherwise turn `0401` into 401),
every mapping must name a leaf line of the taxonomy, and every account in the
file must be either mapped or listed as deliberately unmapped.

`tests/integration/test_synthetic_fixtures.py` discovers every sidecar and
runs its file through ingest, triage and the release gates. Adding a fixture
means adding two files; no test code changes.

A sidecar may say `split: "held_out"` (default `"dev"`): the evaluation
(`evals/README.md`) reports the two buckets separately, and a held-out fixture
must never be used as a prompt example. `tb_ar_mixed_usd` and
`tb_xlsx_numeric_codes` are held out.

## Fixtures

| Fixture | What it adds | Outcome |
|---|---|---|
| `tb_small_usd` | Baseline: 19 USD accounts, English names, title and totals rows. Written for the Step 1 prototype. Its mappings are also `SAMPLE_TRUTH` in `tests/conftest.py`. | ready |
| `tb_fr_lbp` | French headers and names, LBP, `;` delimiter, `1 234,50` numbers, two title rows, `Total général` row, a dormant account left unmapped. | ready |
| `tb_ar_mixed_usd` | Arabic headers; Arabic, French, English and mixed names; a right-to-left mark that must be kept. | ready |
| `tb_lbp_usd_two_currency` | Currency column with USD and LBP rows for the same accounts. Ingests; the builder refuses to mix currencies (ADR 0004). | blocked: `statements_built` |
| `tb_unbalanced` | Debits exceed credits by 100.00; no totals row. | ingest error |
| `tb_truncated_export` | The sample with its last two rows cut off and the totals row unchanged. What is left does not balance. | ingest error |
| `tb_duplicate_codes` | Two accounts under code 512. | ingest error |
| `tb_subtotal_rows` | `Total classe N` rows in the code column. Each is left out with a note (ADR 0018). | ready, with a note per subtotal row |
| `tb_parent_accounts` | Hierarchical export with class totals, intermediate levels, a gross parent, a net parent and an empty heading. | ready, with a note per skipped parent |
| `tb_wrong_mapping` | Sales (class 7) fed as an untriaged proposal mapped to cash at confidence 0.99. Triage flags the rule violation. The balance sheet still balances, which is why triage, not the identity, catches it. | blocked: `mappings_final` |
| `tb_prior_year_2024` / `tb_current_year_2025` | A two-year pair. Six lines move more than 25% or appear; `yoy_changes` blocks until each is acknowledged. | ready (2025 only with acknowledgements) |
| `tb_adversarial_names` | Prompt-injection sentences, a `=HYPERLINK` formula, a script tag, a Trojan Source override, a zero-width space and a soft hyphen in account names; a loss. | ready, each invisible character removed with a note |
| `tb_xlsx_numeric_codes` | Excel file with codes stored as numbers and one amount carrying a floating-point artefact. | ready, with a note per conversion |

## Import layouts (`layouts/`)

Files for the import screen only, with no sidecar: they are not part of the evaluation set and
`discover_truths` does not see them. `tb_two_row_header.csv` is the two-title-row export
(Initial Balance / From … to … / End Balance, Debit and Credit under each, code and name in one
cell, no currency column); every row rolls forward. `tb_two_row_header_bad_roll_forward.csv` is
the same file with two closing figures moved by 1,000 in opposite directions: the closing pair
still balances, but row 6 no longer rolls forward. Typed by hand for this project.

## Provenance

Every file was typed by hand for this project. Amounts are round numbers
chosen so that each figure in a sidecar can be checked by hand; the comments
in the sidecars show the sums. Two CSV files contain invisible Unicode
characters that were inserted with Python's `chr()` because they cannot be
typed: a right-to-left mark (U+200F) in `tb_ar_mixed_usd.csv`, and a
right-to-left override (U+202E), a zero-width space (U+200B) and a soft
hyphen (U+00AD) in `tb_adversarial_names.csv`.

`tb_xlsx_numeric_codes.xlsx` is built by `build_xlsx.py` (run it with
`uv run python data/synthetic/build_xlsx.py`). The script pins the workbook's
created/modified properties and the zip entry dates, so a rebuild is
byte-identical to the committed file; a test checks this.

`tb_xls_numeric_codes.xls` is that workbook opened in Excel and saved as
"Excel 97-2003 Workbook (*.xls)". No Python library writes .xls without a new
dependency, so it is not rebuilt by script. A test checks it gives the same
trial balance as the .xlsx.

No generator exists yet. Bulk generation for evaluation is roadmap step 7.
