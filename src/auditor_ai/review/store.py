"""Where a released period is kept: its statements and its sign-off.

Layout, next to the saved mappings::

    <private_data_dir>/releases/<client_id>/<period_end>/mappings.yaml
    <private_data_dir>/releases/<client_id>/<period_end>/<period_end>.statements.json
    <private_data_dir>/releases/<client_id>/<period_end>/<period_end>.signoff.yaml

Earlier releases used flat statements and sign-off files and a separate mapping store.

The statements file is the prior year the ``yoy_changes`` gate compares
against next period; the sign-off file is the audit trail. Both are written
atomically and never overwritten. Errors name the file, never its content.
"""

import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml
from pydantic import ValidationError

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping.saved import (
    _CLIENT_ID,
    ClientMappings,
    SavedMappingsError,
    _client_id_adapter,
    to_yaml,
)
from auditor_ai.review.models import SignOff, statements_digest
from auditor_ai.statements import FinancialStatements
from auditor_ai.taxonomy import UniqueKeySafeLoader

RELEASES_SUBDIR = "releases"
_STATEMENTS = re.compile(r"^(\d{4}-\d{2}-\d{2})\.statements\.json$")
_CLIENT_FOLDER = re.compile(_CLIENT_ID)


class ReleaseStoreError(SavedMappingsError):
    """A release file is missing, malformed, inconsistent, or would be overwritten."""


class ReleaseWriteError(ReleaseStoreError):
    """The release could not be published and can be retried."""


class _QuotedDumper(yaml.SafeDumper):
    pass


def _quoted(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style='"')


_QuotedDumper.add_representer(str, _quoted)


