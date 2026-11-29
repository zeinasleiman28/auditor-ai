"""A client the firm has signed off before (increment 7, step 5): the start screen offers it,
the review says which lines are the same as last period, and a saved-mappings file that cannot
be read is the accountant's decision, with "stop" as the default. Synthetic data only."""

import secrets
import threading
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from test_web_app import approve_everything, make_session, make_state
from test_web_continue import SamplePipeline, opened, start
from test_web_resume import IFRS, TRUTH
from test_web_upload import upload, wait_for

from auditor_ai.domain import TrialBalance
from auditor_ai.ingest import IngestResult
from auditor_ai.review import ReleaseStore
from auditor_ai.review.progress import FILE_NAME, ProgressStore
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import wording
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.state import LastPeriodUnreadableError, UploadForm, Workspace

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
SMALL = FIXTURES / "tb_small_usd.csv"


def sign_off(client: TestClient) -> None:
    approve_everything(client)
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text


# --- known clients on the start screen ---------------------------------------------------------


def test_no_client_is_known_before_the_first_sign_off(tmp_path: Path) -> None:
    store = ReleaseStore(tmp_path / "private" / "releases")
    assert store.clients() == []
    _, client = opened(tmp_path)
    assert client.get("/api/status").json()["clients"] == []


def test_a_signed_client_is_offered_on_the_start_screen(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    start(client)
    assert client.get("/api/status").json()["clients"] == []  # only shown on the start screen
    sign_off(client)
    assert client.post("/api/new").status_code == 200
    assert client.get("/api/status").json()["clients"] == [
        {
            "client_id": "sample_sal",
            "entity": "Sample Trading SAL",
            "period_end": "2025-12-31",
            "currency": "USD",
        }
    ]
    assert ReleaseStore(tmp_path / "private" / "releases").clients() == ["sample_sal"]


def test_a_client_whose_last_statements_cannot_be_read_is_listed_by_its_code(
    tmp_path: Path,
) -> None:
    """The list is a convenience; the review itself says what is wrong with the file."""
    _, client = opened(tmp_path)
    start(client)
    sign_off(client)
    assert client.post("/api/new").status_code == 200
    releases = tmp_path / "private" / "releases"
    statements = releases / "sample_sal" / "2025-12-31" / "2025-12-31.statements.json"
    assert statements.is_file()  # the file really is damaged
    statements.write_text("{", encoding="utf-8")
    (releases / "not a client id").mkdir()  # a stray folder is not a client
    (releases / "empty_client").mkdir()  # nothing signed there
    assert client.get("/api/status").json()["clients"] == [
        {"client_id": "sample_sal", "entity": "", "period_end": "2025-12-31", "currency": ""}
    ]


# --- the rows say what changed since last period -----------------------------------------------


def test_rows_carry_the_last_period_mark_through_the_api(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    assert {r["period_mark"] for r in client.get("/api/queue").json()["rows"]} == {None}
    state.last_lines = dict(sample_truth)
    rows = {r["code"]: r for r in client.get("/api/queue").json()["rows"]}
    assert rows["411"]["period_mark"] == "Same as last period"
    assert rows["701"]["period_mark"] == "Changed since last period"  # suggested to cash
    assert rows["531"]["period_mark"] is None  # no suggestion yet
    assert client.get("/api/accounts/411").json()["row"]["period_mark"] == "Same as last period"
    assert wording.SAME_AS_LAST_PERIOD == "Same as last period"
    assert wording.CHANGED_SINCE_LAST_PERIOD == "Changed since last period"


# --- last period's choices cannot be read ------------------------------------------------------


class DamagedLastPeriod(SamplePipeline):
    """The client's saved mappings exist and cannot be read; without them the review builds."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.asked_without = 0
        self.hold = threading.Event()
        self.hold.set()

    def review(self, form: UploadForm, result: IngestResult, *, token: str, progress: Any) -> Any:
        raise LastPeriodUnreadableError from ValueError("SENTINELPATH mappings/sample_sal")

    def review_without_last_period(
        self, form: UploadForm, result: IngestResult, *, token: str, progress: Any
    ) -> AppState:
        self.asked_without += 1
        self.hold.wait(timeout=10)
        return self._state(make_session(result.trial_balance, dict(TRUTH), IFRS), token)


def damaged(folder: Path) -> tuple[Workspace, TestClient, DamagedLastPeriod]:
    pipeline = DamagedLastPeriod(folder)
    workspace = Workspace(
        token=secrets.token_urlsafe(32),
        pipeline=pipeline,
        saves_to=ProgressStore(folder / "private" / FILE_NAME),
    )
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    return workspace, client, pipeline


def test_an_unreadable_saved_mappings_file_stops_and_says_which_client(
    tmp_path: Path, capsys: Any
) -> None:
    workspace, client, pipeline = damaged(tmp_path)
    assert upload(client, SMALL.read_bytes()).status_code == 200
    status = wait_for(client, "failed")
    assert status["message"] == (
        "Last period's choices for client sample_sal could not be read. You can stop here and "
        "ask for help, or continue without them: every account is then checked as a new account."
    )
    assert status["can_continue_without_last_period"] is True
    assert status["problems"] == []
    assert workspace.state is None  # stopped: the default
    assert pipeline.asked_without == 0  # nothing continues without the accountant's click
    logged = capsys.readouterr().err
    assert "last_period_unreadable: ValueError" in logged
    assert "SENTINELPATH" not in logged
    assert "sample_sal" not in logged


def test_continuing_without_them_is_the_accountants_click_and_is_recorded(tmp_path: Path) -> None:
    workspace, client, pipeline = damaged(tmp_path)
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "failed")
    pipeline.hold.clear()
    going = client.post("/api/upload/continue-without-last-period")
    assert going.status_code == 200, going.text
    assert going.json()["phase"] == "working"
    assert going.json()["can_continue_without_last_period"] is False
    again = client.post("/api/upload/continue-without-last-period")  # a double click
    assert again.status_code == 409
    pipeline.hold.set()
    ready = wait_for(client, "ready")
    assert ready["can_continue_without_last_period"] is False
    assert pipeline.asked_without == 1
    (event,) = client.get("/api/events").json()
    assert (event["action"], event["code"], event["who"]) == ("without-last-period", "", "Zeina")
    assert event["label"] == "Continued without last period's choices"
    assert workspace.saves_to is not None
    assert [e.action for e in workspace.saves_to.load().events] == ["without-last-period"]
    assert {r["period_mark"] for r in client.get("/api/queue").json()["rows"]} == {None}


def test_stopping_is_just_starting_again_and_nothing_waits_any_more(tmp_path: Path) -> None:
    workspace, client, _ = damaged(tmp_path)
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "failed")
    assert upload(client, SMALL.read_bytes()).status_code == 200  # the accountant tries again
    status = wait_for(client, "failed")
    assert status["can_continue_without_last_period"] is True  # for this upload, not the last
    workspace.fail("something else")  # any other failure clears the offer
    assert client.get("/api/status").json()["can_continue_without_last_period"] is False
    refused = client.post("/api/upload/continue-without-last-period")
    assert refused.status_code == 409
    assert "Choose the trial balance file again" in refused.json()["message"]


def test_nothing_waits_on_a_fresh_start(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    assert client.get("/api/status").json()["can_continue_without_last_period"] is False
    assert client.post("/api/upload/continue-without-last-period").status_code == 409


def test_a_review_continued_without_them_resumes_without_them(tmp_path: Path) -> None:
    """The saved review remembers the choice: the resume replays it and changes no decision."""
    _, client, _ = damaged(tmp_path)
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "failed")
    assert client.post("/api/upload/continue-without-last-period").status_code == 200
    wait_for(client, "ready")
    assert client.post("/api/accounts/411/decision", json={"action": "approve"}).status_code == 200
    _, later = opened(tmp_path)
    assert later.post("/api/saved-review/continue").status_code == 200
    assert [e["action"] for e in later.get("/api/events").json()] == [
        "without-last-period",
        "approve",
        "resume",
    ]
