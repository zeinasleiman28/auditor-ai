"""The engagement file: one signed period as one file the firm owns (ADR 0014).

``<client code>-<period end>.auditorai`` is a zip archive that holds exactly the three files
of that period's release folder and a manifest::

    manifest.json                    format version, client code, period end, SHA-256 per file
    mappings.yaml                    the mappings the statements were built from
    <period end>.statements.json     the signed statements
    <period end>.signoff.yaml        who signed, when, and the digest of the statements

The firm can copy it to a USB stick, keep it as a backup and open it on another computer.
Nothing in it is new: the three files are byte for byte the ones the sign-off wrote, so the
digest in the sign-off still vouches for the statements wherever the file travels.

``pack`` builds the archive. Its bytes depend only on the files and the period (fixed entry
order and timestamps), so two copies of the same period are the same file.

``unpack`` and ``verify`` open one. An engagement file comes from outside (a USB stick, an
email, another computer), so it is untrusted input and is checked in this order, each check
before the next looks at anything more:

1. the size cap (the ingest cap for a file);
2. it is a zip archive;
3. the entry count, and the uncompressed size the archive declares (the ingest limit), and no
   entry is ever read past its declared size;
4. every entry name is a plain file name (no folder, no ``..``, no absolute path, no drive
   letter), and the names are exactly the manifest and the three files allowed for the client
   and the period the manifest names;
5. every file's SHA-256 is the one in the manifest;
6. the statements match the digest in the sign-off, and the files belong to that client and
   period: ``ReleaseStore.load`` itself reads them back, from a scratch folder outside the
   private folder, and the mappings are the version the sign-off names.

Only then does the caller keep the files (``ReleaseStore.adopt``). Nothing here writes under
the private folder, and nothing here logs: a refusal is a ``PackageError`` whose ``kind``
names the check that failed and nothing of the file's content.
"""

import hashlib
import io
import json
import shutil
import tempfile
import zipfile
import zlib
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from auditor_ai.ingest import reader
from auditor_ai.mapping.saved import ClientId, MappingStore, SavedMappingsError
from auditor_ai.review.models import Sha256
from auditor_ai.review.store import RELEASES_SUBDIR, Release, ReleaseStore

EXTENSION: Final = ".auditorai"
FORMAT_VERSION: Final = 1
MANIFEST: Final = "manifest.json"
MAPPINGS: Final = "mappings.yaml"
_EPOCH: Final = (1980, 1, 1, 0, 0, 0)
"""The timestamp of every entry: the earliest a zip can hold, so the bytes never vary."""
MAX_FILE_BYTES = reader.MAX_FILE_BYTES
MAX_UNCOMPRESSED_BYTES = reader.MAX_UNCOMPRESSED_BYTES
"""The ingest limits for a file and for what a zip may expand to, reused as they are."""
MAX_ENTRIES: Final = 4
"""The manifest and the three files of a release folder: an engagement file holds no more."""


class PackageError(ValueError):
    """An engagement file that cannot be built or cannot be opened: ``kind`` is the short
    constant the tests and the log know; nothing of the file's content is in it."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class Manifest(BaseModel):
    """What the archive says it holds: which client and period, and each file's digest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    format_version: Literal[1]
    client_id: ClientId
    period_end: date
    files: dict[str, Sha256]


def file_name(client_id: str, period_end: date) -> str:
    """The generated name of the engagement file: nothing a request sent is part of it
    except a client code and a date the release store has already validated."""
    return f"{client_id}-{period_end.isoformat()}{EXTENSION}"


