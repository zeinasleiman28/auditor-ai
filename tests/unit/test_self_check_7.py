"""What the independent self-check of increment 7 found (step 8), one test per finding.

A fresh reviewer read every new sentence, every new route and five tests, and flagged what is
fixed here: two primary buttons on one screen, messages that named a wrong cause or no action,
a setup check that hid an unfinished review, failures of the disk or of a damaged file that
reached the page as a broken screen, and a saved review that could open with a decision
nobody made. Synthetic data only."""

import threading
from pathlib import Path
from typing import Any

import pytest
from test_web_continue import approve, opened, saved_path, start
from test_web_last_period import sign_off
from test_web_static import js_function
from test_web_upload import upload, wait_for

from auditor_ai.review.progress import ProgressStore, SavedReview
from auditor_ai.web import app as app_module
from auditor_ai.web import state as state_module
from auditor_ai.web import wording
from auditor_ai.web.state import snapshot
from auditor_ai.web.summary import RunSummary, summary_text

SMALL = Path(__file__).parents[2] / "data" / "synthetic" / "tb_small_usd.csv"


# --- the page ----------------------------------------------------------------------------------


def test_try_again_is_not_a_second_primary_button() -> None:
    """UI rule 5: the detail panel beside the message already has the screen's one primary
    button (Approve, or Save). The message is the emphasis; its button is a plain one."""
    banner = js_function("aiBannerHtml")
    assert 'class="btn" id="ai-retry"' in banner
    assert "btn-accent" not in banner


def test_only_a_changed_line_is_a_reason_in_the_list() -> None:
    """UI rule 2: "Same as last period" on nearly every row of a returning client says nothing
    in a column headed "Why this needs your check". Only a changed line is listed there; the
    detail panel still says which of the two it is."""
    row = js_function("rowHtml")
    assert 'r.period_mark === "Changed since last period" ? [' in row
    assert '"same"' not in row
    assert "<dt>Last period</dt>" in js_function("renderPanel")


def test_the_known_client_label_says_which_date_it_shows() -> None:
    """The date is the end of the last signed period, not the day it was signed."""
    label = js_function("knownOptionsHtml")
    assert "last signed off for the year ending ${c.period_end}" in label
    assert "last signed ${" not in label


def test_the_unfinished_screen_says_what_to_do() -> None:
    assert "Continue it, or discard it to start another." in js_function("unfinishedHtml")


def test_the_run_summary_note_says_what_the_file_is_and_who_it_is_for() -> None:
    release = js_function("renderRelease")
    assert "for whoever supports this program" in release
    assert "counts and times only" not in release  # it also holds versions and check results


def test_a_decision_that_was_kept_but_not_saved_is_shown_as_decided() -> None:
    """The decision counts on the server even when the file could not be written. The page
    used to leave the row undecided, and approving it again recorded it twice."""
    assert "error.kept = data.kept === true" in js_function("api")
    assert "if (err.kept) await loadQueue()" in js_function("guarded")


# --- the sentences -----------------------------------------------------------------------------


def test_the_ai_message_names_no_cause_it_cannot_know() -> None:
    """The same message covers an AI that stopped, was too slow or sent something unusable."""
    text = wording.ai_missing_message(9)
    assert text == (
        "The AI could not suggest a line for 9 accounts. The rest of the review is not "
        "affected. Press Try again; if that does not help, choose their lines yourself under "
        "No suggestion yet."
    )
    assert wording.ai_missing_message(1).startswith(
        "The AI could not suggest a line for 1 account."
    )


def test_the_missing_ai_message_says_who_can_fix_it() -> None:
    text = wording.SETUP_MESSAGES["ai_not_installed"]
    assert "Ask whoever installed the program to do step 3 of the setup guide." in text
    assert text.endswith("Then press Check again.")


def test_the_not_saved_message_says_the_decision_counts() -> None:
    assert app_module.NOT_SAVED_MESSAGE.startswith("Your decision is kept, but it could not be")
    assert app_module.CONFIRM_DISCARD_MESSAGE == (
        "The open engagement is discarded only after you confirm. Nothing was changed."
    )


