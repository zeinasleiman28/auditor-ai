"""An engagement is created once on Home, before any file is imported (ADR 0013).

One client and one period, checked on the server; kept on the disk so it is still open after
a restart, with or without a trial balance; one at a time. "Closing the program" is a new
workspace over the same scratch private folder. Synthetic data only."""

import json
import os
import secrets
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_app import approve_everything, make_state
from test_web_continue import SamplePipeline, approve, opened, saved_path, start

from auditor_ai.config import get_settings
from auditor_ai.domain import TrialBalance
from auditor_ai.review import ReleaseStore, ReviewSession
from auditor_ai.review.progress import FILE_NAME, ProgressStore
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import engagements
from auditor_ai.web.app import (
    CANNOT_LEAVE_MESSAGE,
    CONFIRM_REPLACE_MESSAGE,
    ENGAGEMENT_NOT_SAVED_MESSAGE,
    NO_ENGAGEMENT_MESSAGE,
    NOTHING_TO_REPLACE_MESSAGE,
    TOKEN_HEADER,
    UNFINISHED_MESSAGE,
    create_app,
)
from auditor_ai.web.engagements import (
    BAD_CODE,
    BAD_CURRENCY,
    BAD_PERIOD,
    PREPARER_FILE,
    UNKNOWN_CLIENT,
    EngagementStore,
    OpenEngagement,
    next_period,
)
from auditor_ai.web.state import (
    ENGAGEMENT_STUCK_MESSAGE,
    ENGAGEMENT_UNREADABLE_MESSAGE,
    Workspace,
)

DETAILS: dict[str, Any] = {
    "known_client": None,
    "client_code": "sample_sal",
    "entity": "Sample Trading SAL",
    "period_start": "2025-01-01",
    "period_end": "2025-12-31",
    "currency": "USD",
    "prepared_by": "Zeina",
}
OPEN = {
    "client_id": "sample_sal",
    "entity": "Sample Trading SAL",
    "period_start": "2025-01-01",
    "period_end": "2025-12-31",
    "currency": "USD",
    "prepared_by": "Zeina",
}
SENTINELS = ("Sample Trading", "sample_sal", "Zeina", "2025-12-31")


def program(folder: Path) -> tuple[Workspace, TestClient]:
    """The program started (again) over ``folder``: a new key, nothing in memory, the open
    engagement and the review in progress kept under its private folder."""
    private = folder / "private"
    workspace = Workspace(
        token=secrets.token_urlsafe(32),
        pipeline=SamplePipeline(folder),
        saves_to=ProgressStore(private / FILE_NAME),
        releases=ReleaseStore(private / "releases"),
        engagements=EngagementStore(private),
    )
    return workspace, TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})


def create(client: TestClient, **changed: Any) -> Any:
    return client.post("/api/engagement/open", json={**DETAILS, **changed})


def refused(client: TestClient, **changed: Any) -> dict[str, Any]:
    reply = create(client, **changed)
    assert reply.status_code == 422, reply.text
    assert client.get("/api/status").json()["engagement"] is None  # nothing was opened
    return dict(reply.json())


def engagement_file(folder: Path) -> Path:
    return folder / "private" / engagements.FILE_NAME


def sign_a_period(folder: Path) -> None:
    """Create the sample engagement, import the sample, sign it off and go back to Home."""
    _, client = program(folder)
    assert create(client).status_code == 200
    start(client)
    approve_everything(client)
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text
    assert client.post("/api/engagement/close").status_code == 200


# --- the engagement exists before any file --------------------------------------------------------


def test_saving_the_dialog_opens_the_engagement_before_any_file_is_imported(
    tmp_path: Path,
) -> None:
    workspace, client = program(tmp_path)
    before = client.get("/api/status").json()
    assert (before["engagement"], before["saved"], before["has_home"]) == (None, None, True)
    reply = create(client)
    assert reply.status_code == 200, reply.text
    status = reply.json()
    assert status["phase"] == "empty"  # no trial balance yet
    assert status["engagement"] == OPEN
    assert status["saved"] is None  # open in this run: not offered again on Home
    assert workspace.state is None
    kept = json.loads(engagement_file(tmp_path).read_text(encoding="utf-8"))
    assert kept == {"format_version": 1, **OPEN}
    assert not saved_path(tmp_path).exists()  # no review: nothing was imported