def _write_atomic(path: Path, text: str) -> None:
    """Write ``text`` to a new file; ``save`` has already checked that nothing is overwritten."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` to a new file, byte for byte; the caller has checked nothing is
    overwritten. As ``_write_atomic``, for a file whose bytes must not change."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class Release:
    """One signed period as read back from the store."""

    statements: FinancialStatements
    signoff: SignOff


@dataclass(frozen=True)
class ReleaseStore:
    root: Path

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "ReleaseStore":
        s = settings or get_settings()
        return cls(root=s.private_data_dir / RELEASES_SUBDIR)

    def client_dir(self, client_id: str) -> Path:
        try:
            valid = _client_id_adapter.validate_python(client_id)
        except ValidationError as exc:
            raise ReleaseStoreError("invalid client id") from exc
        return self.root / valid

    def paths(self, client_id: str, period_end: date) -> tuple[Path, Path]:
        folder = self.client_dir(client_id)
        stem = period_end.isoformat()
        if (folder / stem).is_dir():
            folder = folder / stem
        return folder / f"{stem}.statements.json", folder / f"{stem}.signoff.yaml"

    def clients(self) -> list[str]:
        """The ids of the clients with at least one signed period, sorted."""
        if not self.root.is_dir():
            return []
        valid = (p.name for p in self.root.iterdir() if p.is_dir() and _CLIENT_FOLDER.match(p.name))
        return sorted(name for name in valid if self.periods(name))

    def periods(self, client_id: str) -> list[date]:
        """Signed period ends, oldest first."""
        folder = self.client_dir(client_id)
        if not folder.is_dir():
            return []
        found = []
        for path in sorted(folder.iterdir()):
            if path.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.name):
                found.append(date.fromisoformat(path.name))
                continue
            match = _STATEMENTS.match(path.name)
            if match:
                found.append(date.fromisoformat(match.group(1)))
        return sorted(set(found))

    def save(self, fs: FinancialStatements, signoff: SignOff) -> tuple[Path, Path]:
        """Write both files. The sign-off must vouch for exactly these statements."""
        statements_path, signoff_path = self.paths(signoff.client_id, signoff.period_end)
        if statements_path.exists() or signoff_path.exists():
            raise ReleaseStoreError(
                f"{statements_path.parent / signoff.period_end.isoformat()}.* already exists; "
                "releases are never overwritten"
            )
        self._write_pair(fs, signoff, statements_path, signoff_path)
        return statements_path, signoff_path

    def publish(
        self, fs: FinancialStatements, signoff: SignOff, mappings: ClientMappings
    ) -> tuple[Path, Path, Path]:
        """Publish all three files with one same-volume directory rename."""
        if (mappings.client_id, mappings.period_end, mappings.version) != (
            signoff.client_id,
            signoff.period_end,
            signoff.mapping_version,
        ):
            raise ReleaseStoreError("the mappings do not match the sign-off")
        folder = self.client_dir(signoff.client_id)
        period = signoff.period_end.isoformat()
        target = folder / period
        duplicate = "This period already exists; signed releases are never overwritten."
        if target.exists() or (folder / f"{period}.signoff.yaml").exists():
            raise ReleaseStoreError(duplicate)
        statements_name = f"{period}.statements.json"
        signoff_name = f"{period}.signoff.yaml"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder, prefix=".pending-") as stage_name:
                stage = Path(stage_name)
                _write_atomic(stage / "mappings.yaml", to_yaml(mappings))
                self._write_pair(fs, signoff, stage / statements_name, stage / signoff_name)
                # A concurrent winner has a non-empty directory, which rename cannot replace.
                stage.rename(target)
        except OSError as exc:
            if target.is_dir():
                raise ReleaseStoreError(duplicate) from exc
            raise ReleaseWriteError(
                "Could not save the release. Check disk access and retry."
            ) from exc
        return target / "mappings.yaml", target / statements_name, target / signoff_name

    @staticmethod
    def _write_pair(
        fs: FinancialStatements, signoff: SignOff, statements_path: Path, signoff_path: Path
    ) -> None:
        if signoff.statements_sha256 != statements_digest(fs):
            raise ReleaseStoreError(
                "the sign-off's statements digest does not match the statements"
            )
        if signoff.period_end != fs.period_end:
            raise ReleaseStoreError("the sign-off's period end does not match the statements")
        _write_atomic(statements_path, fs.model_dump_json(indent=1) + "\n")
        header = (
            f"# Sign-off of client {signoff.client_id!r} for the period ending "
            f"{signoff.period_end.isoformat()}. CONFIDENTIAL. Written by the application.\n"
        )
        body = yaml.dump(
            signoff.model_dump(mode="json"),
            Dumper=_QuotedDumper,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )
        _write_atomic(signoff_path, header + body)

    def load(self, client_id: str, period_end: date) -> Release:
        statements_path, signoff_path = self.paths(client_id, period_end)
        try:
            fs = FinancialStatements.model_validate_json(
                statements_path.read_text(encoding="utf-8")
            )
        except OSError as exc:
            raise ReleaseStoreError(f"cannot read {statements_path}: {exc.strerror}") from exc
        except (ValidationError, UnicodeDecodeError) as exc:  # not valid, or not text at all
            raise ReleaseStoreError(f"{statements_path}: invalid statements file") from exc
        try:
            text = signoff_path.read_text(encoding="utf-8")
            # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
            # rejects duplicate keys, so only plain data types are constructed.
            data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
            signoff = SignOff.model_validate(data)
        except OSError as exc:
            raise ReleaseStoreError(f"cannot read {signoff_path}: {exc.strerror}") from exc
        except (yaml.YAMLError, ValidationError, UnicodeDecodeError) as exc:
            raise ReleaseStoreError(f"{signoff_path}: invalid sign-off file") from exc
        if signoff.statements_sha256 != statements_digest(fs):
            raise ReleaseStoreError(
                f"{statements_path}: the statements do not match the digest in the sign-off; "
                "one of the files was edited or damaged"
            )
        if signoff.client_id != client_id or signoff.period_end != period_end:
            raise ReleaseStoreError(f"{signoff_path}: file does not belong at this path")
        return Release(fs, signoff)

    def files(self, client_id: str, period_end: date) -> dict[str, bytes]:
        """The three files of one signed period's folder, by name, exactly as they are on
        the disk: what an engagement file holds (``review/package.py``). Read-only. Raises
        ``ReleaseStoreError`` when the period is not kept as one folder with its three files
        (the earlier flat layout) or a file cannot be read."""
        stem = period_end.isoformat()
        folder = self.client_dir(client_id) / stem
        names = ("mappings.yaml", f"{stem}.statements.json", f"{stem}.signoff.yaml")
        try:
            return {name: (folder / name).read_bytes() for name in names}
        except OSError as exc:
            raise ReleaseStoreError(f"{folder}: not a release folder with its three files") from exc

    def adopt(self, client_id: str, period_end: date, files: Mapping[str, bytes]) -> Path:
        """Keep a signed period whose files were checked elsewhere (an engagement file,
        ``review/package.py``): the three files are written, byte for byte, into a staging
        folder beside the others and published with one same-volume directory rename, as
        ``publish`` does. Append-only: a period already here raises ``ReleaseStoreError``
        and nothing is written. Only the three names of a release folder are ever written."""
        folder = self.client_dir(client_id)
        period = period_end.isoformat()
        names = ("mappings.yaml", f"{period}.statements.json", f"{period}.signoff.yaml")
        if set(files) != set(names):
            raise ReleaseStoreError("not the three files of a release folder")
        target = folder / period
        duplicate = "This period already exists; signed releases are never overwritten."
        if target.exists() or any((folder / name).exists() for name in names[1:]):
            raise ReleaseStoreError(duplicate)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder, prefix=".pending-") as stage_name:
                stage = Path(stage_name)
                for name in names:
                    _write_bytes_atomic(stage / name, files[name])
                # A concurrent winner has a non-empty directory, which rename cannot replace.
                stage.rename(target)
        except OSError as exc:
            if target.is_dir():
                raise ReleaseStoreError(duplicate) from exc
            raise ReleaseWriteError(
                "Could not save the release. Check disk access and retry."
            ) from exc
        return target

    def latest_before(self, client_id: str, period_end: date) -> Release | None:
        """The most recent signed period that ended before ``period_end``: the prior year."""
        earlier = [p for p in self.periods(client_id) if p < period_end]
        if not earlier:
            return None
        return self.load(client_id, earlier[-1])
