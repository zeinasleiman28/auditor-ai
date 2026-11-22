"""Continue or discard an unfinished review from the start screen (increment 7, step 3).

"Closing the program" is a new workspace over the same scratch private folder: a new key, no
review in memory, the saved file still on disk. Synthetic data only."""

import json
import secrets
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_review_progress import tampered_status, unknown_version, wrong_hash
from test_web_app import approve_everything, make_session, make_state
from test_web_resume import IFRS, RULES, SMALL, TRUTH, prior_year
from test_web_upload import upload, wait_for

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.ingest import IngestOptions, IngestResult, load_trial_balance
from auditor_ai.review import ReleaseStore, ReviewSession
from auditor_ai.review.progress import FILE_NAME, ProgressStore, SavedReview
from auditor_ai.statements import PriorYear
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import wording
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.state import UNREADABLE_MESSAGE, UploadForm, Workspace

SENTINELS = ("Sample Trading", "Merchandise inventory", "125000", "tb_small_usd")
"""An entity, an account name, an amount and the file name of the saved review: never logged."""


class SamplePipeline:
    """Real ingest; the review and the resume build the sample session the other tests use."""

    def __init__(self, folder: Path, prior: PriorYear | None = None) -> None:
        self.folder = folder
        self.prior = prior
        self.fail_resume: Exception | None = None

    def read(self, form: UploadForm, path: Path) -> IngestResult:
        return load_trial_balance(
            path,
            entity=form.entity,
            period_start=form.period_start,
            period_end=form.period_end,
            options=IngestOptions(currency=form.currency),
        )

    def review(self, form: UploadForm, result: IngestResult, *, token: str, progress: Any) -> Any:
        session = make_session(result.trial_balance, dict(TRUTH), IFRS, self.prior)
        return self._state(session, token)

    def resume(self, saved: SavedReview, *, token: str) -> AppState:
        if self.fail_resume is not None:
            raise self.fail_resume
        session = ReviewSession(
            saved.tb,
            list(saved.proposals),
            IFRS,
            reviewer=saved.reviewer,
            client_id=saved.client_id,
            prior=self.prior,
            abstained=dict(saved.abstained),
            rules=RULES,
        )
        return self._state(session, token)

    def _state(self, session: ReviewSession, token: str) -> AppState:
        state = make_state(session, IFRS, self.folder)
        state.token = token
        return state


def opened(folder: Path, prior: PriorYear | None = None) -> tuple[Workspace, TestClient]:
    """The program started (again) over ``folder``: a new key, nothing in memory."""
    workspace = Workspace(
        token=secrets.token_urlsafe(32),
        pipeline=SamplePipeline(folder, prior),
        saves_to=ProgressStore(folder / "private" / FILE_NAME),
        releases=ReleaseStore(folder / "private" / "releases"),
    )
    return workspace, TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})


def start(client: TestClient) -> None:
    assert upload(client, SMALL.read_bytes()).status_code == 200
    wait_for(client, "ready")


def approve(client: TestClient, *codes: str) -> None:
    for code in codes:
        reply = client.post(f"/api/accounts/{code}/decision", json={"action": "approve"})
        assert reply.status_code == 200, reply.text


def trail(client: TestClient) -> list[tuple[Any, ...]]:
    """The audit trail without its times and without the resume itself."""
    return [
        (e["action"], e["code"], e["old_line_id"], e["new_line_id"], e["note"])
        for e in client.get("/api/events").json()
        if e["action"] != "resume"
    ]


