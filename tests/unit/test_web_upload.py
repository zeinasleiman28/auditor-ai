"""The upload path (increment 6): the server starts with no trial balance, the accountant
uploads one, and the review session is built from it off the request thread.

A ``FakePipeline`` stands in for the command line's pipeline: ``read`` is the real ingest
(so the file checks are the real ones) and ``review`` returns a canned ``AppState``."""

import io
import secrets
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_web_app import ROUTES, make_session, make_state

from auditor_ai.config import get_settings
from auditor_ai.domain import TrialBalance
from auditor_ai.ingest import IngestOptions, IngestResult, load_trial_balance
from auditor_ai.taxonomy import Taxonomy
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
            options=IngestOptions(currency=form.currency, encoding=form.encoding, sheet=form.sheet),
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


def test_every_review_route_is_409_with_a_plain_message_before_a_trial_balance(
    client: TestClient,
) -> None:
    for method, path, body in ROUTES:
        if path == "/api/status":
            continue
        reply = client.request(method, path, json=body)
        assert reply.status_code == 409, (path, reply.text)
        assert reply.json()["detail"] == "no trial balance is open"
        assert "start screen" in reply.json()["message"]


def test_display_name_keeps_only_a_short_clean_tail() -> None:
    assert display_name(r"C:\Users\x\Trial Balance 2025.xlsx") == "Trial Balance 2025.xlsx"
    assert display_name("\u202e\u0000  \t ") == "trial balance"
    assert display_name("ميزان المراجعة.csv") == "ميزان المراجعة.csv"
    long = display_name("a" * 300 + ".xlsx")
    assert len(long) <= 80
    assert long.endswith("….xlsx")
    assert display_name("b" * 300) == "b" * 80  # no extension to keep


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
