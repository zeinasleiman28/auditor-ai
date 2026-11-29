"""The import layouts an accountant confirmed, kept per client to pre-fill the next import.

One small file per client under the private folder,
``import-layouts/<client code>.json``: for each ``layout.layout_key`` (a hash of the title
rows, never the titles), the row of the titles, the column of each field and the sign of a
balance column. No account, amount or title is in it.

It is a convenience only: the import screen opens on the remembered layout and the
accountant still confirms it, and the import validates it as any other choice. A file that
is missing or cannot be read fills nothing in; a write that fails loses only the pre-fill.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from auditor_ai.ingest.layout import RememberedLayout
from auditor_ai.web.engagements import _write_atomic

LAYOUTS_SUBDIR = "import-layouts"
MAX_LAYOUTS = 20
"""Per client; the oldest is dropped beyond it (a client changes its export rarely)."""
_KEY = re.compile(r"^[0-9a-f]{64}$")
_CLIENT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class LayoutStore:
    folder: Path

    def _path(self, client_id: str) -> Path:
        if not _CLIENT.match(client_id):  # the engagement's code is already checked; twice is cheap
            raise ValueError("not a client code")
        return self.folder / f"{client_id}.json"

    def load(self, client_id: str) -> dict[str, RememberedLayout]:
        """The client's confirmed layouts by key; empty when there are none or the file
        cannot be read (an entry that is not valid is left out)."""
        try:
            data = json.loads(self._path(client_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        out = {}
        for key, value in data.items():
            if not isinstance(key, str) or not _KEY.match(key):
                continue
            try:
                out[key] = RememberedLayout.model_validate(value)
            except ValidationError:
                continue
        return out

    def remember(self, client_id: str, key: str, layout: RememberedLayout) -> None:
        """Keep ``layout`` under ``key``, newest last, at most ``MAX_LAYOUTS``."""
        if not _KEY.match(key):
            raise ValueError("not a layout key")
        kept: Mapping[str, RememberedLayout] = {
            k: v for k, v in self.load(client_id).items() if k != key
        }
        entries = [*kept.items(), (key, layout)][-MAX_LAYOUTS:]
        text = json.dumps({k: v.model_dump() for k, v in entries}, indent=1, sort_keys=False)
        _write_atomic(self._path(client_id), text + "\n")
