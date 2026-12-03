"""Compare what the import produced with the source file read a second time.

``check`` is given the raw rows of ``source.read_cells`` and a ``Claim``: where the import
says it read (the row of the titles, the columns) and what it produced (one line per account,
exact decimals). It decides by itself, from the cells, which source rows are accounts, which
are summary accounts, the totals row, headings and blanks, and then compares.

A source row that is not in the import must have a reason this module can prove:

* blank, or a heading (text and no amount);
* a row that may be a summary account (a code that starts other codes, or one that does so
  without its trailing zeros and equals the accounts under it), when the reviewer's answer
  (``Claim.summary_answer``) says it is one. Nothing else leaves such a row out: not its
  code, not its balance, not the file's totals row (ADR 0019, decision 1);
* the totals row: a row that is not an account and equals the sum of the accounts;
* a subtotal row: a row that is not an account and whose label starts like "Total classe 5".

A totals row that equals the lowest-level accounts while the answer made some candidates
accounts is left out too, and is a finding: the file's own totals do not agree with the answer.

Anything else left out is a finding. A candidate the answer did not name is an account: it
must be in the import, and it is counted in ``summaries_read``. Amounts are ``Decimal`` and
compared exactly. The candidate rule is written here a second time on purpose (the import's
is in ``ingest/validate.py``); a test runs both on the same sheets.

What this cannot prove: that the import chose the right worksheet and the right pair of
columns. It reads the cells where the import says it read. The report shows the titles of
those columns for a person to read.

No import from ``auditor_ai.ingest`` (a static test enforces it), no logging, no printing.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from auditor_ai.reconcile.source import ENGLISH, SourceRow, amount_of, is_blank, text_of

ZERO = Decimal(0)
BALANCE = "balance"
_CODE_THEN_NAME = re.compile(r"(\d\S*)\s+(.+)", re.DOTALL)
"""A code and a name in one cell: the code starts with a digit ("512 Bank")."""
_MARK = re.compile(r"l\.\s?l\.?|ل\.\s?ل\.?|us\$|\$|€|[a-z]+")
CURRENCY_MARKS: Mapping[str, str] = {
    "ll": "LBP",
    "l.l": "LBP",
    "l.l.": "LBP",
    "lbp": "LBP",
    "ل.ل": "LBP",
    "ل.ل.": "LBP",
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
    "eur": "EUR",
    "€": "EUR",
}

# The failure categories: what the terminal names, with a count, so that the fault can be
# rebuilt on a made-up file.
ROW_COUNT = "account_row_count_differs"
TOTAL_DEBITS = "total_debits_differ"
TOTAL_CREDITS = "total_credits_differ"
AMOUNT = "closing_balance_differs"
NOT_IN_SOURCE = "imported_account_not_in_source"
UNREADABLE = "source_amount_not_a_number"
NOT_IN_BALANCE = "source_debits_do_not_equal_credits"
CURRENCY = "currency_differs_from_column_titles"
PERIOD = "period_differs"
LEFT_OUT = "account_row_left_out_no_reason"
AMOUNTS_LEFT_OUT = "row_with_amounts_left_out_no_reason"
SUMMARY_LEFT_OUT = "summary_account_left_out_without_the_answer"
TOTALS_COUNTED = "totals_row_counted_as_an_account"
SUMMARY_COUNTED = "summary_account_counted_twice"
TOTALS_DISAGREES = "totals_row_disagrees_with_the_answer"

LINES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("number of account rows", (ROW_COUNT,)),
    ("total debits", (TOTAL_DEBITS,)),
    ("total credits", (TOTAL_CREDITS,)),
    ("closing balance of every account", (AMOUNT, NOT_IN_SOURCE, UNREADABLE)),
    ("debits equal credits on the lowest-level accounts", (NOT_IN_BALANCE,)),
    ("currency", (CURRENCY,)),
    ("period", (PERIOD,)),
    ("every row left out has a reason", (LEFT_OUT, AMOUNTS_LEFT_OUT, SUMMARY_LEFT_OUT)),
    ("no row counted that is not an account", (TOTALS_COUNTED, SUMMARY_COUNTED)),
    ("the file's totals row agrees with the answer about summary rows", (TOTALS_DISAGREES,)),
)
"""The lines of the summary, each with the categories that fail it."""

BLANK = "blank"
HEADING = "heading"
TOTALS_ROW = "totals row equal to the accounts"
SUMMARY_BY_ANSWER = "summary account set aside by the reviewer's answer"
SUMMARY_BY_ANSWER_UNEQUAL = (
    "summary account set aside by the reviewer's answer; it does not equal the accounts under it"
)
SUMMARY_BY_ANSWER_NO_BALANCE = (
    "summary account set aside by the reviewer's answer; a heading with no balance"
)
TOTALS_OF_LOWEST = "totals row equal to the lowest-level accounts only"
SUBTOTAL_ROW = "subtotal row"
SUBTOTAL_WORDS = frozenset(
    {"total", "totals", "subtotal", "sub-total", "sous-total", "مجموع", "المجموع", "إجمالي"}
    | {"الإجمالي"}
)
"""First word of a subtotal label ("Total classe 5"); the check's own copy of the list."""
ALL = "all"
MIN_ROWS_FOR_A_TOTAL = 3
"""With two accounts, each equals the sum of the other when the file balances."""


