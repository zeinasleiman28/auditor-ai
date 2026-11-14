"""When the AI cannot make suggestions during a run (increment 7, step 7): the review says so,
says how many accounts have none, and "Try again" asks only about those. An account without a
suggestion is never shown as checked or done.

The whole path is real (the command line's pipeline, the upload, the routes); only the model
server is faked, by a scripted opener. Synthetic data only."""

import csv
import io
import json
import socket
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_upload import upload, wait_for

from auditor_ai import cli as cli_module
from auditor_ai.config import get_settings
from auditor_ai.mapping import local_client as local_client_module
from auditor_ai.review.progress import ProgressStore
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth
from auditor_ai.web import wording
from auditor_ai.web.app import TOKEN_HEADER

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
SMALL = FIXTURES / "tb_small_usd.csv"
TRUTH = load_truth(FIXTURES / f"tb_small_usd{TRUTH_SUFFIX}").mappings
CODES = [
    row[0]
    for row in csv.reader(io.StringIO(SMALL.read_text(encoding="utf-8")))
    if row and row[0].isdigit()
]
FIRST, REST = CODES[:10], CODES[10:]
"""The accounts in the order of the file: ten per request, so the first request carries the
first ten and the second the other nine."""


class Body:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> "Body":
        return self

    def __exit__(self, *args: object) -> None:
        pass


class ScriptedModel:
    """The local AI server, one behaviour per request, then ``then`` for every later one:
    ``ok`` answers each account with its true line, ``down`` refuses the connection, ``slow``
    times out, ``empty`` sends an empty body. ``asked`` records the codes of every request."""

    def __init__(self, *script: str, then: str = "ok") -> None:
        self.script = list(script)
        self.then = then
        self.asked: list[list[str]] = []

    def open(self, http: Any, timeout: float) -> Body:
        if http.data is None:  # the first-run check: which models are installed
            return Body(json.dumps({"data": [{"id": "fake"}]}).encode("utf-8"))
        sent = json.loads(http.data.decode("utf-8"))
        accounts = json.loads(sent["messages"][1]["content"])["accounts"]
        self.asked.append([a["code"] for a in accounts])
        how = self.script.pop(0) if self.script else self.then
        if how == "down":
            raise urllib.error.URLError("connection refused")
        if how == "slow":
            raise TimeoutError
        if how == "empty":
            return Body(b"")
        mappings = [
            {
                "code": a["code"],
                "abstain": False,
                "line_id": TRUTH[a["code"]],
                "confidence": 0.8,
                "rationale": "the name says so",
            }
            for a in accounts
        ]
        answer = {"message": {"content": json.dumps({"mappings": mappings})}}
        body = {"model": "fake", "choices": [answer | {"finish_reason": "stop"}]}
        return Body(json.dumps(body).encode("utf-8"))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The program as the desktop launcher starts it (``serve --agent``, the local model, ten
    accounts per request), over a scripted model server. Gives the real application's client."""

    def start(server: ScriptedModel) -> TestClient:
        monkeypatch.setenv("AUDITOR_AI_PRIVATE_DATA_DIR", str(tmp_path / "private"))
        monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
        monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "fake")
        monkeypatch.setattr(local_client_module, "_HTTP_ONLY", server)
        get_settings.cache_clear()
        apps: list[Any] = []
        out = io.StringIO()
        argv = ["serve", "--agent", "--no-browser", "--port", str(free_port())]
        cli_module.main(argv, out=out, err=io.StringIO(), runner=lambda app, **_: apps.append(app))
        token = out.getvalue().partition("#token=")[2].split()[0]
        client = TestClient(apps[0], headers={TOKEN_HEADER: token})
        assert upload(client, SMALL.read_bytes()).status_code == 200
        wait_for(client, "ready")
        return client

    return start


def rows(client: TestClient) -> dict[str, dict[str, Any]]:
    return {r["code"]: r for r in client.get("/api/queue").json()["rows"]}


