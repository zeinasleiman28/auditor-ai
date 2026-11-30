"""The upload path (increment 6): the server starts with no trial balance, the accountant
uploads one, and the review session is built from it off the request thread.

A ``FakePipeline`` stands in for the command line's pipeline: ``read`` is the real ingest
(so the file checks are the real ones) and ``review`` returns a canned ``AppState``."""

import asyncio
import contextlib
import io
import json
import re
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from test_web_app import ROUTES, make_session, make_state

from auditor_ai.config import get_settings
from auditor_ai.domain import TrialBalance
from auditor_ai.ingest import IngestResult, load_trial_balance
from auditor_ai.ingest import reader as reader_module
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import state as state_module
from auditor_ai.web import wording
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.state import Phase, UploadForm, Workspace, display_name

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
SMALL = FIXTURES / "tb_small_usd.csv"
FIELDS = {
    "file_name": "tb_small_usd.csv",
    "entity": "Sample Trading SAL",
    "period_start": "2025-01-01",
    "period_end": "2025-12-31",
    "currency": "USD",
    "client_id": "sample_sal",
    "reviewer": "Zeina",
}
FILE_FIELDS = {"file_name": "tb_small_usd.csv"}
"""What travels with the file. The rest of ``FIELDS`` is the open engagement's (ADR 0013)."""
ENGAGEMENT_KEYS = ("entity", "period_start", "period_end", "currency", "client_id", "reviewer")
OCTETS = {"Content-Type": "application/octet-stream"}
SENTINEL_NAME = "SENTINELFILE"


class FakePipeline:
    """Real ingest, canned review. Records every path ``read`` saw and can block ``review``."""

    def __init__(self, state: AppState, *, hold: threading.Event | None = None) -> None:
        self.state = state
        self.hold = hold
        self.paths: list[Path] = []
        self.forms: list[UploadForm] = []
        self.existed: list[bool] = []
        self.progress: Callable[[int, int], None] | None = None
        self.raise_in_review: Exception | None = None
        self.raise_in_read: Exception | None = None

    def read(self, form: UploadForm, path: Path) -> IngestResult:
        self.paths.append(path)
        self.forms.append(form)
        self.existed.append(path.is_file())
        if self.raise_in_read is not None:
            raise self.raise_in_read
        return load_trial_balance(
            path,
            entity=form.entity,
            period_start=form.period_start,
            period_end=form.period_end,
            options=form.ingest_options(),  # as the real pipeline: every field of the form
        )

    def review(
        self,
        form: UploadForm,
        result: IngestResult,
        *,
        token: str,
        progress: Callable[[int, int], None],
    ) -> AppState:
        self.progress = progress
        progress(5, 19)
        if self.hold is not None:
            self.hold.wait(timeout=10)
        if self.raise_in_review is not None:
            raise self.raise_in_review
        self.state.token = token
        return self.state


@pytest.fixture
def canned(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> AppState:
    return make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)


@pytest.fixture
def pipeline(canned: AppState) -> FakePipeline:
    return FakePipeline(canned)


@pytest.fixture
def workspace(pipeline: FakePipeline) -> Workspace:
    return Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline)


@pytest.fixture
def client(workspace: Workspace) -> TestClient:
    return TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})


def open_engagement(client: TestClient, **details: str) -> None:
    """Open the sample engagement (``FIELDS``, with ``details`` changed) unless one is open
    or waiting, or this run has no Home: the trial balance is imported inside it."""
    status = client.get("/api/status").json()
    if status["engagement"] is not None or status["saved"] is not None or not status["has_home"]:
        return
    chosen = {**FIELDS, **details}
    opened = client.post(
        "/api/engagement/open",
        json={
            "client_code": chosen["client_id"],
            "entity": chosen["entity"],
            "period_start": chosen["period_start"],
            "period_end": chosen["period_end"],
            "currency": chosen["currency"],
            "prepared_by": chosen["reviewer"],
        },
    )
    assert opened.status_code == 200, opened.text


def upload(client: TestClient, data: bytes, **fields: str) -> Any:
    """Import ``data`` inside the open engagement, opening the sample one first if needed.
    A field that is the engagement's (the client, the period, ...) goes to the engagement."""
    details = {key: fields.pop(key) for key in ENGAGEMENT_KEYS if key in fields}
    with contextlib.suppress(AssertionError):  # refused: the import below then says so
        open_engagement(client, **details)
    return client.post(
        "/api/upload", params={**FILE_FIELDS, **fields}, content=data, headers=OCTETS
    )


