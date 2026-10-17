# Open questions

Questions that need an answer from the firm, a primary source or a design
decision before the step that depends on them is built. The domain questions
(IAS 21, IAS 29, IFRS 18, taxonomy review, firm thresholds) are listed under
"Open domain questions" in [roadmap.md](roadmap.md); this file holds the rest.

## Leading zeros in account codes stored as numbers (known limitation)

- **Issue.** When an export stores account codes as numbers, Excel has already
  turned `0401` into `401` before the file is read; ingest cannot recover the
  zero. A code stored as a float (`4011.0`) gets a reviewer note ("account code
  read from a number"); a code stored as a whole number (`4011`) does not,
  because openpyxl returns it as an `int` and nothing distinguishes it from a
  code that never had a zero.
- **Why it matters.** A chart that pads codes with leading zeros would silently
  merge or mis-key accounts, and saved per-client mappings (roadmap step 5)
  key on the code.
- **Options.** (a) Note every numeric code, not only floats ("code stored as a
  number; leading zeros, if any, were lost before export"). (b) Ask the firm
  whether any client chart uses leading zeros and whether its exports type the
  code column as text. (c) Both.
- **Decision.** Deferred on 17 October 2026: no code change until the firm's
  export layout is known. The fixture `tb_xlsx_numeric_codes` exercises the
  float path; the integer path is covered by
  `tests/unit/test_ingest_loader.py::test_excel_numeric_codes_and_float_amounts`.
