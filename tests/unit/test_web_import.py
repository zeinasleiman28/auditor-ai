"""The import from the browser, in two requests: the file is looked at
(``POST /api/upload/preview``, nothing kept, nothing decided), then imported with the
worksheet and the columns the accountant confirmed (``POST /api/upload``). Synthetic
workbooks only; the ingest is the real one, the review is canned (``FakePipeline``)."""

import json
import secrets
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_app import make_session, make_state
from test_web_ui_words import forbidden_in
from test_web_upload import FIELDS, OCTETS, FakePipeline, open_engagement, wait_for

from auditor_ai.config import get_settings
from auditor_ai.domain import TrialBalance
from auditor_ai.ingest import IngestResult
from auditor_ai.ingest import reader as reader_module
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import state as state_module
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.state import FAILED_MESSAGE, REFUSED_MESSAGE, UploadForm, Workspace
from workbooks import NOTES, multi_sheet, save, signed_rows, tb_rows, workbook

SENTINEL_NAME = "SENTINELACCOUNT"
CONFIRMED = {
    "header_row": "1",
    "col_code": "0",
    "col_name": "1",
    "col_debit": "2",
    "col_credit": "3",
}


class RecordingPipeline(FakePipeline):
    """``FakePipeline`` that also keeps what the ingest returned for each import."""

    def __init__(self, state: AppState, *, hold: threading.Event | None = None) -> None:
        super().__init__(state, hold=hold)
        self.results: list[IngestResult] = []

    def read(self, form: UploadForm, path: Path) -> IngestResult:
        result = super().read(form, path)
        self.results.append(result)
        return result


@pytest.fixture
def canned(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> AppState:
    return make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)


@pytest.fixture
def pipeline(canned: AppState) -> RecordingPipeline:
    return RecordingPipeline(canned)


@pytest.fixture
def workspace(pipeline: RecordingPipeline) -> Workspace:
    return Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline)


@pytest.fixture
def client(workspace: Workspace) -> TestClient:
    return TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})


def preview(client: TestClient, path: Path, **fields: str) -> Any:
    open_engagement(client)  # a file is looked at inside the open engagement
    params = {"file_name": path.name, **fields}
    return client.post(
        "/api/upload/preview", params=params, content=path.read_bytes(), headers=OCTETS
    )


def upload(client: TestClient, path: Path, **fields: str) -> Any:
    open_engagement(client)
    params = {"file_name": path.name, **fields}
    return client.post("/api/upload", params=params, content=path.read_bytes(), headers=OCTETS)


# --- looking at the file ------------------------------------------------------------------------


def test_the_preview_describes_every_worksheet_and_changes_nothing(
    client: TestClient, pipeline: RecordingPipeline, tmp_path: Path
) -> None:
    reply = preview(client, multi_sheet(tmp_path / "client.xlsx"))
    assert reply.status_code == 200, reply.text
    assert reply.headers["Cache-Control"] == "no-store"
    body = reply.json()
    assert body["workbook"] is True
    assert body["suggested"] == "TB 2025"
    assert [(s["name"], s["kind"], s["hidden"]) for s in body["sheets"]] == [
        ("Cover", "other", False),
        ("TB 2025", "table", False),
        ("Empty", "empty", False),
        ("Old notes", "other", True),
    ]
    tb = body["sheets"][1]
    assert (tb["header_row"], tb["width"]) == (3, 4)
    assert tb["columns"] == {"code": 0, "name": 1, "debit": 2, "credit": 3}
    assert tb["rows"][3] == {"number": 4, "cells": ["101", "Share capital", "", "50,000.00"]}
    # Nothing was imported, claimed or kept.
    assert pipeline.paths == []
    status = client.get("/api/status").json()
    assert (status["phase"], status["file_name"], status["problems"]) == ("empty", "", [])