def no_row_is_marked_done(client: TestClient, missing: list[str]) -> None:
    """An account with no suggestion is "No suggestion yet": never approved, never accepted
    automatically, never counted as decided."""
    shown = rows(client)
    for code in missing:
        assert shown[code]["status"] == "unproposed", code
        assert shown[code]["line_id"] is None
        assert shown[code]["pinned"] is True  # it needs its own decision
    counts = client.get("/api/engagement").json()["counts"]
    assert counts["unproposed"] == len(missing)
    assert counts["approved"] == counts["auto_passed"] == 0
    release = client.get("/api/release").json()
    assert release["ready"] is False  # nothing can be signed while an account has no line


def retry(client: TestClient) -> None:
    reply = client.post("/api/suggestions/retry")
    assert reply.status_code == 200, reply.text
    assert reply.json()["phase"] in ("working", "ready")
    wait_for(client, "ready")


def test_the_ai_dies_after_the_first_request_and_try_again_asks_only_the_rest(
    launch: Any, tmp_path: Path
) -> None:
    server = ScriptedModel("ok", "down")
    client = launch(server)
    assert server.asked == [FIRST, REST]
    engagement = client.get("/api/engagement").json()
    assert engagement["ai_missing"] == 9
    assert engagement["ai_message"] == (
        "The AI could not suggest a line for 9 accounts. The rest of the review is not "
        "affected. Press Try again; if that does not help, choose their lines yourself under "
        "No suggestion yet."
    )
    no_row_is_marked_done(client, REST)
    assert all(rows(client)[code]["status"] == "needs_review" for code in FIRST)
    retry(client)
    assert server.asked == [FIRST, REST, REST]  # only the accounts without a suggestion
    engagement = client.get("/api/engagement").json()
    assert (engagement["ai_missing"], engagement["ai_message"]) == (0, None)
    after = rows(client)
    assert all(after[code]["line_id"] == TRUTH[code] for code in CODES)
    assert all(after[code]["status"] == "needs_review" for code in CODES)  # suggested, not done
    (event,) = client.get("/api/events").json()
    assert (event["action"], event["label"], event["code"]) == ("retry", "AI asked again", "")
    saved = ProgressStore(tmp_path / "private" / "review-in-progress.json").load()
    assert len(saved.proposals) == 19  # the new suggestions are saved with the review
    assert saved.unanswered == ()
    assert [e.action for e in saved.events] == ["retry"]
    again = client.post("/api/suggestions/retry")
    assert again.status_code == 409  # nothing is missing any more
    assert "already has a suggestion" in again.json()["message"]


@pytest.mark.parametrize("failure", ["down", "slow", "empty"])
def test_an_ai_that_never_answers_leaves_every_account_open_and_says_so(
    launch: Any, failure: str
) -> None:
    server = ScriptedModel(then=failure)
    client = launch(server)
    engagement = client.get("/api/engagement").json()
    assert engagement["ai_missing"] == 19
    assert engagement["ai_message"].startswith("The AI could not suggest a line for 19 accounts")
    assert engagement["empty_message"] is None  # not "no suggestions were made": the AI failed
    no_row_is_marked_done(client, CODES)
    retry(client)  # still failing
    assert server.asked == [FIRST, REST, FIRST, REST]
    assert client.get("/api/engagement").json()["ai_missing"] == 19
    no_row_is_marked_done(client, CODES)
    server.then = "ok"  # the AI program is back
    retry(client)
    assert client.get("/api/engagement").json()["ai_missing"] == 0
    assert rows(client)[CODES[0]]["line_id"] == TRUTH[CODES[0]]


def test_one_account_missing_is_said_in_the_singular(launch: Any) -> None:
    client = launch(ScriptedModel("ok", "down"))
    hand = {"action": "correct", "line_id": "pl.other_income", "note": "chosen by hand"}
    for code in REST[1:]:
        assert client.post(f"/api/accounts/{code}/decision", json=hand).status_code == 200
    engagement = client.get("/api/engagement").json()
    assert engagement["ai_missing"] == 1
    assert engagement["ai_message"].startswith("The AI could not suggest a line for 1 account.")


