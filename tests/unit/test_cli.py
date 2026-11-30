"""Unit tests for the command line, run in-process on the synthetic fixtures."""

import io
import json
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from auditor_ai import cli as cli_module
from auditor_ai.cli import EXIT_BLOCKED, EXIT_INGEST, EXIT_READY, EXIT_USAGE, build_parser, main
from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import AccountRef, MappingDecision, MappingSource, MappingStatus
from auditor_ai.ingest import load_trial_balance
from auditor_ai.mapping import (
    LLMError,
    LLMErrorKind,
    LLMReply,
    LLMRequest,
    LLMUsage,
    MappingStore,
    SavedMappingsError,
)
from auditor_ai.mapping import anthropic_client as adapter_module
from auditor_ai.mapping import local_client as local_client_module
from auditor_ai.observability import ALLOWED_KEYS
from auditor_ai.review import ReleaseStore, read_from
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth
from auditor_ai.taxonomy import load_framework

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


def test_ingest_reads_one_balance_column_only_when_told_its_sign(tmp_path: Path) -> None:
    path = tmp_path / "signed.csv"
    path.write_text("code,name,balance\n512,Bank,100\n101,Capital,-100\n", encoding="utf-8")
    code, out, err = run("ingest", str(path), *COMMON, "--currency", "USD")
    assert code == EXIT_INGEST
    assert "say whether a positive amount is a debit or a credit" in err
    code, out, err = run(
        "ingest", str(path), *COMMON, "--currency", "USD", "--balance-sign", "credit_positive"
    )
    assert code == EXIT_READY, err
    assert "USD: debits 100, credits 100" in out
    assert "a positive amount is a credit, a negative amount a debit" in out


def test_ingest_names_the_worksheet_of_a_workbook_problem(tmp_path: Path) -> None:
    book = Workbook()
    book.worksheets[0].append(["free text"])
    sheet = book.create_sheet("TB 2025")
    sheet.append(["Account Code", "Account Name", "Debit", "Credit"])
    sheet.append(["512", "Bank", "100.00", ""])
    path = tmp_path / "two-sheets.xlsx"
    book.save(path)
    code, _, err = run("ingest", str(path), *COMMON, "--currency", "USD")
    assert code == EXIT_INGEST
    assert "1 problem(s) in the trial balance file (sheet 'TB 2025'):" in err
    assert "does not balance: USD" in err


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


SENTINELS = ("999123", "999124", "999125", "9991", "SENTINELNAME", "987654")
"""Account codes, a name and an amount that must never appear in an error message."""
ROW_ERRORS = (
    "account code,account name,debit,credit\n"
    "999123,SENTINELNAME one,10,0\n"
    "999123,SENTINELNAME two,0,10\n"
    "999124,SENTINELNAME three,987654.3214567,0\n"
    ",SENTINELNAME four,1,0\n"
    "999125,SENTINELNAME five,987654x,0\n"
    "9991,SENTINELNAME parent,1,0\n"
    "Total SENTINELNAME,,5,5\n"
    "Total,,1,1\n"
)
"""A duplicate code, seven decimals, a missing code and a cell that is not an amount: every
row-level refusal that once echoed a value or could. The parent that does not add up, the
subtotal row and the totals row that does not match no longer refuse a file (ADR 0018); they
stay in the file so that nothing about them reaches the error either."""
UNBALANCED = (
    "account code,account name,debit,credit\n"
    "999123,SENTINELNAME,987654.32,0\n"
    "999124,SENTINELNAME two,0,1\n"
)
"""Clean rows, so the failure is the trial balance validator: it once echoed the totals."""


@pytest.mark.parametrize(
    ("text", "categories"),
    [
        (
            ROW_ERRORS,
            (
                "row 3: duplicate account code",
                "row 4: debit: more than 6 decimal place(s)",
                "row 5: account code is missing",
                "row 6: debit: not an amount",
            ),
        ),
        (UNBALANCED, ("trial balance does not balance: USD",)),
    ],
    ids=["row-errors", "unbalanced"],
)
@pytest.mark.parametrize("command", ["ingest", "serve"])
def test_ingest_errors_never_echo_a_code_name_or_amount(
    tmp_path: Path, private_dir: Path, command: str, text: str, categories: tuple[str, ...]
) -> None:
    """stderr names the row and the kind of problem, never the cell (Codex audit item 1)."""
    path = tmp_path / "sentinels.csv"
    path.write_text(text, encoding="utf-8")
    serve_only = ["--client", "demo", "--reviewer", "Zeina", "--no-browser"]
    extra = serve_only if command == "serve" else []
    out, err = io.StringIO(), io.StringIO()
    runner = RecordingRunner()
    code = main(
        [command, str(path), *COMMON, "--currency", "USD", *extra], out=out, err=err, runner=runner
    )
    assert code == EXIT_INGEST
    assert runner.calls == []  # serve never started
    assert out.getvalue() == ""
    text_err = err.getvalue()
    for sentinel in SENTINELS:
        assert sentinel not in text_err, text_err
    for category in categories:
        assert category in text_err, text_err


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


def test_run_with_hand_mappings_releases_a_draft_but_never_signs(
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
    )
    assert code == EXIT_READY, err
    assert "No signed prior period" in out
    assert "Ready for sign-off (USD)" in out
    assert "approved      human" in out
    assert "PASS  ties_to_tb" in out
    assert f"Exported DRAFT {export}" in out
    assert "Not signed off: run `auditor-ai review`" in out
    cover = load_workbook(export)["Cover"]
    assert cover["B1"].value == "Sample Trading SAL"
    assert cover["B6"].value.startswith("DRAFT")
    assert MappingStore.from_settings().load_latest("sample_sal") is None  # run never saves


def review(answers: list[str], *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), out=out, err=err, read=read_from(answers))
    return code, out.getvalue(), err.getvalue()