def release_names(period_end: date) -> tuple[str, str, str]:
    """The three files of a release folder for this period, and so the only entry names an
    engagement file may hold beside its manifest."""
    stem = period_end.isoformat()
    return MAPPINGS, f"{stem}.statements.json", f"{stem}.signoff.yaml"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pack(files: Mapping[str, bytes], client_id: str, period_end: date) -> bytes:
    """The engagement file of one signed period: its three files, unchanged, and the
    manifest. ``PackageError`` when ``files`` is not exactly the three of that period."""
    names = release_names(period_end)
    if set(files) != set(names):
        raise PackageError("not_a_release_folder")
    manifest = Manifest(
        format_version=FORMAT_VERSION,
        client_id=client_id,
        period_end=period_end,
        files={name: digest(files[name]) for name in names},
    )
    listing = json.dumps(manifest.model_dump(mode="json"), indent=1, sort_keys=True) + "\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in ((MANIFEST, listing.encode("utf-8")), *((n, files[n]) for n in names)):
            entry = zipfile.ZipInfo(name, date_time=_EPOCH)
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, data)
    return buffer.getvalue()


def _plain(name: str) -> bool:
    """Whether an entry name is a bare file name: no folder, no ``..``, no absolute path, no
    drive letter, nothing a path could be built from."""
    return bool(name) and name not in (".", "..") and not any(c in name for c in "/\\:\x00")


def _read(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> bytes:
    """One entry, never past the size the archive declares for it (a header can lie)."""
    try:
        with archive.open(entry) as handle:
            data = handle.read(entry.file_size + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as exc:
        raise PackageError("damaged") from exc  # a bad checksum, a password, an odd method
    if len(data) != entry.file_size:
        raise PackageError("expands_too_much")
    return data


def unpack(data: bytes) -> tuple[Manifest, dict[str, bytes]]:
    """The manifest and the three files of an engagement file, once checks 1 to 5 of the
    module's list hold; ``PackageError`` names the first one that does not. Nothing is
    written anywhere."""
    if len(data) > MAX_FILE_BYTES:
        raise PackageError("too_large")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError) as exc:
        raise PackageError("not_a_zip") from exc
    with archive:
        entries = archive.infolist()
        if len(entries) > MAX_ENTRIES:
            raise PackageError("too_many_entries")
        if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
            raise PackageError("expands_too_much")
        by_name = {entry.filename: entry for entry in entries}
        if not all(_plain(name) for name in by_name):
            raise PackageError("bad_name")
        if len(by_name) != len(entries) or MANIFEST not in by_name:
            raise PackageError("wrong_entries")
        try:
            manifest = Manifest.model_validate_json(_read(archive, by_name[MANIFEST]))
        except ValueError as exc:  # not text, not JSON, or not a manifest
            raise PackageError("bad_manifest") from exc
        names = release_names(manifest.period_end)
        if set(by_name) != {MANIFEST, *names} or set(manifest.files) != set(names):
            raise PackageError("wrong_entries")
        files = {name: _read(archive, by_name[name]) for name in names}
    if any(digest(files[name]) != manifest.files[name] for name in names):
        raise PackageError("digest_mismatch")
    return manifest, files


def verify(manifest: Manifest, files: Mapping[str, bytes]) -> Release:
    """Check 6: the unpacked files are one period as it was signed. They are written to a
    scratch folder outside the private folder, laid out as a release folder, and read back
    by ``ReleaseStore.load`` and ``MappingStore.load`` themselves, so an opened file passes
    exactly the checks a period signed here passes: the statements match the digest in the
    sign-off, every file says the client and the period it is kept under, and the mappings
    are the version the sign-off names. The scratch folder is removed whatever happens."""
    client_id, period_end = manifest.client_id, manifest.period_end
    scratch = Path(tempfile.mkdtemp(prefix="auditor-ai-"))
    try:
        releases = ReleaseStore(scratch / RELEASES_SUBDIR)
        folder = releases.client_dir(client_id) / period_end.isoformat()
        folder.mkdir(parents=True)
        for name in release_names(period_end):  # the three allowed names, never an entry's
            (folder / name).write_bytes(files[name])
        release = releases.load(client_id, period_end)
        mappings = MappingStore(scratch / "mappings").load(client_id, period_end)
    except SavedMappingsError as exc:
        raise PackageError("not_as_signed") from exc
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if mappings.version != release.signoff.mapping_version:
        raise PackageError("not_as_signed")
    return release
