"""The engagement file: one signed period as one file the firm owns (ADR 0014).

"Save a copy" hands out the three files of a release folder, unchanged, with a manifest.
Synthetic data only; every folder is a scratch private folder of the test."""

import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_web_engagement import program, sign_a_period
from test_web_history import sign as sign_flat
from test_web_statements import prior_period

from auditor_ai.config import get_settings
from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.review import ReleaseStore, ReleaseStoreError, package
from auditor_ai.review.package import Manifest, PackageError, digest, file_name, pack, release_names
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.history import NOT_FOUND, NOT_SAVED_AS_FILE

CLIENT = "sample_sal"
END = date(2025, 12, 31)
NAMES = ("mappings.yaml", "2025-12-31.statements.json", "2025-12-31.signoff.yaml")
URL = f"/api/history/{CLIENT}/2025-12-31/file"
SENTINELS = ("Sample Trading", CLIENT, "2025-12-31", "Zeina", "135000", "private")


def release_folder(folder: Path) -> Path:
    return folder / "private" / "releases" / CLIENT / "2025-12-31"


def tree(folder: Path) -> dict[str, bytes]:
    """Every file under ``folder``, by its path from there: to show that nothing changed."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


@pytest.fixture
def signed(tmp_path: Path) -> Path:
    """A scratch computer with the sample client signed off for 2025."""
    sign_a_period(tmp_path)
    return tmp_path


@pytest.fixture
def client(signed: Path) -> TestClient:
    return program(signed)[1]


# --- what the file holds ------------------------------------------------------------------------


def test_a_copy_is_the_three_files_of_the_release_folder_and_a_manifest(
    signed: Path, client: TestClient
) -> None:
    reply = client.get(URL)
    assert reply.status_code == 200, reply.text
    assert reply.headers["Content-Type"] == "application/octet-stream"
    assert reply.headers["Content-Disposition"] == (
        'attachment; filename="sample_sal-2025-12-31.auditorai"'
    )
    assert reply.headers["Cache-Control"] == "no-store"
    with zipfile.ZipFile(io.BytesIO(reply.content)) as archive:
        assert archive.namelist() == ["manifest.json", *NAMES]  # these, and nothing else
        held = {name: archive.read(name) for name in archive.namelist()}
    on_disk = {name: (release_folder(signed) / name).read_bytes() for name in NAMES}
    assert {name: held[name] for name in NAMES} == on_disk  # byte for byte, unchanged
    assert json.loads(held["manifest.json"]) == {
        "format_version": 1,
        "client_id": CLIENT,
        "period_end": "2025-12-31",
        "files": {name: digest(on_disk[name]) for name in NAMES},
    }


def test_two_copies_of_the_same_period_are_the_same_file(client: TestClient) -> None:
    assert client.get(URL).content == client.get(URL).content


def test_saving_a_copy_writes_nothing(signed: Path, client: TestClient) -> None:
    before = tree(signed)
    assert client.get(URL).status_code == 200
    assert tree(signed) == before


def test_the_name_is_generated_and_nothing_in_the_request_names_a_path(
    client: TestClient,
) -> None:
    assert file_name(CLIENT, END) == "sample_sal-2025-12-31.auditorai"
    assert release_names(END) == NAMES
    for client_id, period in (
        ("another-client", "2025-12-31"),  # no such client
        (CLIENT, "2024-12-31"),  # no such period
        (CLIENT, "last-year"),  # not a date
        ("sample.sal", "2025-12-31"),  # not a client code
        ("Sample_SAL", "2025-12-31"),
        (CLIENT, "2025-12-31.statements.json"),
    ):
        reply = client.get(f"/api/history/{client_id}/{period}/file")
        assert (reply.status_code, reply.json()["message"]) == (404, NOT_FOUND), client_id
    assert client.get("/api/history/../2025-12-31/file").status_code == 404  # no such route
    assert client.get(f"/api/history/{CLIENT}/2025-12-31/file?path=C:/x").status_code == 200


def test_home_says_where_the_firms_files_are_kept(signed: Path, client: TestClient) -> None:
    home = client.get("/api/home").json()
    assert home["folder"] == str((signed / "private" / "releases").resolve())
    assert Path(home["folder"]).is_absolute()


# --- a period that does not read back as signed is not handed out --------------------------------


def refused(client: TestClient) -> None:
    reply = client.get(URL)
    assert reply.status_code == 409, reply.text
    assert reply.json()["message"] == NOT_SAVED_AS_FILE
    assert reply.json()["detail"] == "signed period unreadable"


def test_statements_that_no_longer_match_their_sign_off_are_not_saved_as_a_file(
    signed: Path,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    statements = release_folder(signed) / NAMES[1]
    statements.write_text(
        statements.read_text(encoding="utf-8").replace("135000", "135001"), encoding="utf-8"
    )
    refused(client)
    logged = capsys.readouterr().err
    assert "engagement_file_not_built: ReleaseStoreError" in logged
    for private in SENTINELS:
        assert private not in logged, private


def test_mappings_that_are_not_the_ones_the_sign_off_names_are_not_saved_as_a_file(
    signed: Path, client: TestClient
) -> None:
    mappings = release_folder(signed) / "mappings.yaml"
    text = mappings.read_text(encoding="utf-8")
    assert '"period_end": "2025-12-31"' in text
    other_period = text.replace('"period_end": "2025-12-31"', '"period_end": "2024-12-31"')
    mappings.write_text(other_period, encoding="utf-8")
    refused(client)
    mappings.write_bytes(b"\xff\xfe\x00 not text")
    refused(client)
    mappings.unlink()
    refused(client)


def test_a_period_kept_in_the_earlier_flat_layout_is_not_saved_as_a_file(
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
    tmp_path: Path,
) -> None:
    """The earlier layout kept two flat files and the mappings elsewhere: not one folder."""
    store = ReleaseStore(tmp_path / "private" / "releases")
    sign_flat(store, prior_period(sample_tb, sample_mappings, ifrs))
    with pytest.raises(ReleaseStoreError, match="not a release folder"):
        store.files(CLIENT, date(2024, 12, 31))
    _, client = program(tmp_path)
    reply = client.get(f"/api/history/{CLIENT}/2024-12-31/file")
    assert (reply.status_code, reply.json()["message"]) == (409, NOT_SAVED_AS_FILE)
    assert client.get(f"/api/history/{CLIENT}/2024-12-31").status_code == 200  # still readable


# --- the store and the archive, alone ------------------------------------------------------------


def test_the_store_hands_out_the_three_files_and_only_them(signed: Path) -> None:
    store = ReleaseStore(signed / "private" / "releases")
    (release_folder(signed) / "notes.txt").write_text("not part of the release")
    files = store.files(CLIENT, END)
    assert tuple(files) == NAMES
    assert files[NAMES[2]] == (release_folder(signed) / NAMES[2]).read_bytes()
    with pytest.raises(ReleaseStoreError, match="invalid client id"):
        store.files("../other", END)


def test_pack_takes_exactly_the_three_files_of_the_period() -> None:
    files = dict.fromkeys(NAMES, b"x")
    packed = pack(files, CLIENT, END)
    with zipfile.ZipFile(io.BytesIO(packed)) as archive:
        manifest = Manifest.model_validate_json(archive.read(package.MANIFEST))
        stamps = {info.date_time for info in archive.infolist()}
    assert manifest.files == dict.fromkeys(NAMES, digest(b"x"))
    assert stamps == {(1980, 1, 1, 0, 0, 0)}  # no clock in the file: the bytes never vary
    for wrong in (
        dict.fromkeys(NAMES[:2], b"x"),  # one missing
        {**files, "notes.txt": b"x"},  # one too many
        {**dict.fromkeys(NAMES[:2], b"x"), "2024-12-31.signoff.yaml": b"x"},  # another period
    ):
        with pytest.raises(PackageError, match="not_a_release_folder"):
            pack(wrong, CLIENT, END)