@pytest.fixture
def prior(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> PriorYear:
    return prior_year(sample_tb, sample_mappings, ifrs)


@pytest.fixture
def interrupted(tmp_path: Path) -> Path:
    """A review with two decisions made, then the program closed."""
    _, client = opened(tmp_path)
    start(client)
    approve(client, "411", "401")
    return tmp_path


def saved_path(folder: Path) -> Path:
    return folder / "private" / FILE_NAME


# --- the start screen is told ------------------------------------------------------------------


def test_nothing_saved_nothing_offered(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    status = client.get("/api/status").json()
    assert (status["phase"], status["saved"], status["notice"]) == ("empty", None, "")


def test_the_start_screen_is_told_which_review_is_unfinished(interrupted: Path) -> None:
    workspace, client = opened(interrupted)
    status = client.get("/api/status").json()
    assert status["phase"] == "empty"
    assert status["saved"] == {
        "entity": "Sample Trading SAL",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "has_trial_balance": True,
    }
    assert status["notice"] == ""
    assert workspace.state is None  # offered, not loaded


def test_an_open_review_is_not_offered_again(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    start(client)
    assert client.get("/api/status").json()["saved"] is None
    again = client.post("/api/saved-review/continue")
    assert again.status_code == 409
    assert "no open engagement" in again.json()["message"]
    assert client.get("/api/status").json()["phase"] == "ready"  # the open review is untouched


# --- continue ----------------------------------------------------------------------------------


def test_continuing_gives_the_review_back_and_records_the_resume(tmp_path: Path) -> None:
    _, before = opened(tmp_path)
    start(before)
    approve(before, "411")
    before.post("/api/accounts/401/decision", json={"action": "reject"})
    before.post(
        "/api/accounts/701/decision",
        json={"action": "correct", "line_id": "pl.revenue", "note": "sales, not cash"},
    )
    rows_before = before.get("/api/queue").json()["rows"]
    trail_before = trail(before)
    gates_before = before.get("/api/release").json()["gates"]
    engagement_before = before.get("/api/engagement").json()

    workspace, after = opened(tmp_path)
    reply = after.post("/api/saved-review/continue")
    assert reply.status_code == 200, reply.text
    assert reply.json()["phase"] == "ready"
    assert after.get("/api/queue").json()["rows"] == rows_before
    assert after.get("/api/release").json()["gates"] == gates_before
    assert after.get("/api/engagement").json() == engagement_before
    assert trail(after) == trail_before
    last = after.get("/api/events").json()[-1]
    assert (last["action"], last["label"], last["code"]) == ("resume", "Review continued", "")
    assert last["who"] == "Zeina"
    assert workspace.state is not None
    assert workspace.state.saves_to is workspace.saves_to
    # The resume itself is saved, and the review goes on saving.
    assert [e.action for e in workspace.saves_to.load().events][-1] == "resume"
    approve(after, "101")
    assert [e.action for e in workspace.saves_to.load().events][-2:] == ["resume", "approve"]


def finish(client: TestClient) -> dict[str, Any]:
    """Once every account is decided: acknowledge every large change still open, sign off."""
    for move in client.get("/api/release").json()["moves"]:
        if not move["acknowledged"]:
            done = client.post("/api/release/acknowledge", json={"line_id": move["line_id"]})
            assert done.status_code == 200, done.text
    release = client.get("/api/release").json()
    assert release["ready"] is True
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text
    return {"release": release, "trail": trail(client), "paths": signed.json()}


def test_failed_publish_resumes_and_retries_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first = opened(tmp_path)
    start(first)
    approve_everything(first)
    body = {"reviewer": "Zeina", "confirm": True}
    decisions = trail(first)

    def disk_failure(source: Path, target: Path) -> None:
        raise OSError("synthetic disk write failure")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", disk_failure)
        failed = first.post("/api/sign-off", json=body)
    assert failed.status_code == 503
    assert "retry" in failed.json()["message"]
    workspace, restarted = opened(tmp_path)
    assert restarted.post("/api/saved-review/continue").status_code == 200
    assert trail(restarted) == decisions
    assert workspace.state is not None
    state = workspace.state
    assert state.store.load_latest(state.session.client_id) is None
    assert restarted.post("/api/sign-off", json=body).status_code == 200
    assert restarted.post("/api/sign-off", json=body).status_code == 409
    assert state.releases.periods(state.session.client_id) == [state.session.tb.period_end]
    assert restarted.get("/api/workbook").status_code == 200


def test_resume_then_sign_off_matches_the_uninterrupted_run(
    tmp_path: Path, prior: PriorYear
) -> None:
    straight_dir, broken_dir = tmp_path / "straight", tmp_path / "broken"
    _, straight = opened(straight_dir, prior)
    start(straight)
    approve(straight, "411", "401")
    approve_everything(straight)
    whole = finish(straight)

    # The same review, closed twice on the way: once early, once between two acknowledgements.
    _, first = opened(broken_dir, prior)
    start(first)
    approve(first, "411", "401")
    _, second = opened(broken_dir, prior)
    assert second.post("/api/saved-review/continue").status_code == 200
    approve_everything(second)
    moves = second.get("/api/release").json()["moves"]
    assert len(moves) > 1
    assert (
        second.post("/api/release/acknowledge", json={"line_id": moves[0]["line_id"]}).status_code
        == 200
    )
    _, third = opened(broken_dir, prior)
    assert third.post("/api/saved-review/continue").status_code == 200
    kept = third.get("/api/release").json()["moves"]
    assert [m["text"] for m in kept] == [m["text"] for m in moves]  # the acknowledged one too
    assert [m["acknowledged"] for m in kept].count(True) == 1
    pieces = finish(third)

    assert pieces["release"] == whole["release"]  # the same checks, the same large changes
    assert pieces["trail"] == whole["trail"]  # the same audit trail, resumes apart
    for key in ("statements_path",):
        assert (
            Path(pieces["paths"][key]).read_bytes() == Path(whole["paths"][key]).read_bytes()
        )  # the same signed figures, byte for byte
    assert pieces["paths"]["mappings_version"] != ""
    assert not saved_path(broken_dir).exists()  # signed: nothing is left to continue
    assert not saved_path(straight_dir).exists()
    assert third.get("/api/status").json()["saved"] is None


def test_continue_with_nothing_saved_is_refused(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    reply = client.post("/api/saved-review/continue")
    assert reply.status_code == 409
    assert reply.json()["message"] == (
        "There is no open engagement to continue. Start a new engagement from Home."
    )
    assert client.get("/api/status").json()["phase"] == "empty"


# --- a saved file that cannot be read ----------------------------------------------------------


def cut_in_half(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])


def edited(change: Any) -> Any:
    def apply(path: Path) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    return apply


def an_action_nobody_could_take(data: dict[str, Any]) -> None:
    data["events"][0]["code"] = "531"  # approving an account that has no suggestion


@pytest.mark.parametrize(
    "damage",
    [
        edited(tampered_status),
        edited(wrong_hash),
        edited(unknown_version),
        cut_in_half,
    ],
    ids=["tampered status", "wrong hash", "unknown version", "truncated"],
)
def test_an_unreadable_saved_review_is_set_aside_and_said_in_plain_words(
    interrupted: Path, damage: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    damage(saved_path(interrupted))
    damaged = saved_path(interrupted).read_bytes()
    workspace, client = opened(interrupted)
    status = client.get("/api/status").json()
    assert status["phase"] == "empty"
    assert status["saved"] is None  # not offered
    assert status["notice"] == UNREADABLE_MESSAGE
    assert workspace.state is None  # never half-loaded
    # Moved aside inside the private folder, not deleted.
    assert not saved_path(interrupted).exists()
    (kept,) = (interrupted / "private").glob("review-in-progress.unreadable-*.json")
    assert kept.read_bytes() == damaged
    # The log has the class and the place, nothing from the file.
    logged = capsys.readouterr().err
    (event,) = [json.loads(line)["event"] for line in logged.splitlines() if line.startswith("{")]
    assert event.startswith("saved_review_unreadable: SavedReviewError\n")
    assert 'File "auditor_ai/review/progress.py", line ' in event
    assert event.endswith(", in load")
    for sentinel in SENTINELS:
        assert sentinel not in logged, sentinel
    # Continuing is refused; a new review can start.
    refused = client.post("/api/saved-review/continue")
    assert refused.status_code == 409
    assert refused.json()["message"] == UNREADABLE_MESSAGE
    start(client)
    assert client.get("/api/status").json()["notice"] == ""


def test_an_action_that_cannot_be_applied_refuses_the_whole_file(
    interrupted: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The file validates field by field, but its first action approves an account that has
    nothing to approve: the review is refused when it is opened, not half-opened."""
    edited(an_action_nobody_could_take)(saved_path(interrupted))
    workspace, client = opened(interrupted)
    assert client.get("/api/status").json()["saved"] is not None  # it reads; the replay decides
    refused = client.post("/api/saved-review/continue")
    assert refused.status_code == 409
    assert refused.json()["message"] == UNREADABLE_MESSAGE
    assert refused.json()["detail"] == "the saved review was not opened"
    assert workspace.state is None
    status = client.get("/api/status").json()
    assert (status["phase"], status["saved"], status["notice"]) == (
        "empty",
        None,
        UNREADABLE_MESSAGE,
    )
    assert not saved_path(interrupted).exists()
    assert len(list((interrupted / "private").glob("*.unreadable-*.json"))) == 1
    logged = capsys.readouterr().err
    assert "saved_review_unreadable: SavedReviewError" in logged
    for sentinel in SENTINELS:
        assert sentinel not in logged, sentinel


def test_a_failure_that_is_not_the_files_fault_keeps_the_file(
    interrupted: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Something else breaks while the review is opened (last year's file, for example): the
    saved review is good, so it stays where it is and can be continued later."""
    workspace, client = opened(interrupted)
    assert isinstance(workspace.pipeline, SamplePipeline)
    workspace.pipeline.fail_resume = RuntimeError("SENTINELCAUSE Sample Trading")
    reply = client.post("/api/saved-review/continue")
    assert reply.status_code == 409
    message = reply.json()["message"]
    assert "could not be opened" in message
    assert "Nothing was lost" in message
    assert "SENTINELCAUSE" not in reply.text
    assert saved_path(interrupted).is_file()
    status = client.get("/api/status").json()
    assert status["phase"] == "empty"
    assert status["saved"] is not None  # still offered
    assert status["notice"] == message
    logged = capsys.readouterr().err
    assert "resume_failed: RuntimeError" in logged
    assert "SENTINELCAUSE" not in logged
    assert "Sample Trading" not in logged
    workspace.pipeline.fail_resume = None
    assert client.post("/api/saved-review/continue").status_code == 200
    assert client.get("/api/status").json()["notice"] == ""


# --- discard -----------------------------------------------------------------------------------


def test_discard_asks_for_the_confirmation_then_deletes_the_file(interrupted: Path) -> None:
    _, client = opened(interrupted)
    for body in ({"confirm": False}, {}):
        unconfirmed = client.post("/api/saved-review/discard", json=body)
        assert unconfirmed.status_code == 422
        assert saved_path(interrupted).is_file()
    done = client.post("/api/saved-review/discard", json={"confirm": True})
    assert done.status_code == 200, done.text
    assert done.json()["saved"] is None
    assert not saved_path(interrupted).exists()
    assert list((interrupted / "private").glob("*.json")) == []  # deleted, not set aside
    again = client.post("/api/saved-review/discard", json={"confirm": True})
    assert again.status_code == 409
    assert "no open engagement" in again.json()["message"]
    start(client)  # and a new review can begin


def test_an_open_review_cannot_be_discarded_this_way(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    start(client)
    refused = client.post("/api/saved-review/discard", json={"confirm": True})
    assert refused.status_code == 409
    assert saved_path(tmp_path).is_file()
    assert client.get("/api/status").json()["phase"] == "ready"


def test_a_new_upload_is_refused_while_a_review_is_unfinished(interrupted: Path) -> None:
    """The start screen shows only "continue" or "discard"; the API enforces the same."""
    _, client = opened(interrupted)
    before = saved_path(interrupted).read_bytes()
    refused = upload(client, SMALL.read_bytes())
    assert refused.status_code == 409
    assert refused.json()["detail"] == "an unfinished review is saved"
    assert "Continue it or discard it" in refused.json()["message"]
    assert saved_path(interrupted).read_bytes() == before  # the saved work is untouched
    assert client.get("/api/status").json()["phase"] == "empty"


def test_the_new_messages_use_no_forbidden_word() -> None:
    from test_web_ui_words import forbidden_in  # noqa: PLC0415 (the shared word list)

    from auditor_ai.web import app as app_module  # noqa: PLC0415
    from auditor_ai.web import state as state_module  # noqa: PLC0415

    texts = [
        state_module.UNREADABLE_MESSAGE,
        state_module.NOT_OPENED_MESSAGE,
        app_module.NOT_SAVED_MESSAGE,
        app_module.NOTHING_SAVED_MESSAGE,
        app_module.UNFINISHED_MESSAGE,
        app_module.CONFIRM_DISCARD_MESSAGE,
        app_module.NOT_SIGNED_MESSAGE,
        app_module.NOTHING_WAITING_MESSAGE,
        state_module.last_period_message("acme_sal"),
        wording.SAME_AS_LAST_PERIOD,
        wording.CHANGED_SINCE_LAST_PERIOD,
        wording.EVENT_LABELS["without-last-period"],
        wording.EVENT_LABELS["resume"],
    ]
    assert [(t, forbidden_in(t)) for t in texts if forbidden_in(t)] == []