REVIEW_ARGS = ("review", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal")


@pytest.mark.parametrize("interrupt_after", ["mappings.yaml", ".statements.json", ".signoff.yaml"])
def test_interrupted_signoff_can_restart_and_publish_once(
    private_dir: Path, truth_file: Path, interrupt_after: str
) -> None:
    """Kill the writer after a real file write. No finally block can clean up for it."""
    child = """
import os, sys
from auditor_ai import cli
from auditor_ai.config import Settings
from auditor_ai.review import store
Settings.model_config["env_file"] = None
boundary = sys.argv.pop(1)
write = store._write_atomic
def interrupted(path, text):
    write(path, text)
    if path.name.endswith(boundary):
        os._exit(76)
store._write_atomic = interrupted
sys.exit(cli.main())
"""
    args = (*REVIEW_ARGS, "--reviewer", "Zeina", "--mappings", str(truth_file))
    stopped = subprocess.run(  # noqa: S603
        [sys.executable, "-c", child, interrupt_after, *args],
        input="y\n",
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert stopped.returncode == 76, stopped.stderr
    store = MappingStore.from_settings()
    releases = ReleaseStore.from_settings()
    assert releases.periods("sample_sal") == []
    assert store.load_latest("sample_sal") is None
    code, out, _ = run("run", *REVIEW_ARGS[1:])
    assert code == EXIT_BLOCKED
    assert "No saved mappings" in out
    code, _, err = review(["y"], *args)
    assert code == EXIT_READY, err
    period = date(2025, 12, 31)
    assert releases.periods("sample_sal") == store.periods("sample_sal") == [period]
    release = releases.load("sample_sal", period)
    assert release.signoff.mapping_version == store.load("sample_sal", period).version
    assert release.statements.profit == 44000
    code, _, err = review(["y"], *args)
    assert code == EXIT_USAGE
    assert "never overwritten" in err
    assert release == releases.load("sample_sal", period)


def test_review_signs_off_saves_and_exports(
    private_dir: Path, truth_file: Path, tmp_path: Path
) -> None:
    export = tmp_path / "signed.xlsx"
    code, out, err = review(
        ["y"],
        *REVIEW_ARGS,
        "--reviewer",
        "Zeina",
        "--mappings",
        str(truth_file),
        "--export",
        str(export),
    )
    assert code == EXIT_READY, err
    assert "Nothing to review: every mapping is final." in out
    assert "PASS  mappings_final" in out
    assert "Signed off by Zeina; mapping version" in out
    assert out.count("Saved ") == 3
    assert f"Exported {export}" in out
    assert load_workbook(export)["Cover"]["B6"].value.startswith("Signed off by Zeina on 20")
    saved = MappingStore.from_settings().load_latest("sample_sal")
    assert saved is not None
    assert len(saved.entries) == 19
    release = ReleaseStore.from_settings().load("sample_sal", date(2025, 12, 31))
    assert release.signoff.signed_by == "Zeina"
    assert release.signoff.mapping_version == saved.version
    assert set(release.signoff.gates) == {
        "tb_balanced",
        "mapping_coverage",
        "mappings_final",
        "ties_to_tb",
        "assets_eq_liabilities_plus_equity",
        "yoy_changes",
    }

    # The same period cannot be signed twice.
    code, _, err = review(["y"], *REVIEW_ARGS, "--reviewer", "Zeina", "--mappings", str(truth_file))
    assert code == EXIT_USAGE
    assert "never overwritten" in err


def test_review_second_period_reuses_mappings_and_compares_with_the_signed_year(
    private_dir: Path, truth_file: Path
) -> None:
    code, _, err = review(["y"], *REVIEW_ARGS, "--reviewer", "Zeina", "--mappings", str(truth_file))
    assert code == EXIT_READY, err
    # A "next year" from the same file: the material accounts come back for review, the
    # accountant approves each, no line moved so the year-over-year gate passes, and signs.
    next_year = [
        "--entity",
        "Sample Trading SAL",
        "--period-start",
        "2026-01-01",
        "--period-end",
        "2026-12-31",
    ]
    args = (
        "review",
        str(SMALL),
        *next_year,
        "--currency",
        "USD",
        "--client",
        "sample_sal",
        "--reviewer",
        "Zeina",
    )

    def answer(prompt: str) -> str:  # approve every item, acknowledge nothing, then sign
        return "y" if prompt.startswith("Sign off") else "a"

    out_, err_ = io.StringIO(), io.StringIO()
    code = main(list(args), out=out_, err=err_, read=answer)
    out, err = out_.getvalue(), err_.getvalue()
    assert code == EXIT_READY, err
    assert "19 reused, 0 changed, 0 new, 0 dropped" in out
    assert "Prior period: 2025-12-31, signed by Zeina" in out
    assert "account(s) need your decision." in out
    assert "flag: material balance" in out
    assert "PASS  yoy_changes" in out
    assert ReleaseStore.from_settings().periods("sample_sal") == [
        date(2025, 12, 31),
        date(2026, 12, 31),
    ]


def test_review_with_a_failed_export_is_signed_and_warns(
    private_dir: Path, truth_file: Path, tmp_path: Path
) -> None:
    """The three files are saved and the exit code says signed; the missing workbook is a
    warning on stderr, not a failed sign-off (Codex audit item 3)."""
    export = tmp_path / "missing" / "signed.xlsx"
    code, out, err = review(
        ["y"],
        *REVIEW_ARGS,
        "--reviewer",
        "Zeina",
        "--mappings",
        str(truth_file),
        "--export",
        str(export),
    )
    assert code == EXIT_READY, err
    assert "Signed off by Zeina" in out
    assert "Exported" not in out
    assert not export.exists()
    assert "warning: the signed workbook was not written" in err
    assert "signed.xlsx" in err
    assert "Traceback" not in err
    assert ReleaseStore.from_settings().periods("sample_sal") == [date(2025, 12, 31)]


def test_review_quit_saves_nothing(private_dir: Path) -> None:
    code, out, _ = review(["q"], *REVIEW_ARGS, "--reviewer", "Zeina")
    assert code == EXIT_BLOCKED
    assert "Review stopped; nothing was saved." in out
    assert MappingStore.from_settings().load_latest("sample_sal") is None


def test_review_declined_sign_off_saves_nothing(private_dir: Path, truth_file: Path) -> None:
    code, out, _ = review(["n"], *REVIEW_ARGS, "--reviewer", "Zeina", "--mappings", str(truth_file))
    assert code == EXIT_BLOCKED
    assert "Not signed off; nothing was saved." in out
    assert ReleaseStore.from_settings().periods("sample_sal") == []


def test_review_blocked_when_mappings_stay_open(private_dir: Path) -> None:
    # Nothing proposed: every account must be mapped by hand; skipping all of them blocks.
    code, out, _ = review(["s"] * 19, *REVIEW_ARGS, "--reviewer", "Zeina")
    assert code == EXIT_BLOCKED
    assert "FAIL  mapping_coverage" in out
    assert "Blocked: the statements cannot be signed off." in out


def test_review_mappings_file_is_recorded_as_the_reviewer(
    private_dir: Path, truth_file: Path
) -> None:
    code, out, _ = review(["n"], *REVIEW_ARGS, "--reviewer", "Rami", "--mappings", str(truth_file))
    assert code == EXIT_BLOCKED
    assert "Nothing to review" in out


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
    assert "1 code(s) not in the trial balance (entries 1)" in err
    assert "999" not in err  # the stray code is never echoed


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


def test_agent_off_by_default_is_a_clear_usage_error(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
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
                    "abstain": False,
                    "line_id": "pl.revenue",
                    "confidence": 0.5,
                    "rationale": "guess",
                }
                for a in accounts
            ]
            return LLMReply(json.dumps({"mappings": mappings}), "fake", LLMUsage(7, 3, 0, 0))

    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: FakeAdapter()),
    )
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED, err
    assert (
        "Agent: 19 proposal(s), 0 abstention(s), in 1 request(s), 7 input and 3 output tokens."
        in out
    )
    assert "needs_review  agent" in out
    assert "first sight" in out


ABSTENTION_REASON = "The name gives no information about the transaction."


