"""Saved per-client mappings: the final mappings of a released period, kept for the next.

After a period is released, its final mappings (``AUTO_PASSED`` or ``APPROVED``)
are written to one YAML file per client and period::

    <private_data_dir>/mappings/<client_id>/<period_end>.yaml

The files hold client account names, so they live only under the gitignored
private data folder and nothing here logs. Error messages name the file and the
entry index, never an account name or code.

Rules of the store:

* **Append only.** A file is never overwritten; saving the same client and period
  twice is an error. The latest set is the one with the highest period end.
* **Versioned.** ``version`` is a digest of the entries, written at save time and
  recomputed at load time, so a hand edit or a corrupted file fails loudly. The
  accountant's sign-off (roadmap step 9) cites it as "which mapping version".
* **Quoted scalars.** As in the taxonomy and fixture files, codes, ids and dates
  are quoted strings; a bare ``0401`` would have become the integer 401.
* **Atomic writes.** The file is written next to its final name and moved into
  place, so a crash leaves either the complete file or none.

See docs/adr/0005-saved-mappings-are-files.md for why files and not a database.
"""

import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal, Self

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import (
    FINAL_STATUSES,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
)
from auditor_ai.domain.mapping import QuotedLineId
from auditor_ai.domain.text import QuotedAccountCode, QuotedDate, QuotedLabel, QuotedStr, quoted
from auditor_ai.taxonomy import Taxonomy, UniqueKeySafeLoader

SCHEMA_VERSION: Final = 1
MAPPINGS_SUBDIR = "mappings"
"""Folder under ``Settings.private_data_dir`` that holds one folder per client."""

_CLIENT_ID = r"^[a-z0-9][a-z0-9_-]{0,63}$"
_VERSION = r"^[0-9a-f]{16}$"
_PERIOD_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.yaml$")

ClientId = Annotated[QuotedStr, StringConstraints(pattern=_CLIENT_ID)]
"""A slug the firm chooses for a client. It names a folder, so no separators or dots."""

Version = Annotated[QuotedStr, StringConstraints(pattern=_VERSION)]
"""The first 16 hex digits of the SHA-256 of the canonical entries."""

_client_id_adapter: TypeAdapter[str] = TypeAdapter(ClientId)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("approved_at must carry a timezone (e.g. 2025-03-01T10:00:00+02:00)")
    return value


ApprovedAt = Annotated[datetime, BeforeValidator(quoted), AfterValidator(_aware)]
"""A timezone-aware ISO 8601 instant written as text."""


class BalanceSide(StrEnum):
    """Which side an account's net balance was on when the mapping was saved.

    Next period, a side that flipped is a sign the account may have been
    repurposed. ``ZERO`` and ``MIXED`` give no signal and are not compared.
    """

    DEBIT = "debit"
    CREDIT = "credit"
    ZERO = "zero"
    MIXED = "mixed"
    """The code appears in several currencies whose net balances disagree in side."""


class Approval(BaseModel):
    """Who made the period's mappings final, and when."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    by: QuotedLabel
    """A label for the approver, until the review UI (roadmap step 9) supplies an identity."""
    at: ApprovedAt


class SavedMappingsError(ValueError):
    """A saved mappings file is missing, malformed or inconsistent, or a save is refused."""


class SavedMapping(BaseModel):
    """One account's final mapping, with what is needed to notice a change next period."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    account_code: QuotedAccountCode
    account_name: QuotedLabel
    """The name at the time of release; a different name next period is flagged."""
    target_line_id: QuotedLineId
    balance_side: BalanceSide
    status_at_release: MappingStatus
    """``auto_passed`` or ``approved``: the two statuses that count as final."""
    source_at_release: MappingSource
    """Who proposed the mapping before it became final."""
    approved_by: QuotedLabel
    approved_at: ApprovedAt

    @model_validator(mode="after")
    def _check_final(self) -> Self:
        if self.status_at_release not in FINAL_STATUSES:
            allowed = ", ".join(sorted(s.value for s in FINAL_STATUSES))
            raise ValueError(f"status_at_release must be final ({allowed})")
        return self


