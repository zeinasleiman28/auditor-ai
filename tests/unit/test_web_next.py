"""The next trial balance without a restart (increment 7, step 5).

After a sign-off the workspace goes back to the start screen and nothing of the review that was
signed stays in memory. Still one review at a time. Synthetic data only."""

import csv
import io
from pathlib import Path

from fastapi.testclient import TestClient
from test_web_app import ROUTES, approve_everything, make_session, make_state
from test_web_continue import opened, start
from test_web_upload import FILE_FIELDS, OCTETS, upload, wait_for

from auditor_ai.domain import TrialBalance
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, create_app

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"
SMALL = FIXTURES / "tb_small_usd.csv"
SENTINEL = "SENTINELACCOUNT"
NEXT_PERIOD = {"period_start": "2026-01-01", "period_end": "2026-12-31"}
"""The engagement after the signed one: the period just signed is refused for a new one."""


def first_file() -> bytes:
    """The sample with a sentinel in every account name: the trial balance to be forgotten."""
    rows = list(csv.reader(io.StringIO(SMALL.read_text(encoding="utf-8"))))
    for row in rows:
        if row and row[0].isdigit():  # an account row: title, header and totals rows stay
            row[1] = f"{row[1]} {SENTINEL}"
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def sign_off(client: TestClient) -> None:
    approve_everything(client)
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text


def test_the_first_file_really_carries_the_sentinel(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    assert upload(client, first_file(), file_name="first.csv").status_code == 200
    wait_for(client, "ready")
    assert client.get("/api/queue").text.count(SENTINEL) == 19


def test_a_new_trial_balance_starts_after_the_sign_off_and_nothing_of_the_old_one_remains(
    tmp_path: Path,
) -> None:
    workspace, client = opened(tmp_path)
    assert upload(client, first_file(), file_name="first.csv").status_code == 200
    wait_for(client, "ready")
    # Not before the sign-off: the review in hand is not thrown away by one request.
    early = client.post("/api/new")
    assert early.status_code == 409
    assert early.json()["detail"] == "the review is not signed off"
    assert "Sign off" in early.json()["message"]
    assert client.get("/api/status").json()["phase"] == "ready"
    sign_off(client)
    done = client.post("/api/new")
    assert done.status_code == 200, done.text
    status = done.json()
    assert (status["phase"], status["file_name"], status["message"], status["notice"]) == (
        "empty",
        "",
        "",
        "",
    )
    assert (status["done"], status["total"], status["problems"], status["saved"]) == (
        0,
        0,
        [],
        None,
    )
    assert workspace.state is None  # the signed review is out of memory
    assert workspace.signed_off == 1
    # No API answer carries anything of the first trial balance.
    for method, path, body in ROUTES:
        reply = client.request(method, path, json=body)
        assert SENTINEL not in reply.text, path
        assert "first.csv" not in reply.text, path
    again = client.post("/api/new")  # nothing is open: nothing to leave
    assert again.status_code == 409
    # The next file opens on the same running program, and still knows nothing of the first.
    assert upload(client, SMALL.read_bytes(), **NEXT_PERIOD).status_code == 200
    wait_for(client, "ready")
    for path in ("/api/status", "/api/engagement", "/api/queue", "/api/events", "/api/release"):
        reply = client.get(path)
        assert reply.status_code == 200, path
        assert SENTINEL not in reply.text, path
        assert "first.csv" not in reply.text, path
    assert client.get("/api/events").json() == []  # a new audit trail
    assert client.get("/api/engagement").json()["signed"] is False


def test_the_temporary_copy_of_each_upload_is_gone(tmp_path: Path) -> None:
    workspace, client = opened(tmp_path)
    seen: list[Path] = []
    real_read = workspace.pipeline.read  # type: ignore[union-attr]

    def recording_read(form: object, path: Path) -> object:
        seen.append(path)
        return real_read(form, path)  # type: ignore[arg-type]

    workspace.pipeline.read = recording_read  # type: ignore[union-attr, method-assign]
    assert upload(client, first_file(), file_name="first.csv").status_code == 200
    wait_for(client, "ready")
    sign_off(client)
    assert client.post("/api/new").status_code == 200
    assert upload(client, SMALL.read_bytes(), **NEXT_PERIOD).status_code == 200
    wait_for(client, "ready")
    assert len(seen) == 2
    for path in seen:
        assert not path.parent.exists()


def test_still_one_review_at_a_time(tmp_path: Path) -> None:
    _, client = opened(tmp_path)
    start(client)
    second = client.post(
        "/api/upload", params=FILE_FIELDS, content=SMALL.read_bytes(), headers=OCTETS
    )
    assert second.status_code == 409  # as before: an upload while a review is open
    assert second.json()["detail"] == "a trial balance is already open"
    assert "Replace the trial balance" in second.json()["message"]  # the one way to change it


def test_a_review_started_with_the_file_argument_has_no_next_one(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    """``serve FILE`` has no start screen to go back to: the request is refused, the signed
    review stays on screen."""
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    sign_off(client)
    refused = client.post("/api/new")
    assert refused.status_code == 409
    assert client.get("/api/status").json()["phase"] == "ready"
    assert client.get("/api/engagement").json()["signed"] is True