def test_an_engagement_with_no_trial_balance_is_still_open_after_a_restart(
    tmp_path: Path,
) -> None:
    _, first = program(tmp_path)
    assert create(first).status_code == 200
    workspace, again = program(tmp_path)  # the program was closed and started again
    status = again.get("/api/status").json()
    assert status["engagement"] is None  # shown on Home first, not entered by itself
    assert status["saved"] == {
        "entity": "Sample Trading SAL",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "has_trial_balance": False,
    }
    continued = again.post("/api/saved-review/continue")
    assert continued.status_code == 200, continued.text
    assert continued.json()["phase"] == "empty"
    assert continued.json()["engagement"] == OPEN
    assert continued.json()["saved"] is None
    assert workspace.state is None
    start(again)  # and the trial balance is imported inside it
    assert again.get("/api/engagement").json()["client_id"] == "sample_sal"


def test_an_in_progress_file_of_the_previous_version_still_opens(tmp_path: Path) -> None:
    """The previous version wrote the review in progress and no engagement file."""
    _, old = opened(tmp_path)  # a workspace that keeps no engagement file, as before
    start(old)
    approve(old, "411", "401")
    assert saved_path(tmp_path).is_file()
    assert not engagement_file(tmp_path).exists()
    workspace, client = program(tmp_path)
    status = client.get("/api/status").json()
    assert status["saved"] == {
        "entity": "Sample Trading SAL",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "has_trial_balance": True,
    }
    continued = client.post("/api/saved-review/continue")
    assert continued.status_code == 200, continued.text
    assert continued.json()["phase"] == "ready"
    assert continued.json()["engagement"] == OPEN  # read from the review itself
    assert client.get("/api/engagement").json()["counts"]["approved"] == 2
    assert workspace.engagement == OpenEngagement(**OPEN)


def test_the_engagement_of_a_review_with_several_currencies_takes_the_first(
    sample_tb: TrialBalance, ifrs: Taxonomy, tmp_path: Path
) -> None:
    from test_web_app import make_session  # noqa: PLC0415 (the canned session of the suite)
    from test_web_resume import TRUTH  # noqa: PLC0415

    from auditor_ai.web.state import snapshot  # noqa: PLC0415

    session: ReviewSession = make_session(sample_tb, dict(TRUTH), ifrs)
    saved = snapshot(make_state(session, ifrs, tmp_path))
    assert OpenEngagement.from_review(saved).currency == "USD"
    assert OpenEngagement.from_review(saved, "LBP").currency == "LBP"  # as entered, when known
    assert OpenEngagement.from_review(saved).prepared_by == saved.reviewer


def test_a_review_in_progress_speaks_for_its_own_engagement(tmp_path: Path) -> None:
    """A kept engagement that is not the review's (the files do not belong together) never
    renames the review: what would be signed is what Home names."""
    _, old = opened(tmp_path)
    start(old)
    EngagementStore(tmp_path / "private").save(
        OpenEngagement(**{**OPEN, "client_id": "other-client", "entity": "Other Client SARL"})
    )
    _, client = program(tmp_path)
    assert client.get("/api/status").json()["saved"]["entity"] == "Sample Trading SAL"
    assert client.post("/api/saved-review/continue").json()["engagement"] == OPEN


# --- one at a time --------------------------------------------------------------------------------


