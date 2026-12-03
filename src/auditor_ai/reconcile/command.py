"""``auditor-ai reconcile FILE``: import a trial balance the way the import screen does, then
prove the import equals the file.

The terminal gets PASS or FAIL per line, counts and failure categories. It never gets a
name, a code, an amount, a column title, a worksheet name or a cell value, and neither does
an error: the error's type is printed and its detail goes to the report. The full report is
written under ``out/private/`` (git ignores it), for the accountant to open.

The import is the one the screen runs (``web.reading.read_sheets``, then
``load_trial_balance`` with the worksheet, the titles row, the columns and the currency that
were read). A question the screen would ask is a FAIL here, by its kind.
"""

import argparse
import re
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import TextIO

from auditor_ai.ingest import IngestError, IngestOptions, IngestResult, load_trial_balance
from auditor_ai.ingest.amounts import ENGLISH, FRENCH_POINT, FRENCH_SPACE
from auditor_ai.ingest.preview import describe_sheets, raw_sheets
from auditor_ai.ingest.validate import answer_from
from auditor_ai.reconcile.check import LINES, Claim, Imported, Outcome, check
from auditor_ai.reconcile.source import read_cells
from auditor_ai.web.engagements import period_start_for
from auditor_ai.web.reading import read_sheets

EXIT_PASS = 0
EXIT_FAIL = 1
DEFAULT_OUT = Path("out") / "private"
NUMBER_FORMATS = {fmt.name: fmt for fmt in (ENGLISH, FRENCH_SPACE, FRENCH_POINT)}

ASKED_WORKSHEET = "asked_which_worksheet"
ASKED_COLUMNS = "asked_which_columns"
ASKED_FIGURES = "figures_not_proven"
ASKED_SUMMARY_ROWS = "asked_summary_rows"
ASKED_SIGN = "asked_the_sign_of_the_balance_column"
ASKED_CURRENCY = "asked_the_currency"
REFUSALS: tuple[tuple[str, str], ...] = (
    (r"does not balance", "refused_not_in_balance"),
    (r"duplicate account code", "refused_repeated_code"),
    (r"account code is missing", "refused_code_missing"),
    (r"not an amount", "refused_cell_not_an_amount"),
    (r"decimal place", "refused_too_many_decimals"),
    (r"no account rows", "refused_no_account_rows"),
)
"""The loader's refusals by kind. The message itself is never printed: it can quote a
worksheet name or a column title."""
OTHER_REFUSAL = "refused_other"


