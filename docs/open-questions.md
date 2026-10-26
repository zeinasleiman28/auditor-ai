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

## The live API must accept the mapping schema (increment 3 check)

- **Issue.** The mapping schema lets `line_id` be null, to express an
  abstention. The test stubs accept any shape, so no test shows that the
  Anthropic API accepts the schema; the SDK posts it verbatim on the
  `messages.create` path the adapter uses.
- **Why it matters.** If the API rejects it, every batch fails at the first live
  call, and the eval would measure nothing.
- **Done so far (prompt version 3).** The schema uses only the keywords the
  structured-outputs API documents as supported: the nullable line is
  `anyOf: [{type: string, enum: <leaves>}, {type: null}]`, and the rationale
  length and confidence range, which that subset cannot express, moved to the
  reader (`AgentMapping`). A test walks the schema exactly as the adapter and
  the local client post it and fails on any other keyword, on a list-valued
  `type`, on an object without `additionalProperties: false`, or on a
  `required` list that does not name every property.
- **Decision.** The first live run in increment 3 still sends a synthetic batch
  and checks the answer before any eval runs. If the API rejects the schema,
  the schema changes first, and no eval runs until it passes.

## Abstentions must count as review load (increment 3)

- **Issue.** The eval counts an abstained account as unproposed. The review rate
  counts only decisions, so abstentions are missing from review load and it is
  understated.
- **Why it matters.** Blanket abstention would look like a cheap win, and the
  poster would overstate how little the accountant must review.
- **Decision.** Increment 3 reports abstentions separately and counts them in
  review load for every method, including the baselines.

## Suite runtime against the 5 second target

- **Issue.** The local suite takes 25 to 50 seconds. CLAUDE.md sets a target of
  about 5 seconds, measured without coverage.
- **Decision.** Deferred until after the poster. The fix is to lower the `dev`
  Hypothesis counts or speed up the slow tests, not to skip them.