def wait_for(client: TestClient, phase: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status: dict[str, Any] = client.get("/api/status").json()
        if status["phase"] == phase:
            return status
        time.sleep(0.02)
    raise AssertionError(f"the workspace never reached {phase!r}: {status}")


# --- the start state ----------------------------------------------------------------------------


def test_status_starts_empty_and_names_the_app(client: TestClient) -> None:
    status = client.get("/api/status").json()
    assert status["phase"] == "empty"
    assert status["app_name"] == get_settings().app_name
    assert (status["done"], status["total"], status["message"], status["problems"]) == (
        0,
        0,
        "",
        [],
    )


def test_the_start_screen_is_told_what_is_missing_before_any_upload(
    pipeline: FakePipeline,
) -> None:
    """Increment 7, step 7: the AI program not answering, the AI not downloaded, the private
    folder not writable. Each is a plain sentence with the step of the setup guide to do and
    "Check again"; asking again asks the machine again."""
    from test_web_ui_words import forbidden_in  # noqa: PLC0415 (the shared word list)

    found = ["folder_not_writable", "ai_not_answering", "ai_not_installed"]
    workspace = Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline, setup=lambda: found)
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    status = client.get("/api/status").json()
    assert status["phase"] == "empty"
    assert status["setup"] == [wording.SETUP_MESSAGES[kind] for kind in found]
    assert len(set(status["setup"])) == 3
    for message in status["setup"]:
        assert "Check again" in message
        assert "of the setup guide" in message
        assert forbidden_in(message) == [], message
    found.clear()  # fixed
    assert client.get("/api/status").json()["setup"] == []


def test_nothing_is_checked_while_a_review_is_open_or_when_no_check_is_given(
    canned: AppState, client: TestClient
) -> None:
    def never() -> list[str]:
        raise AssertionError("the machine is not checked while a review is open")

    opened = Workspace.ready(canned)
    opened.setup = never
    busy = TestClient(create_app(opened), headers={TOKEN_HEADER: opened.token})
    assert busy.get("/api/status").json()["setup"] == []
    assert client.get("/api/status").json()["setup"] == []  # a workspace with no check at all


def test_each_setup_message_names_a_step_that_exists_in_the_setup_guide() -> None:
    deployment = (Path(__file__).parents[2] / "docs" / "firm-deployment.md").read_text(
        encoding="utf-8"
    )
    steps = {
        "ai_not_answering": (2, "Install Ollama"),
        "ai_not_installed": (3, "Pull the model"),
        "folder_not_writable": (8, "Put the client's export"),
    }
    # The online AI's key is not a step of the guide: it is for demonstrations on made-up data.
    assert set(steps) == set(wording.SETUP_MESSAGES) - {"ai_key_missing"}
    for kind, (step, heading) in steps.items():
        assert f"step {step} of the setup guide" in wording.SETUP_MESSAGES[kind], kind
        assert re.search(rf"^{step}\. \*\*{re.escape(heading)}", deployment, re.M), kind


def test_every_review_route_is_409_with_a_plain_message_before_a_trial_balance(
    client: TestClient,
) -> None:
    for method, path, body in ROUTES:
        workspace_routes = ("/api/status", "/api/new")
        start_screen = (
            "/api/saved-review/",
            "/api/upload",
            "/api/history",
            "/api/home",
            "/api/engagement/",
            "/api/trial-balance/",
            "/api/engagement-file",
        )
        if path in workspace_routes or path.startswith(start_screen):
            continue  # the workspace's own routes: they are for the start screen
        reply = client.request(method, path, json=body)
        assert reply.status_code == 409, (path, reply.text)
        assert reply.json()["detail"] == "no trial balance is open"
        assert "Open Data and import it first." in reply.json()["message"]


def test_upload_is_409_once_a_trial_balance_is_open(canned: AppState) -> None:
    """``serve FILE`` built the session before the server started: the workspace is ready."""
    client = TestClient(create_app(canned), headers={TOKEN_HEADER: canned.token})
    assert client.get("/api/status").json()["phase"] == "ready"
    reply = upload(client, SMALL.read_bytes())
    assert reply.status_code == 409
    assert reply.json()["detail"] == "a trial balance is already open"
    assert client.get("/api/engagement").status_code == 200


