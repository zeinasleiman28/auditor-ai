"""The ingest-check agent: it reads a finished import and proposes findings. It changes nothing.

Every check is deterministic code over the rows and the notes of an ``IngestResult``.
Each one returns a ``Finding`` with a fixed id, a severity, a plain-English reason, an
IFRS reference where one applies, and the source sheet and rows where the import
recorded them. A reviewer accepts or rejects a finding; that decision is logged and
has no effect on the trial balance.

A language model may add one thing: a plain-language ``explanation``. It is sent only
``{id, check, severity}`` per finding, so it never sees an amount, an account or a
name. Its text is kept only if it is short and holds no digit; otherwise the
deterministic ``reason`` stands alone.
"""

import json
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from auditor_ai.domain.trial_balance import TrialBalanceRow
from auditor_ai.ingest.loader import IngestNote, IngestResult
from auditor_ai.mapping.llm import LLMClient, LLMError, LLMRequest

MAX_ACCOUNTS_SHOWN = 20
MAX_EXPLANATION_CHARS = 400

IAS_1_29 = "IAS 1.29 (aggregation of similar items)"
IAS_1_51C = "IAS 1.51(c) (the period covered must be identified)"


class Severity(StrEnum):
    OK = "ok"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class Finding(BaseModel):
    """One proposed observation about an import. Data only; applying it is a human act."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    check: str
    severity: Severity
    reason: str
    reference: str | None = None
    sheet: str | None = None
    rows: tuple[int, ...] = ()
    """Source row numbers, where the import recorded them."""
    accounts: tuple[str, ...] = ()
    """Account codes the finding is about, at most ``MAX_ACCOUNTS_SHOWN``."""
    explanation: str | None = None
    """The model's plain-language wording; None when no model ran or its text was refused."""


def check_balanced(rows: Sequence[TrialBalanceRow], sheet: str | None = None) -> Finding:
    """IC-01: total debits equal total credits, exactly, in every currency."""
    net: dict[str, Decimal] = {}
    for row in rows:
        net[row.currency] = net.get(row.currency, Decimal(0)) + row.debit - row.credit
    off = sorted(currency for currency, difference in net.items() if difference != 0)
    if off:
        return Finding(
            id="IC-01",
            check="debits_equal_credits",
            severity=Severity.ERROR,
            reason=f"Total debits do not equal total credits in: {', '.join(off)}.",
            sheet=sheet,
        )
    return Finding(
        id="IC-01",
        check="debits_equal_credits",
        severity=Severity.OK,
        reason=f"Total debits equal total credits in every currency ({', '.join(sorted(net))}).",
        sheet=sheet,
    )


def check_totals_row(notes: Sequence[IngestNote], sheet: str | None = None) -> Finding:
    """IC-02: the file's own totals row equals the sum of the account rows."""
    tied = tuple(n.row for n in notes if n.message.startswith("totals row skipped") and n.row)
    if tied:
        return Finding(
            id="IC-02",
            check="totals_row_ties",
            severity=Severity.OK,
            reason="The totals row equals the sum of the account rows. It is not counted twice.",
            sheet=sheet,
            rows=tied,
        )
    return Finding(
        id="IC-02",
        check="totals_row_ties",
        severity=Severity.INFO,
        reason="The file has no totals row, so there was no file total to compare with.",
        sheet=sheet,
    )


def check_duplicates(rows: Sequence[TrialBalanceRow], sheet: str | None = None) -> Finding:
    """IC-03: no account code appears twice in the same currency."""
    counts = Counter((row.account_code, row.currency) for row in rows)
    repeated = sorted({code for (code, _), n in counts.items() if n > 1})
    if repeated:
        return Finding(
            id="IC-03",
            check="duplicate_code_and_currency",
            severity=Severity.ERROR,
            reason=f"{len(repeated)} account code(s) appear more than once in one currency.",
            reference=IAS_1_29,
            sheet=sheet,
            accounts=tuple(repeated[:MAX_ACCOUNTS_SHOWN]),
        )
    return Finding(
        id="IC-03",
        check="duplicate_code_and_currency",
        severity=Severity.OK,
        reason="Each account code appears once in each currency.",
        reference=IAS_1_29,
        sheet=sheet,
    )


def check_zero_balances(rows: Sequence[TrialBalanceRow], sheet: str | None = None) -> Finding:
    """IC-04: accounts with no debit and no credit are listed apart; none is removed."""
    zero = sorted({row.account_code for row in rows if row.debit == 0 and row.credit == 0})
    if zero:
        return Finding(
            id="IC-04",
            check="zero_balance_accounts",
            severity=Severity.INFO,
            reason=(
                f"{len(zero)} account(s) have no debit and no credit. They are set aside for "
                "the reviewer; nothing is removed from the trial balance."
            ),
            reference=IAS_1_29,
            sheet=sheet,
            accounts=tuple(zero[:MAX_ACCOUNTS_SHOWN]),
        )
    return Finding(
        id="IC-04",
        check="zero_balance_accounts",
        severity=Severity.OK,
        reason="Every account has a debit or a credit balance.",
        sheet=sheet,
    )


