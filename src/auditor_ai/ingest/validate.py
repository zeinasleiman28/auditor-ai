"""Checks on a worksheet read as a trial balance, apart from finding its columns (ADR 0019).

Debits that equal credits prove that a trial balance balances. They do not prove which rows
are accounts or which columns hold the closing balance. The loader calls what is here, so
the browser, the command line and ``serve FILE`` run the same checks.

* **Candidate summary accounts.** A code is a candidate when it is the start of other codes
  (5 over 512), or when it is so once its trailing zeros are removed and its balance equals
  the codes under it (1000 over 1100 and 1200). A candidate is never set aside because of
  its code or its balance: only the reviewer's answer does that (``SummaryAnswer``). The
  chart reference and a mark in the file will count as evidence once one is verified; none
  is today. The file's totals row only corroborates: it is said, it decides nothing.
* **A balance column beside the debit and the credit column** is compared with them. When
  it differs from debit minus credit (in either sign) on a row, the debit and credit read
  are not the closing balance.

Nothing here logs; a message names a row and a column, never a code, a name or an amount.
"""

import re
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from auditor_ai.domain import TrialBalanceRow
from auditor_ai.ingest.headers import HEADER_ALIASES, normalize_header

ALL: Literal["all"] = "all"
SummaryAnswer = frozenset[str] | Literal["all"] | None
"""The reviewer's answer about the candidates: the codes that are summary rows, or ``"all"``
of them; None when nobody has answered yet. An empty set says none of them is one."""


def answer_from(text: str | None) -> SummaryAnswer:
    """The answer as an option or a form field gives it: ``all``, ``none``, or the codes
    separated by commas. Nothing given is no answer."""
    if text is None or not text.strip():
        return None
    said = text.strip()
    if said.casefold() == ALL:
        return ALL
    if said.casefold() == "none":
        return frozenset()
    return frozenset(code.strip() for code in said.split(",") if code.strip())


ASK_SUMMARY = (
    "may be a summary account (its code starts other codes, or does so without its trailing "
    "zeros and equals them): say whether it is (summary_accounts), or read every code as an "
    "account (detect_parent_accounts=False)"
)
BALANCE_DIFFERS = (
    "the balance in column {letter} differs from debit minus credit: the debit and credit "
    "columns read are not the closing balance"
)
_WORD = re.compile(r"[^\W\d_]+")
_BALANCE_WORDS = frozenset({"bal", "balance", "balances", "solde", "soldes", "رصيد", "الرصيد"})
_SIDE_WORDS = frozenset(
    {"db", "dr", "deb", "debit", "debits", "débit", "débits", "debiteur", "débiteur", "مدين"}
    | {"المدين", "cr", "cred", "credit", "credits", "crédit", "crédits", "crediteur", "دائن"}
    | {"créditeur", "الدائن"}
)
_NOT_CLOSING = frozenset(
    {"opening", "initial", "beginning", "open", "ouverture", "افتتاحي", "الافتتاحي", "prior"}
)


@dataclass(frozen=True)
class Candidate:
    """One row that may be a summary of the rows under it."""

    code: str
    currency: str
    heading: bool
    """It has no balance at all."""
    equals: bool
    """Its balance equals the accounts under it."""
    padded: bool
    """Found by removing its trailing zeros, not because its code starts another code."""
    under: int
    """How many accounts are under it."""


def _net(row: TrialBalanceRow) -> Decimal:
    return row.debit - row.credit


def _under(codes: Sequence[str], start: str, itself: str) -> list[str]:
    """The codes that begin with ``start``, other than ``itself``; ``codes`` is sorted."""
    found = []
    for code in codes[bisect_left(codes, start) :]:
        if not code.startswith(start):
            break
        if code != itself:
            found.append(code)
    return found


def _has_under(codes: Sequence[str], start: str, itself: str) -> bool:
    at = bisect_left(codes, start)
    return any(c != itself and c.startswith(start) for c in codes[at : at + 2])


def _candidates_in(rows: Sequence[TrialBalanceRow], currency: str) -> list[Candidate]:
    net = {row.account_code: _net(row) for row in rows}
    blank = {row.account_code for row in rows if row.debit == 0 and row.credit == 0}
    codes = sorted(net)
    prefix = {code for code in codes if _has_under(codes, code, code)}
    stripped = {code: code.rstrip("0") for code in codes if code not in prefix}
    maybe = [c for c, s in stripped.items() if s and s != c and net[c] and _has_under(codes, s, c)]
    padded: set[str] = set()
    for code in sorted(maybe, key=lambda c: -len(stripped[c])):  # the lowest level first
        lowest = [c for c in _under(codes, stripped[code], code) if c not in prefix | padded]
        if lowest and net[code] == sum((net[c] for c in lowest), Decimal(0)):
            padded.add(code)
    found = []
    for code in codes:
        if code not in prefix and code not in padded:
            continue
        start = code if code in prefix else stripped[code]
        lowest = [c for c in _under(codes, start, code) if c not in prefix | padded]
        equals = net[code] == sum((net[c] for c in lowest), Decimal(0))
        found.append(Candidate(code, currency, code in blank, equals, code in padded, len(lowest)))
    return found


def summary_candidates(rows: Sequence[TrialBalanceRow]) -> tuple[Candidate, ...]:
    """Every row that may be a summary account, per currency, in code order."""
    found: list[Candidate] = []
    for currency in sorted({row.currency for row in rows}):
        found += _candidates_in([row for row in rows if row.currency == currency], currency)
    return tuple(found)


def set_aside(candidates: Sequence[Candidate], answer: SummaryAnswer) -> set[tuple[str, str]]:
    """The (code, currency) of the candidates the reviewer said are summary rows."""
    if answer is None:
        return set()
    return {(c.code, c.currency) for c in candidates if answer == ALL or c.code in answer}


def not_candidates(candidates: Sequence[Candidate], answer: SummaryAnswer) -> int:
    """How many codes of the answer are not candidates at all: the answer is then refused,
    since an account that is not a candidate is never left out."""
    if answer is None or answer == ALL:
        return 0
    return len(set(answer) - {c.code for c in candidates})


def is_balance_title(cell: object) -> bool:
    """Whether a column title names a balance with no side: "Balance", "Bal LL", "Solde"."""
    text = normalize_header(cell)
    if text in HEADER_ALIASES["balance"]:
        return True
    words = set(_WORD.findall(text))
    return bool(words & _BALANCE_WORDS) and not words & (_SIDE_WORDS | _NOT_CLOSING)


def balance_column(titles: Sequence[object], used: Mapping[str, int]) -> int | None:
    """The one column titled as a balance that is not read, beside a debit and a credit
    column; None when there is none, or more than one (two currencies, two years)."""
    if "debit" not in used or "credit" not in used:
        return None
    taken = set(used.values())
    found = [i for i, cell in enumerate(titles) if i not in taken and is_balance_title(cell)]
    return found[0] if len(found) == 1 else None


def differs(debit: Decimal, credit: Decimal, balance: Decimal) -> bool:
    """Whether a balance is neither debit minus credit nor credit minus debit."""
    return abs(debit - credit) != abs(balance)