@dataclass
class _Report:
    """The private report, written line by line, and the terminal summary."""

    lines: list[str] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)

    def say(self, line: str) -> None:
        """A line for both: only ever a label, PASS or FAIL, a count, a category."""
        self.summary.append(line)
        self.lines.append(line)

    def detail(self, line: str = "") -> None:
        """A line for the private report only."""
        self.lines.append(line)


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    sub = commands.add_parser(
        "reconcile", help="import the file, then prove the import equals the file"
    )
    sub.add_argument("file", type=Path, help="CSV, XLSX, XLSM or XLS trial balance export")
    sub.add_argument("--period-end", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD")
    sub.add_argument("--period-start", type=date.fromisoformat, metavar="YYYY-MM-DD")
    sub.add_argument("--entity", default="Reconciliation", help="entity name")
    sub.add_argument("--currency", help="the engagement's currency, when the file names none")
    sub.add_argument("--number-format", choices=sorted(NUMBER_FORMATS), default=ENGLISH.name)
    sub.add_argument("--encoding", choices=["utf-8", "cp1256"], default="utf-8", help="CSV only")
    sub.add_argument(
        "--no-parent-detection", action="store_true", help="read parent accounts as accounts"
    )
    sub.add_argument(
        "--summary-accounts",
        metavar="all|none|CODES",
        help="which of the rows that may be summary accounts are: all, none, or their codes",
    )
    sub.add_argument(
        "--out", type=Path, default=DEFAULT_OUT, help="folder of the full report (private)"
    )


def _categories(found: list[str]) -> str:
    counts: dict[str, int] = {}
    for category in found:
        counts[category] = counts.get(category, 0) + 1
    return ", ".join(f"{category} {count}" for category, count in sorted(counts.items()))


def refusal(message: str) -> str:
    return next((slug for pattern, slug in REFUSALS if re.search(pattern, message)), OTHER_REFUSAL)


@dataclass(frozen=True)
class _Read:
    """What the import screen would state, and what it would ask."""

    sheet: str | None
    options: IngestOptions | None
    asked: tuple[str, ...]
    details: tuple[str, ...]


def _as_the_screen_reads(args: argparse.Namespace) -> _Read:
    """The worksheet, the columns and the currency, read as the import screen reads them."""
    workbook, raw = raw_sheets(args.file, args.encoding)
    described = describe_sheets(workbook, raw)
    readings, currencies, chosen = read_sheets(
        raw,
        described,
        number_format=NUMBER_FORMATS[args.number_format],
        detect_parent_accounts=not args.no_parent_detection,
        summary_accounts=answer_from(args.summary_accounts),
        expected_currency=args.currency.strip().upper() if args.currency else None,
        last_currency=None,
    )
    names = [sheet.name for sheet in described.sheets]
    details = [f"worksheets: {names}", f"worksheet read: {chosen.name!r} {chosen.note}"]
    if workbook and (chosen.name is None or chosen.name not in names):
        return _Read(None, None, (ASKED_WORKSHEET,), tuple(details))
    index = names.index(chosen.name) if workbook and chosen.name is not None else 0
    reading, money = readings[index], currencies[index]
    details += [f"reading: {reading!r}", f"currency: {money!r}"]
    asked = []
    if reading.columns is None or reading.header_row is None:
        asked.append(ASKED_COLUMNS)
    elif reading.summary is not None:  # rows that may be summary accounts, and no answer
        asked.append(ASKED_SUMMARY_ROWS)
    elif not reading.proven:
        one_balance = "balance" in reading.columns and not reading.questions
        asked.append(ASKED_SIGN if one_balance else ASKED_FIGURES)
    if money.ask:
        asked.append(ASKED_CURRENCY)
    sheet = names[index] if workbook else None
    if asked:
        return _Read(sheet, None, tuple(asked), tuple(details))
    options = IngestOptions(
        currency=None if money.from_column else money.value,
        number_format=NUMBER_FORMATS[args.number_format],
        encoding=args.encoding,
        sheet=sheet,
        detect_parent_accounts=not args.no_parent_detection,
        header_row=reading.header_row,
        columns=reading.columns,
        summary_accounts=answer_from(args.summary_accounts),
    )
    return _Read(sheet, options, (), tuple(details))


def _claim(result: IngestResult, options: IngestOptions, expected: tuple[date, date]) -> Claim:
    tb = result.trial_balance
    assert options.header_row is not None  # noqa: S101 (set by _as_the_screen_reads)
    assert options.columns is not None  # noqa: S101
    return Claim(
        header_row=options.header_row,
        columns=dict(options.columns),
        rows=tuple(Imported(r.account_code, r.debit, r.credit, r.currency) for r in tb.rows),
        period=(tb.period_start, tb.period_end),
        expected_period=expected,
        currency=options.currency,
        number_format=options.number_format.name,
        detect_summary_accounts=options.detect_parent_accounts,
        summary_answer=options.summary_accounts,
    )


def _write_outcome(report: _Report, outcome: Outcome, claim: Claim) -> None:
    for label, categories in LINES:
        failed = outcome.count(*categories)
        found = [f.category for f in outcome.findings if f.category in categories]
        report.say(f"{label}: " + (f"FAIL ({_categories(found)})" if failed else "PASS"))
    report.say(
        f"accounts: import {len(claim.rows)}, source {outcome.source_accounts}, "
        f"compared {outcome.compared}; summary accounts read as accounts: "
        f"{outcome.summaries_read}"
    )
    reasons = outcome.reasons()
    listed = ", ".join(f"{reason} {count}" for reason, count in sorted(reasons.items()))
    report.say(
        f"rows left out with a reason: {len(outcome.left_out)}" + (f" ({listed})" if listed else "")
    )
    report.detail()
    report.detail(f"titles of the columns read: {outcome.titles}")
    report.detail(f"titles row {claim.header_row}, columns {dict(claim.columns)}")
    report.detail(f"currency {claim.currency}, period {claim.period}")
    report.detail()
    report.detail("Findings (category, row, detail):")
    for finding in outcome.findings:
        report.detail(f"  {finding.category} | row {finding.row} | {finding.detail}")
    report.detail()
    report.detail("Rows left out (row, reason, cells):")
    for row in outcome.left_out:
        report.detail(f"  {row.row} | {row.reason} | {list(row.cells)}")


def _run(args: argparse.Namespace, report: _Report) -> bool:
    end: date = args.period_end
    start: date = args.period_start or period_start_for(end, [])
    try:
        read = _as_the_screen_reads(args)
    except IngestError as exc:
        found = [refusal(message) for message in exc.errors]
        report.say(f"the file could be read: FAIL ({_categories(found)})")
        report.detail(str(exc))
        return False
    for line in read.details:
        report.detail(line)
    if read.options is None:
        report.say(f"the import asked no question: FAIL ({_categories(list(read.asked))})")
        return False
    report.say("the import asked no question: PASS")
    try:
        result = load_trial_balance(
            args.file, entity=args.entity, period_start=start, period_end=end, options=read.options
        )
    except IngestError as exc:
        found = [refusal(message) for message in exc.errors]
        report.say(f"the import accepted the file: FAIL ({_categories(found)})")
        report.detail(str(exc))
        return False
    report.say("the import accepted the file: PASS")
    report.detail("notes of the import:")
    for note in result.notes:
        report.detail(f"  row {note.row}: {note.message}")
    claim = _claim(result, read.options, (start, end))
    outcome = check(read_cells(args.file, read.sheet, args.encoding), claim)
    _write_outcome(report, outcome, claim)
    return outcome.passed


def reconcile_command(args: argparse.Namespace, out: TextIO) -> int:
    """Run the import and the check; print the summary; write the report. 0 only on PASS."""
    report = _Report()
    try:
        passed = _run(args, report)
    except Exception as exc:  # any error: its type is printed, its text stays private
        passed = False
        report.say(f"error: {type(exc).__name__}, 1")
        report.detail(traceback.format_exc())
    report.lines.insert(0, f"Reconciliation of {args.file}: {'PASS' if passed else 'FAIL'}")
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        path = args.out / f"reconcile-{datetime.now():%Y%m%d-%H%M%S-%f}.txt"  # noqa: DTZ005 (local)
        path.write_text("\n".join(report.lines) + "\n", encoding="utf-8", newline="\n")
        report.summary.append(f"Full report: {path.as_posix()}")
    except OSError as exc:
        passed = False
        report.summary.append(f"the report could not be written: {type(exc).__name__}, 1")
    report.summary.insert(0, f"Reconciliation: {'PASS' if passed else 'FAIL'}")
    print("\n".join(report.summary), file=out)
    return EXIT_PASS if passed else EXIT_FAIL