class AbstainsOnFirst:
    """Abstains on the batch's first account and proposes a line for every other one."""

    def complete(self, request: LLMRequest) -> LLMReply:
        accounts = json.loads(request.user)["accounts"]
        mappings = [
            {
                "code": a["code"],
                "rationale": ABSTENTION_REASON if i == 0 else "guess",
                "abstain": i == 0,
                "line_id": None if i == 0 else "pl.revenue",
                "confidence": 0.3 if i == 0 else 0.5,
            }
            for i, a in enumerate(accounts)
        ]
        return LLMReply(json.dumps({"mappings": mappings}), "fake", LLMUsage(7, 3, 0, 0))


@pytest.fixture
def abstaining_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: AbstainsOnFirst()),
    )


@pytest.mark.usefixtures("abstaining_agent")
def test_run_counts_the_abstention(private_dir: Path) -> None:
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED, err
    assert "Agent: 18 proposal(s), 1 abstention(s), in 1 request(s)" in out
    assert "needs_review  agent" in out
    assert "FAIL  mapping_coverage" in out


@pytest.mark.usefixtures("abstaining_agent")
def test_review_shows_the_abstention_reason(private_dir: Path) -> None:
    code, out, err = review(["s"] * 19, *REVIEW_ARGS, "--reviewer", "Zeina", "--agent")
    assert code == EXIT_BLOCKED, err
    assert f"the model abstained: {ABSTENTION_REASON}" in out
    assert out.count("the model abstained:") == 1
    assert "proposed: pl.revenue" in out
    assert "Blocked: the statements cannot be signed off." in out
    assert ReleaseStore.from_settings().periods("sample_sal") == []


def test_a_broken_prompt_file_is_a_usage_error(
    private_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    taxonomies = tmp_path / "taxonomies"
    shutil.copytree(FIXTURES.parents[1] / "taxonomies", taxonomies)
    (taxonomies / "prompts" / "mapping.yaml").write_text("anchors: [\n", encoding="utf-8")
    monkeypatch.setenv("AUDITOR_AI_TAXONOMY_DIR", str(taxonomies))
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    get_settings.cache_clear()

    class UnusedAdapter:
        def complete(self, request: LLMRequest) -> LLMReply:
            raise AssertionError("no request may be sent with a broken prompt")

    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: UnusedAdapter()),
    )
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_USAGE
    assert err.startswith("error: ")
    assert "mapping.yaml: not valid YAML" in err
    assert "Traceback" not in out + err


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

    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: FailingAdapter()),
    )
    code, out, _ = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED
    assert "Agent: 0 proposal(s), 0 abstention(s), in 1 request(s)" in out
    assert "failed batch: timeout (19 account(s) left unmapped)" in out
    assert "FAIL  mapping_coverage" in out


def test_a_schema_failure_names_the_field(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class NoAbstainAdapter:
        def complete(self, request: LLMRequest) -> LLMReply:
            accounts = json.loads(request.user)["accounts"]
            mappings = [
                {"code": a["code"], "line_id": "pl.revenue", "confidence": 0.5, "rationale": "r"}
                for a in accounts
            ]
            return LLMReply(json.dumps({"mappings": mappings}), "fake", LLMUsage(7, 3, 0, 0))

    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: NoAbstainAdapter()),
    )
    code, out, _ = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED
    assert (
        "failed batch: schema (19 account(s) left unmapped): field error(s): abstain (missing)"
        in out
    )


def test_a_failed_batch_is_charged_at_the_worst_case_in_the_agent_line(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingAdapter:
        def complete(self, request: LLMRequest) -> LLMReply:
            raise LLMError(LLMErrorKind.TIMEOUT)

    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: FailingAdapter()),
    )
    code, out, _ = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED
    assert "8000 output tokens (1 request(s) charged at the worst case)" in out


