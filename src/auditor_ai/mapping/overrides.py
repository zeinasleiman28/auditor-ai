"""Persistent user choices, separate from immutable signed mapping snapshots."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from auditor_ai.mapping.saved import SavedMappingsError

BalanceSheetSection = Literal["assets", "liabilities", "equity"]


@dataclass(frozen=True)
class MappingOverride:
    target: str | None
    """A statement category or leaf line. None explicitly restores automatic mapping."""
    reviewer: str
    note: str
    subcategory: str | None = None
    section: BalanceSheetSection | None = None


@dataclass(frozen=True)
class OverrideStore:
    path: Path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS mapping_overrides (
                        company TEXT NOT NULL, code TEXT NOT NULL, target TEXT,
                        reviewer TEXT NOT NULL, note TEXT NOT NULL, subcategory TEXT, section TEXT,
                        PRIMARY KEY (company, code)
                    )
                """)
                columns_to_add = {"subcategory", "section"}
                if columns_to_add - self._columns(db):
                    db.execute("BEGIN IMMEDIATE")
                    existing = self._columns(db)
                    if "subcategory" not in existing:
                        db.execute("ALTER TABLE mapping_overrides ADD COLUMN subcategory TEXT")
                    if "section" not in existing:
                        db.execute("ALTER TABLE mapping_overrides ADD COLUMN section TEXT")
                yield db
        except (OSError, sqlite3.Error) as exc:
            raise SavedMappingsError("Could not access the local mapping overrides.") from exc

    @staticmethod
    def _columns(db: sqlite3.Connection) -> set[str]:
        return {row[1] for row in db.execute("PRAGMA table_info(mapping_overrides)")}

    def load(self, company: str) -> dict[str, MappingOverride]:
        if not self.path.is_file():
            return {}
        with self._connect() as db:
            rows = db.execute(
                "SELECT code, target, reviewer, note, subcategory, section "
                "FROM mapping_overrides WHERE company = ?",
                (company,),
            )
            return {
                code: MappingOverride(target, reviewer, note, subcategory, section)
                for code, target, reviewer, note, subcategory, section in rows
            }

    def save(self, company: str, code: str, override: MappingOverride) -> None:
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO mapping_overrides
                    (company, code, target, reviewer, note, subcategory, section)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (company, code) DO UPDATE SET
                    target = excluded.target, reviewer = excluded.reviewer, note = excluded.note,
                    subcategory = excluded.subcategory, section = excluded.section
                """,
                (
                    company,
                    code,
                    override.target,
                    override.reviewer,
                    override.note,
                    override.subcategory,
                    override.section,
                ),
            )
