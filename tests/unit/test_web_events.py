"""Unit tests for the in-memory audit log: append-only, filtered by code, copies out."""

from datetime import UTC, datetime

from auditor_ai.web.events import EventLog, ReviewEvent

AT = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


def event(code: str, action: str = "approve") -> ReviewEvent:
    return ReviewEvent(AT, "Zeina", action, code, "pl.revenue", "pl.other_income", None)


def test_append_then_read() -> None:
    log = EventLog()
    assert log.all() == ()
    first, second = event("701"), event("758", "reject")
    log.append(first)
    log.append(second)
    assert log.all() == (first, second)


def test_for_code_filters() -> None:
    log = EventLog()
    log.append(event("701"))
    log.append(event("758"))
    log.append(event("701", "correct"))
    assert [e.action for e in log.for_code("701")] == ["approve", "correct"]
    assert log.for_code("999") == ()


def test_readers_get_copies_and_the_log_is_append_only() -> None:
    log = EventLog()
    log.append(event("701"))
    snapshot = log.all()
    log.append(event("758"))
    assert len(snapshot) == 1  # a reader's copy does not grow with the log
    assert len(log.all()) == 2
    assert not hasattr(log, "remove")
    assert not hasattr(log, "clear")
    assert isinstance(log.all(), tuple)
    assert isinstance(log.for_code("701"), tuple)