def test_the_run_summary_uses_no_developer_words() -> None:
    made = RunSummary(
        app_version="0.1.0",
        prompt_version="3",
        model="qwen2.5:7b-instruct",
        accounts=19,
        accepted_automatically=0,
        needed_a_check=19,
        reasons=(),
        no_suggestion=0,
        changed_by_the_accountant=1,
        checks=(),
        seconds_classifying=77,
        minutes_to_sign_off=14,
    )
    lines = summary_text(made, "Auditor AI").splitlines()
    assert "Version of the AI's instructions: 3" in lines
    assert "AI used: qwen2.5:7b-instruct" in lines
    assert "Seconds the AI took: 77" in lines
    assert not any(line.startswith(("Prompt", "AI model", "Seconds classifying")) for line in lines)


# --- the workspace -----------------------------------------------------------------------------


def test_try_again_counts_accounts_from_the_first_moment(tmp_path: Path) -> None:
    """The page said "Reading the file…" for the minutes before the first answer: no file is
    being read then. The count is known at once, so the page can say "0 of 2"."""
    workspace, client = opened(tmp_path)
    start(client)
    state = workspace.state
    assert state is not None
    waiting = ("411", "401")
    state.session.decisions = [d for d in state.session.decisions if d.account.code not in waiting]
    state.unanswered = waiting
    gate = threading.Event()
    workspace.pipeline.suggest_again = lambda state, progress: gate.wait(5)  # type: ignore[union-attr]
    try:
        status = client.post("/api/suggestions/retry").json()
        assert (status["phase"], status["done"], status["total"]) == ("working", 0, 2)
    finally:
        gate.set()
    wait_for(client, "ready")


def test_an_unfinished_review_is_offered_before_the_computer_is_checked(tmp_path: Path) -> None:
    """Continuing a saved review asks the AI nothing, so an AI program that is not running must
    not stand between the accountant and the work already done."""
    _, client = opened(tmp_path)
    start(client)
    approve(client, "411")
    workspace, client = opened(tmp_path)
    workspace.setup = lambda: ["ai_not_answering"]
    status = client.get("/api/status").json()
    assert status["saved"] is not None
    assert status["setup"] == []
    assert client.post("/api/saved-review/discard", json={"confirm": True}).status_code == 200
    assert len(client.get("/api/status").json()["setup"]) == 1  # a new review needs the AI


def test_statements_that_are_not_text_do_not_break_the_start_screen(tmp_path: Path) -> None:
    """A damaged file of an earlier client used to make every status request fail, so the
    start screen never appeared. The client is listed by its code, as for any unreadable file."""
    _, client = opened(tmp_path)
    start(client)
    sign_off(client)
    assert client.post("/api/new").status_code == 200
    releases = tmp_path / "private" / "releases" / "sample_sal" / "2025-12-31"
    assert (releases / "2025-12-31.statements.json").is_file()  # the file really is damaged
    (releases / "2025-12-31.statements.json").write_bytes(b"\xff\xfe\xfa not text")
    status = client.get("/api/status")
    assert status.status_code == 200
    assert status.json()["clients"] == [
        {"client_id": "sample_sal", "entity": "", "period_end": "2025-12-31", "currency": ""}
    ]


def test_a_saved_review_that_cannot_be_moved_aside_is_said_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The file is damaged and locked (open in another program): the start screen still
    appears, says so, and nothing with a path of this computer reaches a log."""
    _, client = opened(tmp_path)
    start(client)
    approve(client, "411")
    saved_path(tmp_path).write_text("{", encoding="utf-8")

    def locked(self: ProgressStore, now: Any) -> Path:
        raise PermissionError(13, "in use", str(self.path))

    monkeypatch.setattr(ProgressStore, "set_aside", locked)
    _, client = opened(tmp_path)
    with caplog.at_level("ERROR"):
        status = client.get("/api/status")
    assert status.status_code == 200
    assert status.json()["saved"] is None
    assert status.json()["notice"] == state_module.STUCK_MESSAGE
    assert str(tmp_path) not in caplog.text
    assert saved_path(tmp_path).exists()  # nothing was deleted


def test_a_sign_off_stands_when_the_saved_review_cannot_be_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The release is written; failing to delete the working file must not turn a sign-off
    that succeeded into "Nothing was changed"."""
    _, client = opened(tmp_path)
    start(client)

    def locked(self: ProgressStore) -> None:
        raise PermissionError(13, "in use", str(self.path))

    monkeypatch.setattr(ProgressStore, "discard", locked)
    with caplog.at_level("ERROR"):
        sign_off(client)  # asserts the 200 itself
    assert client.get("/api/release").json()["signed"] is True
    assert str(tmp_path) not in caplog.text


