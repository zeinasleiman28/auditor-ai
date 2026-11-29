"""The import screen remembers the layout the accountant confirmed, per client, and opens on
it at the next import of a file with the same titles (still for confirmation)."""

import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_web_import import RecordingPipeline, canned, preview, upload  # noqa: F401 (fixture)
from test_web_upload import wait_for

from auditor_ai.web import state as state_module
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.engagements import EngagementStore
from auditor_ai.web.state import Workspace

LAYOUTS = Path(__file__).parents[2] / "data" / "synthetic" / "layouts"
TWO_ROWS = LAYOUTS / "tb_two_row_header.csv"
CONFIRMED = {"header_row": "3", "col_code": "0", "col_name": "0", "col_debit": "5"}
CONFIRMED |= {"col_credit": "6"}


@pytest.fixture
def setup(
    canned: AppState,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> tuple[TestClient, Path]:
    private = tmp_path / "private"
    workspace = Workspace(
        token=secrets.token_urlsafe(32),
        pipeline=RecordingPipeline(canned),
        engagements=EngagementStore(private),
    )
    client = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    return client, private


def test_the_confirmed_layout_is_offered_at_the_next_import(
    setup: tuple[TestClient, Path],
) -> None:
    client, private = setup
    first = preview(client, TWO_ROWS).json()["sheets"][0]
    assert first["remembered"] is None
    assert first["columns"] == {"code": 0, "name": 0, "debit": 5, "credit": 6}
    reply = upload(client, TWO_ROWS, **CONFIRMED)
    assert reply.status_code == 200, reply.text
    wait_for(client, "ready")
    assert (private / "import-layouts" / "sample_sal.json").is_file()
    replaced = client.post("/api/trial-balance/replace", json={"confirm": True})
    assert replaced.status_code == 200, replaced.text
    again = preview(client, TWO_ROWS).json()["sheets"][0]
    assert again["remembered"] == {
        "header_row": 3,
        "columns": {"code": 0, "name": 0, "debit": 5, "credit": 6},
        "balance_sign": None,
    }


def test_an_import_without_the_screen_remembers_nothing(
    setup: tuple[TestClient, Path], tmp_path: Path
) -> None:
    client, private = setup
    plain = tmp_path / "plain.csv"
    plain.write_bytes(b"Code,Name,Debit,Credit\n101,Capital,,5\n512,Bank,5,\n")
    assert upload(client, plain).status_code == 200
    wait_for(client, "ready")
    assert not (private / "import-layouts").exists()


def test_a_layout_that_cannot_be_saved_does_not_stop_the_import(
    setup: tuple[TestClient, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = setup
    failures: list[str] = []

    def refuse(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(state_module.LayoutStore, "remember", refuse)
    monkeypatch.setattr(state_module, "log_failure", lambda kind, _exc: failures.append(kind))
    assert upload(client, TWO_ROWS, **CONFIRMED).status_code == 200
    wait_for(client, "ready")
    assert failures == ["layout_not_saved"]
