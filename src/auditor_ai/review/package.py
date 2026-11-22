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
order and timestamps), so two copies of the same period are the same file. Nothing here
reads or writes the disk, and nothing here logs: the caller hands over bytes and gets bytes.
"""

import hashlib
import io
import json
import zipfile
from collections.abc import Mapping
from datetime import date
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from auditor_ai.mapping.saved import ClientId
from auditor_ai.review.models import Sha256

EXTENSION: Final = ".auditorai"
FORMAT_VERSION: Final = 1
MANIFEST: Final = "manifest.json"
MAPPINGS: Final = "mappings.yaml"
_EPOCH: Final = (1980, 1, 1, 0, 0, 0)
"""The timestamp of every entry: the earliest a zip can hold, so the bytes never vary."""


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