def test_the_previewed_file_is_written_under_a_generated_name_and_removed(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders: list[Path] = []
    names: list[str] = []
    real_mkdtemp, real_read = state_module.tempfile.mkdtemp, state_module.raw_sheets

    def mkdtemp(**kwargs: Any) -> str:
        folders.append(Path(real_mkdtemp(**kwargs)))
        return str(folders[-1])

    def watching(path: Path, encoding: str) -> Any:
        names.append(path.name)
        return real_read(path, encoding)

    monkeypatch.setattr(state_module.tempfile, "mkdtemp", mkdtemp)
    monkeypatch.setattr(state_module, "raw_sheets", watching)
    path = multi_sheet(tmp_path / f"{SENTINEL_NAME}.xlsx")
    assert preview(client, path).status_code == 200
    assert names == ["upload.xlsx"]  # never the name the browser sent
    assert len(folders) == 1
    assert not folders[0].exists()
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not a workbook")
    assert preview(client, broken).status_code == 422
    assert not folders[1].exists()


def test_a_csv_is_previewed_as_one_sheet(client: TestClient) -> None:
    path = Path(__file__).parents[2] / "data" / "synthetic" / "tb_small_usd.csv"
    body = preview(client, path).json()
    assert (body["workbook"], body["suggested"]) == (False, "")
    assert body["sheets"][0]["kind"] == "table"


def test_an_unreadable_file_is_refused_in_plain_words_and_the_start_screen_stays(
    client: TestClient, tmp_path: Path
) -> None:
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not a workbook")
    reply = preview(client, broken)
    assert reply.status_code == 422
    body = reply.json()
    assert body["detail"] == "the file was refused"
    assert body["message"] == REFUSED_MESSAGE
    assert body["problems"] == ["not a valid Excel file (.xlsx/.xlsm are zip archives)"]
    assert client.get("/api/status").json()["phase"] == "empty"


@pytest.mark.parametrize("name", ["tb.xlsm", "tb.pdf", "tb", "tb.xlsx.exe"])
def test_the_preview_refuses_a_wrong_extension(client: TestClient, name: str) -> None:
    reply = client.post(
        "/api/upload/preview", params={"file_name": name}, content=b"x", headers=OCTETS
    )
    assert reply.status_code == 422
    assert reply.json()["detail"] == "unsupported file type"


def test_the_preview_refuses_a_wrong_content_type_a_bad_form_and_a_large_file(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = multi_sheet(tmp_path / "client.xlsx")
    wrong_type = client.post(
        "/api/upload/preview",
        params={"file_name": path.name},
        content=path.read_bytes(),
        headers={"Content-Type": "text/csv"},
    )
    assert wrong_type.status_code == 415
    bad_form = preview(client, path, encoding="latin-1", entity=SENTINEL_NAME)
    assert bad_form.status_code == 422
    assert bad_form.json()["detail"] == "invalid form: encoding, entity"
    assert SENTINEL_NAME not in bad_form.text
    monkeypatch.setattr(reader_module, "MAX_FILE_BYTES", 100)
    too_large = preview(client, path)
    assert too_large.status_code == 413
    assert "larger than" in too_large.json()["message"]
    assert client.get("/api/status").json()["phase"] == "empty"  # only an upload fails a workspace


def test_the_preview_is_only_for_the_start_screen(canned: AppState, tmp_path: Path) -> None:
    path = multi_sheet(tmp_path / "client.xlsx")
    opened = TestClient(create_app(canned), headers={TOKEN_HEADER: canned.token})
    assert preview(opened, path).status_code == 409
    hold = threading.Event()
    busy_space = Workspace(
        token=secrets.token_urlsafe(32), pipeline=FakePipeline(canned, hold=hold)
    )
    busy = TestClient(create_app(busy_space), headers={TOKEN_HEADER: busy_space.token})
    try:
        assert upload(busy, path).status_code == 200
        wait_for(busy, "working")
        assert preview(busy, path).status_code == 409
    finally:
        hold.set()
    wait_for(busy, "ready")


def test_a_preview_that_breaks_is_500_in_plain_words_and_logs_only_the_class(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()

    def boom(path: Path, encoding: str) -> Any:
        raise OSError(f"disk full while reading {SENTINEL_NAME}")

    monkeypatch.setattr(state_module, "raw_sheets", boom)
    reply = preview(client, multi_sheet(tmp_path / "client.xlsx"))
    assert reply.status_code == 500
    assert reply.json()["message"] == FAILED_MESSAGE
    logged = capsys.readouterr().err
    assert "preview_failed: OSError" in logged
    assert SENTINEL_NAME not in logged


def test_nothing_from_a_previewed_file_reaches_the_log(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    rows = tb_rows(accounts=(("999123", SENTINEL_NAME, 987654, 0),))
    good = save(workbook({SENTINEL_NAME: rows}), tmp_path / f"{SENTINEL_NAME}.xlsx")
    assert SENTINEL_NAME in preview(client, good).text  # the page gets it; the log does not
    empty = save(workbook({SENTINEL_NAME: []}), tmp_path / "empty.xlsx")
    assert preview(client, empty).status_code == 422
    logged = capsys.readouterr().err
    records = [json.loads(line) for line in logged.splitlines() if line.startswith("{")]
    assert [r["event"] for r in records] == ["preview_refused: IngestError"]
    for value in (SENTINEL_NAME, "999123", "987654"):
        assert value not in logged


# --- importing what was confirmed ---------------------------------------------------------------


def test_the_confirmed_worksheet_and_columns_are_what_the_import_reads(
    client: TestClient, pipeline: RecordingPipeline, tmp_path: Path
) -> None:
    """The whole path of the defect: a workbook with a cover, an empty and a hidden sheet is
    looked at, the accountant confirms what the screen shows, and the review opens."""
    path = multi_sheet(tmp_path / "client.xlsx")
    shown = preview(client, path).json()
    tb = next(s for s in shown["sheets"] if s["name"] == shown["suggested"])
    confirmed = {"sheet": tb["name"], "header_row": str(tb["header_row"])}
    confirmed |= {f"col_{field}": str(column) for field, column in tb["columns"].items()}
    reply = upload(client, path, **confirmed)
    assert reply.status_code == 200, reply.text
    status = wait_for(client, "ready")
    assert status["file_name"] == "client.xlsx"
    form = pipeline.forms[0]
    assert (form.sheet, form.header_row) == ("TB 2025", 3)
    assert form.columns == {"code": 0, "name": 1, "debit": 2, "credit": 3}
    result = pipeline.results[0]
    assert len(result.trial_balance.rows) == 19
    notes = [n.message for n in result.notes]
    assert (
        "sheet 'TB 2025' read; sheets not read: 'Cover', 'Empty' (empty), 'Old notes' (hidden)"
        in notes
    )
    chosen = (
        "columns chosen by the reviewer: account code = A, account name = B, debit = C, credit = D"
    )
    assert chosen in notes
    assert client.get("/api/engagement").json()["entity"] == "Sample Trading SAL"


def test_two_candidate_worksheets_are_refused_until_one_is_chosen(
    client: TestClient, pipeline: RecordingPipeline, tmp_path: Path
) -> None:
    sheets = {"TB 2025": tb_rows(), "TB 2024": tb_rows(), "Notes": NOTES}
    path = save(workbook(sheets), tmp_path / "tb.xlsx")
    assert preview(client, path).json()["suggested"] is None
    refused = upload(client, path)
    assert refused.status_code == 422
    assert refused.json()["problems"] == [
        (
            "workbook has 2 sheets that look like a trial balance (TB 2025, TB 2024); "
            "choose the worksheet to read"
        )
    ]
    assert upload(client, path, sheet="TB 2024", **CONFIRMED).status_code == 200
    wait_for(client, "ready")
    assert pipeline.forms[-1].sheet == "TB 2024"


def test_unknown_column_titles_are_imported_once_the_columns_are_chosen(
    client: TestClient, pipeline: RecordingPipeline, tmp_path: Path
) -> None:
    odd = tb_rows(header=("Ref", "Label", "In", "Out"), above=[["Synthetic SAL"], []])
    path = save(workbook({"Data": odd, "Notes": NOTES}), tmp_path / "tb.xlsx")
    shown = preview(client, path).json()
    assert shown["suggested"] is None
    assert shown["sheets"][0]["columns"] == {}
    refused = upload(client, path, sheet="Data")
    assert refused.status_code == 422
    assert refused.json()["problems"][0].startswith('Worksheet "Data": no header row found')
    chosen = {**CONFIRMED, "header_row": "3", "sheet": "Data"}
    assert upload(client, path, **chosen).status_code == 200
    wait_for(client, "ready")
    assert len(pipeline.results[-1].trial_balance.rows) == 6


def test_one_balance_column_is_imported_only_with_its_sign(
    client: TestClient, pipeline: RecordingPipeline, tmp_path: Path
) -> None:
    path = save(workbook({"TB": signed_rows(), "Notes": NOTES}), tmp_path / "tb.xlsx")
    columns = {
        "sheet": "TB",
        "header_row": "1",
        "col_code": "0",
        "col_name": "1",
        "col_balance": "2",
    }
    refused = upload(client, path, **columns)
    assert refused.status_code == 422
    assert refused.json()["problems"] == [
        (
            'Worksheet "TB": amounts are in one balance column: choose whether a positive amount '
            "is a debit or a credit"
        )
    ]
    assert upload(client, path, **columns, balance_sign="debit_positive").status_code == 200
    wait_for(client, "ready")
    rows = pipeline.results[-1].trial_balance.rows
    assert [(r.account_code, r.debit > 0, r.credit > 0) for r in rows][:2] == [
        ("101", False, True),
        ("213", True, False),
    ]


DUPLICATE_ROW_8 = (
    'Worksheet "TB 2025", row 8: the account code is already used on an earlier row (USD).'
)
NOT_AN_AMOUNT_ROW_9 = (
    'Worksheet "TB 2025", row 9: the debit is not an amount written as 1,234.50. If the file '
    "writes its amounts another way, choose how where you choose the file."
)


def test_row_problems_name_the_worksheet_and_the_row(client: TestClient, tmp_path: Path) -> None:
    rows = tb_rows()
    rows.append(["512", "Bank again", 5, None])
    rows.append(["640", "Not a number", "12O.00", None])
    path = save(workbook({"Cover": NOTES, "TB 2025": rows}), tmp_path / "tb.xlsx")
    reply = upload(client, path, sheet="TB 2025", **CONFIRMED)
    assert reply.status_code == 422
    body = reply.json()
    assert body["message"] == REFUSED_MESSAGE
    assert body["problems"] == [DUPLICATE_ROW_8, NOT_AN_AMOUNT_ROW_9]  # no field name
    assert client.get("/api/status").json()["problems"] == body["problems"]
    for text in (body["message"], *body["problems"]):
        assert forbidden_in(text) == [], text


def test_an_unbalanced_workbook_is_refused_by_currency(client: TestClient, tmp_path: Path) -> None:
    accounts = (("512", "Bank", 100, 0), ("101", "Capital", 0, 90))
    path = save(workbook({"TB": tb_rows(accounts=accounts), "N": NOTES}), tmp_path / "tb.xlsx")
    reply = upload(client, path, sheet="TB", **CONFIRMED)
    assert reply.status_code == 422
    assert reply.json()["problems"] == [
        'Worksheet "TB": the debits do not equal the credits in USD.'
    ]


# --- the form -----------------------------------------------------------------------------------


def test_the_form_carries_the_confirmed_columns_into_the_import_options() -> None:
    form = UploadForm.model_validate(
        {
            **FIELDS,
            "sheet": "TB",
            "header_row": "4",
            "col_code": "0",
            "col_name": "2",
            "col_balance": "5",
            "col_currency": "6",
            "balance_sign": "credit_positive",
        }
    )
    assert form.columns == {"code": 0, "name": 2, "balance": 5, "currency": 6}
    options = form.ingest_options()
    assert (options.sheet, options.header_row, options.balance_sign) == ("TB", 4, "credit_positive")
    assert options.columns == form.columns
    plain = UploadForm.model_validate(FIELDS)
    assert plain.columns is None
    assert plain.ingest_options().header_row is None
    assert plain.ingest_options().currency == "USD"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("col_code", "-1"),
        ("col_debit", "100"),
        ("col_name", "B"),
        ("header_row", "0"),
        ("header_row", "20001"),
        ("balance_sign", "positive"),
        ("col_opening", "3"),
    ],
)
def test_a_wrong_column_choice_never_reaches_the_file(
    client: TestClient, pipeline: RecordingPipeline, tmp_path: Path, field: str, value: str
) -> None:
    reply = upload(client, multi_sheet(tmp_path / "client.xlsx"), **{field: value})
    assert reply.status_code == 422
    assert reply.json()["detail"] == f"invalid form: {field}"
    assert pipeline.paths == []