# --- the upload ---------------------------------------------------------------------------------


def test_a_good_file_is_read_and_the_review_is_built_off_the_request(
    client: TestClient, pipeline: FakePipeline, canned: AppState
) -> None:
    reply = upload(client, SMALL.read_bytes())
    assert reply.status_code == 200, reply.text
    assert reply.json()["phase"] in ("working", "ready")
    status = wait_for(client, "ready")
    assert status["file_name"] == "tb_small_usd.csv"
    assert (status["done"], status["total"]) == (19, 19)
    assert client.get("/api/engagement").json()["entity"] == "Sample Trading SAL"
    assert pipeline.forms[0].client_id == "sample_sal"
    assert pipeline.forms[0].reviewer == "Zeina"
    assert canned.token == client.headers[TOKEN_HEADER]


def test_progress_is_shown_while_working_and_a_second_upload_is_refused(
    canned: AppState,
) -> None:
    hold = threading.Event()
    pipeline = FakePipeline(canned, hold=hold)
    workspace = Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline)
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    try:
        assert upload(client, SMALL.read_bytes()).status_code == 200
        status = wait_for(client, "working")
        assert (status["done"], status["total"]) == (5, 19)
        again = upload(client, SMALL.read_bytes())
        assert again.status_code == 409
        assert again.json()["detail"] == "a trial balance is being prepared"
        assert client.get("/api/queue").status_code == 409
    finally:
        hold.set()
    wait_for(client, "ready")
    third = upload(client, SMALL.read_bytes())
    assert third.status_code == 409
    assert third.json()["detail"] == "a trial balance is already open"
    assert len(pipeline.paths) == 1


def test_the_temporary_file_is_gone_after_success_and_after_failure(
    client: TestClient, pipeline: FakePipeline
) -> None:
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "ready")
    assert pipeline.existed == [True]
    assert not pipeline.paths[0].exists()
    assert not pipeline.paths[0].parent.exists()
    failed = Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline)
    client2 = TestClient(create_app(failed), headers={TOKEN_HEADER: failed.token})
    assert upload(client2, (FIXTURES / "tb_unbalanced.csv").read_bytes()).status_code == 422
    assert pipeline.existed == [True, True]
    assert not pipeline.paths[1].exists()
    assert not pipeline.paths[1].parent.exists()


@pytest.mark.parametrize(
    "name", ["tb.xlsm", "tb.pdf", "tb", "tb.csv.exe", "tb.CSV.", "tb.xlsx/..", "tb.xls.txt"]
)
def test_a_wrong_extension_is_refused_before_anything_is_written(
    client: TestClient, pipeline: FakePipeline, name: str
) -> None:
    reply = upload(client, SMALL.read_bytes(), file_name=name)
    assert reply.status_code == 422
    assert reply.json()["detail"] == "unsupported file type"
    assert reply.json()["message"] == "Choose a .csv, .xlsx or .xls file."
    assert pipeline.paths == []
    assert client.get("/api/status").json()["phase"] == "empty"


def test_a_wrong_content_type_is_refused(client: TestClient, pipeline: FakePipeline) -> None:
    open_engagement(client)
    reply = client.post(
        "/api/upload", params=FILE_FIELDS, content=b"a,b", headers={"Content-Type": "text/csv"}
    )
    assert reply.status_code == 415
    assert reply.json()["detail"] == "unsupported media type"
    assert pipeline.paths == []


def test_a_bad_form_names_the_field_and_never_the_value(
    client: TestClient, pipeline: FakePipeline
) -> None:
    open_engagement(client)
    missing = client.post("/api/upload", params={}, content=b"", headers=OCTETS)
    assert missing.status_code == 422
    assert "file_name" in missing.json()["detail"]
    bad_format = upload(client, b"", number_format="SENTINEL 1'234")
    assert bad_format.status_code == 422
    assert "number_format" in bad_format.json()["detail"]
    assert "SENTINEL" not in bad_format.text
    extra = client.post(
        "/api/upload", params={**FILE_FIELDS, "mappings": "x.yaml"}, content=b"", headers=OCTETS
    )
    assert extra.status_code == 422
    assert pipeline.paths == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("entity", "Another Client SARL"),
        ("client_id", "another-client"),
        ("period_start", "2024-01-01"),
        ("period_end", "2024-12-31"),
        ("currency", "LBP"),
        ("reviewer", "Somebody Else"),
    ],
)
def test_the_import_never_takes_the_engagements_details_from_the_request(
    client: TestClient, pipeline: FakePipeline, field: str, value: str
) -> None:
    """ADR 0013: the client, the period, the currency and the preparer are the open
    engagement's. Sent with the file they are an unknown field, and the file is refused."""
    open_engagement(client)
    reply = client.post(
        "/api/upload",
        params={**FILE_FIELDS, field: value},
        content=SMALL.read_bytes(),
        headers=OCTETS,
    )
    assert reply.status_code == 422
    assert reply.json()["detail"] == f"invalid form: {field}"
    assert value not in reply.text
    assert pipeline.paths == []  # nothing was written, nothing was read


