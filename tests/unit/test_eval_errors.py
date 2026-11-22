"""The per-account error file of an evaluation run (increment 8, step 9).

The list of accounts a run got wrong used to exist only in ``evals/results/``, which is not
committed and may hold a private dataset's report. For a dataset that declares itself
synthetic the runner now also writes a small file meant to be committed: one row per account
the run got wrong or gave nothing for, with seven fields and no amount. Fabricated data only."""

import io
import json
from pathlib import Path

import pytest

from auditor_ai.config import Settings, get_settings
from auditor_ai.evals import errors as errors_module
from auditor_ai.evals import runner
from auditor_ai.evals.errors import FIELDS, MARKER, ErrorRow, is_synthetic, write_errors
from auditor_ai.evals.runner import main, run_evals, same_client
from auditor_ai.mapping import LLMReply, LLMRequest, LLMUsage

ROOT = Path(__file__).parents[2]
SENTINEL = "987654.32"
"""An amount that appears nowhere else: if it reaches the file, an amount can."""

TRUTH = f"""\
name: "tiny"
description: "Two accounts with a sentinel amount."
provenance: "Fabricated for this test: no client data."
file: "tiny.csv"
entity: "Tiny Test SAL"
period_start: "2025-01-01"
period_end: "2025-12-31"
ingest:
  currency: "USD"
mappings:
  "512": "sofp.cash_and_cash_equivalents"
  "101": "sofp.issued_capital"
outcome: "ready"
figures:
  assets: "{SENTINEL}"
  liabilities: "0.00"
  profit: "0.00"
  equity_including_profit: "{SENTINEL}"
"""
CSV = (
    f"code,name,debit,credit\n512,Bank current account,{SENTINEL},\n101,Share capital,,{SENTINEL}\n"
)


class AlwaysInventories:
    """A model that sends every account to Inventories: wrong for both accounts here."""

    def complete(self, request: LLMRequest) -> LLMReply:
        accounts = json.loads(request.user)["accounts"]
        mappings = [
            {
                "code": a["code"],
                "abstain": a["code"] == "101",  # one wrong line, one account left with nothing
                "line_id": None if a["code"] == "101" else "sofp.inventories",
                "confidence": 0.9,
                "rationale": "stock",
            }
            for a in accounts
        ]
        return LLMReply(json.dumps({"mappings": mappings}), "fake", LLMUsage(1, 1, 0, 0))


def dataset(folder: Path, *, marked: bool) -> Path:
    folder.mkdir()
    (folder / "tiny.truth.yaml").write_text(TRUTH, encoding="utf-8", newline="\n")
    (folder / "tiny.csv").write_text(CSV, encoding="utf-8", newline="\n")
    if marked:
        (folder / MARKER).write_text("synthetic: true\n", encoding="utf-8", newline="\n")
    return folder


def rows_of(folder: Path) -> list[ErrorRow]:
    found: list[ErrorRow] = []
    run_evals(
        same_client(AlwaysInventories()),
        "fake",
        "fake",
        Settings(_env_file=None),
        folder,
        errors=found,
    )
    return found


def test_the_rows_are_the_accounts_the_run_got_wrong_or_gave_nothing_for(tmp_path: Path) -> None:
    found = rows_of(dataset(tmp_path / "data", marked=True))
    assert found == [
        ErrorRow(
            account_code="512",
            account_name="Bank current account",
            true_line_id="sofp.cash_and_cash_equivalents",
            proposed_line_id="sofp.inventories",
            source="model",
            confidence=0.9,
            triage_flags=found[0].triage_flags,
        ),
        ErrorRow(
            account_code="101",
            account_name="Share capital",
            true_line_id="sofp.issued_capital",
            proposed_line_id="none",
            source="model",
            confidence=None,
            triage_flags=(),
        ),
    ]
    assert any(
        flag.startswith("RULE: class 5 account cannot map") for flag in found[0].triage_flags
    )


def test_a_correct_run_has_no_rows() -> None:
    found: list[ErrorRow] = []
    run_evals(runner.oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None), errors=found)
    assert found == []