def check_layout(
    notes: Sequence[IngestNote], sheet: str | None = None, *, manual_layout: bool = False
) -> Finding:
    """IC-05: the sheet, the header row and the code, name, debit and credit columns."""
    header_rows = tuple(n.row for n in notes if n.message.startswith("header found on") and n.row)
    where = f"sheet {sheet!r}" if sheet else "the file"
    if manual_layout:
        return Finding(
            id="IC-05",
            check="layout_detected",
            severity=Severity.WARNING,
            reason=(
                f"The header row and the columns of {where} were chosen by hand, not detected. "
                "Confirm the debit and credit columns."
            ),
            sheet=sheet,
            rows=header_rows,
        )
    above = " Rows above the header were skipped." if header_rows else ""
    return Finding(
        id="IC-05",
        check="layout_detected",
        severity=Severity.OK,
        reason=(
            f"The header row and the code, name, debit and credit columns were detected in "
            f"{where}.{above}"
        ),
        sheet=sheet,
        rows=header_rows,
    )


def check_period(*, period_in_file: bool, sheet: str | None = None) -> Finding:
    """IC-06: the reporting period comes from the file, not from a default."""
    if period_in_file:
        return Finding(
            id="IC-06",
            check="period_found_in_file",
            severity=Severity.OK,
            reason="The reporting period was read from the file.",
            reference=IAS_1_51C,
            sheet=sheet,
        )
    return Finding(
        id="IC-06",
        check="period_found_in_file",
        severity=Severity.WARNING,
        reason=(
            "The reporting period was not read from the file. It comes from the workbook "
            "settings or the current year. Confirm it before the statements are used."
        ),
        reference=IAS_1_51C,
        sheet=sheet,
    )


def run_checks(
    result: IngestResult,
    *,
    sheet: str | None = None,
    manual_layout: bool = False,
    period_in_file: bool = False,
) -> tuple[Finding, ...]:
    """Every check over one finished import, in id order. Reads only; returns findings."""
    rows = result.trial_balance.rows
    return (
        check_balanced(rows, sheet),
        check_totals_row(result.notes, sheet),
        check_duplicates(rows, sheet),
        check_zero_balances(rows, sheet),
        check_layout(result.notes, sheet, manual_layout=manual_layout),
        check_period(period_in_file=period_in_file, sheet=sheet),
    )


# --- The model's part: wording only ---------------------------------------------------

EXPLAIN_SYSTEM = (
    "You explain the results of import checks on a trial balance to an accountant. "
    "For each item write one or two plain sentences that say what the check means and "
    "why it matters. Do not write any digit. Do not tell the reader to change data. "
    'Answer with JSON only: {"explanations": [{"id": "...", "text": "..."}]}.'
)

EXPLAIN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["explanations"],
    "properties": {
        "explanations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "text"],
                "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
            },
        }
    },
}


def explain_payload(findings: Sequence[Finding]) -> str:
    """What the model is sent: id, check name and severity. No amount, account or name."""
    return json.dumps(
        [{"id": f.id, "check": f.check, "severity": f.severity.value} for f in findings]
    )


def _accepted_texts(text: str, ids: set[str]) -> dict[str, str]:
    """The model's wording per finding id; anything malformed, long or with a digit is dropped."""
    try:
        items = json.loads(text)["explanations"]
    except (ValueError, TypeError, KeyError):
        return {}
    accepted: dict[str, str] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        key, words = item.get("id"), item.get("text")
        if key not in ids or not isinstance(words, str):
            continue
        words = words.strip()
        if 0 < len(words) <= MAX_EXPLANATION_CHARS and not any(c.isdigit() for c in words):
            accepted[key] = words
    return accepted


def explain(findings: Sequence[Finding], client: LLMClient) -> tuple[Finding, ...]:
    """Add the model's wording to each finding. A failed request leaves them unchanged."""
    request = LLMRequest(
        system=EXPLAIN_SYSTEM, user=explain_payload(findings), schema=EXPLAIN_SCHEMA
    )
    try:
        reply = client.complete(request)
    except LLMError:
        return tuple(findings)
    texts = _accepted_texts(reply.text, {f.id for f in findings})
    return tuple(f.model_copy(update={"explanation": texts.get(f.id)}) for f in findings)
