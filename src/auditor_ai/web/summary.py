"""The run summary: how a review went, in counts and durations only (increment 7, step 6).

It is the one thing about a real client's review that may leave the firm, so it is built from
an allow-list. ``RunSummary`` has a field for each number the file may carry and no field that
could hold an account code, an account name, an amount, an entity, a client code, a file name,
a period or a reviewer. Its labels come from the two tables below, never from the sentences on
screen (a sentence can hold a name: "Renamed since last year (was ...)"). A field added to the
review later cannot reach the file unless someone adds it here.

The model's name is the one piece of free text, and it comes from the model server: it is
written only when it is a plain tag (letters, digits and ``._:/-``), otherwise as "unknown".
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import auditor_ai
from auditor_ai.domain import MappingDecision, MappingStatus
from auditor_ai.mapping import PROMPT_VERSION
from auditor_ai.statements import ReleaseResult
from auditor_ai.web.queue import build_queue
from auditor_ai.web.state import AppState
from auditor_ai.web.wording import GATE_TITLES, Certainty, plain_reason

REASON_LABELS: Final = {
    "first_sight": "New account",
    "low": "AI not sure enough",
    "contra": "Balance on the unusual side",
    "material": "Large balance",
    "chart": "Code outside the chart of accounts",
    "rule": "Breaks a rule",
    "explanation": "Explanation did not match the account",
    "renamed": "Renamed since last year",
    "side": "Balance changed side",
    "stale": "Last year's line no longer exists",
    "other": "Other reason",
}
"""One label per kind of reason an account needs a check (``wording.Reason.kind``), in the
order the file lists them. A test fails if ``wording`` gains a kind without a label here."""

OTHER_CHECK = "Other check"
WAITING = (MappingStatus.NEEDS_REVIEW, MappingStatus.PROPOSED)
_MODEL_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$")


def safe_model(served: str) -> str:
    """The model's name as the file may carry it: a plain tag, "none" or "unknown"."""
    if not served:
        return "none"
    return served if _MODEL_TAG.match(served) else "unknown"


def check_label(gate: str) -> str:
    """A check's title from our own table; a check this module has never seen is "Other"."""
    return GATE_TITLES.get(gate, OTHER_CHECK)


@dataclass(frozen=True)
class RunSummary:
    """Everything the file holds. Whole numbers, results, versions, one sanitised tag."""

    app_version: str
    prompt_version: str
    model: str
    accounts: int
    accepted_automatically: int
    needed_a_check: int
    reasons: tuple[tuple[str, int], ...]
    """(label, accounts) for each kind of reason at least one account had."""
    no_suggestion: int
    changed_by_the_accountant: int
    checks: tuple[tuple[str, bool], ...]
    seconds_classifying: int
    minutes_to_sign_off: int


def _reason_counts(
    waiting: Sequence[MappingDecision], state: AppState
) -> tuple[tuple[str, int], ...]:
    certainty = Certainty.from_settings()
    counts = dict.fromkeys(REASON_LABELS, 0)
    for decision in waiting:
        kinds = {plain_reason(f, decision, state.taxonomy, certainty).kind for f in decision.flags}
        for kind in kinds:
            counts[kind] += 1
    return tuple((REASON_LABELS[kind], n) for kind, n in counts.items() if n)


def collect(state: AppState, released: ReleaseResult, signed_at: datetime) -> RunSummary:
    """The summary of a signed review, counted from the suggestions as the review opened, the
    decisions as they were signed, and the checks."""
    suggested = {p.account.code: p for p in state.proposals}
    final = {d.account.code: d.target_line_id for d in state.session.decisions}
    waiting = [p for p in suggested.values() if p.status in WAITING]
    rows = build_queue(state.session, state.rules)
    waited = (signed_at - state.uploaded_at).total_seconds()
    return RunSummary(
        app_version=auditor_ai.__version__,
        prompt_version=PROMPT_VERSION,
        model=safe_model(state.model),
        accounts=len({row.account_code for row in state.session.tb.rows}),
        accepted_automatically=sum(
            p.status is MappingStatus.AUTO_PASSED for p in suggested.values()
        ),
        needed_a_check=len(waiting),
        reasons=_reason_counts(waiting, state),
        no_suggestion=sum(row.code not in suggested for row in rows),
        changed_by_the_accountant=sum(
            final.get(code) != p.target_line_id for code, p in suggested.items()
        ),
        checks=tuple((check_label(r.gate), r.passed) for r in released.report.results),
        seconds_classifying=state.classify_seconds,
        minutes_to_sign_off=max(0, int(waited // 60)),
    )


def summary_text(summary: RunSummary, app_name: str) -> str:
    """The file: one "label: value" per line, the reasons indented under "Needed a check"."""
    lines = [
        f"{app_name} run summary",
        f"Program version: {summary.app_version}",
        f"Version of the AI's instructions: {summary.prompt_version}",
        f"AI used: {summary.model}",
        f"Accounts: {summary.accounts}",
        f"Accepted automatically: {summary.accepted_automatically}",
        f"Needed a check: {summary.needed_a_check}",
        *(f"  {label}: {n}" for label, n in summary.reasons),
        f"No suggestion: {summary.no_suggestion}",
        f"Suggestions changed by the accountant: {summary.changed_by_the_accountant}",
        *(
            f'Check "{label}": {"passed" if passed else "failed"}'
            for label, passed in summary.checks
        ),
        f"Seconds the AI took: {summary.seconds_classifying}",
        f"Minutes from upload to sign-off: {summary.minutes_to_sign_off}",
    ]
    return "\n".join(lines) + "\n"
