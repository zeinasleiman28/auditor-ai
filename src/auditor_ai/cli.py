"""Command line: run a trial balance file through the pipeline and print a reviewer report.

Two commands:

* ``auditor-ai ingest FILE ...`` reads the file and prints what was read: row
  and currency totals, every note, or every error. Nothing else runs.
* ``auditor-ai run FILE --client ID ...`` goes on to mappings and release:
  the client's saved mappings first (``prior_year``), then a hand-written
  mappings file if given (human decisions), then the LLM agent if asked for,
  then triage and the gates. It prints every mapping with its status and
  flags, every gate, and the headline figures; it exports an Excel workbook
  when the gates pass and ``--export`` is given; and it saves the final
  mappings for next period when ``--save`` is given and the gates pass.

The report goes to standard output for the accountant; it is the review
surface until the review UI (roadmap step 9) exists. Nothing is logged.
Exit codes: 0 ready for sign-off, 1 blocked by the gates, 2 the file could
not be read, 3 a usage or configuration problem.
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TextIO

import yaml
from pydantic import TypeAdapter, ValidationError

from auditor_ai.config import get_settings
from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
)
from auditor_ai.domain.mapping import QuotedLineId
from auditor_ai.domain.text import QuotedAccountCode
from auditor_ai.export import export_excel
from auditor_ai.ingest import (
    ENGLISH,
    FRENCH_POINT,
    FRENCH_SPACE,
    IngestError,
    IngestOptions,
    IngestResult,
    load_trial_balance,
)
from auditor_ai.mapping import (
    AgentProposer,
    Approval,
    ChartRules,
    LLMError,
    MappingStore,
    PriorYearProposer,
    SavedMappingsError,
    save_final_mappings,
    unproposed_codes,
)
from auditor_ai.statements import ReleaseResult, triage_all, try_release
from auditor_ai.taxonomy import Taxonomy, TaxonomyError, UniqueKeySafeLoader, load_framework

EXIT_READY = 0
EXIT_BLOCKED = 1
EXIT_INGEST = 2
EXIT_USAGE = 3

NUMBER_FORMATS = {fmt.name: fmt for fmt in (ENGLISH, FRENCH_SPACE, FRENCH_POINT)}
_HAND_MAPPINGS: TypeAdapter[dict[str, str]] = TypeAdapter(dict[QuotedAccountCode, QuotedLineId])


class UsageError(ValueError):
    """A problem with the arguments or the configuration, reported with exit code 3."""


# --- Arguments ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    app = get_settings().app_name
    parser = argparse.ArgumentParser(
        prog="auditor-ai", description=f"{app}: trial balance to draft statements."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def file_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("file", type=Path, help="CSV, XLSX or XLSM trial balance export")
        sub.add_argument("--entity", required=True, help="entity name as it should appear")
        sub.add_argument(
            "--period-start", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD"
        )
        sub.add_argument(
            "--period-end", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD"
        )
        sub.add_argument("--currency", help="currency of every row (unless the file has a column)")
        sub.add_argument("--number-format", choices=sorted(NUMBER_FORMATS), default=ENGLISH.name)
        sub.add_argument(
            "--encoding", choices=["utf-8", "cp1256"], default="utf-8", help="CSV only"
        )
        sub.add_argument("--sheet", help="Excel only: the sheet to read")
        sub.add_argument(
            "--no-parent-detection", action="store_true", help="read parent accounts as accounts"
        )

    ingest = commands.add_parser("ingest", help="read the file and report what was read")
    file_options(ingest)

    run = commands.add_parser("run", help="ingest, map, triage, gate, and report")
    file_options(run)
    run.add_argument(
        "--client", required=True, help="client id: lowercase letters, digits, _ and -"
    )
    run.add_argument(
        "--mappings", type=Path, help="YAML of quoted code: line id pairs, approved by you"
    )
    run.add_argument("--approved-by", help="your name, recorded with --mappings and --save")
    run.add_argument(
        "--agent", action="store_true", help="ask the LLM agent about unmapped accounts"
    )
    run.add_argument(
        "--export", type=Path, metavar="OUT.xlsx", help="write the statements when ready"
    )
    run.add_argument("--save", action="store_true", help="save the final mappings for next period")
    return parser


def _options(args: argparse.Namespace) -> IngestOptions:
    return IngestOptions(
        currency=args.currency,
        number_format=NUMBER_FORMATS[args.number_format],
        encoding=args.encoding,
        sheet=args.sheet,
        detect_parent_accounts=not args.no_parent_detection,
    )


# --- Reporting ---------------------------------------------------------------------------


def _report_ingest(result: IngestResult, out: TextIO) -> None:
    tb = result.trial_balance
    print(
        f"Read {len(tb.rows)} account rows for {tb.entity}, {tb.period_start} to {tb.period_end}.",
        file=out,
    )
    for totals in tb.totals_by_currency().values():
        print(f"  {totals.currency}: debits {totals.debit}, credits {totals.credit}", file=out)
    if result.notes:
        print(f"{len(result.notes)} note(s) for the reviewer:", file=out)
        for note in result.notes:
            where = f"row {note.row}" if note.row is not None else "file"
            print(f"  [{where}] {note.message}", file=out)
    else:
        print("No notes: nothing was converted, skipped or removed.", file=out)


def _report_mappings(decisions: Sequence[MappingDecision], tb: TrialBalance, out: TextIO) -> None:
    print(
        f"Mappings ({len(decisions)} of {len({r.account_code for r in tb.rows})} accounts):",
        file=out,
    )
    for d in sorted(decisions, key=lambda d: d.account.code):
        flags = f"  flags: {'; '.join(d.flags)}" if d.flags else ""
        print(
            f"  {d.account.code:<10} {d.status.value:<13} {d.source.value:<10} "
            f"{d.confidence:.2f}  {d.target_line_id}  ({d.account.name}){flags}",
            file=out,
        )
    missing = unproposed_codes(tb, decisions)
    if missing:
        print(f"  unmapped: {', '.join(missing)}", file=out)


def _report_release(released: ReleaseResult, out: TextIO) -> None:
    print("Gates:", file=out)
    for result in released.report.results:
        print(f"  {'PASS' if result.passed else 'FAIL'}  {result.gate}", file=out)
        for detail in result.details:
            print(f"        {detail}", file=out)
    fs = released.statements
    if fs is None:
        print("Blocked: the statements are not released.", file=out)
        return
    print(f"Ready for sign-off ({fs.currency}):", file=out)
    lines = fs.lines_by_id()
    for line_id in ("sofp.assets", "sofp.liabilities", "sofp.equity"):
        if line_id in lines:
            print(f"  {line_id:<24} {lines[line_id].amount}", file=out)
    print(f"  {'profit':<24} {fs.profit}", file=out)
    print(f"  {'equity incl. profit':<24} {fs.equity_including_profit}", file=out)


# --- The run command -----------------------------------------------------------------------


@dataclass(frozen=True)
class RunContext:
    taxonomy: Taxonomy
    rules: ChartRules
    store: MappingStore


def _load_hand_mappings(path: Path, tb: TrialBalance, approved_by: str) -> list[MappingDecision]:
    try:
        text = path.read_text(encoding="utf-8")
        # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
        # rejects duplicate keys, so only plain data types are constructed.
        data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
        pairs = _HAND_MAPPINGS.validate_python(data)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise UsageError(f"cannot read mappings file {path}: {exc}") from exc
    names = {r.account_code: r.account_name for r in tb.rows}
    unknown = sorted(set(pairs) - set(names))
    if unknown:
        raise UsageError(
            f"mappings file names {len(unknown)} code(s) not in the trial balance: "
            f"{', '.join(unknown)}"
        )
    return [
        MappingDecision(
            account=AccountRef(code=code, name=names[code]),
            target_line_id=line_id,
            confidence=1.0,
            rationale=f"mapped by {approved_by} in {path.name}",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        )
        for code, line_id in pairs.items()
    ]


def _agent_decisions(
    tb: TrialBalance, codes: Sequence[str], ctx: RunContext, out: TextIO
) -> list[MappingDecision]:
    from auditor_ai.mapping.anthropic_client import AnthropicClient  # noqa: PLC0415 (loads the SDK)

    try:
        client = AnthropicClient.from_settings()
    except LLMError as exc:
        raise UsageError(f"the agent cannot run: {exc}") from exc
    result = AgentProposer.create(client, ctx.taxonomy, ctx.rules).propose_accounts(tb, codes)
    print(
        f"Agent: {len(result.decisions)} proposal(s) in {result.requests} request(s), "
        f"{result.usage.input_tokens} input and {result.usage.output_tokens} output tokens.",
        file=out,
    )
    for failure in result.failures:
        print(
            f"  failed batch: {failure.kind.value} ({failure.accounts} account(s) left unmapped)",
            file=out,
        )
    return list(result.decisions)


def _run(args: argparse.Namespace, result: IngestResult, ctx: RunContext, out: TextIO) -> int:
    tb = result.trial_balance
    if args.save and args.approved_by is None:
        raise UsageError("--save needs --approved-by")
    if args.mappings is not None and args.approved_by is None:
        raise UsageError("--mappings needs --approved-by: these mappings are your decisions")
    decisions: list[MappingDecision] = []
    saved = ctx.store.load_latest(args.client)
    if saved is None:
        print(f"No saved mappings for client {args.client!r}.", file=out)
    else:
        proposals, report = PriorYearProposer(saved, ctx.taxonomy).propose_with_report(tb)
        decisions += proposals
        print(
            f"Saved mappings from {saved.period_end} (version {saved.version}): "
            f"{report.reused} reused, {report.changed} changed, {report.new} new, "
            f"{report.dropped} dropped.",
            file=out,
        )
    if args.mappings is not None:
        hand = _load_hand_mappings(args.mappings, tb, args.approved_by)
        covered = {d.account.code for d in hand}
        decisions = [d for d in decisions if d.account.code not in covered] + hand
    remaining = unproposed_codes(tb, decisions)
    if args.agent and remaining:
        decisions += _agent_decisions(tb, remaining, ctx, out)
    decisions = triage_all(tb, decisions, ctx.rules)
    _report_mappings(decisions, tb, out)
    released = try_release(tb, decisions, ctx.taxonomy)
    _report_release(released, out)
    if released.statements is None:
        return EXIT_BLOCKED
    if args.export is not None:
        notes = [(n.row, n.message) for n in result.notes]
        export_excel(released.statements, ctx.taxonomy, decisions, args.export, notes)
        print(f"Exported {args.export}", file=out)
    if args.save:
        approval = Approval.model_validate(
            {"by": args.approved_by, "at": datetime.now(UTC).isoformat()}
        )
        path = ctx.store.save(
            save_final_mappings(decisions, tb, args.client, ctx.taxonomy, approval)
        )
        print(f"Saved final mappings to {path}", file=out)
    return EXIT_READY


def _context() -> RunContext:
    taxonomy = load_framework("ifrs_full")
    return RunContext(taxonomy, ChartRules.load(taxonomy), MappingStore.from_settings())


def main(
    argv: Sequence[str] | None = None, out: TextIO = sys.stdout, err: TextIO = sys.stderr
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = load_trial_balance(
            args.file,
            entity=args.entity,
            period_start=args.period_start,
            period_end=args.period_end,
            options=_options(args),
        )
    except IngestError as exc:  # every file problem, including a missing file, arrives here
        print(str(exc), file=err)
        return EXIT_INGEST
    _report_ingest(result, out)
    if args.command == "ingest":
        return EXIT_READY
    try:
        return _run(args, result, _context(), out)
    except (UsageError, SavedMappingsError, TaxonomyError) as exc:
        print(f"error: {exc}", file=err)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
