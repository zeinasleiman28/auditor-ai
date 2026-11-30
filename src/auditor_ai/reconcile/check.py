"""Compare what the import produced with the source file read a second time.

``check`` is given the raw rows of ``source.read_cells`` and a ``Claim``: where the import
says it read (the row of the titles, the columns) and what it produced (one line per account,
exact decimals). It decides by itself, from the cells, which source rows are accounts, which
are summary accounts, the totals row, headings and blanks, and then compares.

A source row that is not in the import must have a reason this module can prove:

* blank, or a heading (text and no amount);
* a summary account (its code starts other codes) with no balance, or equal to the accounts
  under it;
* a summary account that does not equal the accounts under it, but only when the file's own
  totals row equals the accounts read: the totals then prove that nothing is missing;
* the totals row: a row that is not an account and equals the sum of the accounts.

Anything else left out is a finding. Amounts are ``Decimal`` and compared exactly.

What this cannot prove: that the import chose the right worksheet and the right pair of
columns. It reads the cells where the import says it read. The report shows the titles of
those columns for a person to read.

No import from ``auditor_ai.ingest`` (a static test enforces it), no logging, no printing.
"""

import re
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
SUMMARY_LEFT_OUT = "summary_account_left_out_not_adding_up"
TOTALS_COUNTED = "totals_row_counted_as_an_account"
SUMMARY_COUNTED = "summary_account_counted_twice"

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
)
"""The lines of the summary, each with the categories that fail it."""

BLANK = "blank"
HEADING = "heading"
TOTALS_ROW = "totals row equal to the accounts"
SUMMARY_NO_BALANCE = "summary account with no balance"
SUMMARY_EQUAL = "summary account equal to the accounts under it"
SUMMARY_PROVEN_BY_TOTALS = (
    "summary account not equal to the accounts under it; the accounts read equal the "
    "file's totals row"
)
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


class _Check:
    def __init__(self, source: Sequence[SourceRow], claim: Claim) -> None:
        self.claim = claim
        self.out = Outcome()
        self.rows = [_read(row, claim) for row in source if row.number > claim.header_row]
        self.imported = {(r.code, r.currency): r for r in claim.rows}
        accounts = [r for r in self.rows if r.is_account]
        keys = sorted({r.key for r in accounts})
        self.summaries: set[tuple[str, str]] = set()
        if claim.detect_summary_accounts:
            self.summaries = {
                a
                for a in keys
                if any(b != a and b[1] == a[1] and b[0].startswith(a[0]) for b in keys)
            }
        self.accounts = accounts
        # The accounts of the source: the lowest-level codes, and a summary account the
        # import read as one (an account that is posted to; it is checked for double counting).
        self.counted = [
            r for r in accounts if r.key not in self.summaries or r.key in self.imported
        ]

    def find(self, category: str, row: int | None, detail: str) -> None:
        self.out.findings.append(Finding(category, row, detail))

    def leave(self, row: _Row, reason: str) -> None:
        self.out.left_out.append(LeftOut(row.source.number, reason, row.source.cells))

    def under(self, summary: _Row) -> Decimal:
        """The net of the lowest-level accounts under a summary account."""
        return sum(
            (
                r.net
                for r in self.accounts
                if r.key not in self.summaries
                and r.currency == summary.currency
                and r.code != summary.code
                and r.code.startswith(summary.code)
            ),
            ZERO,
        )

    def sums(self) -> dict[str, tuple[Decimal, Decimal]]:
        totals: dict[str, tuple[Decimal, Decimal]] = {}
        for r in self.counted:
            debit, credit = totals.get(r.currency, (ZERO, ZERO))
            totals[r.currency] = (debit + (r.debit or ZERO), credit + (r.credit or ZERO))
        return totals

    def is_totals(self, row: _Row) -> bool:
        totals = self.sums()
        if len(totals) != 1 or row.debit is None or row.credit is None:
            return False
        debit, credit = next(iter(totals.values()))
        if BALANCE in self.claim.columns:
            return row.net == debit - credit
        return (row.debit, row.credit) == (debit, credit)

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
        if row.key in self.summaries:
            self.out.summaries_read += 1
            if row.net and row.net == self.under(row):
                self.find(SUMMARY_COUNTED, row.source.number, f"account {row.code}")

    def summary_left_out(self, row: _Row) -> bool:
        """Whether a summary account that was not imported has a reason by itself."""
        if not (row.debit or row.credit):
            self.leave(row, SUMMARY_NO_BALANCE)
        elif row.net == self.under(row):
            self.leave(row, SUMMARY_EQUAL)
        else:
            return False
        return True

    def classify(self) -> None:
        unequal: list[_Row] = []
        proven_by_totals = False
        for row in self.rows:
            if row.is_account and row.key in self.imported:
                self.compare(row)
            elif row.is_account and row.key in self.summaries:
                if not self.summary_left_out(row):
                    unequal.append(row)
            elif row.is_account:
                self.find(LEFT_OUT, row.source.number, f"account {row.code}")
            elif not row.filled:
                blank = all(is_blank(cell) for cell in row.source.cells)
                self.leave(row, BLANK if blank else HEADING)
            elif self.is_totals(row):
                proven_by_totals = True
                self.leave(row, TOTALS_ROW)
            else:
                self.find(AMOUNTS_LEFT_OUT, row.source.number, "amounts and no account")
        for row in unequal:
            if proven_by_totals:
                self.leave(row, SUMMARY_PROVEN_BY_TOTALS)
            else:
                self.find(SUMMARY_LEFT_OUT, row.source.number, f"account {row.code}")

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