def test_a_synthetic_run_writes_exactly_the_allowed_fields(tmp_path: Path) -> None:
    found = rows_of(dataset(tmp_path / "data", marked=True))
    target = tmp_path / "errors" / "fake.json"
    write_errors(
        target, client="fake", model="fake", prompt_version="3", dataset_sha256="0" * 64, rows=found
    )
    written = json.loads(target.read_text(encoding="utf-8"))
    assert set(written) == {"client", "model", "prompt_version", "dataset_sha256", "errors"}
    assert len(written["errors"]) == 2
    for row in written["errors"]:
        assert tuple(row) == FIELDS
    assert FIELDS == (
        "account_code",
        "account_name",
        "true_line_id",
        "proposed_line_id",
        "source",
        "confidence",
        "triage_flags",
    )
    assert target.read_bytes().endswith(b"\n")
    assert b"\r" not in target.read_bytes()


def test_no_amount_reaches_the_file(tmp_path: Path) -> None:
    """The row has no field that could hold one; the sentinel proves it on a real run."""
    found = rows_of(dataset(tmp_path / "data", marked=True))
    target = tmp_path / "fake.json"
    write_errors(
        target, client="fake", model="fake", prompt_version="3", dataset_sha256="0" * 64, rows=found
    )
    text = target.read_text(encoding="utf-8")
    assert "Bank current account" in text  # the run did reach the file
    assert "987654" not in text
    assert not {"debit", "credit", "amount", "balance"} & set(FIELDS)


def test_the_same_run_writes_the_same_bytes(tmp_path: Path) -> None:
    """No time and no commit in the file: its diff is the change in the errors."""
    found = rows_of(dataset(tmp_path / "data", marked=True))
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    for target in (a, b):
        write_errors(
            target, client="x", model="y", prompt_version="3", dataset_sha256="1" * 64, rows=found
        )
    assert a.read_bytes() == b.read_bytes()


@pytest.mark.parametrize(
    "marker",
    [None, "synthetic: false\n", "synthetic: yes please\n", "- synthetic\n", "synthetic: [", ""],
)
def test_only_a_dataset_that_says_it_is_synthetic_counts(
    tmp_path: Path, marker: str | None
) -> None:
    folder = dataset(tmp_path / "data", marked=False)
    if marker is not None:
        (folder / MARKER).write_text(marker, encoding="utf-8")
    assert is_synthetic(folder) is False


def test_the_committed_fixtures_say_they_are_synthetic() -> None:
    assert is_synthetic(ROOT / "data" / "synthetic") is True


@pytest.fixture
def command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The command over the tiny dataset, with the error files going to a scratch folder."""
    monkeypatch.setenv("AUDITOR_AI_TAXONOMY_DIR", str(ROOT / "taxonomies"))
    monkeypatch.setattr(runner, "ERRORS_DIR", tmp_path / "errors")
    get_settings.cache_clear()
    return tmp_path


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = main(list(argv), out=out, err=io.StringIO())
    return code, out.getvalue()


def test_the_command_writes_the_file_for_a_synthetic_dataset(
    command: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_SYNTHETIC_DIR", str(dataset(command / "data", marked=True)))
    get_settings.cache_clear()
    _, out = run("--client", "oracle", "--out", str(command / "report.json"))
    target = command / "errors" / "oracle.json"
    assert json.loads(target.read_text(encoding="utf-8"))["errors"] == []
    assert f"Error file written to {target} (0 accounts)" in out
    # The report that may be kept for any dataset still holds no account name.
    assert "Bank current account" not in (command / "report.json").read_text(encoding="utf-8")


def test_a_dataset_not_marked_synthetic_writes_nothing_and_says_so(
    command: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_SYNTHETIC_DIR", str(dataset(command / "data", marked=False)))
    get_settings.cache_clear()
    code, out = run("--client", "oracle", "--out", str(command / "report.json"))
    assert code == 0
    assert not (command / "errors").exists()
    assert "No error file: this dataset is not marked synthetic." in out


def test_the_prior_year_row_writes_no_error_file(command: Path) -> None:
    """It scores saved mappings on one fixture pair, not a model: nothing to target."""
    code, out = run("--client", "prior-year", "--out", str(command / "report.json"))
    assert code == 0
    assert not (command / "errors").exists()
    assert "rror file" not in out


def test_the_error_module_imports_nothing_that_reads_amounts() -> None:
    source = Path(errors_module.__file__).read_text(encoding="utf-8")
    assert "debit" not in source
    assert "credit" not in source
