"""View models for the review queue: what the page shows, built from the session.

Pure Python: it imports the domain, the review session, the chart rules and the
taxonomy, never a web framework. Every amount is the TB row's ``Decimal`` as a
string (``format(d, "f")``), so nothing here rounds, converts or adds. The status
is the decision's ``MappingStatus``, or the view-only ``unproposed`` for an account
that has no decision and is not dormant; dormant accounts are excluded exactly as
``ReviewSession.items`` excludes them.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from auditor_ai.mapping import RULE_PREFIX, ChartRules
from auditor_ai.mapping.saved import balance_side
from auditor_ai.review import ReviewSession
from auditor_ai.web.wording import (
    CHANGED_SINCE_LAST_PERIOD,
    SAME_AS_LAST_PERIOD,
    UNSURE,
    Certainty,
    explanation,
    plain_reason,
    plain_violation,
    suggested_by,
    why_not_automatic,
)


class QueueStatus(StrEnum):
    """The five mapping statuses plus the view-only ``unproposed``."""

    PROPOSED = "proposed"
    NEEDS_REVIEW = "needs_review"
    AUTO_PASSED = "auto_passed"
    APPROVED = "approved"
    REJECTED = "rejected"
    UNPROPOSED = "unproposed"


@dataclass(frozen=True)
class AmountView:
    """One TB row's amounts, as strings: ``Decimal`` in, text out, nothing computed."""

    currency: str
    debit: str
    credit: str


@dataclass(frozen=True)
class QueueRow:
    code: str
    name: str
    chart_class: str | None
    balance_side: str
    amounts: tuple[AmountView, ...]
    line_id: str | None
    line_title: str | None
    confidence: float | None
    source: str | None
    status: QueueStatus
    flags: tuple[str, ...]
    hard_flags: int
    rationale: str | None
    abstain_reason: str | None
    certainty: str | None = None
    """"Sure", "Fairly sure" or "Unsure" from the score (``wording.Certainty``); None without
    a suggestion. The page shows the word, never the score."""
    reasons: tuple[str, ...] = ()
    """The flags as plain sentences, in the flags' order."""
    why_not_automatic: str | None = None
    """One line for a sure suggestion that still waits for the accountant."""
    suggested_by: str = ""
    explanation: str | None = None
    """The AI's own words, last year's approval, or the reviewer's note."""
    pinned: bool = False
    """Needs an individual decision (UI rule 4): no suggestion, the AI unsure, a rule broken, a
    balance that changed side since last year. Excluded from group and bulk approval."""
    line_order: int | None = None
    """The suggested line's position in the taxonomy, for grouping the queue by line."""
    period_mark: str | None = None
    """For an account that had a line last period and has one now: "Same as last period" or
    "Changed since last period". None for a new account, an account with no line, and a client
    with no saved period."""


@dataclass(frozen=True)
class LineOption:
    """A leaf line the picker offers, with the chart rules' objections if any."""

    line_id: str
    title: str
    violates: tuple[str, ...]
    reason: str | None = None
    """The first objection in plain words, for the picker."""


def amount_text(amount: Decimal) -> str:
    """A ``Decimal`` as the page shows it: its exact digits, nothing rounded."""
    return format(amount, "f")


def _period_mark(line_id: str | None, last_line: str | None) -> str | None:
    if line_id is None or last_line is None:
        return None
    return SAME_AS_LAST_PERIOD if line_id == last_line else CHANGED_SINCE_LAST_PERIOD