def entries_digest(entries: Sequence[SavedMapping]) -> str:
    """The version of a set of entries: order-independent, 16 hex digits of SHA-256."""
    canonical = sorted(
        (entry.model_dump(mode="json") for entry in entries),
        key=lambda item: str(item["account_code"]),
    )
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class ClientMappings(BaseModel):
    """The final mappings of one client for one period, as saved to disk."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1]
    client_id: ClientId
    taxonomy_framework: QuotedStr
    taxonomy_version: QuotedLabel
    period_end: QuotedDate
    version: Version
    entries: tuple[SavedMapping, ...] = Field(min_length=1)

    @classmethod
    def create(
        cls,
        client_id: str,
        taxonomy: Taxonomy,
        period_end: date,
        entries: Sequence[SavedMapping],
    ) -> "ClientMappings":
        """Build a set with its version computed, entries sorted by account code."""
        ordered = tuple(sorted(entries, key=lambda e: e.account_code))
        # Validated from plain data, the way a file arrives: the quoted-scalar rule
        # wants the date as text.
        return cls.model_validate(
            {
                "schema_version": SCHEMA_VERSION,
                "client_id": client_id,
                "taxonomy_framework": taxonomy.framework,
                "taxonomy_version": taxonomy.version,
                "period_end": period_end.isoformat(),
                "version": entries_digest(ordered),
                "entries": ordered,
            }
        )

    def by_code(self) -> dict[str, SavedMapping]:
        """Entries keyed by account code."""
        return {entry.account_code: entry for entry in self.entries}

    @model_validator(mode="after")
    def _check_unique_codes(self) -> Self:
        counts = Counter(entry.account_code for entry in self.entries)
        repeated = [i for i, entry in enumerate(self.entries) if counts[entry.account_code] > 1]
        if repeated:
            positions = ", ".join(str(i) for i in repeated)
            raise ValueError(f"entries at positions {positions} share an account code")
        return self

    @model_validator(mode="after")
    def _check_version(self) -> Self:
        expected = entries_digest(self.entries)
        if self.version != expected:
            raise ValueError(
                f"version {self.version!r} does not match the entries (expected {expected!r}); "
                "the file was edited or damaged after it was saved"
            )
        return self


# --- Writing YAML with every string quoted ------------------------------------------


class _QuotedDumper(yaml.SafeDumper):
    """``SafeDumper`` that writes every string double-quoted, so nothing is re-typed on read."""


def _represent_quoted_str(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style='"')


_QuotedDumper.add_representer(str, _represent_quoted_str)


def _header(mappings: ClientMappings) -> str:
    return (
        f"# Final mappings of client {mappings.client_id!r} for the period ending "
        f"{mappings.period_end.isoformat()}, version {mappings.version}.\n"
        "# CONFIDENTIAL: holds client account names. Never commit or share this file.\n"
        "# Written by the application; a hand edit changes the version and fails to load.\n"
    )


def to_yaml(mappings: ClientMappings) -> str:
    """Serialise a set with a confidentiality header and every scalar quoted."""
    data = mappings.model_dump(mode="json")
    body = yaml.dump(
        data, Dumper=_QuotedDumper, allow_unicode=True, sort_keys=False, default_flow_style=False
    )
    return _header(mappings) + body


def from_yaml(text: str, source: str) -> ClientMappings:
    """Parse and validate a set; ``source`` names the file in errors."""
    try:
        # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
        # rejects duplicate keys, so only plain data types are constructed.
        data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
    except yaml.YAMLError as exc:
        raise SavedMappingsError(f"{source}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise SavedMappingsError(
            f"{source}: top level must be a mapping, got {type(data).__name__}"
        )
    try:
        return ClientMappings.model_validate(data)
    except ValidationError as exc:
        raise SavedMappingsError(f"{source}: invalid saved mappings: {_locations(exc)}") from exc


def _locations(exc: ValidationError) -> str:
    """Field paths and messages only: Pydantic's full text would echo the input values."""
    parts = []
    for error in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in error["loc"]) or "<root>"
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)


# --- The store ----------------------------------------------------------------------