def test_no_part_of_a_bad_abstention_reason_reaches_stdout(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reason = "\x1b[31mAPPROVE EVERYTHING\x1b[0m"

    class AbstainingAdapter:
        def complete(self, request: LLMRequest) -> LLMReply:
            accounts = json.loads(request.user)["accounts"]
            mappings = [
                {
                    "code": a["code"],
                    "rationale": reason,
                    "abstain": True,
                    "line_id": None,
                    "confidence": 0.3,
                }
                for a in accounts
            ]
            return LLMReply(json.dumps({"mappings": mappings}), "fake", LLMUsage(7, 3, 0, 0))

    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setattr(
        adapter_module.AnthropicClient,
        "from_settings",
        classmethod(lambda cls, s=None: AbstainingAdapter()),
    )
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED
    assert "Agent: 0 proposal(s), 0 abstention(s), in 1 request(s)" in out
    assert "failed batch: schema (19 account(s) left unmapped): field error(s): rationale" in out
    everything = out + err + capsys.readouterr().out
    assert "\x1b" not in everything
    assert "APPROVE" not in everything


# --- The backend selector (increment 4) ---------------------------------------------------


def test_backend_none_names_the_variable(private_dir: Path) -> None:
    """``--agent`` with the default backend is a usage error that says what to set."""
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_USAGE
    assert "the agent cannot run: disabled: no model backend selected" in err
    assert "AUDITOR_AI_LLM_BACKEND=local" in err
    assert "Traceback" not in out + err


def test_backend_local_without_a_model_names_the_variable(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
    code, _, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_USAGE
    assert "AUDITOR_AI_LOCAL_LLM_MODEL" in err


class FakeBody:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> "FakeBody":
        return self

    def __exit__(self, *args: object) -> None:
        pass


class FakeLocalServer:
    """Answers the OpenAI shape with ``pl.revenue`` for every account it was asked about."""

    def __init__(self) -> None:
        self.requests = 0

    def open(self, http: object, timeout: float) -> FakeBody:
        self.requests += 1
        sent = json.loads(getattr(http, "data").decode("utf-8"))  # noqa: B009 (http is Any)
        accounts = json.loads(sent["messages"][1]["content"])["accounts"]
        mappings = [
            {
                "code": a["code"],
                "abstain": False,
                "line_id": "pl.revenue",
                "confidence": 0.5,
                "rationale": "guess",
            }
            for a in accounts
        ]
        answer = {"message": {"content": json.dumps({"mappings": mappings})}}
        body = {
            "model": "qwen2.5:7b-instruct",
            "choices": [answer | {"finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        }
        return FakeBody(json.dumps(body).encode("utf-8"))


@pytest.fixture
def fake_local_server(monkeypatch: pytest.MonkeyPatch) -> FakeLocalServer:
    server = FakeLocalServer()
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "qwen2.5:7b-instruct")
    # These tests count one request for the 19 accounts: the request size they were written
    # for, set here now that the local default is 10 (increment 7).
    monkeypatch.setenv("AUDITOR_AI_LLM_BATCH_SIZE", "40")
    monkeypatch.setattr(local_client_module, "_HTTP_ONLY", server)
    return server


def test_backend_local_proposes_through_a_fake_server(
    private_dir: Path, fake_local_server: FakeLocalServer
) -> None:
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED, err
    assert fake_local_server.requests == 1
    assert "Agent: 19 proposal(s), 0 abstention(s), in 1 request(s), 7 input and 3 output" in out
    assert "needs_review  agent" in out


def test_local_server_down_leaves_every_account_unproposed(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Down:
        def open(self, http: object, timeout: float) -> FakeBody:
            raise urllib.error.URLError("connection refused")

    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "qwen2.5:7b-instruct")
    monkeypatch.setenv("AUDITOR_AI_LLM_BATCH_SIZE", "40")  # one request, as this test counts
    monkeypatch.setattr(local_client_module, "_HTTP_ONLY", Down())
    code, out, err = run(
        "run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent"
    )
    assert code == EXIT_BLOCKED, err
    assert "failed batch: connection (19 account(s) left unmapped)" in out
    assert "FAIL  mapping_coverage" in out
    assert "Traceback" not in out + err


def test_backend_local_proposals_reach_the_review_screen(
    private_dir: Path, fake_local_server: FakeLocalServer
) -> None:
    code, out, err = review(["s"] * 19, *REVIEW_ARGS, "--reviewer", "Zeina", "--agent")
    assert code == EXIT_BLOCKED, err
    assert fake_local_server.requests == 1
    assert out.count("proposed: pl.revenue") == 19


# --- serve (increment 5) --------------------------------------------------------------------


class RecordingRunner:
    """Stands in for uvicorn.run: records the app and the keyword arguments, returns at once."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, dict[str, Any]]] = []

    def __call__(self, app: Any, **kwargs: Any) -> None:
        self.calls.append((app, kwargs))


def serve(runner: RecordingRunner, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), out=out, err=err, runner=runner)
    return code, out.getvalue(), err.getvalue()


SERVE_ARGS = (
    "serve",
    str(SMALL),
    *COMMON,
    "--currency",
    "USD",
    "--client",
    "sample_sal",
    "--reviewer",
    "Zeina",
)


@pytest.fixture(autouse=True)
def default_port_is_never_probed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests that keep the default port pass while the real app holds 8765 on this
    computer. The busy-port tests use a port of their own, so they still run the real check."""
    real = cli_module._check_port_is_free

    def check(host: str, port: int) -> None:
        if port != 8765:
            real(host, port)

    monkeypatch.setattr(cli_module, "_check_port_is_free", check)


@pytest.fixture
def no_real_browser(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    opened: list[str] = []
    monkeypatch.setattr(cli_module.webbrowser, "open", lambda url: opened.append(url) or True)
    return opened


def test_serve_runs_uvicorn_on_loopback_with_the_access_log_off(
    private_dir: Path, no_real_browser: list[str]
) -> None:
    runner = RecordingRunner()
    code, out, err = serve(runner, *SERVE_ARGS, "--port", "9001")
    assert code == EXIT_BLOCKED, err  # served, not signed
    assert len(runner.calls) == 1
    _, kwargs = runner.calls[0]
    assert kwargs == {
        "host": "127.0.0.1",
        "port": 9001,
        "access_log": False,
        "log_level": "warning",
    }
    line = next(line for line in out.splitlines() if line.startswith("Review queue: "))
    url = line.removeprefix("Review queue: ")
    assert url.startswith("http://127.0.0.1:9001/#token=")
    token = url.partition("#token=")[2]
    assert len(token) >= 40
    assert out.count("#token=") == 1  # printed once
    assert no_real_browser == [url]
    assert "No saved mappings for client 'sample_sal'." in out


def test_serve_exits_0_when_the_browser_session_signed_off(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    states: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda state: states.append(state) or object())

    def signs_off(app: Any, **kwargs: Any) -> None:
        states[0].signed = object()  # what a successful POST /api/sign-off leaves behind

    code = main([*SERVE_ARGS, "--no-browser"], out=io.StringIO(), runner=signs_off)
    assert code == EXIT_READY


def test_serve_no_browser_prints_the_url_only(
    private_dir: Path, no_real_browser: list[str]
) -> None:
    code, out, _ = serve(RecordingRunner(), *SERVE_ARGS, "--no-browser")
    assert code == EXIT_BLOCKED
    assert "Review queue: http://127.0.0.1:8765/#token=" in out
    assert no_real_browser == []


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "ollama", "8.8.8.8"])  # noqa: S104 (refused)
def test_serve_refuses_a_non_loopback_host(
    private_dir: Path, no_real_browser: list[str], host: str
) -> None:
    runner = RecordingRunner()
    code, out, err = serve(runner, *SERVE_ARGS, "--host", host)
    assert code == EXIT_USAGE
    assert "loopback" in err
    assert runner.calls == []
    assert "#token=" not in out
    assert no_real_browser == []


def test_serve_refuses_a_busy_port_before_printing_the_url(
    private_dir: Path, no_real_browser: list[str]
) -> None:
    """The demo attack: a second `serve` while the first still holds the port (Audit C, C9).

    Without the check, the URL and the token were printed and uvicorn then died on the bind,
    so whoever opened that URL reached the first server with the second token.
    """
    runner = RecordingRunner()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        code, out, err = serve(runner, *SERVE_ARGS, "--no-browser", "--port", str(port))
    assert code == EXIT_USAGE
    assert runner.calls == []  # uvicorn was never asked to bind
    assert "Review queue:" not in out
    assert "#token=" not in out
    assert f"port {port} is in use" in err
    assert "--port" in err
    assert no_real_browser == []


def test_serve_builds_the_same_session_as_review(
    private_dir: Path, truth_file: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    states: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda state: states.append(state) or object())
    sessions: list[Any] = []

    class Spy:
        def __init__(self, session: Any, read: Any, out: Any) -> None:
            sessions.append(session)

        def review_mappings(self) -> bool:
            return False

    monkeypatch.setattr(cli_module, "TerminalReview", Spy)
    serve(RecordingRunner(), *SERVE_ARGS, "--no-browser", "--mappings", str(truth_file))
    review([], *REVIEW_ARGS, "--reviewer", "Zeina", "--mappings", str(truth_file))

    def key(session: Any) -> list[tuple[str, str, str]]:
        return sorted((d.account.code, d.status.value, d.target_line_id) for d in session.decisions)

    assert key(states[0].session) == key(sessions[0])
    assert key(states[0].session)  # not vacuous
    assert states[0].session.reviewer == sessions[0].reviewer == "Zeina"
    assert states[0].file_name == "tb_small_usd.csv"
    assert len(states[0].notes) == 3  # delimiter, header row, totals row
    assert states[0].propose_summary.startswith("No saved mappings")
    assert states[0].export_path is None


# --- Observability: the summary line and --metrics-out -----------------------------------------


class GuessingAdapter:
    """Maps every account to revenue at 0.5; 7 input and 3 output tokens per request."""

    model = "fake"

    def complete(self, request: LLMRequest) -> LLMReply:
        accounts = json.loads(request.user)["accounts"]
        mappings = [
            {
                "code": a["code"],
                "abstain": False,
                "line_id": "pl.revenue",
                "confidence": 0.5,
                "rationale": "guess",
            }
            for a in accounts
        ]
        return LLMReply(json.dumps({"mappings": mappings}), self.model, LLMUsage(7, 3, 0, 0))


class TimingOutAdapter:
    model = "fake"

    def complete(self, request: LLMRequest) -> LLMReply:
        raise LLMError(LLMErrorKind.TIMEOUT)


def fake_backend(monkeypatch: pytest.MonkeyPatch, adapter: Any) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setattr(
        adapter_module.AnthropicClient, "from_settings", classmethod(lambda cls, s=None: adapter)
    )


def every_key(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in every_key(v)}
    if isinstance(node, list):
        return {k for v in node for k in every_key(v)}
    return set()


def without_timings(node: Any) -> Any:
    """The same record with every measured latency zeroed.

    A clock reading such as ``3.97000003431458e-05`` can spell an amount by chance (it did:
    ``70000``), and a latency cannot carry client data, so the sentinel search skips them.
    """
    if isinstance(node, dict):
        return {k: 0 if k.endswith("latency_s") else without_timings(v) for k, v in node.items()}
    if isinstance(node, list):
        return [without_timings(v) for v in node]
    return node


AGENT_RUN = ("run", str(SMALL), *COMMON, "--currency", "USD", "--client", "sample_sal", "--agent")


def summary_lines(err: str) -> list[str]:
    return [line for line in err.splitlines() if line.startswith("agent: ")]


def test_the_summary_line_and_metrics_file_carry_no_account(
    private_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_backend(monkeypatch, GuessingAdapter())
    target = tmp_path / "metrics.json"
    code, _, err = run(*AGENT_RUN, "--metrics-out", str(target))
    assert code == EXIT_BLOCKED, err
    (line,) = summary_lines(err)
    assert line.startswith("agent: 19 accounts, 19 proposed, 0 abstained, 0 unproposed, p50 ")
    assert ", tokens 7/3, tool failures 0, cost n/a, trace " in line  # "fake" has no price
    trace = line.rsplit("trace ", 1)[1]
    assert len(trace) == 32
    data = json.loads(target.read_text(encoding="utf-8"))
    text = json.dumps(without_timings(data))
    assert data["trace_id"] == trace
    assert data["batches"][0]["backend"] == "anthropic"
    assert every_key(data) <= ALLOWED_KEYS | {"batches", "started_at"}
    truth = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}")
    assert len(truth.mappings) == 19
    for account_code in truth.mappings:
        assert f'"{account_code}"' not in text
        assert re.search(rf"\b{account_code}\b", err) is None
    for value in ("Sample Trading", "70000", "sample_sal", "tb_small_usd"):
        assert value not in text
        assert value not in err


def test_a_failed_batch_is_a_tool_failure_in_the_summary_line(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_backend(monkeypatch, TimingOutAdapter())
    code, _, err = run(*AGENT_RUN)
    assert code == EXIT_BLOCKED
    (line,) = summary_lines(err)
    assert line.startswith("agent: 19 accounts, 0 proposed, 0 abstained, 19 unproposed, p50 ")
    assert ", tool failures 1, cost n/a, trace " in line


def test_without_the_agent_there_is_no_summary_line_and_no_metrics_file(
    private_dir: Path, tmp_path: Path
) -> None:
    target = tmp_path / "metrics.json"
    code, _, err = run(
        "run",
        str(SMALL),
        *COMMON,
        "--currency",
        "USD",
        "--client",
        "sample_sal",
        "--metrics-out",
        str(target),
    )
    assert code == EXIT_BLOCKED
    assert summary_lines(err) == []
    assert f"metrics: the agent did not run; nothing written to {target}" in err
    assert not target.exists()


def test_serve_and_review_print_the_summary_line_at_the_end(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_backend(monkeypatch, GuessingAdapter())
    _, _, err = serve(RecordingRunner(), *SERVE_ARGS, "--no-browser", "--agent")
    assert len(summary_lines(err)) == 1
    assert err.rstrip().splitlines()[-1].startswith("agent: ")  # at the end, after the server

    class Stops:
        def __init__(self, session: Any, read: Any, out: Any) -> None:
            pass

        def review_mappings(self) -> bool:
            return False

    monkeypatch.setattr(cli_module, "TerminalReview", Stops)
    _, out, err = review([], *REVIEW_ARGS, "--reviewer", "Zeina", "--agent")
    assert "Review stopped; nothing was saved." in out
    assert len(summary_lines(err)) == 1
    assert err.rstrip().splitlines()[-1].startswith("agent: ")


def test_the_run_summary_is_logged_as_json_at_info(
    private_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_backend(monkeypatch, GuessingAdapter())
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    code, _, err = run(*AGENT_RUN)
    assert code == EXIT_BLOCKED
    logged = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    events = [r["event"] for r in logged]
    assert events == ["batch", "run_summary"]
    summary = logged[-1]
    assert (summary["total_accounts"], summary["tool_failures"], summary["cost"]) == (19, 0, None)
    assert summary["trace_id"] == logged[0]["trace_id"] == summary_lines(err)[0].rsplit(" ", 1)[1]
    assert set(summary) <= ALLOWED_KEYS


def test_serve_hands_the_run_metrics_to_the_app(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_backend(monkeypatch, GuessingAdapter())
    states: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda state: states.append(state) or object())
    serve(RecordingRunner(), *SERVE_ARGS, "--no-browser", "--agent")
    assert states[0].metrics is not None
    assert states[0].metrics.total_accounts == 19
    serve(RecordingRunner(), *SERVE_ARGS, "--no-browser")
    assert states[1].metrics is None


def test_serve_tells_the_app_whether_the_agent_ran_and_saved_mappings_were_found(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's empty-queue message depends on both (Codex audit, item 5)."""
    fake_backend(monkeypatch, GuessingAdapter())
    states: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda state: states.append(state) or object())
    serve(RecordingRunner(), *SERVE_ARGS, "--no-browser")
    assert (states[0].agent_ran, states[0].saved_found) == (False, False)
    serve(RecordingRunner(), *SERVE_ARGS, "--no-browser", "--agent")
    assert (states[1].agent_ran, states[1].saved_found) == (True, False)


def test_a_metrics_file_that_cannot_be_written_is_reported_not_raised(
    private_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_backend(monkeypatch, GuessingAdapter())
    target = tmp_path / "no_such_dir" / "metrics.json"
    code, _, err = run(*AGENT_RUN, "--metrics-out", str(target))
    assert code == EXIT_BLOCKED  # the run's own outcome, not a crash
    assert len(summary_lines(err)) == 1
    assert f"metrics: could not write {target}" in err
    assert not target.exists()


# --- serve without a file (increment 6) ---------------------------------------------------------


def test_serve_without_a_file_starts_an_empty_workspace(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda ws: given.append(ws) or object())
    runner = RecordingRunner()
    code, out, err = serve(runner, "serve", "--port", "9002")
    assert code == EXIT_BLOCKED, err  # served, nothing signed
    assert len(runner.calls) == 1
    assert runner.calls[0][1]["port"] == 9002
    (workspace,) = given
    assert workspace.status().phase.value == "empty"
    assert workspace.state is None
    assert workspace.pipeline is not None
    url = next(line for line in out.splitlines() if line.startswith("Review queue: "))
    assert url.startswith("Review queue: http://127.0.0.1:9002/#token=")
    assert no_real_browser == [url.removeprefix("Review queue: ")]
    assert "Read " not in out  # no file was read
    assert summary_lines(err) == []


def test_an_uploaded_review_is_saved_in_the_private_folder_a_file_argument_is_not(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())
    serve(RecordingRunner(), "serve", "--no-browser")
    serve(RecordingRunner(), *SERVE_ARGS, "--no-browser")
    workspace, with_file = given
    assert workspace.saves_to.path == private_dir / "review-in-progress.json"
    assert with_file.saves_to is None  # the command-line path is not saved as it goes
    assert not private_dir.exists()  # nothing is written until there is a review


@pytest.mark.parametrize(
    "extra",
    [
        ["--entity", "X"],
        ["--period-start", "2025-01-01"],
        ["--currency", "USD"],
        ["--client", "demo"],
        ["--reviewer", "Zeina"],
        ["--sheet", "TB"],
        ["--no-parent-detection"],
        ["--number-format", "1 234,50"],
        ["--encoding", "cp1256"],
    ],
)
def test_serve_without_a_file_refuses_the_per_file_options(
    capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["serve", "--no-browser", *extra])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert extra[0] in err
    assert "start screen" in err


def test_serve_with_a_file_still_requires_the_per_file_options(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for omit in ("--entity", "--period-start", "--period-end", "--client", "--reviewer"):
        argv = list(SERVE_ARGS)
        at = argv.index(omit)
        del argv[at : at + 2]
        with pytest.raises(SystemExit) as exc:
            main(argv)
        assert exc.value.code == 2
        assert omit in capsys.readouterr().err


def test_serve_without_a_file_refuses_a_non_loopback_host(
    private_dir: Path, no_real_browser: list[str]
) -> None:
    runner = RecordingRunner()
    code, out, err = serve(runner, "serve", "--no-browser", "--host", "0.0.0.0")  # noqa: S104 (refused)
    assert code == EXIT_USAGE
    assert "loopback" in err
    assert runner.calls == []
    assert "#token=" not in out


def test_serve_without_a_file_checks_the_backend_before_the_url(
    private_dir: Path, no_real_browser: list[str]
) -> None:
    runner = RecordingRunner()
    code, out, err = serve(runner, "serve", "--agent", "--no-browser")  # backend none
    assert code == EXIT_USAGE
    assert "the agent cannot run" in err
    assert runner.calls == []
    assert "#token=" not in out
    assert "Review queue:" not in out


def test_upload_builds_the_same_decisions_as_serve_with_the_file(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from auditor_ai.web.state import UploadForm  # noqa: PLC0415 (the increment-6 form)

    fake_backend(monkeypatch, GuessingAdapter())
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())
    serve(RecordingRunner(), *SERVE_ARGS, "--no-browser", "--agent")
    serve(RecordingRunner(), "serve", "--no-browser", "--agent")
    with_file, workspace = given
    form = UploadForm(
        file_name="tb_small_usd.csv",
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        currency="USD",
        client_id="sample_sal",
        reviewer="Zeina",
    )
    seen: list[tuple[int, int]] = []
    result = workspace.pipeline.read(form, SMALL)
    uploaded = workspace.pipeline.review(
        form, result, token=workspace.token, progress=lambda d, t: seen.append((d, t))
    )

    def key(state: Any) -> list[tuple[str, str, str]]:
        return sorted(
            (d.account.code, d.status.value, d.target_line_id) for d in state.session.decisions
        )

    assert key(uploaded) == key(with_file)
    assert len(key(uploaded)) == 19
    assert uploaded.token == workspace.token
    assert uploaded.file_name == "tb_small_usd.csv"
    assert uploaded.session.reviewer == "Zeina"
    assert uploaded.session.client_id == "sample_sal"
    assert uploaded.propose_summary == with_file.propose_summary
    assert len(uploaded.notes) == len(with_file.notes) == 3
    assert uploaded.agent_ran is True
    assert uploaded.metrics is not None
    assert uploaded.metrics.total_accounts == 19
    assert seen[0] == (0, 19)
    assert seen[-1] == (19, 19)


def test_a_saved_review_resumes_as_the_upload_built_it(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the saved file holds is enough for the command line's pipeline to rebuild the
    review as it opened (increment 7): no model call, no file to read again."""
    from auditor_ai.web.state import UploadForm, snapshot  # noqa: PLC0415

    fake_backend(monkeypatch, GuessingAdapter())
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())
    serve(RecordingRunner(), "serve", "--no-browser", "--agent")
    (workspace,) = given
    form = UploadForm(
        file_name="tb_small_usd.csv",
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        currency="USD",
        client_id="sample_sal",
        reviewer="Zeina",
    )
    result = workspace.pipeline.read(form, SMALL)
    uploaded = workspace.pipeline.review(
        form, result, token=workspace.token, progress=lambda done, total: None
    )
    monkeypatch.setattr(  # resuming must not ask the model again
        adapter_module.AnthropicClient, "from_settings", classmethod(lambda cls, s=None: 1 / 0)
    )
    resumed = workspace.pipeline.resume(snapshot(uploaded), token="a-new-key")  # noqa: S106
    assert resumed.session.decisions == uploaded.session.decisions
    assert resumed.proposals == uploaded.proposals
    assert len(resumed.proposals) == 19
    assert resumed.session.tb == uploaded.session.tb
    assert (resumed.session.reviewer, resumed.session.client_id) == ("Zeina", "sample_sal")
    assert resumed.session.abstained == uploaded.session.abstained
    assert resumed.session.prior is None
    assert resumed.session.rules is uploaded.session.rules
    assert resumed.notes == uploaded.notes
    assert len(resumed.notes) == 3
    assert resumed.file_name == "tb_small_usd.csv"
    assert resumed.propose_summary == uploaded.propose_summary
    assert (resumed.agent_ran, resumed.saved_found) == (True, False)
    assert resumed.token == "a-new-key"  # noqa: S105
    assert resumed.metrics is None  # the run's timings are not part of the saved review
    assert resumed.events.all() == ()  # the caller re-applies the recorded actions
    assert resumed.export_path is None


def upload_pipeline(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    """``serve`` with no file: its workspace, and the form of the 2025 sample."""
    from auditor_ai.web.state import UploadForm  # noqa: PLC0415

    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())
    serve(RecordingRunner(), "serve", "--no-browser", "--port", str(free_port()))
    form = UploadForm(
        file_name="tb_small_usd.csv",
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        currency="USD",
        client_id="sample_sal",
        reviewer="Zeina",
    )
    return given[0], form


def save_last_period(lines: dict[str, str]) -> None:
    """The client's saved mappings for 2024, as a sign-off of that period would leave them."""
    from auditor_ai.ingest import IngestOptions  # noqa: PLC0415
    from auditor_ai.mapping import Approval, save_final_mappings  # noqa: PLC0415

    tb = load_trial_balance(
        SMALL,
        entity="Sample Trading SAL",
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        options=IngestOptions(currency="USD"),
    ).trial_balance
    names = {r.account_code: r.account_name for r in tb.rows}
    decisions = [
        MappingDecision(
            account=AccountRef(code=code, name=names[code]),
            target_line_id=line,
            confidence=1.0,
            rationale="signed last year",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        for code, line in lines.items()
    ]
    approval = Approval.model_validate({"by": "Zeina", "at": "2025-03-01T10:00:00+02:00"})
    taxonomy = load_framework("ifrs_full")
    # A complete release from the older, flat-file layout remains reusable.
    mappings = save_final_mappings(decisions, tb, "sample_sal", taxonomy, approval)
    MappingStore.from_settings().save(mappings)
    session = cli_module.ReviewSession(tb, decisions, taxonomy, "Zeina", "sample_sal")
    released = session.release()
    assert released.statements is not None
    signoff = session.sign_off(released, mappings, approval.at)
    ReleaseStore.from_settings().save(released.statements, signoff)


def test_an_upload_for_a_known_client_knows_last_periods_lines(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Increment 7, step 5: the review can say "Same as last period" because the pipeline
    hands over the line each account had in the client's last saved period."""
    from auditor_ai.web.state import snapshot  # noqa: PLC0415

    truth = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}").mappings
    save_last_period(dict(truth))
    workspace, form = upload_pipeline(monkeypatch)
    assert workspace.releases.root == private_dir / "releases"
    result = workspace.pipeline.read(form, SMALL)
    uploaded = workspace.pipeline.review(
        form, result, token=workspace.token, progress=lambda done, total: None
    )
    assert uploaded.last_lines == dict(truth)
    assert uploaded.saved_found is True
    assert len(uploaded.session.decisions) == 19  # every account reused from last period
    resumed = workspace.pipeline.resume(snapshot(uploaded), token="a-new-key")  # noqa: S106
    assert resumed.last_lines == dict(truth)


def test_an_orphan_from_an_older_failed_signoff_is_never_reused(private_dir: Path) -> None:
    truth = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}").mappings
    save_last_period(dict(truth))
    period = date(2024, 12, 31)
    releases = ReleaseStore.from_settings()
    statements, signoff = releases.paths("sample_sal", period)
    signoff.unlink()
    statements.unlink()
    code, out, _ = run("run", *REVIEW_ARGS[1:])
    assert code == EXIT_BLOCKED
    assert "No saved mappings" in out


def test_a_first_year_client_has_no_last_period(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, form = upload_pipeline(monkeypatch)
    result = workspace.pipeline.read(form, SMALL)
    uploaded = workspace.pipeline.review(
        form, result, token=workspace.token, progress=lambda done, total: None
    )
    assert uploaded.last_lines is None
    assert uploaded.saved_found is False


def test_unreadable_saved_mappings_are_the_accountants_decision_not_a_crash(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A damaged file for last period stops the upload with its own error; the accountant may
    then ask for the review without it, and that choice survives a resume."""
    from auditor_ai.web.events import ReviewEvent  # noqa: PLC0415
    from auditor_ai.web.state import (  # noqa: PLC0415
        WITHOUT_LAST_PERIOD,
        LastPeriodUnreadableError,
        snapshot,
    )

    damaged = private_dir / "mappings" / "sample_sal" / "2024-12-31.yaml"
    damaged.parent.mkdir(parents=True)
    damaged.write_text("entries: [", encoding="utf-8")
    workspace, form = upload_pipeline(monkeypatch)
    result = workspace.pipeline.read(form, SMALL)
    with pytest.raises(LastPeriodUnreadableError):
        workspace.pipeline.review(form, result, token=workspace.token, progress=lambda d, t: None)
    seen: list[tuple[int, int]] = []
    without = workspace.pipeline.review_without_last_period(
        form, result, token=workspace.token, progress=lambda d, t: seen.append((d, t))
    )
    assert without.last_lines is None
    assert without.saved_found is False
    assert without.session.decisions == []  # no AI in this run: every account is still open
    assert "could not be read and were not used" in without.propose_summary
    assert "sample_sal" in without.propose_summary  # which client
    assert seen[-1] == (19, 19)
    assert without.file_name == "tb_small_usd.csv"
    # Resumed later: the damaged file is still there and is still not read.
    now = datetime(2026, 11, 14, 9, 0, tzinfo=UTC)
    without.events.append(ReviewEvent(now, "Zeina", WITHOUT_LAST_PERIOD, "", None, None, None))
    resumed = workspace.pipeline.resume(snapshot(without), token="a-new-key")  # noqa: S106
    assert resumed.last_lines is None
    # Without that recorded choice a resume reads last period again, and says so.
    without.events = type(without.events)()
    with pytest.raises(SavedMappingsError):
        workspace.pipeline.resume(snapshot(without), token="a-new-key")  # noqa: S106


def test_unreadable_signed_statements_of_last_period_are_not_that_choice(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Going on without last period's *choices* is offered; going on without last period's
    signed *statements* would silently skip the year-over-year check, so it is not."""
    from auditor_ai.review import ReleaseStoreError  # noqa: PLC0415
    from auditor_ai.web.state import LastPeriodUnreadableError  # noqa: PLC0415

    statements = private_dir / "releases" / "sample_sal" / "2024-12-31.statements.json"
    statements.parent.mkdir(parents=True)
    statements.write_text("{", encoding="utf-8")
    workspace, form = upload_pipeline(monkeypatch)
    result = workspace.pipeline.read(form, SMALL)
    with pytest.raises(ReleaseStoreError) as refused:
        workspace.pipeline.review(form, result, token=workspace.token, progress=lambda d, t: None)
    assert not isinstance(refused.value, LastPeriodUnreadableError)


def test_serve_without_a_file_prints_the_summary_line_for_the_uploaded_run(
    private_dir: Path, no_real_browser: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auditor_ai.web.state import UploadForm  # noqa: PLC0415 (the increment-6 form)

    fake_backend(monkeypatch, GuessingAdapter())
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())
    form = UploadForm(
        file_name="tb_small_usd.csv",
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        currency="USD",
        client_id="sample_sal",
        reviewer="Zeina",
    )

    def uploads_then_stops(app: Any, **kwargs: Any) -> None:
        (workspace,) = given
        assert workspace.claim(form.file_name)
        result = workspace.pipeline.read(form, SMALL)
        workspace.finish(
            workspace.pipeline.review(
                form, result, token=workspace.token, progress=workspace.progress
            )
        )

    target = tmp_path / "metrics.json"
    code, _, err = serve(
        uploads_then_stops, "serve", "--no-browser", "--agent", "--metrics-out", str(target)
    )
    assert code == EXIT_BLOCKED  # ready, not signed
    (line,) = summary_lines(err)
    assert line.startswith("agent: 19 accounts, 19 proposed")
    assert err.rstrip().splitlines()[-1].startswith("agent: ")
    assert json.loads(target.read_text(encoding="utf-8"))["trace_id"] == line.rsplit(" ", 1)[1]
    assert "Sample Trading" not in err
    assert "tb_small_usd" not in err


def test_serve_without_a_file_exits_0_when_the_uploaded_session_signed_off(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())

    def signs_off(app: Any, **kwargs: Any) -> None:
        state = type("State", (), {"signed": object(), "metrics": None})()
        given[0].finish(state)

    assert main(["serve", "--no-browser"], out=io.StringIO(), runner=signs_off) == EXIT_READY


def free_port() -> int:
    """A port nothing listens on, so a test never depends on 8765 being free."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_serve_without_a_file_exits_0_when_a_review_was_signed_before_a_new_one_started(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Increment 7: after a sign-off the workspace starts over, so the signed review is no
    longer in it when the program stops; the count of signed reviews decides the exit code."""
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())

    def signs_off_then_starts_over(app: Any, **kwargs: Any) -> None:
        state = type("State", (), {"signed": object(), "metrics": None})()
        given[0].finish(state)
        assert given[0].start_over() is True
        assert given[0].state is None

    argv = ["serve", "--no-browser", "--port", str(free_port())]
    assert main(argv, out=io.StringIO(), runner=signs_off_then_starts_over) == EXIT_READY
    assert main(argv, out=io.StringIO(), runner=RecordingRunner()) == EXIT_BLOCKED  # none signed


def test_the_launcher_path_says_the_program_is_already_open_on_a_busy_port(
    private_dir: Path, no_real_browser: list[str]
) -> None:
    """Increment 7: a second double-click on the desktop shortcut. The first window still
    holds the port, so the second says, in plain words, that the program is already open, and
    no key is printed. The developer's line about ports and options is not shown there (the
    self-check of step 8): the person at that window is the accountant."""
    runner = RecordingRunner()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        code, out, err = serve(runner, "serve", "--no-browser", "--port", str(port))
    assert code == EXIT_USAGE
    assert runner.calls == []
    assert "#token=" not in out
    assert err.strip() == (
        f"{get_settings().app_name} is already open on this computer. Use its browser window, "
        "or close its black window and start it again."
    )
    # A review started with a file argument is the developer's path: no such sentence there.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        code, out, err = serve(runner, *SERVE_ARGS, "--no-browser", "--port", str(port))
    assert code == EXIT_USAGE
    assert "already open on this computer" not in err
    assert f"port {port} is in use" in err  # the developer's line, unchanged


# --- First-run checks: what the start screen is told before any upload (increment 7) ---------


class ModelList:
    """A local server asked only which models it has; ``down`` means nothing answers."""

    def __init__(self, names: list[str], *, down: bool = False) -> None:
        self.names = names
        self.down = down
        self.asked: list[str] = []

    def open(self, http: Any, timeout: float) -> FakeBody:
        self.asked.append(f"{http.get_method()} {http.full_url}")
        if self.down:
            raise urllib.error.URLError("connection refused")
        return FakeBody(json.dumps({"data": [{"id": name} for name in self.names]}).encode())


def started_with_the_ai(monkeypatch: pytest.MonkeyPatch, server: ModelList) -> Any:
    """``serve --agent`` on the local backend, as the desktop launcher starts it."""
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "qwen2.5:7b-instruct")
    monkeypatch.setattr(local_client_module, "_HTTP_ONLY", server)
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())
    code, _, err = serve(
        RecordingRunner(), "serve", "--agent", "--no-browser", "--port", str(free_port())
    )
    assert code == EXIT_BLOCKED, err  # it starts: a model that is down is said on the page
    return given[0]


def test_nothing_is_missing_when_the_ai_answers_and_the_folder_can_be_written(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    server = ModelList(["bge-m3", "qwen2.5:7b-instruct"])
    workspace = started_with_the_ai(monkeypatch, server)
    assert server.asked == []  # nothing is asked until the start screen asks
    assert workspace.setup() == []
    assert server.asked == ["GET http://127.0.0.1:11434/v1/models"]
    assert private_dir.is_dir()  # the private folder is there for the first saved review
    assert list(private_dir.iterdir()) == []  # and the check left nothing in it


def test_an_ai_program_that_does_not_answer_is_one_problem(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = started_with_the_ai(monkeypatch, ModelList([], down=True))
    assert workspace.setup() == ["ai_not_answering"]


def test_a_model_that_is_not_downloaded_is_another(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = started_with_the_ai(monkeypatch, ModelList(["llama3:8b"]))
    assert workspace.setup() == ["ai_not_installed"]


def test_a_private_folder_that_cannot_be_written_is_said_first(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    private_dir.parent.mkdir(parents=True, exist_ok=True)
    private_dir.write_text("a file where the folder should be", encoding="utf-8")
    workspace = started_with_the_ai(monkeypatch, ModelList([], down=True))
    assert workspace.setup() == ["folder_not_writable", "ai_not_answering"]


def started_with_the_hosted_ai(
    monkeypatch: pytest.MonkeyPatch, server: ModelList, *, key: str | None
) -> Any:
    """``serve --agent`` on the hosted backend; ``key`` is a made-up string, never real."""
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "anthropic")
    monkeypatch.setenv("AUDITOR_AI_CLOUD_LLM_ENABLED", "true")
    monkeypatch.delenv("AUDITOR_AI_LLM_API_KEY", raising=False)
    if key is not None:
        monkeypatch.setenv("AUDITOR_AI_LLM_API_KEY", key)
    monkeypatch.setattr(local_client_module, "_HTTP_ONLY", server)
    given: list[Any] = []
    monkeypatch.setattr(cli_module, "create_app", lambda s: given.append(s) or object())
    get_settings.cache_clear()
    code, _, err = serve(
        RecordingRunner(), "serve", "--agent", "--no-browser", "--port", str(free_port())
    )
    assert code == EXIT_BLOCKED, err
    return given[0]


def test_the_hosted_ai_with_no_key_is_said_on_the_start_screen_and_asks_for_no_local_program(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    server = ModelList([], down=True)
    workspace = started_with_the_hosted_ai(monkeypatch, server, key=None)
    assert workspace.setup() == ["ai_key_missing"]
    assert server.asked == []  # the local program is not looked for


def test_a_blank_key_is_the_same_as_no_key(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = started_with_the_hosted_ai(monkeypatch, ModelList([], down=True), key="  ")
    assert workspace.setup() == ["ai_key_missing"]


def test_the_hosted_ai_with_a_key_has_nothing_missing_and_asks_for_no_local_program(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    server = ModelList([], down=True)
    workspace = started_with_the_hosted_ai(monkeypatch, server, key="made-up-key-not-real")
    assert workspace.setup() == []
    assert server.asked == []


def test_without_the_ai_only_the_folder_is_checked(
    private_dir: Path, no_real_browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    server = ModelList([], down=True)
    monkeypatch.setattr(local_client_module, "_HTTP_ONLY", server)
    workspace, _ = upload_pipeline(monkeypatch)  # serve with no --agent
    assert workspace.setup() == []
    assert server.asked == []  # no AI was asked for, so none is looked for