def test_the_import_reads_its_client_and_period_from_the_open_engagement(
    client: TestClient, pipeline: FakePipeline
) -> None:
    open_engagement(
        client,
        entity="Cedar Stores SARL",
        client_id="cedar",
        period_start="2024-07-01",
        period_end="2025-06-30",
        currency="USD",
        reviewer="Maya",
    )
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "ready")
    (form,) = pipeline.forms
    assert (form.entity, form.client_id, form.reviewer, form.currency) == (
        "Cedar Stores SARL",
        "cedar",
        "Maya",
        "USD",
    )
    assert (form.period_start.isoformat(), form.period_end.isoformat()) == (
        "2024-07-01",
        "2025-06-30",
    )
    assert form.file_name == "tb_small_usd.csv"


def test_an_import_with_no_engagement_open_is_refused_in_plain_words(
    client: TestClient, pipeline: FakePipeline
) -> None:
    refused = client.post(
        "/api/upload", params=FILE_FIELDS, content=SMALL.read_bytes(), headers=OCTETS
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == "no engagement is open"
    assert refused.json()["message"] == (
        "No engagement is open, so there is nowhere to import this file. Go to Home, choose "
        "New engagement, then import the trial balance inside it."
    )
    looked = client.post(
        "/api/upload/preview", params=FILE_FIELDS, content=SMALL.read_bytes(), headers=OCTETS
    )
    assert (looked.status_code, looked.json()["detail"]) == (409, "no engagement is open")
    assert pipeline.paths == []
    assert client.get("/api/status").json()["phase"] == "empty"  # nothing was started


@pytest.mark.parametrize(
    "name",
    [
        r"..\..\evil.csv",
        "/etc/passwd.csv",
        r"C:\Users\someone\tb.csv",
        "\u202eevil\u202c.csv",
        "tb\u200b.csv",
        "a" * 300 + ".csv",
    ],
)
def test_the_file_name_never_becomes_a_path(
    client: TestClient, pipeline: FakePipeline, name: str
) -> None:
    reply = upload(client, SMALL.read_bytes(), file_name=name)
    assert reply.status_code == 200, reply.text
    wait_for(client, "ready")
    (path,) = pipeline.paths
    assert path.name == "upload.csv"
    assert not path.exists()
    shown = client.get("/api/status").json()["file_name"]
    assert re.search(r"[\\/:]", shown) is None
    assert "\u202e" not in shown
    assert "\u200b" not in shown
    assert len(shown) <= 80
    assert shown.endswith(".csv")


def test_display_name_keeps_only_a_short_clean_tail() -> None:
    assert display_name(r"C:\Users\x\Trial Balance 2025.xlsx") == "Trial Balance 2025.xlsx"
    assert display_name("\u202e\u0000  \t ") == "trial balance"
    assert display_name("ميزان المراجعة.csv") == "ميزان المراجعة.csv"
    long = display_name("a" * 300 + ".xlsx")
    assert len(long) <= 80
    assert long.endswith("….xlsx")
    assert display_name("b" * 300) == "b" * 80  # no extension to keep


def test_an_unbalanced_tb_is_refused_with_a_plain_message_and_the_row_problems(
    client: TestClient,
) -> None:
    reply = upload(client, (FIXTURES / "tb_unbalanced.csv").read_bytes())
    assert reply.status_code == 422
    body = reply.json()
    assert body["detail"] == "the file was refused"
    assert "could not be read as a trial balance" in body["message"]
    assert body["problems"] == ["The debits do not equal the credits in USD."]
    status = client.get("/api/status").json()
    assert status["phase"] == "failed"
    assert status["problems"] == body["problems"]
    assert status["message"] == body["message"]
    # A failed upload leaves the start screen open for another file.
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "ready")


