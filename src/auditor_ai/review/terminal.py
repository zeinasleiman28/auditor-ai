"""The review screen, in a terminal.

It is a form, not a chat: every account that needs a human is shown with its
name, balance side, the proposed line, the confidence, the reason it was
flagged and the rationale, and the accountant answers with one of a fixed set
of commands. Then the gates run; large year-over-year moves are listed for
acknowledgement one by one; and the session ends with an explicit sign-off
question. Input and output are injected so the whole flow is testable.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TextIO

from auditor_ai.review.models import ReviewAction
from auditor_ai.review.session import ReviewError, ReviewItem, ReviewSession
from auditor_ai.statements import ReleaseResult

HELP = (
    "  a            approve the proposed line\n"
    "  m LINE_ID    map the account to LINE_ID (your decision)\n"
    "  r            reject the proposal (account stays unmapped; blocks release)\n"
    "  s            skip for now (blocks release)\n"
    "  ? TEXT       list leaf lines whose id or title contains TEXT\n"
    "  q            stop reviewing"
)


@dataclass
class TerminalReview:
    session: ReviewSession
    read: Callable[[str], str]
    out: TextIO

    def say(self, text: str = "") -> None:
        print(text, file=self.out)

    def ask(self, prompt: str) -> str:
        try:
            return self.read(prompt).strip()
        except EOFError:
            return "q"

    # --- Mappings ------------------------------------------------------------------------

    def show(self, item: ReviewItem, index: int, total: int) -> None:
        self.say()
        self.say(
            f"[{index}/{total}] {item.code}  {item.name}  ({item.balance_side}, {item.currencies})"
        )
        d = item.decision
        if d is None:
            if item.reason is not None:
                self.say(f"  the model abstained: {item.reason}")
            self.say("  no proposal: this account must be mapped by hand")
            return
        self.say(
            f"  proposed: {d.target_line_id}  confidence {d.confidence:.2f}  "
            f"({d.source.value}, {d.status.value})"
        )
        for flag in d.flags:
            self.say(f"  flag: {flag}")
        self.say(f"  rationale: {d.rationale}")

    def review_mappings(self) -> bool:
        """Walk every item. Returns False if the accountant quit."""
        items = self.session.items()
        if not items:
            self.say("Nothing to review: every mapping is final.")
            return True
        self.say(f"{len(items)} account(s) need your decision.")
        self.say(HELP)
        for index, item in enumerate(items, start=1):
            self.show(item, index, len(items))
            if not self._decide(item):
                return False
        return True

    def _decide(self, item: ReviewItem) -> bool:
        while True:
            answer = self.ask("> ")
            if answer == "q":
                return False
            if answer.startswith("?"):
                for line_id in self.session.leaf_lines(answer[1:].strip()):
                    self.say(f"    {line_id}: {self.session.taxonomy.lines_by_id()[line_id].title}")
                continue
            try:
                self._apply(item, answer)
            except ReviewError as exc:
                self.say(f"  cannot do that: {exc}")
                continue
            if answer not in ("", "h", "help"):
                return True

    def _apply(self, item: ReviewItem, answer: str) -> None:
        parts = answer.split(maxsplit=1)
        command = parts[0] if parts else ""
        if command == "a":
            self.session.apply(item.code, ReviewAction.APPROVE)
        elif command == "m":
            line_id = parts[1].strip() if len(parts) > 1 else ""
            if not line_id:
                raise ReviewError("m needs a line id, e.g. m sofp.inventories")
            for warning in self.session.apply(item.code, ReviewAction.CORRECT, line_id):
                self.say(f"  warning: {warning} (recorded as an override)")
        elif command == "r":
            self.session.apply(item.code, ReviewAction.REJECT)
        elif command == "s":
            self.session.apply(item.code, ReviewAction.SKIP)
        elif command in ("", "h", "help"):
            self.say(HELP)
        else:
            raise ReviewError(f"unknown command {answer!r}; type h for help")

    # --- Gates and acknowledgements -----------------------------------------------------

    def report_gates(self, released: ReleaseResult) -> None:
        self.say()
        self.say("Gates:")
        for result in released.report.results:
            self.say(f"  {'PASS' if result.passed else 'FAIL'}  {result.gate}")
            for detail in result.details:
                self.say(f"        {detail}")

    def acknowledge_moves(self, released: ReleaseResult) -> ReleaseResult:
        """Offer each unacknowledged year-over-year move; re-run the gates after."""
        yoy = next((r for r in released.report.failures if r.gate == "yoy_changes"), None)
        if yoy is None:
            return released
        self.say()
        self.say("Large year-over-year moves need your acknowledgement:")
        for detail in yoy.details:
            line_id = detail.split(":")[0]
            self.say(f"  {detail}")
            if self.ask("  acknowledge? [y/N] ").lower() == "y":
                self.session.acknowledge(line_id)
        return self.session.release()

    def confirm_sign_off(self) -> bool:
        answer = self.ask(f"Sign off these statements as {self.session.reviewer}? [y/N] ")
        return answer.lower() == "y"


def read_from(lines: Sequence[str]) -> Callable[[str], str]:
    """A ``read`` function fed from a fixed list of answers, for tests and scripted runs."""
    pending = list(lines)

    def read(prompt: str) -> str:
        if not pending:
            raise EOFError
        return pending.pop(0)

    return read