def test_an_account_decided_by_hand_meanwhile_is_not_asked_again(launch: Any) -> None:
    server = ScriptedModel("ok", "down")
    client = launch(server)
    by_hand = REST[0]
    chosen = {"action": "correct", "line_id": "pl.other_income", "note": "chosen by hand"}
    assert client.post(f"/api/accounts/{by_hand}/decision", json=chosen).status_code == 200
    assert client.get("/api/engagement").json()["ai_missing"] == 8  # one fewer to ask about
    retry(client)
    assert server.asked[-1] == REST[1:]
    after = rows(client)
    assert after[by_hand]["line_id"] == "pl.other_income"  # the accountant's line stands
    assert after[by_hand]["status"] == "approved"
    assert [e["action"] for e in client.get("/api/events").json()] == ["correct", "retry"]


def test_a_try_again_that_breaks_keeps_the_review_as_it_was(
    launch: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = ScriptedModel("ok", "down")
    client = launch(server)

    def breaks(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("SENTINELCAUSE Sample Trading")

    monkeypatch.setattr(cli_module.CliPipeline, "suggest_again", breaks)
    retry(client)  # it fails inside; the review comes back as it was
    assert client.get("/api/engagement").json()["ai_missing"] == 9
    no_row_is_marked_done(client, REST)
    logged = capsys.readouterr().err
    assert "retry_failed: RuntimeError" in logged
    assert "SENTINELCAUSE" not in logged
    assert "Sample Trading" not in logged
    monkeypatch.undo()


def test_the_question_survives_a_closed_window(launch: Any, tmp_path: Path) -> None:
    """The accounts the AI did not answer for are saved with the review, so Try again is still
    offered after the review is continued."""
    client = launch(ScriptedModel("ok", "down"))
    assert (
        client.post(f"/api/accounts/{FIRST[0]}/decision", json={"action": "approve"}).status_code
        == 200
    )
    saved = ProgressStore(tmp_path / "private" / "review-in-progress.json").load()
    assert list(saved.unanswered) == REST
    later = launch_again(client, tmp_path)
    assert later.get("/api/engagement").json()["ai_missing"] == 9


def launch_again(client: TestClient, tmp_path: Path) -> TestClient:
    """The same program, started again over the same private folder (the env is still set)."""
    apps: list[Any] = []
    out = io.StringIO()
    argv = ["serve", "--agent", "--no-browser", "--port", str(free_port())]
    cli_module.main(argv, out=out, err=io.StringIO(), runner=lambda app, **_: apps.append(app))
    token = out.getvalue().partition("#token=")[2].split()[0]
    later = TestClient(apps[0], headers={TOKEN_HEADER: token})
    assert later.post("/api/saved-review/continue").status_code == 200
    return later


def test_a_review_with_no_ai_behind_it_refuses_try_again_and_stays_open(
    sample_tb: Any, sample_truth: dict[str, str], ifrs: Any, tmp_path: Path
) -> None:
    """A review started with the file on the command line has nothing to ask again with. The
    request is refused and the review is not paused for nothing (it would never come back)."""
    from test_web_app import make_session, make_state  # noqa: PLC0415

    from auditor_ai.web.app import create_app  # noqa: PLC0415
    from auditor_ai.web.state import Workspace  # noqa: PLC0415

    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    state.unanswered = ("531",)  # the one account of that session with no suggestion
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    assert client.get("/api/engagement").json()["ai_missing"] == 1
    refused = client.post("/api/suggestions/retry")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "no account is waiting for the AI"
    assert client.get("/api/status").json()["phase"] == "ready"  # still open
    assert client.get("/api/queue").status_code == 200
    # Only an open, unsigned review can be paused at all.
    assert Workspace(token="t").pause() is None  # noqa: S106 (a key for a test)
    signed = Workspace.ready(state)
    state.signed = object()  # type: ignore[assignment]
    assert signed.pause() is None
    assert signed.phase.value == "ready"


def test_the_new_words_use_no_forbidden_word() -> None:
    from test_web_ui_words import forbidden_in  # noqa: PLC0415 (the shared word list)

    from auditor_ai.web import app as app_module  # noqa: PLC0415

    texts = [
        wording.ai_missing_message(1),
        wording.ai_missing_message(9),
        wording.EVENT_LABELS["retry"],
        app_module.NOTHING_MISSING_MESSAGE,
    ]
    assert [(t, forbidden_in(t)) for t in texts if forbidden_in(t)] == []
