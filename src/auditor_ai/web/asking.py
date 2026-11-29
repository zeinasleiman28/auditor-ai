"""Questions about the figures, as the page asks and shows them.

The page sends a question; ``assistant.Coordinator`` answers it from deterministic lookups
over a snapshot of the open review (``engagement_of``). What goes back is written for the
accountant: the wording (the AI's, only when every figure in it was looked up), the looked-up
figures as tables, who answered, and the steps taken in plain words. The record of every step
with its technical names is a separate request, for whoever supports the program.

Nothing here changes the review: the snapshot is read-only and the assistant has no lookup
that writes.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from auditor_ai.assistant import TOOLS, Action, Answer, Coordinator, Engagement, connect
from auditor_ai.assistant.coordinator import AI_REQUEST, HANDOFF, MAX_QUESTION
from auditor_ai.config import get_settings
from auditor_ai.domain import MappingDecision
from auditor_ai.web.queue import QueueRow, build_queue
from auditor_ai.web.state import AppState, release
from auditor_ai.web.wording import plain_gate, plain_violation

BUSY = "Another question is still being answered. Wait for its answer, then ask again."
WORDED_BY = {
    "local": "Worded by the AI on this computer",
    "cloud": "Worded by an online AI service",
    "none": "Figures only",
}
BLOCKED_STEP = (
    "Refused a step the AI asked for: only the accountant can change, approve or sign anything"
)
REFUSED_STEP = "Refused a lookup the AI asked for that is not available here"
NO_AI_STEP = "The AI gave no usable reply"


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=MAX_QUESTION)


class TableOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    title: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


class AskOut(BaseModel):
    """One answer as the page shows it. Every figure is text and was looked up; ``text`` is
    the AI's wording only when ``status`` is ``answered``."""

    question: str
    status: Literal["answered", "figures_only", "withheld"]
    text: str
    answered_by: str
    worded_by: str
    took: str
    tables: tuple[TableOut, ...]
    steps: tuple[str, ...]
    problems: tuple[str, ...]


class ActionOut(BaseModel):
    """One line of the technical record, with the names the program uses."""

    model_config = ConfigDict(from_attributes=True)
    at: str
    agent: str
    tool: str
    engagement: str
    input: str
    output: str
    status: str
    error: str


class _Words:
    """What the review queue says about an account, reused so the assistant reads the same
    words the accountant sees: no score, no internal name."""

    def __init__(self, rows: dict[str, QueueRow]) -> None:
        self._rows = rows

    def __call__(self, decision: MappingDecision) -> dict[str, object]:
        row = self._rows[decision.account.code]
        return {
            "suggested_by": row.suggested_by,
            "how_sure": row.certainty or "",
            "explanation_as_recorded": row.explanation or "",
            "reasons_to_check": list(row.reasons),
        }


def engagement_of(state: AppState) -> Engagement:
    """A read-only snapshot of the open review. Call it with ``state.lock`` held, so the
    decisions and the checks belong to one moment."""
    session = state.session
    settings = get_settings()
    rows = {row.code: row for row in build_queue(session, state.rules)}
    return Engagement(
        client_id=session.client_id,
        tb=session.tb,
        decisions=tuple(session.decisions),
        taxonomy=state.taxonomy,
        rules=state.rules,
        release=release(state),
        prior=session.prior.statements if session.prior is not None else None,
        material_share=settings.material_share,
        yoy_threshold=settings.yoy_change_threshold,
        gate_words=lambda result: plain_gate(result, state.taxonomy),
        account_words=_Words(rows),
        rule_words=plain_violation,
    )


def assistant_of(state: AppState) -> Coordinator:
    """This review's coordinator, made on the first question: it keeps the last few questions
    and the record of every step for as long as the review is open."""
    if state.assistant is None:
        client, kind = connect()
        state.assistant = Coordinator(client, kind)
    return state.assistant


def _step(action: Action) -> str | None:
    """One recorded step in the page's words; None for a step the accountant need not read."""
    if action.tool == AI_REQUEST:
        return NO_AI_STEP if action.status == "error" else None
    if action.tool == HANDOFF:
        return f"Passed the question on to {action.output}" if action.status == "ok" else None
    if action.status == "blocked":
        return BLOCKED_STEP
    if action.status == "refused" and action.tool not in TOOLS:
        return REFUSED_STEP
    title = TOOLS[action.tool].title
    return title if action.status == "ok" else f"{title}: {action.output}"


def _took(seconds: float) -> str:
    whole = max(1, round(seconds))
    return f"{whole} second{'' if whole == 1 else 's'}"


def ask_out(question: str, answer: Answer) -> AskOut:
    steps = [step for step in map(_step, answer.actions) if step is not None]
    return AskOut(
        question=" ".join(question.split()),
        status=answer.status,
        text=answer.text,
        answered_by=answer.agent_title,
        worded_by=WORDED_BY[answer.ai if answer.status == "answered" else "none"],
        took=_took(answer.seconds),
        tables=tuple(TableOut.model_validate(e.table) for e in answer.evidence),
        steps=tuple(dict.fromkeys(steps)),
        problems=answer.problems,
    )


def actions_out(state: AppState) -> tuple[ActionOut, ...]:
    log = state.assistant.log if state.assistant is not None else []
    return tuple(
        ActionOut(
            at=a.at.isoformat(timespec="seconds"),
            agent=a.agent,
            tool=a.tool,
            engagement=a.engagement,
            input=a.input,
            output=a.output,
            status=a.status,
            error=a.error,
        )
        for a in log
    )
