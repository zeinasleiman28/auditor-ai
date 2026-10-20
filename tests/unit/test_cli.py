"""Unit tests for the command line, run in-process on the synthetic fixtures."""

import io
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from auditor_ai.cli import EXIT_BLOCKED, EXIT_INGEST, EXIT_READY, EXIT_USAGE, build_parser, main
from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping import LLMError, LLMErrorKind, LLMReply, LLMRequest, LLMUsage, MappingStore
from auditor_ai.mapping import anthropic_client as adapter_module
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
SMALL = FIXTURES / "tb_small_usd.csv"
COMMON = [
    "--entity",
    "Sample Trading SAL",
    "--period-start",
    "2025-01-01",
    "--period-end",
    "2025-12-31",
]


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def private_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point the mapping store at a temporary private folder."""
    monkeypatch.setenv("AUDITOR_AI_PRIVATE_DATA_DIR", str(tmp_path / "private"))
    get_settings.cache_clear()
    yield tmp_path / "private"
    get_settings.cache_clear()


@pytest.fixture
def truth_file(tmp_path: Path) -> Path:
    """The sample TB's ground truth as a hand-written mappings file."""
    truth = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}")
    path = tmp_path / "mappings.yaml"
    path.write_text(
        "".join(f'"{code}": "{line}"\n' for code, line in truth.mappings.items()), encoding="utf-8"
    )
    return path


# --- ingest -----------------------------------------------------------------------------


def test_ingest_reports_rows_totals_and_notes() -> None:
    code, out, err = run(
        "ingest",
        str(FIXTURES / "tb_fr_lbp.csv"),
        *COMMON,
        "--currency",
        "LBP",
        "--number-format",
        "1 234,50",
    )
    assert code == EXIT_READY, err
    assert "account rows for Sample Trading SAL" in out
    assert "LBP: debits" in out
    assert "note(s) for the reviewer" in out


def test_ingest_without_notes_says_so(tmp_path: Path) -> None:
    # A clean workbook: header on row 1, no totals row, nothing converted.
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.append(["Account Code", "Account Name", "Debit", "Credit"])
    sheet.append(["512", "Bank", "100.00", ""])
    sheet.append(["101", "Capital", "", "100.00"])
    path = tmp_path / "clean.xlsx"
    book.save(path)
    code, out, _ = run("ingest", str(path), *COMMON, "--currency", "USD")
    assert code == EXIT_READY, out
    assert "No notes" in out


def test_ingest_errors_go_to_stderr_with_exit_2() -> None:
    code, out, err = run(
        "ingest", str(FIXTURES / "tb_unbalanced.csv"), *COMMON, "--currency", "USD"
    )
    assert code == EXIT_INGEST
    assert "problem(s) in the trial balance file" in err
    assert out == ""


def test_missing_file_is_exit_2(tmp_path: Path) -> None:
    code, _, err = run("ingest", str(tmp_path / "nope.csv"), *COMMON, "--currency", "USD")
    assert code == EXIT_INGEST
    assert "file not found" in err


def test_parser_options_map_to_ingest_options() -> None:
    args = build_parser().parse_args(
        [
            "ingest",
            "x.csv",
            *COMMON,
            "--currency",
            "USD",
            "--encoding",
            "cp1256",
            "--sheet",
            "TB",
            "--no-parent-detection",
        ]
    )
    assert args.encoding == "cp1256"
    assert args.sheet == "TB"
    assert args.no_parent_detection is True
    with pytest.raises(SystemExit):
        build_parser().parse_args(["ingest", "x.csv", *COMMON, "--number-format", "bogus"])


# --- run ----------------------------------------------------------------------------------


def test_run_without_mappings_is_blocked_on_coverage(private_dir: Path) -> None:
    code, out, _ = run("run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal")
    assert code == EXIT_BLOCKED
    assert "No saved mappings for client 'sample_sal'" in out
    assert "unmapped:" in out
    assert "FAIL  mapping_coverage" in out
    assert "Blocked" in out


def test_run_with_hand_mappings_releases_exports_and_saves(
    private_dir: Path, truth_file: Path, tmp_path: Path
) -> None:
    export = tmp_path / "out.xlsx"
    code, out, err = run(
        "run",
        str(SMALL),
        *COMMON,
        "--currency",
        "USD",
        "--client",
        "sample_sal",
        "--mappings",
        str(truth_file),
        "--approved-by",
        "Zeina",
        "--export",
        str(export),
        "--save",
    )
    assert code == EXIT_READY, err
    assert "Ready for sign-off (USD)" in out
    assert "approved      human" in out
    assert "PASS  ties_to_tb" in out
    assert f"Exported {export}" in out
    assert load_workbook(export)["Cover"]["B1"].value == "Sample Trading SAL"
    store = MappingStore.from_settings()
    saved = store.load_latest("sample_sal")
    assert saved is not None
    assert len(saved.entries) == 19
    assert saved.entries[0].approved_by == "Zeina"

    # Next run: the saved mappings carry the whole TB without a mappings file.
    code, out, err = run("run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal")
    assert "Saved mappings from 2025-12-31" in out
    assert "19 reused, 0 changed, 0 new, 0 dropped" in out
    assert "prior_year" in out
    # Under the firm policy, material accounts still need review, so release is blocked.
    assert code == EXIT_BLOCKED
    assert "FAIL  mappings_final" in out