def test_an_unreadable_amount_names_its_row(client: TestClient) -> None:
    text = "account code,account name,debit,credit\n512,Bank,abc,0\n101,Capital,0,10\n"
    reply = upload(client, text.encode("utf-8"))
    assert reply.status_code == 422
    assert reply.json()["problems"][0].startswith("Row 2: the debit is not an amount")


def test_a_zip_bomb_is_refused(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.append(["Code", "Name", "Debit", "Credit"])
    sheet.append(["512", "Bank", 100, None])
    sheet.append(["101", "Capital", None, 100])
    path = tmp_path / "tb.xlsx"
    book.save(path)
    monkeypatch.setattr(reader_module, "MAX_UNCOMPRESSED_BYTES", 100)
    reply = upload(client, path.read_bytes(), file_name="tb.xlsx")
    assert reply.status_code == 422
    assert any("expands to" in p for p in reply.json()["problems"])
    assert client.get("/api/status").json()["phase"] == "failed"


def asgi_post(app: Any, token: str, chunks: list[bytes], content_length: int) -> tuple[int, Any]:
    """POST /api/upload straight into the ASGI app with a Content-Length that lies."""
    query = "&".join(f"{k}={v}" for k, v in FILE_FIELDS.items()).replace(" ", "%20")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/upload",
        "raw_path": b"/api/upload",
        "query_string": query.encode(),
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/octet-stream"),
            (b"content-length", str(content_length).encode()),
            (TOKEN_HEADER.lower().encode(), token.encode()),
        ],
        "client": ("127.0.0.1", 1234),
        "server": ("127.0.0.1", 80),
    }
    pending = [{"type": "http.request", "body": c, "more_body": True} for c in chunks]
    pending.append({"type": "http.request", "body": b"", "more_body": False})
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return pending.pop(0)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, json.loads(body)


def test_the_body_stops_at_the_cap_whatever_content_length_says(
    workspace: Workspace, pipeline: FakePipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader_module, "MAX_FILE_BYTES", 1000)
    app = create_app(workspace)
    open_engagement(TestClient(app, headers={TOKEN_HEADER: workspace.token}))
    chunks = [b"x" * 400, b"x" * 400, b"x" * 201, b"never read"]
    status, body = asgi_post(app, workspace.token, chunks, content_length=10)
    assert status == 413
    assert body["detail"] == "file too large"
    assert "larger than" in body["message"]
    assert pipeline.paths == []  # nothing was written or read
    assert workspace.status().phase is Phase.FAILED
    assert chunks[-1] == b"never read"  # the fourth chunk was never requested
    exactly, _ = asgi_post(
        app, workspace.token, [b"x" * 1000], content_length=1000
    )  # at the cap: read, then refused by ingest as not a trial balance (422), not as too large
    assert exactly == 422


def test_a_failing_review_ends_failed_with_a_plain_message_and_logs_only_the_class(
    canned: AppState,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    pipeline = FakePipeline(canned)
    pipeline.raise_in_review = RuntimeError(f"{SENTINEL_NAME} 987654.321 leaked")
    workspace = Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline)
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    assert upload(client, SMALL.read_bytes(), file_name=f"{SENTINEL_NAME}.csv").status_code == 200
    status = wait_for(client, "failed")
    assert "Something went wrong" in status["message"]
    assert SENTINEL_NAME not in status["message"]
    assert "987654" not in status["message"]
    assert status["problems"] == []
    logged = capsys.readouterr().err
    records = [json.loads(line) for line in logged.splitlines() if line.startswith("{")]
    (event,) = [r["event"] for r in records]
    assert event.startswith("review_failed: RuntimeError\n")
    assert 'File "' in event  # where it failed: code frames, never a value
    assert "raise_in_review" in event or "review" in event
    assert SENTINEL_NAME not in logged
    assert "987654" not in logged
    assert "Sample Trading" not in logged
    # The start screen is open again.
    assert upload(client, SMALL.read_bytes()).status_code == 200