@dataclass(frozen=True)
class Imported:
    """One account as the import produced it."""

    code: str
    debit: Decimal
    credit: Decimal
    currency: str


@dataclass(frozen=True)
class Claim:
    """Where the import says it read, and what it produced."""

    header_row: int
    columns: Mapping[str, int]
    rows: tuple[Imported, ...]
    period: tuple[date, date]
    expected_period: tuple[date, date]
    currency: str | None = None
    """The one currency of the import; None when a currency column gives each row its own."""
    number_format: str = ENGLISH
    balance_sign: str | None = None
    detect_summary_accounts: bool = True
    """False: every code is an account and nothing is a candidate (``--no-parent-detection``)."""
    summary_answer: str | frozenset[str] | None = None
    """The reviewer's answer about the candidates: ``"all"``, the codes that are summary
    accounts (an empty set: none of them), or None when nobody answered."""

    def set_aside(self, code: str) -> bool:
        answer = self.summary_answer
        return answer == ALL or (isinstance(answer, frozenset) and code in answer)


@dataclass(frozen=True)
class Finding:
    category: str
    row: int | None
    detail: str
    """For the private report only: it may quote a code or an amount."""


@dataclass(frozen=True)
class LeftOut:
    row: int
    reason: str
    cells: tuple[object, ...]