def test_hand_mappings_need_an_approver(private_dir: Path, truth_file: Path) -> None:
    code, _, err = run(
        "run",
        str(SMALL),
        *COMMON,
        "--currency",
        "USD",
        "--client",
        "sample_sal",
        "--mappings",
        str(truth_file),
    )
    assert code == EXIT_USAGE
    assert "--mappings needs --approved-by" in err


def test_save_needs_an_approver(private_dir: Path) -> None:
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--save"
    )
    assert code == EXIT_USAGE, out
    assert "--save needs --approved-by" in err
    assert "Mappings (" not in out  # refused before any work was done


def test_unknown_code_in_hand_mappings_is_a_usage_error(private_dir: Path, tmp_path: Path) -> None:
    path = tmp_path / "m.yaml"
    path.write_text('"999": "pl.revenue"\n', encoding="utf-8")
    code, _, err = run(
        "run",
        str(SMALL),
        *COMMON,
        "--currency",
        "USD",
        "--client",
        "sample_sal",
        "--mappings",
        str(path),
        "--approved-by",
        "Z",
    )
    assert code == EXIT_USAGE
    assert "1 code(s) not in the trial balance: 999" in err


@pytest.mark.parametrize(
    "text", ["701: pl.revenue\n", '"701": pl.revenue\n"701": pl.revenue\n', "- 1\n", "{"]
)
def test_malformed_hand_mappings_are_usage_errors(
    private_dir: Path, tmp_path: Path, text: str
) -> None:
    path = tmp_path / "m.yaml"
    path.write_text(text, encoding="utf-8")
    code, _, err = run(
        "run",
        str(SMALL),
        *COMMON,
        "--currency",
        "USD",
        "--client",
        "sample_sal",
        "--mappings",
        str(path),
        "--approved-by",
        "Z",
    )
    assert code == EXIT_USAGE
    assert "cannot read mappings file" in err


def test_bad_client_id_is_a_usage_error(private_dir: Path) -> None:
    code, _, err = run("run", str(SMALL), *COMMON, "--currency", "USD", "--client", "../x")
    assert code == EXIT_USAGE
    assert "invalid client id" in err


def test_agent_off_by_default_is_a_clear_usage_error(private_dir: Path) -> None:
    code, _, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_USAGE
    assert "the agent cannot run: disabled: the cloud model is switched off" in err


def test_agent_runs_when_enabled(private_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeAdapter:
        def complete(self, request: LLMRequest) -> LLMReply:
            accounts = json.loads(request.user)["accounts"]
            mappings = [
                {
                    "code": a["code"],
                    "line_id": "pl.revenue",
                    "confidence": 0.5,
                    "rationale": "guess",
                }
                for a in accounts
            ]
            return LLMReply(json.dumps({"mappings": mappings}), "fake", LLMUsage(7, 3, 0, 0))

    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: FakeAdapter()),
    )
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED, err
    assert "Agent: 19 proposal(s) in 1 request(s), 7 input and 3 output tokens." in out
    assert "needs_review  agent" in out
    assert "first sight" in out


def test_settings_default_private_dir_is_used_when_unset() -> None:
    assert MappingStore.from_settings(Settings(_env_file=None)).root == Path(
        "data/private/mappings"
    )


def test_run_ready_without_export_or_save(private_dir: Path, truth_file: Path) -> None:
    code, out, err = run(
        "run",
        str(SMALL),
        *COMMON,
        "--currency",
        "USD",
        "--client",
        "sample_sal",
        "--mappings",
        str(truth_file),
        "--approved-by",
        "Zeina",
    )
    assert code == EXIT_READY, err
    assert "Exported" not in out
    assert "Saved final mappings" not in out
    assert MappingStore.from_settings().load_latest("sample_sal") is None


def test_agent_failures_are_reported_per_batch(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingAdapter:
        def complete(self, request: LLMRequest) -> LLMReply:
            raise LLMError(LLMErrorKind.TIMEOUT)

    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: FailingAdapter()),
    )
    code, out, _ = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED
    assert "Agent: 0 proposal(s) in 1 request(s)" in out
    assert "failed batch: timeout (19 account(s) left unmapped)" in out
    assert "FAIL  mapping_coverage" in out