def build_queue(
    session: ReviewSession,
    rules: ChartRules,
    certainty: Certainty | None = None,
    last_lines: Mapping[str, str] | None = None,
) -> list[QueueRow]:
    """One row per non-dormant TB account, in TB order, with its plain words. ``last_lines``
    is the line each account had in the client's last signed period, by code, when known."""
    cert = certainty or Certainty.from_settings()
    last = last_lines or {}
    by_code = {d.account.code: d for d in session.decisions}
    lines = session.taxonomy.lines_by_id()
    order = {line_id: i for i, line_id in enumerate(lines)}
    sides: dict[str, list[tuple[Decimal, Decimal]]] = {}
    names: dict[str, str] = {}
    amounts: dict[str, list[AmountView]] = {}
    for row in session.tb.rows:
        sides.setdefault(row.account_code, []).append((row.debit, row.credit))
        names.setdefault(row.account_code, row.account_name)
        amounts.setdefault(row.account_code, []).append(
            AmountView(row.currency, amount_text(row.debit), amount_text(row.credit))
        )
    rows = []
    for code, pairs in sides.items():
        decision = by_code.get(code)
        if decision is None and all(debit == credit for debit, credit in pairs):
            continue  # dormant, exactly as ReviewSession.items()
        line = lines.get(decision.target_line_id) if decision is not None else None
        word = cert.word(decision.confidence) if decision is not None else None
        reasons = (
            [plain_reason(f, decision, session.taxonomy, cert) for f in decision.flags]
            if decision is not None
            else []
        )
        rows.append(
            QueueRow(
                code=code,
                name=names[code],
                chart_class=rules.chart_class(code),
                balance_side=balance_side(pairs).value,
                amounts=tuple(amounts[code]),
                line_id=decision.target_line_id if decision is not None else None,
                line_title=line.title if line is not None else None,
                confidence=decision.confidence if decision is not None else None,
                source=decision.source.value if decision is not None else None,
                status=(
                    QueueStatus(decision.status.value)
                    if decision is not None
                    else QueueStatus.UNPROPOSED
                ),
                flags=tuple(decision.flags) if decision is not None else (),
                hard_flags=(
                    sum(flag.startswith(RULE_PREFIX) for flag in decision.flags)
                    if decision is not None
                    else 0
                ),
                rationale=decision.rationale if decision is not None else None,
                abstain_reason=session.abstained.get(code),
                certainty=word,
                reasons=tuple(r.text for r in reasons),
                why_not_automatic=(
                    why_not_automatic(decision, word, reasons) if decision is not None else None
                ),
                suggested_by=suggested_by(decision, session.reviewer),
                explanation=explanation(decision) if decision is not None else None,
                pinned=decision is None or word == UNSURE or any(r.pins for r in reasons),
                line_order=(order.get(decision.target_line_id) if decision is not None else None),
                period_mark=_period_mark(
                    decision.target_line_id if decision is not None else None, last.get(code)
                ),
            )
        )
    return rows


def sort_rows(rows: Iterable[QueueRow]) -> list[QueueRow]:
    """Hard flags first, then confidence ascending, then code.

    A row without a confidence (unproposed) sorts as confidence 0: it needs the most
    work (ASSUMPTION-9).
    """
    return sorted(
        rows,
        key=lambda r: (
            0 if r.hard_flags else 1,
            r.confidence if r.confidence is not None else 0.0,
            r.code,
        ),
    )


def counts(rows: Iterable[QueueRow]) -> dict[QueueStatus, int]:
    """Rows per status; every status is present, zero when empty."""
    result = dict.fromkeys(QueueStatus, 0)
    for row in rows:
        result[row.status] += 1
    return result


def empty_queue_reason(
    rows: Iterable[QueueRow], *, agent_ran: bool, saved_found: bool
) -> str | None:
    """Why there is nothing to review when no account has a proposal, or None otherwise.

    An empty "needs review" tab on a first run is the normal state of a session started
    without ``--agent`` and without saved mappings; the page must say so and name the flag
    rather than show an empty card (Codex audit, item 5).
    """
    rows = list(rows)
    if not rows or any(r.status is not QueueStatus.UNPROPOSED for r in rows):
        return None
    why = []
    if not saved_found:
        why.append("this client has no saved mappings from an earlier period")
    why.append(
        "the agent proposed nothing"
        if agent_ran
        else "the agent did not run (start auditor-ai serve with --agent)"
    )
    return (
        f"Nothing was proposed: {'; '.join(why)}. Every account is under Unproposed: "
        "map each one by hand with E, or restart with the agent."
    )


def line_options(
    session: ReviewSession, rules: ChartRules, code: str, q: str = ""
) -> list[LineOption]:
    """Every leaf line whose id or title contains ``q``, with the rules' objections."""
    lines = session.taxonomy.lines_by_id()
    options = []
    for line_id in session.leaf_lines(q):
        violates = tuple(rules.violations(code, line_id))
        reason = plain_violation(violates[0]) if violates else None
        options.append(LineOption(line_id, lines[line_id].title, violates, reason))
    return options
