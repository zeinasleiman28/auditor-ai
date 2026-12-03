"""Plain words for the page (increment 6, UI rules 1 to 3).

One place turns the raw score, the triage flags, the gate names and the refusals into the
sentences an accountant reads. The raw values stay in the API for the audit trail and the
tests; the page shows only what this module returns. Nothing here reads an amount, changes a
status or decides anything: it rewords.

Certainty: "Sure" at or above the triage auto-pass threshold (read from the policy), "Fairly
sure" at or above ``Settings.fairly_sure_confidence`` (0.70, a placeholder to confirm with the
firm), "Unsure" below. Reasons: each flag the triage or the prior-year proposer writes has a
sentence, a "why" clause for the sure-but-waiting line, whether it is a hard rule break, and
whether it pins the account to an individual decision (unsure, a rule broken, a balance that
changed side since last year). A flag this module has never seen is shown as it is, so nothing
is hidden by a rewording that failed.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import MappingDecision, MappingSource, MappingStatus
from auditor_ai.mapping import FIRST_SIGHT_FLAG, RULE_PREFIX, TriagePolicy
from auditor_ai.mapping.explanation import EXPLANATION_FLAG
from auditor_ai.review import ReviewError
from auditor_ai.statements import GateResult
from auditor_ai.taxonomy import Taxonomy

SURE = "Sure"
FAIRLY_SURE = "Fairly sure"
UNSURE = "Unsure"

CHART_CLASS_WORDS = {
    "1": "capital",
    "2": "fixed-asset",
    "3": "inventory",
    "4": "third-party",
    "5": "cash and bank",
    "6": "expense",
    "7": "revenue",
}
"""What each Lebanese chart class holds, for "a class 7 (revenue) account"."""

GATE_TITLES = {
    "tb_balanced": "Debits equal credits",
    "mapping_coverage": "Every account has a line",
    "mappings_final": "Every account is decided",
    "ties_to_tb": "Each line adds up to its accounts",
    "assets_eq_liabilities_plus_equity": "Assets equal liabilities plus equity",
    "yoy_changes": "Large changes since last year are acknowledged",
    "statements_built": "Statements could be prepared",
}

EVENT_LABELS = {
    "approve": "Approved",
    "reject": "Rejected",
    "correct": "Changed",
    "skip": "Left for later",
    "acknowledge": "Acknowledged",
    "sign-off": "Signed off",
    "export": "Excel file written",
    "group-approve": "Approved with its group",
    "resume": "Review continued",
    "without-last-period": "Continued without last period's choices",
    "retry": "AI asked again",
}


def set_aside_message(accounts: int) -> str:
    """The one note about accounts with a zero balance: how many were set aside and why that
    changes nothing. Plain accounting words; no mention of the AI."""
    if accounts == 1:
        return "1 account with a zero balance was set aside: it changes no figure."
    return f"{accounts} accounts with a zero balance were set aside: they change no figure."


SET_ASIDE_REASON = "Set aside: changes no figure"


def ai_missing_message(accounts: int) -> str:
    """What the review says when the AI gave no answer for some accounts (it stopped
    answering, was too slow, or sent something unusable; the page cannot know which, so it
    names no cause): how many, that nothing else is touched, the action, and the way on if
    the action does not help."""
    noun = "account" if accounts == 1 else "accounts"
    return (
        f"The AI could not suggest a line for {accounts} {noun}. The rest of the review is not "
        "affected. Press Try again; if that does not help, choose their lines yourself under "
        "No suggestion yet."
    )


SETUP_MESSAGES = {
    "ai_not_answering": (
        "The AI program on this computer is not answering. Start it (Ollama, in the Start "
        "menu), or see step 2 of the setup guide. Then press Check again."
    ),
    "ai_not_installed": (
        "The AI program is running, but the AI itself is not downloaded yet. Ask whoever "
        "installed the program to do step 3 of the setup guide. Then press Check again."
    ),
    "ai_key_missing": (
        "The online AI cannot be used because its access key is missing. Ask whoever "
        "installed the program to add it, then close the program and start it again."
    ),
    "folder_not_writable": (
        "The folder where reviews are saved cannot be written to. Ask whoever installed the "
        "program to check it: step 8 of the setup guide. Then press Check again."
    ),
}
"""What is missing on this computer before any upload (increment 7), by the kind the pipeline
reports. The setup guide is ``docs/firm-deployment.md``; a test checks each step exists."""
SAME_AS_LAST_PERIOD = "Same as last period"
CHANGED_SINCE_LAST_PERIOD = "Changed since last period"

EMPTY_MESSAGE = (
    "No suggestions were made for this file. Choose a statement line for each account under "
    "No suggestion yet."
)
UNKNOWN_REFUSAL = "That cannot be done. Nothing was changed. Reload the page and try again."
NO_PRIOR_YEAR = "No signed prior year to compare with."
HIDDEN_EXPLANATION = "The AI's explanation did not match this account and was hidden"

_LINE_ID = re.compile(r"\b(?:sofp|pl)\.[a-z0-9_]+")
_RULE_CLASS = re.compile(r"^class (\d) account cannot map to '([^']+)'")
_RENAMED = re.compile(r"^account name changed since \S+: was '(.*)', now '.*'$")
_SIDE = re.compile(r"^balance side changed since \S+: was \w+, now (\w+)")
_PRIOR = re.compile(r"^approved by (.+) on (\d{4}-\d{2}-\d{2}) for the period ending (\S+)")
_AUDIT_SUFFIX = re.compile(r"\s\[(?:approve|reject)d by [^\]]*\]$")
_NOTE = " — note: "
_ARROW = "→"


@dataclass(frozen=True)
class Certainty:
    """The two thresholds behind the three words."""

    sure: float
    fairly_sure: float

    @classmethod
    def from_settings(
        cls, settings: Settings | None = None, policy: TriagePolicy | None = None
    ) -> "Certainty":
        s = settings or get_settings()
        p = policy or TriagePolicy.from_settings(s)
        return cls(sure=p.auto_pass_confidence, fairly_sure=s.fairly_sure_confidence)

    def word(self, confidence: float | None) -> str | None:
        if confidence is None:
            return None
        if confidence >= self.sure:
            return SURE
        if confidence >= self.fairly_sure:
            return FAIRLY_SURE
        return UNSURE


@dataclass(frozen=True)
class Reason:
    """One plain reason an account needs a check."""

    kind: str
    """``first_sight``, ``low``, ``contra``, ``material``, ``chart``, ``rule``, ``renamed``,
    ``side``, ``stale``, ``explanation`` or ``other`` (a flag this module does not know)."""
    text: str
    why: str
    """The clause after "Sure, but ..." when a sure suggestion still waits."""
    hard: bool
    """A rule break (the flag starts with ``RULE:``)."""
    pins: bool
    """The account needs an individual decision and is excluded from group approval."""


def _title(taxonomy: Taxonomy, line_id: str) -> str:
    line = taxonomy.lines_by_id().get(line_id)
    return line.title if line is not None else line_id


def _titles(text: str, taxonomy: Taxonomy) -> str:
    return _LINE_ID.sub(lambda m: _title(taxonomy, m.group(0)), text)


def _class_word(chart_class: str) -> str:
    return CHART_CLASS_WORDS.get(chart_class, "chart")


# --- reasons -------------------------------------------------------------------------------------

_Context = tuple[MappingDecision, Taxonomy, Certainty]
_ReasonRule = tuple[Callable[[str, bool], bool], Callable[[str, bool, _Context], Reason]]


def _first_sight(body: str, hard: bool, ctx: _Context) -> Reason:
    return Reason(
        "first_sight",
        "New account",
        "every new account is checked once before its line is reused next year",
        False,
        False,
    )


def _low(body: str, hard: bool, ctx: _Context) -> Reason:
    decision, _, certainty = ctx
    unsure = certainty.word(decision.confidence) == UNSURE
    text = "AI unsure" if unsure else "AI fairly sure"
    return Reason("low", text, "the AI was not sure enough", False, unsure)


def _contra(body: str, hard: bool, ctx: _Context) -> Reason:
    text = "Balance on the unusual side for this line"
    return Reason("contra", text, "its balance is on the unusual side for this line", False, False)


def _material(body: str, hard: bool, ctx: _Context) -> Reason:
    return Reason(
        "material", "Large balance", "a balance this large is always checked", False, False
    )


def _chart(body: str, hard: bool, ctx: _Context) -> Reason:
    text = "Code outside the chart of accounts"
    return Reason("chart", text, "its code is outside the chart of accounts", False, False)


def _rule_class(body: str, hard: bool, ctx: _Context) -> Reason:
    match = _RULE_CLASS.match(body)
    assert match is not None  # noqa: S101 (the matcher ran first)
    chart_class, line_id = match.groups()
    text = (
        f"Breaks a rule: a class {chart_class} ({_class_word(chart_class)}) account cannot go "
        f"to {_title(ctx[1], line_id)}"
    )
    return Reason("rule", text, "it breaks a rule of the chart of accounts", True, True)


def _rule_subtotal(body: str, hard: bool, ctx: _Context) -> Reason:
    why = "the suggested line is a total, not a line"
    return Reason("rule", f"Breaks a rule: {why}", why, True, True)


def _rule_unknown(body: str, hard: bool, ctx: _Context) -> Reason:
    why = "the suggested line does not exist"
    return Reason("rule", f"Breaks a rule: {why}", why, True, True)


def _explanation(body: str, hard: bool, ctx: _Context) -> Reason:
    why = "the AI's explanation does not match this account"
    return Reason("explanation", HIDDEN_EXPLANATION, why, True, True)


def _renamed(body: str, hard: bool, ctx: _Context) -> Reason:
    match = _RENAMED.match(body)
    assert match is not None  # noqa: S101 (the matcher ran first)
    text = f"Renamed since last year (was {match.group(1)})"
    return Reason("renamed", text, "it was renamed since last year", False, False)


def _side(body: str, hard: bool, ctx: _Context) -> Reason:
    match = _SIDE.match(body)
    assert match is not None  # noqa: S101 (the matcher ran first)
    text = f"Balance moved to the {match.group(1)} side since last year"
    return Reason("side", text, "its balance changed side since last year", False, True)


def _stale(body: str, hard: bool, ctx: _Context) -> Reason:
    why = "last year's line no longer exists"
    return Reason("stale", "Last year's line no longer exists", why, False, True)


_REASON_RULES: tuple[_ReasonRule, ...] = (
    (lambda body, hard: body == FIRST_SIGHT_FLAG, _first_sight),
    (lambda body, hard: body.startswith("low confidence ("), _low),
    (lambda body, hard: body.startswith("balance is opposite to the line's normal side"), _contra),
    (lambda body, hard: body == "material balance", _material),
    (lambda body, hard: body.startswith("code not in "), _chart),
    (lambda body, hard: hard and _RULE_CLASS.match(body) is not None, _rule_class),
    (lambda body, hard: hard and "is a subtotal" in body, _rule_subtotal),
    (lambda body, hard: hard and "is not a line of taxonomy" in body, _rule_unknown),
    (lambda body, hard: hard and body.startswith(EXPLANATION_FLAG), _explanation),
    (lambda body, hard: _RENAMED.match(body) is not None, _renamed),
    (lambda body, hard: _SIDE.match(body) is not None, _side),
    (lambda body, hard: body.startswith("saved target line "), _stale),
)


def plain_reason(
    flag: str, decision: MappingDecision, taxonomy: Taxonomy, certainty: Certainty
) -> Reason:
    """The sentence for one triage or prior-year flag."""
    hard = flag.startswith(RULE_PREFIX)
    body = flag.removeprefix(RULE_PREFIX)
    ctx: _Context = (decision, taxonomy, certainty)
    for matches, make in _REASON_RULES:
        if matches(body, hard):
            return make(body, hard, ctx)
    text = f"Breaks a rule: {body}" if hard else body
    return Reason("other", text, text, hard, hard)


def why_not_automatic(
    decision: MappingDecision, word: str | None, reasons: list[Reason]
) -> str | None:
    """One line for a sure suggestion that still waits for the accountant."""
    waiting = decision.status in (MappingStatus.PROPOSED, MappingStatus.NEEDS_REVIEW)
    if word != SURE or not waiting or not reasons:
        return None
    return "Sure, but " + " and ".join(dict.fromkeys(r.why for r in reasons))


def suggested_by(decision: MappingDecision | None, reviewer: str) -> str:
    if decision is None:
        return "No suggestion yet"
    by_source = {
        MappingSource.HUMAN: f"Decided by {reviewer}",
        MappingSource.PRIOR_YEAR: "Used last year",
        MappingSource.RULE: "By the chart of accounts",
    }
    return by_source.get(decision.source, "Suggested by AI")


def explanation(decision: MappingDecision) -> str | None:
    """What the panel shows under the suggestion: the AI's own words, last year's approval, or
    the reviewer's note. The audit suffix ``[approved by X]`` is not the AI's text."""
    text = decision.rationale
    if decision.source is MappingSource.AGENT:
        if any(f.startswith(RULE_PREFIX + EXPLANATION_FLAG) for f in decision.flags):
            return None  # it contradicts the account (UI rule 7): the reason says so instead
        return _AUDIT_SUFFIX.sub("", text)
    if decision.source is MappingSource.PRIOR_YEAR:
        match = _PRIOR.match(text)
        if match is None:
            return None
        who, on, period = match.groups()
        return f"Approved by {who} on {on} for the year ending {period}"
    if decision.source is MappingSource.HUMAN:
        _, found, note = text.partition(_NOTE)
        return f"Note: {note}" if found and note.strip() else None
    return None


def plain_violation(raw: str) -> str:
    """A chart-rule objection on a line the picker offers, in one short clause."""
    match = _RULE_CLASS.match(raw)
    if match:
        chart_class = match.group(1)
        return f"Not allowed for a class {chart_class} ({_class_word(chart_class)}) account"
    return "Not allowed by the chart of accounts"


# --- gates and moves -----------------------------------------------------------------------------


def _detail_balanced(detail: str, taxonomy: Taxonomy) -> str:
    currency, _, rest = detail.partition(": debits - credits = ")
    return f"{currency}: debits and credits differ by {rest}" if rest else detail


def _detail_coverage(detail: str, taxonomy: Taxonomy) -> str:
    if detail.startswith("unmapped account: "):
        return f"{detail.removeprefix('unmapped account: ')} has no line yet"
    if detail.startswith("mapping for unknown account: "):
        code = detail.removeprefix("mapping for unknown account: ")
        return f"{code} is not in the trial balance"
    match = re.match(r"^mapped (\d+) times: (.+)$", detail)
    if match:
        times = {"2": "two", "3": "three"}.get(match.group(1), match.group(1))
        return f"{match.group(2)} is on {times} lines"
    return detail


def _detail_final(detail: str, taxonomy: Taxonomy) -> str:
    match = re.match(r"^(.+): status (\w+)$", detail)
    if match is None:
        return detail
    code, status = match.groups()
    if status == "rejected":
        return f"{code} was rejected and has no line"
    return f"{code} is not decided yet"


def _detail_balance_sheet(detail: str, taxonomy: Taxonomy) -> str:
    prefix = "A - (L + E) = "
    if detail.startswith(prefix):
        return f"Assets differ from liabilities plus equity by {detail.removeprefix(prefix)}"
    return "The statements do not balance."


def _detail_yoy(detail: str, taxonomy: Taxonomy) -> str:
    if detail == "no prior year: skipped":
        return NO_PRIOR_YEAR
    return f"{plain_move(detail, taxonomy)} since last year, not yet acknowledged"


def _detail_ties(detail: str, taxonomy: Taxonomy) -> str:
    return _titles(detail.replace("TB gives", "the accounts give"), taxonomy)


def _detail_built(detail: str, taxonomy: Taxonomy) -> str:
    match = re.search(r"more than one currency \(([^)]*)\)", detail)
    if match:
        currencies = match.group(1)
        return (
            f"The file holds more than one currency ({currencies}); statements need one currency."
        )
    return "The statements could not be prepared."


def _detail_as_is(detail: str, taxonomy: Taxonomy) -> str:
    return detail


_DETAILS: dict[str, Callable[[str, Taxonomy], str]] = {
    "tb_balanced": _detail_balanced,
    "mapping_coverage": _detail_coverage,
    "mappings_final": _detail_final,
    "assets_eq_liabilities_plus_equity": _detail_balance_sheet,
    "yoy_changes": _detail_yoy,
    "ties_to_tb": _detail_ties,
    "statements_built": _detail_built,
}


def plain_gate(result: GateResult, taxonomy: Taxonomy) -> tuple[str, tuple[str, ...]]:
    """The check's title and its details in plain words (empty when it passed, except the
    skipped year-over-year check, which says why)."""
    title = GATE_TITLES.get(result.gate, result.gate)
    skipped = result.gate == "yoy_changes" and result.details == ("no prior year: skipped",)
    if result.passed and not skipped:
        return title, ()
    reword = _DETAILS.get(result.gate, _detail_as_is)
    return title, tuple(reword(d, taxonomy) for d in result.details)


def plain_move(detail: str, taxonomy: Taxonomy) -> str:
    """``sofp.x: 100 -> 200 (not acknowledged)`` as ``Title: 100 → 200``."""
    line_id, _, rest = detail.partition(": ")
    change = rest.removesuffix(" (not acknowledged)").replace(" -> ", f" {_ARROW} ")
    return f"{_title(taxonomy, line_id)}: {change}"


# --- refusals and ingest problems ----------------------------------------------------------------

_REVIEW_MESSAGES: tuple[tuple[str, str], ...] = (
    ("has no proposal to", "This account has no suggested line yet. Choose one with Change line."),
    ("is not a leaf line", "That is a total, not a line accounts can go to. Choose another line."),
    ("a correction needs a note", "Write a short note saying why, then save."),
    ("is not in the trial balance", "This account is not in the trial balance. Reload the page."),
    (
        "invalid note",
        "The note contains characters that cannot be saved. Remove them and try again.",
    ),
    ("is not a line of the taxonomy", "That line does not exist. Choose another line."),
)


def review_message(exc: ReviewError) -> str:
    """The sentence for a refusal the session raised."""
    text = str(exc)
    for fragment, message in _REVIEW_MESSAGES:
        if fragment in text:
            return message
    return UNKNOWN_REFUSAL


_INGEST_REWORDS = (
    ("set detect_parent_accounts=False", "untick 'Skip summary accounts' under More options"),
    (
        "(an Arabic Windows export may need encoding='cp1256')",
        "(tick 'The CSV comes from an Arabic Windows program' under More options)",
    ),
    ("name the sheet to read", "choose the worksheet to read"),
    (
        "say whether a positive amount is a debit or a credit",
        "choose whether a positive amount is a debit or a credit",
    ),
)


def plain_ingest_problem(text: str, sheet: str | None = None) -> str:
    """An ingest problem as the page shows it: the row and the problem stay; a setting name
    becomes the control on the screen; a problem inside a workbook names its worksheet."""
    for raw, plain in _INGEST_REWORDS:
        text = text.replace(raw, plain)
    if not sheet:
        return text
    return f'Worksheet "{sheet}"{", " if text.startswith("row ") else ": "}{text}'


# --- The import's problems, grouped (plan of 29 Nov, step 1) -------------------------------------

SUMMARY_ASK = (
    "may be a total of the accounts under it. Say whether these rows are summary rows before "
    "importing."
)
BALANCE_DIFFERS = (
    "the balance in column {1} is not the debit less the credit read beside it, so those "
    "debit and credit columns do not hold the closing balance. Choose the columns that do."
)
SUMMARY_DIFFERS = (
    "a summary account does not equal the sum of the accounts under it. Check those rows in "
    "the file; if they are accounts you post to, untick 'Skip summary accounts' where you "
    "choose the file."
)
TOTALS_DIFFER = (
    "the totals row does not equal the sum of the accounts. The export may be cut short: "
    "export it again."
)
NAME_INVISIBLE = (
    "the account name holds an invisible character that is not allowed. Retype the name in "
    "the file."
)
CURRENCY_MISSING = (
    "the currency is missing. Type the file's currency on the screen that checks the file."
)
NOT_WRITTEN_AS = (
    "the {1} is not an amount written as {2}. If the file writes its amounts another way, "
    "choose how where you choose the file."
)
NO_SAVED_RESULT = (
    "column {1} holds a formula with no saved result. Open the file in Excel, save it, and "
    "choose it again."
)
SEVERAL_CURRENCIES_TOTALS = (
    "the totals row cannot be checked in a file with several currencies. Delete it, or "
    "export one currency per file."
)
AMOUNTS_AS_CURRENCY = (
    "column {1} holds amounts, so it cannot be the currency column. Choose another column "
    "for the currency, or none."
)
SUBTOTAL_ROW = "a subtotal row. Export the trial balance without subtotals, or delete these rows."

_AMOUNT_WORDS = {
    "debit": "debit",
    "credit": "credit",
    "balance": "balance",
    "totals debit": "total of the debits",
    "totals credit": "total of the credits",
}
_AMOUNT = r"(debit|credit|balance|totals debit|totals credit)"
_PROBLEM_KINDS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), sentence)
    for pattern, sentence in (
        (r"^a parent account with ", SUMMARY_DIFFERS),
        (r"^may be a summary account", SUMMARY_ASK),
        (r"^the balance in column (\S+) differs from debit minus credit", BALANCE_DIFFERS),
        (r"^totals row does not equal the sum of the account rows", TOTALS_DIFFER),
        (r"^account code is missing$", "the account code is missing."),
        (r"^account name is missing$", "the account name is missing."),
        (
            r"^account code is a number with a fraction",
            "the account code is a number with decimals, not a whole number.",
        ),
        (r"^account code is a \w+, not text", "the account code is not text or a whole number."),
        (r"^account name contains format character", NAME_INVISIBLE),
        (r"^currency is missing", CURRENCY_MISSING),
        (
            r"^currency \S+ differs from the file's currency option (\S+)$",
            "the currency column does not hold {1}, the currency of this file.",
        ),
        (rf"^{_AMOUNT}: not an amount in format (.+)$", NOT_WRITTEN_AS),
        (
            rf"^{_AMOUNT}: more than \d+ decimal place",
            "the {1} has more decimal places than the currency allows.",
        ),
        (rf"^{_AMOUNT}: ", "the {1} cannot be read as an amount."),
        (
            r"^duplicate account code in (\S+)",
            "the account code is already used on an earlier row ({1}).",
        ),
        (r"^looks like a subtotal row", SUBTOTAL_ROW),
        (r"^column (\w+): formula has no cached value", NO_SAVED_RESULT),
        (
            r"^the account code and name are read from one column",
            "the cell does not start with an account code followed by its name.",
        ),
        (r"^currency '(\w+)' is not supported", "the currency {1} is not one the program knows."),
        (r"^trial balance does not balance: (\S+)", "the debits do not equal the credits in {1}."),
        (
            r"^more than one totals row \(rows (.+)\)",
            "rows {1} each look like a totals row. Keep one in the file and choose it again.",
        ),
        (r"^a totals row cannot be checked in a file with", SEVERAL_CURRENCIES_TOTALS),
        (
            r"^no account rows found below the header",
            "no accounts were found below the column titles.",
        ),
        (r"^column (\w+) is chosen as the currency, but it holds amounts", AMOUNTS_AS_CURRENCY),
    )
)
_ROW = re.compile(r"^row (\d+): (.*)$", re.DOTALL)
ROWS_LISTED = 10
"""Rows named one by one in a sentence; the rest are counted."""


def _kind(text: str) -> str | None:
    """The plain sentence for one problem, or None when it is not one of the import's own."""
    for pattern, sentence in _PROBLEM_KINDS:
        found = pattern.match(text)
        if found is not None:
            parts = [_AMOUNT_WORDS.get(g, g) for g in found.groups()]
            return sentence.format("", *parts)
    return None