def test_a_failure_is_logged_before_the_phase_turns_failed(
    canned: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever sees ``failed`` may read the log at once, so the line must already be there
    (the review runs on its own thread; failure-matrix row 59)."""
    pipeline = FakePipeline(canned)
    pipeline.raise_in_review = RuntimeError("boom")
    workspace = Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline)
    seen: list[tuple[str, Phase]] = []
    monkeypatch.setattr(
        state_module, "log_failure", lambda event, exc, **_: seen.append((event, workspace.phase))
    )
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "failed")
    assert seen == [("review_failed", Phase.WORKING)]


def test_a_read_that_breaks_for_another_reason_is_500_with_the_plain_message(
    canned: AppState, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    pipeline = FakePipeline(canned)
    pipeline.raise_in_read = OSError(f"{SENTINEL_NAME} disk gone")
    workspace = Workspace(token=secrets.token_urlsafe(32), pipeline=pipeline)
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    reply = upload(client, SMALL.read_bytes(), file_name=f"{SENTINEL_NAME}.csv")
    assert reply.status_code == 500
    assert reply.json()["detail"] == "preparing the review failed"
    assert "Something went wrong" in reply.json()["message"]
    assert reply.json()["problems"] == []
    assert SENTINEL_NAME not in reply.text
    assert not pipeline.paths[0].parent.exists()  # the temporary folder is gone
    status = client.get("/api/status").json()
    assert (status["phase"], status["problems"]) == ("failed", [])
    logged = capsys.readouterr().err
    assert "read_failed: OSError" in logged
    assert 'File \\"' in logged  # the frames, JSON-escaped, on the same log line
    assert SENTINEL_NAME not in logged


def test_nothing_from_a_refused_file_reaches_the_log(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    text = f"account code,account name,debit,credit\n999123,{SENTINEL_NAME},987654.321,0\n"
    reply = upload(client, text.encode("utf-8"), file_name=f"{SENTINEL_NAME}.csv")
    assert reply.status_code == 422
    logged = capsys.readouterr().err
    records = [json.loads(line) for line in logged.splitlines() if line.startswith("{")]
    assert [r["event"] for r in records] == ["ingest_refused: IngestError"]  # no frames: not a bug
    for value in (SENTINEL_NAME, "999123", "987654"):
        assert value not in logged
        assert value not in reply.json()["message"]


def test_workspace_claim_is_atomic_and_fail_resets_the_file(canned: AppState) -> None:
    workspace = Workspace(token="t", pipeline=FakePipeline(canned))  # noqa: S106 (a test token)
    assert workspace.claim("a.csv") is True
    assert workspace.claim("b.csv") is False  # working
    workspace.progress(3, 9)
    assert (workspace.status().done, workspace.status().total) == (3, 9)
    workspace.fail("plain", ("row 2: x",))
    assert workspace.status().phase is Phase.FAILED
    assert workspace.claim("c.csv") is True  # failed may be retried
    workspace.finish(canned)
    assert workspace.status().phase is Phase.READY
    assert workspace.claim("d.csv") is False
    without_pipeline = Workspace.ready(canned)
    assert without_pipeline.claim("e.csv") is False
    assert without_pipeline.token == canned.token


def test_upload_form_accepts_only_the_cli_file_options() -> None:
    form = UploadForm.model_validate({**FIELDS, "number_format": "1 234,50", "encoding": "cp1256"})
    assert form.number_format == "1 234,50"
    assert form.detect_parent_accounts is True
    with pytest.raises(ValueError, match="number_format"):
        UploadForm.model_validate({**FIELDS, "number_format": "1'234.50"})
    with pytest.raises(ValueError, match="encoding"):
        UploadForm.model_validate({**FIELDS, "encoding": "latin-1"})
    assert form.extension == ".csv"
    assert UploadForm.model_validate({**FIELDS, "file_name": "tb.XLSX"}).extension == ".xlsx"
    assert UploadForm.model_validate({**FIELDS, "file_name": "tb.xlsm"}).extension is None


def test_the_working_message_is_sent_as_json_with_the_same_security_headers(
    client: TestClient,
) -> None:
    reply = client.get("/api/status")
    assert reply.headers["Cache-Control"] == "no-store"
    assert reply.headers["Content-Security-Policy"] == "default-src 'self'; frame-ancestors 'none'"


def test_the_page_is_served_without_a_token_in_every_phase(workspace: Workspace) -> None:
    bare = TestClient(create_app(workspace))
    assert bare.get("/").status_code == 200
    assert bare.get("/api/status").status_code == 401


def _unused(_: io.StringIO) -> None:  # pragma: no cover (keeps the import list honest)
    pass