def test_only_one_engagement_is_open_at_a_time(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    assert create(client).status_code == 200
    second = create(client, client_code="another", entity="Another Client SARL")
    assert second.status_code == 409
    assert second.json()["message"] == UNFINISHED_MESSAGE
    assert client.get("/api/status").json()["engagement"] == OPEN  # the first one stands
    _, again = program(tmp_path)  # after a restart it waits on Home: still one at a time
    waiting = create(again, client_code="another", entity="Another Client SARL")
    assert (waiting.status_code, waiting.json()["message"]) == (409, UNFINISHED_MESSAGE)
    assert json.loads(engagement_file(tmp_path).read_text(encoding="utf-8"))["client_id"] == (
        "sample_sal"
    )


def test_no_engagement_is_created_over_a_review_started_with_the_file_argument(
    sample_tb: TrialBalance, ifrs: Taxonomy, tmp_path: Path
) -> None:
    from test_web_app import make_session  # noqa: PLC0415
    from test_web_resume import TRUTH  # noqa: PLC0415

    state = make_state(make_session(sample_tb, dict(TRUTH), ifrs), ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    assert client.get("/api/status").json()["has_home"] is False
    assert create(client).status_code == 409
    left = client.post("/api/engagement/close")
    assert (left.status_code, left.json()["message"]) == (409, CANNOT_LEAVE_MESSAGE)


# --- the client's code ----------------------------------------------------------------------------


def test_a_new_clients_code_is_lowercased_first(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    reply = create(client, client_code="  ACME-Trading_1 ", entity="Acme Trading SARL")
    assert reply.status_code == 200, reply.text
    assert reply.json()["engagement"]["client_id"] == "acme-trading_1"


@pytest.mark.parametrize(
    "code", ["", "   ", "-acme", "_acme", "acme sal", "acme.sal", "société", "a" * 65, "acme/1"]
)
def test_a_code_that_does_not_keep_the_stored_form_is_refused(tmp_path: Path, code: str) -> None:
    _, client = program(tmp_path)
    reply = refused(client, client_code=code)
    assert reply["message"] == BAD_CODE
    assert reply["detail"] == "invalid client code"
    assert not engagement_file(tmp_path).exists()


def test_the_longest_code_that_keeps_the_form_is_accepted(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    assert create(client, client_code="a" * 64).json()["engagement"]["client_id"] == "a" * 64


def test_a_code_that_belongs_to_a_client_with_another_name_is_refused_naming_that_client(
    tmp_path: Path,
) -> None:
    sign_a_period(tmp_path)
    _, client = program(tmp_path)
    reply = refused(
        client,
        entity="Cedar Stores SARL",
        client_code="SAMPLE_SAL",
        period_start="2026-01-01",
        period_end="2026-12-31",
    )
    assert reply["message"] == (
        'The code "sample_sal" already belongs to Sample Trading SAL. Choose that client '
        "from the list, or use another code."
    )
    assert not engagement_file(tmp_path).exists()


def test_the_same_code_with_the_same_name_is_that_client(tmp_path: Path) -> None:
    sign_a_period(tmp_path)
    _, client = program(tmp_path)
    reply = create(
        client,
        entity="  sample   TRADING sal ",
        period_start="2026-01-01",
        period_end="2026-12-31",
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["engagement"]["client_id"] == "sample_sal"


def test_a_code_whose_client_cannot_be_read_is_refused_without_a_name(tmp_path: Path) -> None:
    sign_a_period(tmp_path)
    releases = ReleaseStore(tmp_path / "private" / "releases")
    releases.paths("sample_sal", date(2025, 12, 31))[0].write_text("{", encoding="utf-8")
    _, client = program(tmp_path)
    reply = refused(client, period_start="2026-01-01", period_end="2026-12-31")
    assert reply["message"].startswith(
        'The code "sample_sal" already belongs to a client whose saved files cannot be read.'
    )


def test_a_known_clients_code_cannot_be_changed(tmp_path: Path) -> None:
    sign_a_period(tmp_path)
    _, client = program(tmp_path)
    reply = create(
        client,
        known_client="sample_sal",
        client_code="sample_sa1",  # one different character: ignored for a known client
        entity="Sample Trading SAL (renamed)",
        period_start="2026-01-01",
        period_end="2026-12-31",
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["engagement"]["client_id"] == "sample_sal"
    assert reply.json()["engagement"]["entity"] == "Sample Trading SAL (renamed)"


def test_a_known_client_that_is_not_on_this_computer_is_refused(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    assert refused(client, known_client="sample_sal")["message"] == UNKNOWN_CLIENT


# --- the period -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start_day", "end_day"), [("2025-12-31", "2025-12-31"), ("2026-01-01", "2025-12-31")]
)
def test_the_period_must_start_before_it_ends(tmp_path: Path, start_day: str, end_day: str) -> None:
    _, client = program(tmp_path)
    reply = refused(client, period_start=start_day, period_end=end_day)
    assert reply["message"] == BAD_PERIOD


def test_a_period_end_already_signed_for_the_client_is_refused_here(tmp_path: Path) -> None:
    """Not at sign-off, after the whole review: here, before anything is imported."""
    sign_a_period(tmp_path)
    _, client = program(tmp_path)
    for known in ("sample_sal", None):  # chosen from the list, or typed with the same name
        reply = refused(client, known_client=known, period_start="2025-07-01")
        assert reply["message"] == (
            "The period ending 31 December 2025 is already signed off for this client. Open "
            "it from Home to read it, or choose another period."
        )
    other = create(client, client_code="cedar", entity="Cedar Stores SARL")
    assert other.status_code == 200  # another client may have the same period end


# --- the other details ----------------------------------------------------------------------------


def test_the_currency_is_a_code_the_program_knows(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    for bad in ("US", "DOLLARS", "XXX", "12$"):
        assert refused(client, currency=bad)["message"] == BAD_CURRENCY
    assert create(client, currency=" lbp ").json()["engagement"]["currency"] == "LBP"


@pytest.mark.parametrize(
    "changed",
    [
        {"prepared_by": ""},
        {"entity": ""},
        {"period_end": "31/12/2025"},
        {"period_end": None},  # a start with no year end; the year end alone is enough
        {"entity": "Sample\u202eTrading"},  # a direction-changing character pasted with it
        {"reviewer": "Zeina"},  # a field the dialog never sends
    ],
)
def test_a_detail_that_is_missing_or_wrong_names_the_field_and_never_the_value(
    tmp_path: Path, changed: dict[str, Any]
) -> None:
    _, client = program(tmp_path)
    reply = refused(client, **changed)
    assert reply["message"].startswith("Something is missing or wrong in the details")
    assert reply["detail"].startswith("invalid form: ")
    assert next(iter(changed)) in reply["detail"]
    for value in changed.values():
        if value:
            assert str(value) not in reply["detail"]


def test_a_body_that_is_not_the_dialogs_is_refused_in_plain_words(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    for body in (b"not json", b"[]", b'"text"', b""):
        reply = client.post(
            "/api/engagement/open", content=body, headers={"Content-Type": "application/json"}
        )
        assert reply.status_code == 422
        assert reply.json()["message"].startswith("Something is missing or wrong")


def test_an_engagement_that_cannot_be_written_is_not_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()

    def full(self: EngagementStore, engagement: OpenEngagement) -> None:
        raise OSError(28, "No space left on device", str(self.path))

    monkeypatch.setattr(EngagementStore, "save", full)
    workspace, client = program(tmp_path)
    reply = create(client)
    assert (reply.status_code, reply.json()["message"]) == (503, ENGAGEMENT_NOT_SAVED_MESSAGE)
    assert workspace.engagement is None
    logged = capsys.readouterr().err
    assert "open_engagement_not_saved: OSError" in logged
    for private in (*SENTINELS, "private"):
        assert private not in logged, private


def test_nothing_typed_in_the_dialog_reaches_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    _, client = program(tmp_path)
    refused(client, client_code="Sample Trading!")
    refused(client, period_end="2024-12-31")
    assert create(client).status_code == 200
    assert client.post("/api/engagement/close").status_code == 200
    assert capsys.readouterr().err == ""


# --- "Prepared by" is remembered ------------------------------------------------------------------


def test_prepared_by_is_remembered_on_this_computer_as_the_name_only(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    assert client.get("/api/status").json()["prepared_by"] == ""
    assert create(client, prepared_by="Zeina Sleiman").status_code == 200
    kept = tmp_path / "private" / PREPARER_FILE
    assert kept.read_text(encoding="utf-8") == "Zeina Sleiman\n"  # the name and nothing else
    _, again = program(tmp_path)
    assert again.get("/api/status").json()["prepared_by"] == "Zeina Sleiman"


@pytest.mark.parametrize("content", [b"\xff\xfe\x00 not text", b"", b"   \n", b"A\x00B\n"])
def test_a_remembered_name_that_is_not_a_plain_name_fills_nothing_in(
    tmp_path: Path, content: bytes
) -> None:
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / PREPARER_FILE).write_bytes(content)
    _, client = program(tmp_path)
    assert client.get("/api/status").json()["prepared_by"] == ""


def test_a_workspace_that_keeps_nothing_remembers_nothing(tmp_path: Path) -> None:
    workspace, client = opened(tmp_path)  # no engagement store
    assert create(client).status_code == 200
    assert client.get("/api/status").json()["prepared_by"] == ""
    assert workspace.engagement == OpenEngagement(**OPEN)
    workspace.forget_kept_engagement()  # nothing kept: nothing to forget, and no error
    assert not engagement_file(tmp_path).exists()


# --- leaving for Home, discarding, signing --------------------------------------------------------


def test_home_leaves_the_engagement_as_it_is_and_it_waits_there(tmp_path: Path) -> None:
    workspace, client = program(tmp_path)
    nothing = client.post("/api/engagement/close")
    assert (nothing.status_code, nothing.json()["message"]) == (409, CANNOT_LEAVE_MESSAGE)
    assert create(client).status_code == 200
    left = client.post("/api/engagement/close")
    assert left.status_code == 200
    assert (left.json()["engagement"], left.json()["saved"]["has_trial_balance"]) == (None, False)
    assert engagement_file(tmp_path).is_file()  # nothing was deleted
    assert client.post("/api/saved-review/continue").json()["engagement"] == OPEN
    start(client)
    approve(client, "411", "401")
    left = client.post("/api/engagement/close")
    assert left.status_code == 200
    assert left.json()["saved"]["has_trial_balance"] is True
    assert workspace.state is None  # out of memory; every decision is on the disk
    assert client.get("/api/queue").status_code == 409
    back = client.post("/api/saved-review/continue")
    assert back.json()["phase"] == "ready"
    assert client.get("/api/engagement").json()["counts"]["approved"] == 2


def test_an_engagement_is_not_left_while_its_file_is_being_prepared(tmp_path: Path) -> None:
    workspace, client = program(tmp_path)
    assert create(client).status_code == 200
    assert workspace.claim("tb.csv")  # an upload is in hand
    busy = client.post("/api/engagement/close")
    assert (busy.status_code, busy.json()["message"]) == (409, CANNOT_LEAVE_MESSAGE)
    assert workspace.engagement is not None


def test_discarding_on_home_deletes_the_engagement_and_its_review(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    assert create(client).status_code == 200
    start(client)
    inside = client.post("/api/saved-review/discard", json={"confirm": True})
    assert inside.status_code == 409  # an open engagement is left for Home first
    assert client.post("/api/engagement/close").status_code == 200
    unconfirmed = client.post("/api/saved-review/discard", json={"confirm": False})
    assert unconfirmed.status_code == 422
    assert engagement_file(tmp_path).is_file()
    assert saved_path(tmp_path).is_file()
    gone = client.post("/api/saved-review/discard", json={"confirm": True})
    assert gone.status_code == 200
    assert gone.json()["saved"] is None
    assert not engagement_file(tmp_path).exists()
    assert not saved_path(tmp_path).exists()
    assert create(client).status_code == 200  # and a new one can be created


def test_an_engagement_with_no_trial_balance_can_be_discarded(tmp_path: Path) -> None:
    _, first = program(tmp_path)
    assert create(first, period_end="2025-12-30").status_code == 200  # a typing mistake
    _, client = program(tmp_path)
    assert client.post("/api/saved-review/discard", json={"confirm": True}).status_code == 200
    assert not engagement_file(tmp_path).exists()
    assert client.get("/api/status").json()["saved"] is None


def test_nothing_waits_on_home_after_the_sign_off(tmp_path: Path) -> None:
    sign_a_period(tmp_path)
    assert not engagement_file(tmp_path).exists()
    assert not saved_path(tmp_path).exists()
    _, client = program(tmp_path)
    status = client.get("/api/status").json()
    assert (status["saved"], status["engagement"]) == (None, None)
    assert [c["client_id"] for c in status["clients"]] == ["sample_sal"]


def test_a_kept_engagement_that_cannot_be_removed_after_the_sign_off_is_logged_by_class(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()

    def locked(self: EngagementStore) -> None:
        raise PermissionError(13, "Permission denied", str(self.path))

    workspace, client = program(tmp_path)
    assert create(client).status_code == 200
    monkeypatch.setattr(EngagementStore, "discard", locked)
    workspace.forget_kept_engagement()  # the sign-off stands whatever happens here
    logged = capsys.readouterr().err
    assert "open_engagement_not_removed: PermissionError" in logged
    for private in SENTINELS:
        assert private not in logged, private


# --- a file of the open engagement that cannot be read --------------------------------------------


def test_an_unreadable_engagement_file_is_set_aside_and_said_in_plain_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    engagement_file(tmp_path).parent.mkdir(parents=True)
    engagement_file(tmp_path).write_text('{"client_id": "Sample Trading', encoding="utf-8")
    _, client = program(tmp_path)
    status = client.get("/api/status").json()
    assert (status["saved"], status["notice"]) == (None, ENGAGEMENT_UNREADABLE_MESSAGE)
    assert not engagement_file(tmp_path).exists()
    aside = list((tmp_path / "private").glob("open-engagement.unreadable-*.json"))
    assert len(aside) == 1  # moved, not deleted
    logged = capsys.readouterr().err
    assert "open_engagement_unreadable: EngagementFileError" in logged
    assert "Sample Trading" not in logged
    assert create(client).status_code == 200  # a new one can be created at once


def test_an_unreadable_engagement_file_that_cannot_be_moved_stops_with_a_plain_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engagement_file(tmp_path).parent.mkdir(parents=True)
    engagement_file(tmp_path).write_text("{", encoding="utf-8")

    def locked(source: Any, target: Any) -> None:
        raise PermissionError(13, "Permission denied")

    _, client = program(tmp_path)
    monkeypatch.setattr(os, "replace", locked)
    status = client.get("/api/status").json()
    assert (status["saved"], status["notice"]) == (None, ENGAGEMENT_STUCK_MESSAGE)
    assert engagement_file(tmp_path).is_file()  # nothing was deleted


# --- "Start next period" --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("last_end", "expected"),
    [
        (date(2025, 12, 31), (date(2026, 1, 1), date(2026, 12, 31))),
        (date(2025, 6, 30), (date(2025, 7, 1), date(2026, 6, 30))),
        (date(2023, 2, 28), (date(2023, 3, 1), date(2024, 2, 29))),  # into a leap year
        (date(2024, 2, 29), (date(2024, 3, 1), date(2025, 2, 28))),
        (date(2024, 2, 28), (date(2024, 2, 29), date(2025, 2, 28))),  # starts on 29 February
        (date(2025, 3, 15), (date(2025, 3, 16), date(2026, 3, 15))),
    ],
)
def test_the_next_period_runs_from_the_day_after_to_one_year_later(
    last_end: date, expected: tuple[date, date]
) -> None:
    assert next_period(last_end) == expected


def test_home_gives_the_dialog_its_values_for_start_next_period(tmp_path: Path) -> None:
    sign_a_period(tmp_path)
    _, client = program(tmp_path)
    (listed,) = client.get("/api/home").json()["clients"]
    assert (listed["client_id"], listed["entity"], listed["currency"]) == (
        "sample_sal",
        "Sample Trading SAL",
        "USD",
    )
    assert (listed["next_period_start"], listed["next_period_end"]) == ("2026-01-01", "2026-12-31")
    following = create(
        client,
        known_client=listed["client_id"],
        client_code="",
        entity=listed["entity"],
        period_start=listed["next_period_start"],
        period_end=listed["next_period_end"],
        currency=listed["currency"],
    )
    assert following.status_code == 200, following.text
    assert following.json()["engagement"] == {
        **OPEN,
        "period_start": "2026-01-01",
        "period_end": "2026-12-31",
    }


# --- the words ------------------------------------------------------------------------------------


def test_the_engagement_messages_use_no_forbidden_word() -> None:
    from test_web_ui_words import forbidden_in  # noqa: PLC0415 (the list of UI rule 1)

    for text in (
        BAD_CODE,
        BAD_PERIOD,
        BAD_CURRENCY,
        UNKNOWN_CLIENT,
        UNFINISHED_MESSAGE,
        CANNOT_LEAVE_MESSAGE,
        ENGAGEMENT_NOT_SAVED_MESSAGE,
        ENGAGEMENT_UNREADABLE_MESSAGE,
        ENGAGEMENT_STUCK_MESSAGE,
    ):
        assert forbidden_in(text) == [], text
        assert text.endswith(".")


# --- the edges of the two small files -----------------------------------------------------------


def test_a_crash_while_writing_leaves_the_previous_engagement_file_and_no_leftover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = EngagementStore(tmp_path / "private")
    first = OpenEngagement(**OPEN)
    store.save(first)

    def cut(source: Any, target: Any) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "replace", cut)
    with pytest.raises(OSError, match="Input/output error"):
        store.save(first.model_copy(update={"entity": "Changed SARL"}))
    assert store.load() == first  # the old file, whole
    assert sorted(p.name for p in store.folder.iterdir()) == [engagements.FILE_NAME]


def test_a_waiting_engagement_is_not_entered_by_a_run_without_a_home(tmp_path: Path) -> None:
    private = tmp_path / "private"
    EngagementStore(private).save(OpenEngagement(**OPEN))
    workspace = Workspace(token="t", engagements=EngagementStore(private))  # noqa: S106
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: "t"})
    assert client.post("/api/saved-review/continue").status_code == 409
    assert workspace.engagement is None


def test_an_engagement_is_discarded_where_no_review_is_kept(tmp_path: Path) -> None:
    private = tmp_path / "private"
    workspace = Workspace(
        token="t",  # noqa: S106
        pipeline=SamplePipeline(tmp_path),
        engagements=EngagementStore(private),
    )
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: "t"})
    assert create(client).status_code == 200
    assert client.post("/api/engagement/close").status_code == 200
    assert client.post("/api/saved-review/discard", json={"confirm": True}).status_code == 200
    assert not (private / engagements.FILE_NAME).exists()


def test_continuing_a_review_with_nothing_saved_does_nothing(tmp_path: Path) -> None:
    from auditor_ai.web.state import continue_engagement, continue_saved  # noqa: PLC0415

    workspace, _ = program(tmp_path)
    assert continue_saved(workspace) is False
    assert continue_engagement(workspace) is False
    assert workspace.phase.value == "empty"


# --- "Replace the trial balance" ------------------------------------------------------------------


def replace(client: TestClient, confirm: bool = True) -> Any:
    return client.post("/api/trial-balance/replace", json={"confirm": confirm})


def test_replacing_asks_for_the_confirmation_and_then_keeps_only_the_engagement(
    tmp_path: Path,
) -> None:
    workspace, client = program(tmp_path)
    assert create(client).status_code == 200
    start(client)
    approve(client, "411", "401")
    unconfirmed = replace(client, confirm=False)
    assert unconfirmed.status_code == 422
    assert unconfirmed.json()["message"] == CONFIRM_REPLACE_MESSAGE
    assert client.get("/api/engagement").json()["counts"]["approved"] == 2  # nothing changed
    done = replace(client)
    assert done.status_code == 200, done.text
    status = done.json()
    assert (status["phase"], status["file_name"], status["saved"]) == ("empty", "", None)
    assert status["engagement"] == OPEN  # the client and the period are kept
    assert workspace.state is None
    assert not saved_path(tmp_path).exists()  # the review and its decisions are gone
    assert engagement_file(tmp_path).is_file()
    assert client.get("/api/queue").status_code == 409
    start(client)  # the other file is imported inside the same engagement
    fresh = client.get("/api/engagement").json()
    assert (fresh["client_id"], fresh["counts"]["approved"]) == ("sample_sal", 0)
    assert client.get("/api/events").json() == []  # a new audit trail for the new file


def test_a_replaced_review_of_the_previous_version_keeps_its_engagement_after_a_restart(
    tmp_path: Path,
) -> None:
    _, old = opened(tmp_path)  # the previous version: a review in progress, no engagement file
    start(old)
    _, client = program(tmp_path)
    assert client.post("/api/saved-review/continue").json()["phase"] == "ready"
    assert not engagement_file(tmp_path).exists()
    assert replace(client).status_code == 200
    assert engagement_file(tmp_path).is_file()  # written now, so the details survive
    _, again = program(tmp_path)
    assert again.get("/api/status").json()["saved"] == {
        "entity": "Sample Trading SAL",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "has_trial_balance": False,
    }


def test_a_decision_still_in_flight_writes_nothing_after_the_replace(tmp_path: Path) -> None:
    from auditor_ai.web.state import save_progress  # noqa: PLC0415

    workspace, client = program(tmp_path)
    assert create(client).status_code == 200
    start(client)
    held = workspace.state  # a request that read the review just before it was replaced
    assert held is not None
    assert replace(client).status_code == 200
    save_progress(held)
    assert not saved_path(tmp_path).exists()  # the thrown-away review does not come back


def test_there_is_nothing_to_replace_without_an_unsigned_trial_balance_from_home(
    sample_tb: TrialBalance, ifrs: Taxonomy, tmp_path: Path
) -> None:
    from test_web_app import make_session  # noqa: PLC0415
    from test_web_resume import TRUTH  # noqa: PLC0415

    workspace, client = program(tmp_path)
    nothing = replace(client)  # Home: no engagement is open
    assert (nothing.status_code, nothing.json()["message"]) == (409, NOTHING_TO_REPLACE_MESSAGE)
    assert create(client).status_code == 200
    assert replace(client).status_code == 409  # no trial balance imported yet
    assert workspace.claim("tb.csv")
    assert replace(client).status_code == 409  # a file is being prepared
    workspace.fail("refused")
    start(client)
    approve_everything(client)
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text
    after = replace(client)
    assert after.status_code == 409  # signed: nothing can be replaced
    assert client.get("/api/engagement").json()["signed"] is True
    state = make_state(make_session(sample_tb, dict(TRUTH), ifrs), ifrs, tmp_path / "file")
    with_file = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    assert replace(with_file).status_code == 409  # the file came with the command: no Home
    assert with_file.get("/api/queue").status_code == 200


def test_the_replace_messages_use_no_forbidden_word() -> None:
    from test_web_ui_words import forbidden_in  # noqa: PLC0415

    for text in (CONFIRM_REPLACE_MESSAGE, NOTHING_TO_REPLACE_MESSAGE, NO_ENGAGEMENT_MESSAGE):
        assert forbidden_in(text) == [], text


def test_a_trial_balance_is_replaced_where_nothing_is_kept_on_the_disk(tmp_path: Path) -> None:
    workspace = Workspace(token="t", pipeline=SamplePipeline(tmp_path))  # noqa: S106
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: "t"})
    assert create(client).status_code == 200
    start(client)
    assert replace(client).json()["engagement"] == OPEN
    assert workspace.state is None
    assert not (tmp_path / "private").exists()  # nothing was written anywhere
