# data/synthetic

Fabricated trial balances for tests and evaluation. Committed to the repo.

Rules: every file must be invented from scratch (no anonymised client data),
and must state at the top, or in a sibling note, how it was generated.

## Files

- `tb_small_usd.csv`: "Sample Trading SAL", 19 accounts in USD, written by
  hand for the Step 1 prototype (no client data). It has a title row, a
  blank row and a totals row on purpose. Ground-truth mappings are
  `SAMPLE_TRUTH` in `tests/conftest.py`; the expected figures are in
  `tests/integration/test_ingest_sample.py`.
