"""Opening an engagement file (ADR 0014): a signed period saved on another computer.

The file is untrusted input. Every refusal below is one fixture: an archive built by hand
from a good copy, with one thing wrong. After each refusal the receiving computer's private
folder is exactly as it was: nothing is written before every check has passed. Synthetic
data only; "another computer" is a second scratch private folder."""

import io
import json
import os
import tempfile
import warnings
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_engagement_file import CLIENT, END, NAMES, URL, release_folder, tree
from test_web_continue import start
from test_web_engagement import create, program, sign_a_period
from test_web_upload import OCTETS

from auditor_ai.config import get_settings
from auditor_ai.ingest import reader
from auditor_ai.mapping import MappingStore
from auditor_ai.mapping.saved import ClientMappings, entries_digest, from_yaml, to_yaml
from auditor_ai.review import ReleaseStore, ReleaseStoreError, package
from auditor_ai.review.package import PackageError, digest, unpack, verify
from auditor_ai.review.store import ReleaseWriteError
from auditor_ai.web.app import FILE_NOT_KEPT_MESSAGE, OPEN_FROM_HOME_MESSAGE
from auditor_ai.web.history import (
    ALREADY_HERE,
    CHANGED_OR_DAMAGED,
    NOT_AN_ENGAGEMENT_FILE,
    NOT_WHAT_IT_HOLDS,
    OPEN_REFUSALS,
)

MANIFEST = package.MANIFEST
SENTINELS = ("Sample Trading", CLIENT, "2025-12-31", "Zeina", "135000", "auditorai", "private")
Entries = list[tuple[str, bytes]]


def entries_of(archive: bytes) -> Entries:
    with zipfile.ZipFile(io.BytesIO(archive)) as held:
        return [(name, held.read(name)) for name in held.namelist()]


def rezip(entries: Entries) -> bytes:
    """An archive with exactly these entries, in this order (names may repeat)."""
    buffer = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(buffer, "w") as archive:
        warnings.simplefilter("ignore", UserWarning)  # zipfile warns about a repeated name
        for name, data in entries:
            entry = zipfile.ZipInfo(name)
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, data)
    return buffer.getvalue()


def with_manifest(entries: Entries, **changed: Any) -> Entries:
    """The same entries with the manifest rewritten: its digests recomputed from the files
    as they now are, then ``changed`` applied on top."""
    files = [(name, data) for name, data in entries if name != MANIFEST]
    manifest = json.loads(dict(entries)[MANIFEST])
    manifest["files"] = {name: digest(data) for name, data in files}
    manifest.update(changed)
    return [(MANIFEST, json.dumps(manifest).encode("utf-8")), *files]


def replaced(entries: Entries, name: str, data: bytes) -> Entries:
    return [(n, data if n == name else d) for n, d in entries]


def renamed(entries: Entries, old: str, new: str) -> Entries:
    return [(new if n == old else n, d) for n, d in entries]