def _rows_phrase(rows: Sequence[int]) -> str:
    shown = [str(n) for n in rows[:ROWS_LISTED]]
    more = len(rows) - len(shown)
    if more:
        return f"rows {', '.join(shown)} and {more} more"
    if len(shown) == 1:
        return f"row {shown[0]}"
    return f"rows {', '.join(shown[:-1])} and {shown[-1]}"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def plain_problems(errors: Sequence[str], sheet: str | None = None) -> tuple[str, ...]:
    """The import's problems as the page shows them: one sentence per kind of problem, naming
    every row it was found on, in plain words (no field name, no setting name), in the order
    the kinds were first met. A problem that is not one of the import's own keeps the words
    of ``plain_ingest_problem``. No value from the file is quoted."""
    grouped: dict[str, list[int]] = {}
    alone: list[str] = []
    for error in errors:
        found = _ROW.match(error)
        row, text = (int(found[1]), found[2]) if found else (None, error)
        sentence = _kind(text)
        if sentence is None:
            alone.append(plain_ingest_problem(error, sheet))
            continue
        rows = grouped.setdefault(sentence, [])
        if row is not None and row not in rows:
            rows.append(row)
    out = []
    for sentence, rows in grouped.items():
        said = f"{_rows_phrase(rows)}: {sentence}" if rows else sentence
        out.append(
            f'Worksheet "{sheet}"{", " if rows else ": "}{said}' if sheet else _capital(said)
        )
    return (*out, *alone)