def test_a_save_that_fails_says_the_decision_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = opened(tmp_path)
    start(client)

    def full(self: ProgressStore, saved: SavedReview) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ProgressStore, "save", full)
    reply = client.post("/api/accounts/411/decision", json={"action": "approve"})
    assert reply.status_code == 500
    assert reply.json()["kept"] is True
    assert reply.json()["message"] == app_module.NOT_SAVED_MESSAGE
    assert client.get("/api/accounts/411").json()["row"]["status"] == "approved"


@pytest.mark.parametrize("name", ["Zei" + chr(0x200B) + "na", "Zeina" + chr(0x202E)])
def test_a_name_the_saved_file_would_refuse_is_refused_at_the_upload(
    tmp_path: Path, name: str
) -> None:
    """An invisible character pasted with the name used to pass the upload and then break the
    first save, after the AI's minutes. The name is checked as the saved file checks it, and
    since ADR 0013 even earlier: when the engagement is created, before any file."""
    workspace, client = opened(tmp_path)
    reply = client.post(
        "/api/engagement/open",
        json={
            "client_code": "sample_sal",
            "entity": "Sample Trading SAL",
            "period_start": "2025-01-01",
            "period_end": "2025-12-31",
            "currency": "USD",
            "prepared_by": name,
        },
    )
    assert reply.status_code == 422
    assert "Check them and try again" in reply.json()["message"]
    assert workspace.engagement is None
    refused = upload(client, SMALL.read_bytes(), reviewer=name)  # and so no file is imported
    assert refused.status_code == 409
    assert workspace.state is None


# --- the saved file ----------------------------------------------------------------------------


def test_a_consistent_edit_is_not_detected_and_the_threat_model_says_so(tmp_path: Path) -> None:
    """The limit, kept visible: the file's hash has no secret behind it, so an "approve" line
    added by hand replays as an approval. The threat model used to present the hash as a
    defence against a hand edit; it now says what it is (a check against damage) and what
    does limit a deliberate edit. If this test fails because the file became tamper-proof,
    correct the threat model."""
    workspace, client = opened(tmp_path)
    start(client)
    approve(client, "411")
    assert workspace.state is not None
    data = snapshot(workspace.state).model_dump(mode="json")
    data["events"].append(data["events"][0] | {"code": "401"})  # nobody approved 401
    assert len(SavedReview.model_validate(data).events) == 2
    threat_model = (Path(__file__).parents[2] / "docs" / "threat-model.md").read_text(
        encoding="utf-8"
    )
    assert "The SHA-256 has no secret behind it" in threat_model
    assert "detects damage, not intent" in threat_model


def test_a_continued_review_keeps_the_facts_of_its_run(tmp_path: Path) -> None:
    """The run summary of a review that was interrupted must not say "AI used: none" and zero
    seconds: the three facts come back from the file (the test of the save alone passed with
    the restore removed)."""
    workspace, client = opened(tmp_path)
    start(client)
    assert workspace.state is not None
    workspace.state.classify_seconds, workspace.state.model = 77, "qwen2.5:7b-instruct"
    uploaded_at = workspace.state.uploaded_at
    approve(client, "411")  # saves the review as it stands
    workspace, client = opened(tmp_path)
    assert client.post("/api/saved-review/continue").status_code == 200
    resumed = workspace.state
    assert resumed is not None
    assert (resumed.uploaded_at, resumed.classify_seconds, resumed.model) == (
        uploaded_at,
        77,
        "qwen2.5:7b-instruct",
    )