@pytest.fixture(scope="module")
def copy(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """A good engagement file: the sample client's 2025, saved on the first computer."""
    first = tmp_path_factory.mktemp("first-computer")
    sign_a_period(first)
    saved = program(first)[1].get(URL)
    assert saved.status_code == 200
    return bytes(saved.content)


@pytest.fixture
def other(tmp_path: Path) -> Path:
    """Another computer: an empty private folder."""
    return tmp_path


@pytest.fixture
def client(other: Path) -> TestClient:
    return program(other)[1]


def send(client: TestClient, data: bytes) -> Any:
    return client.post("/api/engagement-file", content=data, headers=OCTETS)


# --- the round trip -------------------------------------------------------------------------------


def test_a_copy_opens_on_an_empty_computer_with_the_same_statements(
    copy: bytes, other: Path, client: TestClient
) -> None:
    assert client.get("/api/home").json()["clients"] == []
    reply = send(client, copy)
    assert reply.status_code == 200, reply.text
    assert reply.json() == {
        "outcome": "opened",
        "client_id": CLIENT,
        "entity": "Sample Trading SAL",
        "period_end": "2025-12-31",
        "message": (
            "Opened Sample Trading SAL, period ending 31 December 2025. It is listed below "
            "like any signed period, and opens read-only."
        ),
    }
    sent = dict(entries_of(copy))
    statements = (release_folder(other) / NAMES[1]).read_text(encoding="utf-8")
    assert statements == sent[NAMES[1]].decode("utf-8")  # equal as strings
    assert {n: (release_folder(other) / n).read_bytes() for n in NAMES} == {
        n: sent[n] for n in NAMES
    }  # and every file byte for byte
    assert sorted(p.name for p in release_folder(other).iterdir()) == sorted(NAMES)
    # It appears on Home like any signed period, and opens read-only.
    (listed,) = client.get("/api/home").json()["clients"]
    assert (listed["client_id"], listed["entity"], listed["latest_period_end"]) == (
        CLIENT,
        "Sample Trading SAL",
        "2025-12-31",
    )
    assert listed["signed_by"] == "Zeina"
    shown = client.get(f"/api/history/{CLIENT}/2025-12-31").json()
    assert (shown["signed"], shown["signed_by"], shown["currency"]) == (True, "Zeina", "USD")
    assert shown["statements"]
    # The same checks a period signed here passes, and last period's choices for next year.
    store = ReleaseStore(other / "private" / "releases")
    assert store.load(CLIENT, END).signoff.signed_by == "Zeina"
    mappings = MappingStore(other / "private" / "mappings").load(CLIENT, END)
    assert mappings.version == store.load(CLIENT, END).signoff.mapping_version
    assert client.get(URL).content == copy  # and a copy saved here is the same file again


def test_the_same_period_opened_again_is_already_on_this_computer(
    copy: bytes, other: Path, client: TestClient
) -> None:
    assert send(client, copy).status_code == 200
    before = tree(other)
    again = send(client, copy)
    assert again.status_code == 200
    assert (again.json()["outcome"], again.json()["message"]) == ("already", ALREADY_HERE)
    assert tree(other) == before


def test_a_period_already_here_with_other_content_is_never_overwritten(
    copy: bytes, other: Path
) -> None:
    sign_a_period(other)  # the same client and period, signed here: another sign-off
    _, client = program(other)
    before = tree(other)
    reply = send(client, copy)
    assert reply.status_code == 409
    assert reply.json()["message"] == (
        "The period ending 31 December 2025 of client sample_sal is already on this "
        "computer, and it is not the same as the one in this file. Nothing was changed: a "
        "signed period is never replaced."
    )
    assert tree(other) == before


def test_a_period_kept_here_in_the_earlier_flat_layout_is_not_replaced_either(
    copy: bytes, other: Path
) -> None:
    files = dict(entries_of(copy)[1:])
    flat = other / "private" / "releases" / CLIENT
    flat.mkdir(parents=True)
    for name in NAMES[1:]:  # the earlier layout: the statements and the sign-off, flat
        (flat / name).write_bytes(files[name])
    _, client = program(other)
    before = tree(other)
    reply = send(client, copy)
    assert reply.status_code == 409
    assert "a signed period is never replaced" in reply.json()["message"]
    assert tree(other) == before


# --- one fixture per refusal ----------------------------------------------------------------------

BAD_NAMES = ("../evil.yaml", "/etc/evil.yaml", "C:\\evil.yaml", "sub/mappings.yaml", "..\\x", "..")


def one_changed_byte(entries: Entries) -> Entries:
    statements = dict(entries)[NAMES[1]]
    return replaced(entries, NAMES[1], statements.replace(b"135000", b"135001", 1))


def other_statements_with_true_digests(entries: Entries) -> Entries:
    """The statements edited and the manifest's digests recomputed to match: only the
    sign-off's own digest of the statements still tells."""
    return with_manifest(one_changed_byte(entries))


def another_clients_file(entries: Entries) -> Entries:
    return with_manifest(entries, client_id="another-client")


def another_periods_file(entries: Entries) -> Entries:
    moved = [(name.replace("2025-12-31", "2024-12-31"), data) for name, data in entries]
    return with_manifest(moved, period_end="2024-12-31")


def other_mappings(entries: Entries) -> Entries:
    """Mappings that are well formed for this client and period, but not the version the
    sign-off names."""
    text = dict(entries)["mappings.yaml"].decode("utf-8")
    version = next(line for line in text.splitlines() if line.startswith('"version"'))
    return with_manifest(
        replaced(entries, "mappings.yaml", text.replace(version, '"version": "0000"').encode())
    )


def whole_mappings_of_another_version(entries: Entries) -> Entries:
    """A mappings file that holds together on its own (its version is the digest of its
    entries) but is one entry short of what was signed: only the sign-off's mapping version
    still tells."""
    signed = from_yaml(dict(entries)["mappings.yaml"].decode("utf-8"), "mappings.yaml")
    fewer = signed.entries[:-1]
    other = ClientMappings.model_validate(
        {
            **signed.model_dump(mode="json"),
            "entries": [entry.model_dump(mode="json") for entry in fewer],
            "version": entries_digest(fewer),
        }
    )
    assert other.version != signed.version
    return with_manifest(replaced(entries, "mappings.yaml", to_yaml(other).encode("utf-8")))


REFUSALS: dict[str, tuple[Callable[[Entries], bytes], str]] = {
    "not a zip": (lambda e: b"this is not an archive", "not_a_zip"),
    "an empty file": (lambda e: b"", "not_a_zip"),
    "a truncated archive": (lambda e: rezip(e)[:200], "not_a_zip"),
    "five entries": (lambda e: rezip([*e, ("notes.txt", b"x")]), "too_many_entries"),
    "no manifest": (lambda e: rezip(e[1:]), "wrong_entries"),
    "an extra entry instead of the mappings": (
        lambda e: rezip(renamed(e, "mappings.yaml", "notes.txt")),
        "wrong_entries",
    ),
    "a missing file": (lambda e: rezip(e[:-1]), "wrong_entries"),
    "the same name twice": (lambda e: rezip([*e[:-1], e[1]]), "wrong_entries"),
    "a manifest that lists another file": (
        lambda e: rezip(with_manifest(e, files={"notes.txt": "0" * 64})),
        "wrong_entries",
    ),
    "a manifest that is not JSON": (lambda e: rezip(replaced(e, MANIFEST, b"{")), "bad_manifest"),
    "a manifest of another format version": (
        lambda e: rezip(with_manifest(e, format_version=2)),
        "bad_manifest",
    ),
    "a manifest with a client code that is a path": (
        lambda e: rezip(with_manifest(e, client_id="../../other")),
        "bad_manifest",
    ),
    "a manifest with a field of its own": (
        lambda e: rezip(with_manifest(e, target="C:/Windows")),
        "bad_manifest",
    ),
    "one changed byte": (lambda e: rezip(one_changed_byte(e)), "digest_mismatch"),
    "a wrong digest in the manifest": (
        lambda e: rezip(
            with_manifest(e, files={**json.loads(e[0][1])["files"], NAMES[2]: "f" * 64})
        ),
        "digest_mismatch",
    ),
    "statements the sign-off does not vouch for": (
        lambda e: rezip(other_statements_with_true_digests(e)),
        "not_as_signed",
    ),
    "a manifest that names another client than the sign-off": (
        lambda e: rezip(another_clients_file(e)),
        "not_as_signed",
    ),
    "a manifest that names another period than the sign-off": (
        lambda e: rezip(another_periods_file(e)),
        "not_as_signed",
    ),
    "mappings whose version line was edited": (
        lambda e: rezip(other_mappings(e)),
        "not_as_signed",
    ),
    "whole mappings that are not the version the sign-off names": (
        lambda e: rezip(whole_mappings_of_another_version(e)),
        "not_as_signed",
    ),
    **{
        f"an entry named {name!r}": (
            lambda e, name=name: rezip(renamed(e, "mappings.yaml", name)),  # type: ignore[misc]
            "bad_name",
        )
        for name in BAD_NAMES
    },
}


@pytest.mark.parametrize("case", REFUSALS, ids=list(REFUSALS))
def test_a_file_that_fails_a_check_is_refused_and_nothing_is_written(
    case: str, copy: bytes, other: Path, client: TestClient
) -> None:
    build, kind = REFUSALS[case]
    bad = build(entries_of(copy))
    with pytest.raises(PackageError) as refused:
        verify(*unpack(bad))
    assert refused.value.kind == kind
    before = tree(other)
    reply = send(client, bad)
    assert reply.status_code == 422, reply.text
    assert reply.json()["detail"] == f"refused: {kind}"
    assert reply.json()["message"] == OPEN_REFUSALS[kind]
    assert tree(other) == before  # nothing under the private folder, not even a folder
    assert not (other / "private" / "releases").exists()
    assert client.get("/api/home").json()["clients"] == []


def test_every_check_has_a_sentence_for_the_accountant() -> None:
    from test_web_ui_words import forbidden_in  # noqa: PLC0415 (the list of UI rule 1)

    assert {kind for _, kind in REFUSALS.values()} | {
        "too_large",
        "expands_too_much",
        "damaged",
    } == (set(OPEN_REFUSALS))
    said = {*OPEN_REFUSALS.values(), ALREADY_HERE, FILE_NOT_KEPT_MESSAGE, OPEN_FROM_HOME_MESSAGE}
    assert said >= {NOT_AN_ENGAGEMENT_FILE, NOT_WHAT_IT_HOLDS, CHANGED_OR_DAMAGED}
    for text in said:
        assert forbidden_in(text) == [], text
        assert "Nothing was changed" in text or "Go to Home" in text or ".auditorai" in text


def test_a_zip_bomb_is_refused_by_the_size_it_declares(
    copy: bytes, other: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Five megabytes of zeros in a few kilobytes: refused before anything is decompressed."""
    assert package.MAX_UNCOMPRESSED_BYTES == reader.MAX_UNCOMPRESSED_BYTES  # the ingest limit
    assert package.MAX_FILE_BYTES == reader.MAX_FILE_BYTES
    bomb = rezip(replaced(entries_of(copy), "mappings.yaml", b"\0" * 5_000_000))
    assert len(bomb) < 20_000
    monkeypatch.setattr(package, "MAX_UNCOMPRESSED_BYTES", 1_000_000)
    read: list[str] = []
    real_read = package._read
    monkeypatch.setattr(
        package, "_read", lambda a, entry: read.append(entry.filename) or real_read(a, entry)
    )
    reply = send(client, bomb)
    assert (reply.status_code, reply.json()["detail"]) == (422, "refused: expands_too_much")
    assert reply.json()["message"] == NOT_WHAT_IT_HOLDS
    assert read == []  # not one entry was decompressed
    assert not (other / "private").exists() or tree(other) == {}


def test_an_entry_that_is_larger_than_it_declares_is_not_read_past_its_size(copy: bytes) -> None:
    """A header can lie about the size: an entry is read up to what it declares plus one
    byte, and anything more is a refusal, not memory."""
    entries = entries_of(copy)
    lying = bytearray(rezip(replaced(entries, "mappings.yaml", b"A" * 4000)))
    for claimed, kind in ((10, "damaged"), (5000, "expands_too_much")):
        with zipfile.ZipFile(io.BytesIO(bytes(lying))) as archive:
            entry = archive.getinfo("mappings.yaml")
            entry.file_size = claimed  # what a forged central directory would claim
            with pytest.raises(PackageError) as refused:
                package._read(archive, entry)
        assert refused.value.kind == kind, claimed  # fewer bytes or more: never taken as said


def test_a_file_over_the_size_cap_is_refused_while_it_is_read(
    copy: bytes, other: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(package, "MAX_FILE_BYTES", len(copy) - 1)
    reply = send(client, copy)
    assert (reply.status_code, reply.json()["detail"]) == (413, "file too large")
    assert reply.json()["message"] == NOT_WHAT_IT_HOLDS
    with pytest.raises(PackageError) as refused:
        unpack(copy)
    assert refused.value.kind == "too_large"
    assert not (other / "private" / "releases").exists()
    monkeypatch.setattr(package, "MAX_FILE_BYTES", len(copy))
    assert send(client, copy).status_code == 200  # at the cap: read and checked


def test_a_password_protected_or_damaged_entry_is_refused(copy: bytes, client: TestClient) -> None:
    damaged = bytearray(copy)
    with zipfile.ZipFile(io.BytesIO(copy)) as archive:
        start_of_data = archive.getinfo(NAMES[1]).header_offset + 60
    damaged[start_of_data] ^= 0xFF  # one bit of the compressed statements
    reply = send(client, bytes(damaged))
    assert reply.status_code == 422
    assert reply.json()["message"] == CHANGED_OR_DAMAGED


# --- nothing is written before every check has passed ---------------------------------------------


def test_the_scratch_folder_of_the_last_check_is_outside_the_private_folder_and_removed(
    copy: bytes, other: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[Path] = []
    real = tempfile.mkdtemp

    def recording(*args: Any, **kwargs: Any) -> str:
        made.append(Path(real(*args, **kwargs)))
        return str(made[-1])

    monkeypatch.setattr(tempfile, "mkdtemp", recording)
    before_keeping: list[list[Path]] = []
    real_adopt = ReleaseStore.adopt

    def adopt(self: ReleaseStore, *args: Any) -> Path:
        before_keeping.append(list(made))  # every folder made while the file was checked
        assert all(not folder.exists() for folder in made)  # the checks are over, all removed
        return real_adopt(self, *args)

    monkeypatch.setattr(ReleaseStore, "adopt", adopt)
    private = (other / "private").resolve()
    bad = rezip(other_statements_with_true_digests(entries_of(copy)))
    assert send(client, bad).status_code == 422
    assert before_keeping == []  # the store was never asked to keep a refused file
    assert len(made) == 1  # the scratch folder of the last check
    assert not private.exists()  # and nothing at all under the private folder
    assert send(client, copy).status_code == 200
    (scratch,) = before_keeping
    assert len(scratch) == 2
    for folder in scratch:
        assert private not in folder.resolve().parents  # outside the private folder
        assert not folder.exists()
    # Only after the checks: the store's own staging folder, beside the client's periods.
    (staging,) = made[2:]
    assert staging.parent == private / "releases" / CLIENT
    assert not staging.exists()


def test_a_period_that_cannot_be_written_leaves_nothing_behind(
    copy: bytes, other: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(self: Path, target: Any) -> Path:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "rename", full)
    reply = send(client, copy)
    assert (reply.status_code, reply.json()["message"]) == (503, FILE_NOT_KEPT_MESSAGE)
    monkeypatch.undo()
    assert tree(other) == {}  # no half-written period, no staging folder
    assert list((other / "private" / "releases" / CLIENT).iterdir()) == []
    assert client.get("/api/home").json()["clients"] == []
    assert send(client, copy).status_code == 200  # and it opens once the disk allows


# --- who may send one, and what the log holds -----------------------------------------------------


def test_the_file_is_sent_as_raw_bytes_from_home_only(
    copy: bytes, other: Path, client: TestClient
) -> None:
    as_text = client.post(
        "/api/engagement-file", content=copy, headers={"Content-Type": "text/plain"}
    )
    assert as_text.status_code == 415
    assert create(client).status_code == 200  # an engagement is open: not on Home
    inside = send(client, copy)
    assert (inside.status_code, inside.json()["message"]) == (409, OPEN_FROM_HOME_MESSAGE)
    start(client)
    assert send(client, copy).status_code == 409  # nor while a review is open
    assert not (other / "private" / "releases").exists()
    keyless = TestClient(client.app)
    assert keyless.post("/api/engagement-file", content=copy, headers=OCTETS).status_code == 401
    assert keyless.get(URL).status_code == 401
    foreign = client.post(
        "/api/engagement-file", content=copy, headers={**OCTETS, "Origin": "https://evil.example"}
    )
    assert foreign.status_code == 403


def test_nothing_of_an_engagement_file_reaches_the_log(
    copy: bytes,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    entries = entries_of(copy)
    assert send(client, rezip(one_changed_byte(entries))).status_code == 422
    assert send(client, rezip(renamed(entries, "mappings.yaml", "../evil.yaml"))).status_code == 422
    assert send(client, copy).status_code == 200
    assert send(client, copy).json()["outcome"] == "already"
    assert client.get(URL).status_code == 200
    logged = capsys.readouterr().err
    records = [json.loads(line) for line in logged.splitlines() if line.startswith("{")]
    assert [r["event"] for r in records] == [
        "engagement_file_refused: PackageError",
        "engagement_file_refused: PackageError",
    ]  # the class of each refusal, and nothing for a file that was opened or saved
    for private in (*SENTINELS, "evil", "mappings", "statements"):
        assert private not in logged, private


# --- the store, alone -----------------------------------------------------------------------------


def test_the_store_adopts_only_the_three_files_and_never_overwrites(
    copy: bytes, tmp_path: Path
) -> None:
    files = dict(entries_of(copy)[1:])
    store = ReleaseStore(tmp_path / "releases")
    for wrong in ({**files, "notes.txt": b"x"}, {n: files[n] for n in NAMES[:2]}, {"../x": b"x"}):
        with pytest.raises(ReleaseStoreError, match="not the three files"):
            store.adopt(CLIENT, END, wrong)
    assert not (tmp_path / "releases").exists()
    target = store.adopt(CLIENT, END, files)
    assert target == tmp_path / "releases" / CLIENT / "2025-12-31"
    assert store.files(CLIENT, END) == files
    assert sorted(p.name for p in target.parent.iterdir()) == ["2025-12-31"]  # no staging left
    with pytest.raises(ReleaseStoreError, match="never overwritten"):
        store.adopt(CLIENT, END, {**files, "mappings.yaml": b"changed"})
    assert store.files(CLIENT, END) == files  # the first one stands
    with pytest.raises(ReleaseStoreError, match="invalid client id"):
        store.adopt("../other", END, files)


def test_the_store_does_not_adopt_over_a_period_kept_in_the_earlier_flat_layout(
    copy: bytes, tmp_path: Path
) -> None:
    files = dict(entries_of(copy)[1:])
    store = ReleaseStore(tmp_path / "releases")
    flat = tmp_path / "releases" / CLIENT
    flat.mkdir(parents=True)
    (flat / NAMES[2]).write_bytes(files[NAMES[2]])  # the earlier layout: flat files
    with pytest.raises(ReleaseStoreError, match="never overwritten"):
        store.adopt(CLIENT, END, files)
    assert sorted(p.name for p in flat.iterdir()) == [NAMES[2]]


def test_a_rename_that_loses_to_another_writer_is_a_duplicate_not_a_write_error(
    copy: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = dict(entries_of(copy)[1:])
    store = ReleaseStore(tmp_path / "releases")
    real = Path.rename

    def lost(self: Path, target: Any) -> Path:
        Path(target).mkdir()  # another request published the period first
        (Path(target) / "mappings.yaml").write_bytes(b"theirs")
        raise OSError(39, "Directory not empty")

    monkeypatch.setattr(Path, "rename", lost)
    with pytest.raises(ReleaseStoreError, match="never overwritten") as raced:
        store.adopt(CLIENT, END, files)
    assert not isinstance(raced.value, ReleaseWriteError)
    monkeypatch.setattr(Path, "rename", real)
    assert (
        tmp_path / "releases" / CLIENT / "2025-12-31" / "mappings.yaml"
    ).read_bytes() == b"theirs"


def test_a_byte_file_that_cannot_be_written_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auditor_ai.review import store as store_module  # noqa: PLC0415

    def cut(source: Any, target: Any) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "replace", cut)
    with pytest.raises(OSError, match="Input/output error"):
        store_module._write_bytes_atomic(tmp_path / "mappings.yaml", b"x")
    assert list(tmp_path.iterdir()) == []