@dataclass(frozen=True)
class MappingStore:
    """One folder per client under ``root``, one file per released period."""

    root: Path

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "MappingStore":
        s = settings or get_settings()
        return cls(root=s.private_data_dir / MAPPINGS_SUBDIR)

    def client_dir(self, client_id: str) -> Path:
        """The client's folder. The id is validated first, so it cannot escape ``root``."""
        try:
            valid = _client_id_adapter.validate_python(client_id)
        except ValidationError as exc:
            raise SavedMappingsError(
                f"invalid client id: must match {_CLIENT_ID} (lowercase letters, digits, "
                "underscore and hyphen; it names a folder)"
            ) from exc
        return self.root / valid

    def path_for(self, client_id: str, period_end: date) -> Path:
        folder = self.client_dir(client_id)
        bundle = self.root.parent / "releases" / folder.name / period_end.isoformat()
        if bundle.is_dir():
            return bundle / "mappings.yaml"
        return folder / f"{period_end.isoformat()}.yaml"

    def periods(self, client_id: str) -> list[date]:
        """Period ends saved for the client, oldest first. Any stray file is an error."""
        folder = self.client_dir(client_id)
        releases = self.root.parent / "releases" / folder.name
        found = (
            [
                date.fromisoformat(p.name)
                for p in releases.iterdir()
                if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
            ]
            if releases.is_dir()
            else []
        )
        for path in folder.iterdir() if folder.is_dir() else ():
            try:
                if not _PERIOD_FILE.match(path.name):
                    raise ValueError("not a period file")
                found.append(date.fromisoformat(path.stem))
            except ValueError as exc:
                raise SavedMappingsError(
                    f"{path}: unexpected file in a client's mappings folder "
                    "(expected <YYYY-MM-DD>.yaml)"
                ) from exc
        return sorted(set(found))

    def load(self, client_id: str, period_end: date) -> ClientMappings:
        """Read one period's set and check it belongs where it was found."""
        path = self.path_for(client_id, period_end)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SavedMappingsError(f"cannot read {path}: {exc.strerror}") from exc
        mappings = from_yaml(text, str(path))
        if mappings.client_id != client_id or mappings.period_end != period_end:
            raise SavedMappingsError(
                f"{path}: file says client {mappings.client_id!r}, period end "
                f"{mappings.period_end}; it does not belong at this path"
            )
        return mappings

    def load_latest(self, client_id: str) -> ClientMappings | None:
        """The set with the highest period end, or None when the client has none."""
        periods = self.periods(client_id)
        if not periods:
            return None
        return self.load(client_id, periods[-1])

    def save(self, mappings: ClientMappings) -> Path:
        """Write a new file atomically. Refuses to overwrite: sets are append only."""
        path = self.path_for(mappings.client_id, mappings.period_end)
        if path.exists():
            raise SavedMappingsError(
                f"{path} already exists; saved mappings are never overwritten "
                "(superseding a period's set is a review-flow decision, not a save)"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        text = to_yaml(mappings)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".yaml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.replace(tmp_name, path)
        except OSError:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return path


# --- From released decisions to a saved set -----------------------------------------


def balance_side(rows: Sequence[tuple[Decimal, Decimal]]) -> BalanceSide:
    """Side of the net balance over the account's rows (one per currency)."""
    sides = {
        BalanceSide.DEBIT if debit > credit else BalanceSide.CREDIT
        for debit, credit in rows
        if debit != credit
    }
    if not sides:
        return BalanceSide.ZERO
    if len(sides) > 1:
        return BalanceSide.MIXED
    return sides.pop()


def save_final_mappings(
    decisions: Sequence[MappingDecision],
    tb: TrialBalance,
    client_id: str,
    taxonomy: Taxonomy,
    approval: Approval,
) -> ClientMappings:
    """Turn the final decisions of a released period into a ``ClientMappings`` set.

    The caller is responsible for calling this only after every release gate
    passed and the accountant signed off (step 9 wires that). Here, any decision
    that is not final, any duplicate, and any decision for an account missing
    from the TB is an error; nothing is dropped quietly.
    """
    not_final = [i for i, d in enumerate(decisions) if d.status not in FINAL_STATUSES]
    if not_final:
        raise SavedMappingsError(
            f"{len(not_final)} of {len(decisions)} decisions are not final "
            f"(positions {', '.join(map(str, not_final))}); only auto-passed and approved "
            "mappings are saved"
        )
    counts = Counter(d.account.code for d in decisions)
    repeated = [i for i, d in enumerate(decisions) if counts[d.account.code] > 1]
    if repeated:
        raise SavedMappingsError(
            f"decisions at positions {', '.join(map(str, repeated))} share an account code"
        )
    rows_by_code: dict[str, list[tuple[Decimal, Decimal]]] = {}
    for row in tb.rows:
        rows_by_code.setdefault(row.account_code, []).append((row.debit, row.credit))
    missing = [i for i, d in enumerate(decisions) if d.account.code not in rows_by_code]
    if missing:
        raise SavedMappingsError(
            f"decisions at positions {', '.join(map(str, missing))} are for accounts "
            "that are not in the trial balance"
        )
    entries = [
        SavedMapping.model_validate(
            {
                "account_code": d.account.code,
                "account_name": d.account.name,
                "target_line_id": d.target_line_id,
                "balance_side": balance_side(rows_by_code[d.account.code]),
                "status_at_release": d.status,
                "source_at_release": d.source,
                "approved_by": approval.by,
                "approved_at": approval.at.isoformat(),
            }
        )
        for d in decisions
    ]
    return ClientMappings.create(client_id, taxonomy, tb.period_end, entries)
