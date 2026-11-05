"""The audit log of what the reviewer did in the browser, in memory for this increment.

Append-only: there is no remove and no clear, and readers get tuples, never the
list itself. Persisting it to the release store is increment 5b (roadmap).
"""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class ReviewEvent:
    at: datetime
    who: str
    action: str
    code: str
    old_line_id: str | None
    new_line_id: str | None
    note: str | None


@dataclass
class EventLog:
    _events: list[ReviewEvent] = field(default_factory=list)

    def append(self, event: ReviewEvent) -> None:
        self._events.append(event)

    def for_code(self, code: str) -> tuple[ReviewEvent, ...]:
        return tuple(e for e in self._events if e.code == code)

    def all(self) -> tuple[ReviewEvent, ...]:
        return tuple(self._events)