@dataclass
class Outcome:
    findings: list[Finding] = field(default_factory=list)
    left_out: list[LeftOut] = field(default_factory=list)
    source_accounts: int = 0
    compared: int = 0
    summaries_read: int = 0
    titles: dict[str, str] = field(default_factory=dict)
    """The titles of the columns read, for the private report."""

    def count(self, *categories: str) -> int:
        return sum(f.category in categories for f in self.findings)

    def reasons(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.left_out:
            counts[row.reason] = counts.get(row.reason, 0) + 1
        return counts

    @property
    def passed(self) -> bool:
        return not self.findings


@dataclass(frozen=True)
class _Row:
    source: SourceRow
    code: str
    name: str
    debit: Decimal | None
    credit: Decimal | None
    currency: str
    filled: bool
    """An amount cell holds something."""

    @property
    def key(self) -> tuple[str, str]:
        return self.code, self.currency

    @property
    def is_account(self) -> bool:
        return bool(self.code) and bool(self.name)

    @property
    def net(self) -> Decimal:
        return (self.debit or ZERO) - (self.credit or ZERO)


def _sides(row: SourceRow, claim: Claim) -> tuple[Decimal | None, Decimal | None, bool]:
    columns, fmt = claim.columns, claim.number_format
    if BALANCE in columns:
        cell = row.at(columns[BALANCE])
        net = amount_of(cell, fmt)
        if net is None:
            return None, None, True
        if claim.balance_sign == "credit_positive":
            net = -net
        return max(net, ZERO), max(-net, ZERO), not is_blank(cell)
    debit, credit = row.at(columns["debit"]), row.at(columns["credit"])
    filled = not (is_blank(debit) and is_blank(credit))
    return amount_of(debit, fmt), amount_of(credit, fmt), filled


def _read(row: SourceRow, claim: Claim) -> _Row:
    columns = claim.columns
    code, name = text_of(row.at(columns["code"])), text_of(row.at(columns["name"]))
    if columns["code"] == columns["name"]:
        both = _CODE_THEN_NAME.fullmatch(code)
        code, name = (both[1], both[2].strip()) if both else ("", code)
    debit, credit, filled = _sides(row, claim)
    currency = claim.currency or ""
    if "currency" in columns:
        currency = text_of(row.at(columns["currency"])).upper()
    return _Row(row, code, name, debit, credit, currency, filled)


def named_currencies(source: Sequence[SourceRow], claim: Claim) -> set[str]:
    """The currencies named in the titles of the amount columns read."""
    titles = next((row for row in source if row.number == claim.header_row), None)
    found: set[str] = set()
    for name in ("debit", "credit", BALANCE):
        if titles is None or name not in claim.columns:
            continue
        title = text_of(titles.at(claim.columns[name])).lower()
        marks = [m.replace(" ", "") for m in _MARK.findall(title)]
        found |= {CURRENCY_MARKS[m] for m in marks if m in CURRENCY_MARKS}
    return found


def _starts_another(codes: Sequence[str], start: str, itself: str) -> bool:
    return any(c != itself and c.startswith(start) for c in codes)


def summary_candidates(nets: Mapping[str, Decimal]) -> dict[str, str]:
    """The codes of one currency that may be summary accounts, each with the start of the
    codes under it: its own code (it starts other codes), or its code without its trailing
    zeros (a padded code whose balance equals the accounts under it). The same rule as the
    import's, written again here so that the check never runs the import's code."""
    codes = sorted(nets)
    prefix = {c for c in codes if _starts_another(codes, c, c)}
    stripped = {c: c.rstrip("0") for c in codes if c not in prefix}
    maybe = [
        c for c, s in stripped.items() if s and s != c and nets[c] and _starts_another(codes, s, c)
    ]
    padded: set[str] = set()
    for code in sorted(maybe, key=lambda c: -len(stripped[c])):  # the lowest level first
        start = stripped[code]
        lowest = [
            c for c in codes if c != code and c.startswith(start) and c not in prefix | padded
        ]
        if lowest and nets[code] == sum((nets[c] for c in lowest), ZERO):
            padded.add(code)
    return {c: (c if c in prefix else stripped[c]) for c in codes if c in prefix or c in padded}


class _Check:
    def __init__(self, source: Sequence[SourceRow], claim: Claim) -> None:
        self.claim = claim
        self.out = Outcome()
        self.rows = [_read(row, claim) for row in source if row.number > claim.header_row]
        self.imported = {(r.code, r.currency): r for r in claim.rows}
        accounts = [r for r in self.rows if r.is_account]
        self.accounts = accounts
        # The rows that may be summary accounts, per currency, with the start of the codes
        # under each; and those of them the reviewer said are summary accounts.
        self.candidates: dict[tuple[str, str], str] = {}
        if claim.detect_summary_accounts:
            for currency in sorted({r.currency for r in accounts}):
                nets = {r.code: r.net for r in accounts if r.currency == currency}
                for code, start in summary_candidates(nets).items():
                    self.candidates[code, currency] = start
        self.summaries = {key for key in self.candidates if claim.set_aside(key[0])}
        # The accounts of the source: every account row but the summary accounts the answer
        # set aside; one of those the import read anyway is counted, to be found twice.
        self.counted = [
            r for r in accounts if r.key not in self.summaries or r.key in self.imported
        ]

    def find(self, category: str, row: int | None, detail: str) -> None:
        self.out.findings.append(Finding(category, row, detail))

    def leave(self, row: _Row, reason: str) -> None:
        self.out.left_out.append(LeftOut(row.source.number, reason, row.source.cells))

    def under(self, summary: _Row) -> Decimal:
        """The net of the lowest-level accounts under a candidate: those that start with its
        start and are not candidates themselves."""
        start = self.candidates.get(summary.key, summary.code)
        return sum(
            (
                r.net
                for r in self.accounts
                if r.key not in self.candidates
                and r.currency == summary.currency
                and r.code != summary.code
                and r.code.startswith(start)
            ),
            ZERO,
        )

    def sums(self) -> dict[str, tuple[Decimal, Decimal]]:
        totals: dict[str, tuple[Decimal, Decimal]] = {}
        for r in self.counted:
            debit, credit = totals.get(r.currency, (ZERO, ZERO))
            totals[r.currency] = (debit + (r.debit or ZERO), credit + (r.credit or ZERO))
        return totals

    def sums_of(self, rows: Sequence[_Row]) -> dict[str, tuple[Decimal, Decimal]]:
        totals: dict[str, tuple[Decimal, Decimal]] = {}
        for r in rows:
            debit, credit = totals.get(r.currency, (ZERO, ZERO))
            totals[r.currency] = (debit + (r.debit or ZERO), credit + (r.credit or ZERO))
        return totals

    def equals(self, row: _Row, totals: Mapping[str, tuple[Decimal, Decimal]]) -> bool:
        if len(totals) != 1 or row.debit is None or row.credit is None:
            return False
        debit, credit = next(iter(totals.values()))
        if BALANCE in self.claim.columns:
            return row.net == debit - credit
        return (row.debit, row.credit) == (debit, credit)

    def is_totals(self, row: _Row) -> bool:
        return self.equals(row, self.sums())

    def is_totals_of_the_lowest(self, row: _Row) -> bool:
        """The file's totals row adds the lowest-level accounts only, while the answer made
        some candidates accounts: the file and the answer disagree."""
        lowest = [r for r in self.accounts if r.key not in self.candidates]
        return len(lowest) != len(self.counted) and self.equals(row, self.sums_of(lowest))

    @staticmethod
    def is_subtotal(row: _Row) -> bool:
        # Read as the import reads a label: compatibility forms folded, marks that do not
        # print (a direction mark, a zero-width space) taken out.
        text = unicodedata.normalize("NFKC", row.code or row.name)
        text = "".join(c for c in text if unicodedata.category(c) != "Cf")
        words = text.casefold().split()
        return len(words) > 1 and words[0] in SUBTOTAL_WORDS

    def compare(self, row: _Row) -> None:
        """A source account that the import read."""
        got = self.imported[row.key]
        self.out.compared += 1
        if row.debit is None or row.credit is None:
            self.find(UNREADABLE, row.source.number, f"account {row.code}")
            return
        if (row.debit, row.credit) != (got.debit, got.credit):
            self.find(
                AMOUNT,
                row.source.number,
                f"account {row.code}: source debit {row.debit} credit {row.credit}; "
                f"import debit {got.debit} credit {got.credit}",
            )
        if row.key in self.candidates:
            # A candidate the import read: an account by the reviewer's word, or a summary
            # account the answer set aside and the import counted beside its accounts.
            if row.key in self.summaries:
                self.find(SUMMARY_COUNTED, row.source.number, f"account {row.code}")
            else:
                self.out.summaries_read += 1

    def set_aside_reason(self, row: _Row) -> str:
        """Why a candidate the answer set aside is left out, as the private report says it."""
        if not (row.debit or row.credit):
            return SUMMARY_BY_ANSWER_NO_BALANCE
        return SUMMARY_BY_ANSWER if row.net == self.under(row) else SUMMARY_BY_ANSWER_UNEQUAL

    def not_an_account(self, row: _Row) -> None:
        """A row with no code or no name: blank, a heading, the totals row, a subtotal row,
        or amounts left out for no reason."""
        if not row.filled:
            blank = all(is_blank(cell) for cell in row.source.cells)
            self.leave(row, BLANK if blank else HEADING)
        elif self.is_totals(row):
            self.leave(row, TOTALS_ROW)
        elif self.is_totals_of_the_lowest(row):  # before the label: "Total général" is one
            self.leave(row, TOTALS_OF_LOWEST)
            self.find(TOTALS_DISAGREES, row.source.number, "the totals row")
        elif self.is_subtotal(row):
            self.leave(row, SUBTOTAL_ROW)
        else:
            self.find(AMOUNTS_LEFT_OUT, row.source.number, "amounts and no account")

    def classify(self) -> None:
        for row in self.rows:
            if not row.is_account:
                self.not_an_account(row)
            elif row.key in self.imported:
                self.compare(row)
            elif row.key in self.summaries:
                self.leave(row, self.set_aside_reason(row))
            elif row.key in self.candidates:
                self.find(SUMMARY_LEFT_OUT, row.source.number, f"account {row.code}")
            else:
                self.find(LEFT_OUT, row.source.number, f"account {row.code}")

    def totals(self) -> None:
        source_keys = {r.key for r in self.accounts}
        for key in self.imported:
            if key not in source_keys:
                self.find(NOT_IN_SOURCE, None, f"account {key[0]}")
        self.out.source_accounts = len(self.counted)
        if len(self.claim.rows) != len(self.counted):
            self.find(ROW_COUNT, None, f"source {len(self.counted)}, import {len(self.claim.rows)}")
        sums = self.sums()
        for currency in sorted({*sums, *(r.currency for r in self.claim.rows)}):
            debit, credit = sums.get(currency, (ZERO, ZERO))
            got = [r for r in self.claim.rows if r.currency == currency]
            got_debit = sum((r.debit for r in got), ZERO)
            got_credit = sum((r.credit for r in got), ZERO)
            if debit != got_debit:
                self.find(TOTAL_DEBITS, None, f"{currency}: source {debit}, import {got_debit}")
            if credit != got_credit:
                self.find(TOTAL_CREDITS, None, f"{currency}: source {credit}, import {got_credit}")
            if debit != credit:
                self.find(NOT_IN_BALANCE, None, f"{currency}: debits {debit}, credits {credit}")

    def a_total_among_the_accounts(self) -> None:
        """An imported line that equals the sum of all the others is the totals row."""
        rows = self.claim.rows
        if len(rows) < MIN_ROWS_FOR_A_TOTAL or len({r.currency for r in rows}) != 1:
            return
        debit = sum((r.debit for r in rows), ZERO)
        credit = sum((r.credit for r in rows), ZERO)
        for r in rows:
            if (r.debit or r.credit) and (r.debit, r.credit) == (
                debit - r.debit,
                credit - r.credit,
            ):
                self.find(TOTALS_COUNTED, None, f"account {r.code}")

    def currency_and_period(self, source: Sequence[SourceRow]) -> None:
        claim = self.claim
        named = named_currencies(source, claim)
        if named and claim.currency is not None and named != {claim.currency}:
            self.find(
                CURRENCY, claim.header_row, f"titles {sorted(named)}, import {claim.currency}"
            )
        if claim.period != claim.expected_period:
            self.find(PERIOD, None, f"import {claim.period}, engagement {claim.expected_period}")
        titles = next((row for row in source if row.number == claim.header_row), None)
        if titles is not None:
            self.out.titles = {
                name: text_of(titles.at(column)) for name, column in claim.columns.items()
            }


def check(source: Sequence[SourceRow], claim: Claim) -> Outcome:
    """Compare the import (``claim``) with the source rows. Never raises on a file's content:
    whatever does not match is a ``Finding``."""
    run = _Check(source, claim)
    run.classify()
    run.totals()
    run.a_total_among_the_accounts()
    run.currency_and_period(source)
    return run.out
