"""Command line: run a trial balance file through the pipeline and print a reviewer report.

Four commands:

* ``auditor-ai ingest FILE ...`` reads the file and prints what was read: row
  and currency totals, every note, or every error. Nothing else runs.
* ``auditor-ai run FILE --client ID ...`` goes on to mappings and release:
  the client's saved mappings first (``prior_year``), then a hand-written
  mappings file if given (human decisions), then the LLM agent if asked for
  (``--agent``; the model comes from ``AUDITOR_AI_LLM_BACKEND``, a local model
  in production), then triage and the gates against the client's last signed period. It
  prints every mapping with its status and flags, every gate, and the
  headline figures, and exports a DRAFT workbook when the gates pass and
  ``--export`` is given. It never signs off.
* ``auditor-ai serve FILE --client ID --reviewer NAME ...`` is the same pipeline
  followed by the review queue in the browser: it binds loopback only, prints a
  URL carrying a per-run token once, and serves one session until stopped. The
  sign-off happens in the browser through the same ``finalize_sign_off``.
  Without ``FILE`` (increment 6) it serves the start screen instead: the accountant
  uploads the trial balance and enters the per-file options there, and the same
  pipeline runs off the request thread (``CliPipeline``). The per-file options are
  then refused on the command line; ``--agent``, ``--mappings``, ``--export`` and
  ``--metrics-out`` still apply to whatever is uploaded.
* ``auditor-ai review FILE --client ID --reviewer NAME ...`` is the same
  pipeline followed by the review screen: every mapping that needs a human is
  decided one by one, large year-over-year moves are acknowledged, and the
  session ends with an explicit sign-off that saves the final mappings, the
  statements and the sign-off record for next period, and exports the signed
  workbook when ``--export`` is given.

When the agent ran, every command ends with one summary line on stderr (accounts,
proposals, abstentions, unproposed, p50/p95 latency, tokens, tool failures, cost, trace id)
and writes the run's metrics as JSON to ``--metrics-out`` when asked; the same numbers go to
the ``auditor_ai`` JSON log at INFO. Nothing about an account is ever logged or written to the
metrics file (``docs/observability.md``); stderr otherwise carries only error messages, and an
ingest error names the offending row as it always has. Exit codes: 0 ready or signed, 1
blocked by the gates or not signed, 2 the file could not be read, 3 a usage or configuration
problem.
"""

import argparse
import io
import json
import secrets
import socket
import sys
import tempfile
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, TextIO

import yaml
from pydantic import TypeAdapter, ValidationError

from auditor_ai.config import Settings, get_settings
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
    IngestNote,
    IngestOptions,
    IngestResult,
    load_trial_balance,
)
from auditor_ai.ingest.validate import answer_from
from auditor_ai.mapping import (
    AgentProposer,
    ChartRules,
    ClientMappings,
    LLMClient,
    LLMError,
    LocalClient,
    MappingStore,
    PriorYearProposer,
    PromptError,
    SavedMappingsError,
    unproposed_codes,
    zero_balance_codes,
)
from auditor_ai.mapping.factory import make_llm_client
from auditor_ai.netguard import host_kind
from auditor_ai.observability import RunMetrics, get_logger
from auditor_ai.reconcile import add_reconcile_parser, reconcile_command
from auditor_ai.review import (
    ReleaseStore,
    ReleaseStoreError,
    ReviewSession,
    TerminalReview,
    finalize_sign_off,
)
from auditor_ai.review.progress import ProgressStore, SavedReview
from auditor_ai.statements import PriorYear, ReleaseResult, triage_all, try_release
from auditor_ai.taxonomy import Taxonomy, TaxonomyError, UniqueKeySafeLoader, load_framework
from auditor_ai.web import server
from auditor_ai.web.app import AppState, create_app
from auditor_ai.web.engagements import EngagementStore
from auditor_ai.web.events import EventLog
from auditor_ai.web.state import (
    WITHOUT_LAST_PERIOD,
    LastPeriodUnreadableError,
    Progress,
    UploadForm,
    Workspace,
    missing_suggestions,
)

EXIT_READY = 0
EXIT_BLOCKED = 1
EXIT_INGEST = 2
EXIT_USAGE = 3

NUMBER_FORMATS = {fmt.name: fmt for fmt in (ENGLISH, FRENCH_SPACE, FRENCH_POINT)}
_HAND_MAPPINGS: TypeAdapter[dict[str, str]] = TypeAdapter(dict[QuotedAccountCode, QuotedLineId])


class UsageError(ValueError):
    """A problem with the arguments or the configuration, reported with exit code 3."""


class PortInUseError(UsageError):
    """The review server's port is taken: most often the program is already open."""


def _can_write(folder: Path) -> bool:
    """Whether a file can be created in ``folder`` (made if missing); nothing is left in it."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError:
        return False
    return True


# --- Arguments ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    app = get_settings().app_name
    parser = argparse.ArgumentParser(
        prog="auditor-ai", description=f"{app}: trial balance to draft statements."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def file_options(sub: argparse.ArgumentParser, *, required: bool = True) -> None:
        if required:
            sub.add_argument("file", type=Path, help="CSV, XLSX or XLSM trial balance export")
        else:
            sub.add_argument(
                "file",
                type=Path,
                nargs="?",
                help="CSV, XLSX or XLSM trial balance export; without it, the browser "
                "opens on the start screen and the file is uploaded there",
            )
        sub.add_argument("--entity", required=required, help="entity name as it should appear")
        sub.add_argument(
            "--period-start", required=required, type=date.fromisoformat, metavar="YYYY-MM-DD"
        )
        sub.add_argument(
            "--period-end", required=required, type=date.fromisoformat, metavar="YYYY-MM-DD"
        )
        sub.add_argument("--currency", help="currency of every row (unless the file has a column)")
        sub.add_argument("--number-format", choices=sorted(NUMBER_FORMATS), default=ENGLISH.name)
        sub.add_argument(
            "--encoding", choices=["utf-8", "cp1256"], default="utf-8", help="CSV only"
        )
        sub.add_argument("--sheet", help="Excel only: the sheet to read")
        sub.add_argument(
            "--balance-sign",
            choices=["debit_positive", "credit_positive"],
            help="for a file with one balance column: which side a positive amount is on",
        )
        sub.add_argument(
            "--no-parent-detection", action="store_true", help="read parent accounts as accounts"
        )
        sub.add_argument(
            "--summary-accounts",
            metavar="all|none|CODES",
            help="which of the rows that may be summary accounts are: all of them, none, or "
            "their codes separated by commas. A file with such rows is refused without it",
        )

    ingest = commands.add_parser("ingest", help="read the file and report what was read")
    file_options(ingest)

    def pipeline_options(sub: argparse.ArgumentParser, *, required: bool = True) -> None:
        sub.add_argument(
            "--client", required=required, help="client id: lowercase letters, digits, _ and -"
        )
        sub.add_argument(
            "--mappings", type=Path, help="YAML of quoted code: line id pairs, approved by you"
        )
        sub.add_argument(
            "--agent", action="store_true", help="ask the LLM agent about unmapped accounts"
        )
        sub.add_argument(
            "--export", type=Path, metavar="OUT.xlsx", help="write the statements when ready"
        )
        sub.add_argument(
            "--metrics-out", type=Path, metavar="PATH", help="write the agent run's metrics as JSON"
        )

    run = commands.add_parser("run", help="ingest, map, triage, gate, and report (no sign-off)")
    file_options(run)
    pipeline_options(run)
    run.add_argument("--approved-by", help="your name, recorded with --mappings")

    review = commands.add_parser("review", help="the pipeline, then review and sign off")
    file_options(review)
    pipeline_options(review)
    review.add_argument("--reviewer", required=True, help="your name, recorded on every decision")

    serve = commands.add_parser("serve", help="the pipeline, then the review queue in your browser")
    file_options(serve, required=False)
    pipeline_options(serve, required=False)
    serve.add_argument("--reviewer", help="your name, recorded on every decision")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--host", default="127.0.0.1", help="loopback only (127.0.0.1 or localhost)")
    serve.add_argument("--no-browser", action="store_true", help="print the URL, do not open it")
    add_reconcile_parser(commands)
    return parser


PER_FILE_OPTIONS: tuple[tuple[str, str, object], ...] = (
    ("--entity", "entity", None),
    ("--period-start", "period_start", None),
    ("--period-end", "period_end", None),
    ("--currency", "currency", None),
    ("--number-format", "number_format", ENGLISH.name),
    ("--encoding", "encoding", "utf-8"),
    ("--sheet", "sheet", None),
    ("--balance-sign", "balance_sign", None),
    ("--no-parent-detection", "no_parent_detection", False),
    ("--summary-accounts", "summary_accounts", None),
    ("--client", "client", None),
    ("--reviewer", "reviewer", None),
)
"""``serve``'s options that describe one file (flag, attribute, default): required with a
file argument, refused without one, when the start screen supplies them."""
REQUIRED_WITH_FILE = ("--entity", "--period-start", "--period-end", "--client", "--reviewer")


def _check_serve_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """``serve FILE`` needs the per-file options; ``serve`` alone must not be given any."""
    if args.file is None:
        given = [flag for flag, attr, default in PER_FILE_OPTIONS if getattr(args, attr) != default]
        if given:
            parser.error(
                f"{', '.join(given)}: these options describe a file; without a file argument "
                "the accountant enters them on the start screen"
            )
        return
    missing = [
        flag
        for flag, attr, _ in PER_FILE_OPTIONS
        if flag in REQUIRED_WITH_FILE and getattr(args, attr) is None
    ]
    if missing:
        parser.error(f"the following arguments are required with a file: {', '.join(missing)}")


def _options(args: argparse.Namespace) -> IngestOptions:
    return IngestOptions(
        currency=args.currency,
        number_format=NUMBER_FORMATS[args.number_format],
        encoding=args.encoding,
        sheet=args.sheet,
        detect_parent_accounts=not args.no_parent_detection,
        balance_sign=args.balance_sign,
        summary_accounts=answer_from(args.summary_accounts),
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
    releases: ReleaseStore

    def signed_mappings(self, client: str) -> ClientMappings | None:
        for period in reversed(self.store.periods(client)):
            mappings = self.store.load(client, period)
            _, signoff_path = self.releases.paths(client, period)
            if not signoff_path.is_file():
                # Older versions could leave a valid mappings file after a failed sign-off.
                continue
            release = self.releases.load(client, period)
            if release.signoff.mapping_version != mappings.version:
                raise SavedMappingsError("saved mappings do not match the signed version")
            return mappings
        return None


def _load_hand_mappings(path: Path, tb: TrialBalance, approved_by: str) -> list[MappingDecision]:
    try:
        text = path.read_text(encoding="utf-8")
        # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
        # rejects duplicate keys, so only plain data types are constructed.
        data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
        pairs = _HAND_MAPPINGS.validate_python(data)
    except ValidationError as exc:  # its str would echo the entries; keep the locations only
        where = "; ".join(
            ".".join(str(part) for part in e["loc"]) + ": " + e["msg"]
            for e in exc.errors(include_input=False, include_url=False)
        )
        raise UsageError(f"cannot read mappings file {path}: {where}") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise UsageError(f"cannot read mappings file {path}: {exc}") from exc
    names = {r.account_code: r.account_name for r in tb.rows}
    unknown = [i + 1 for i, code in enumerate(pairs) if code not in names]
    if unknown:
        raise UsageError(
            f"mappings file names {len(unknown)} code(s) not in the trial balance "
            f"(entries {', '.join(map(str, unknown))})"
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


def _hosted_key_missing(settings: Settings) -> bool:
    """The hosted AI was asked for and no access key is set (the key's value is never read
    further than whether it is empty)."""
    if settings.llm_backend != "anthropic":
        return False
    key = settings.llm_api_key
    return key is None or not key.get_secret_value().strip()


def _llm_client() -> LLMClient:
    try:
        return make_llm_client()
    except LLMError as exc:
        raise UsageError(f"the agent cannot run: {exc}") from exc


def _agent_decisions(
    tb: TrialBalance,
    codes: Sequence[str],
    ctx: RunContext,
    out: TextIO,
    on_batch: Callable[[int, int], None] | None = None,
) -> tuple[list[MappingDecision], dict[str, str], RunMetrics]:
    """The agent's proposals, its reason for each account it abstained on, and the run's metrics."""
    client = _llm_client()
    started = datetime.now(UTC)
    result = AgentProposer.create(client, ctx.taxonomy, ctx.rules).propose_accounts(
        tb, codes, on_batch
    )
    metrics = RunMetrics(result.trace_id, started, result.metrics)
    estimated = result.usage.estimated_requests
    charged = f" ({estimated} request(s) charged at the worst case)" if estimated else ""
    print(
        f"Agent: {len(result.decisions)} proposal(s), {len(result.abstained)} abstention(s), "
        f"in {result.requests} request(s), "
        f"{result.usage.input_tokens} input and {result.usage.output_tokens} output tokens"
        f"{charged}.",
        file=out,
    )
    for failure in result.failures:
        detail = f": {failure.detail}" if failure.detail else ""
        print(
            f"  failed batch: {failure.kind.value} ({failure.accounts} account(s) left unmapped)"
            f"{detail}",
            file=out,
        )
    return list(result.decisions), {a.code: a.reason for a in result.abstained}, metrics


@dataclass(frozen=True)
class Proposed:
    """What ``_propose`` gives back: the triaged decisions, the agent's abstention reasons,
    and the agent run's metrics (None when the agent did not run)."""

    decisions: list[MappingDecision]
    abstained: dict[str, str]
    metrics: RunMetrics | None
    saved_found: bool = False
    """Whether the client had saved mappings; with ``metrics``, why a queue may be empty."""
    last_lines: dict[str, str] | None = None
    """The line each account had in the client's last saved period, by code; None without one."""
    unanswered: tuple[str, ...] = ()
    """Accounts the agent was asked about and gave no answer for (their request failed)."""
    set_aside: tuple[str, ...] = ()
    """Accounts with a zero balance in every currency (and none last period): no model call,
    no decision, no row to check. They change no figure."""


def _unanswered(
    asked: Sequence[str], proposed: Sequence[MappingDecision], abstained: dict[str, str]
) -> tuple[str, ...]:
    """The accounts of ``asked`` with neither a proposal nor an abstention: their request
    failed (the model stopped answering, was too slow, or sent something unusable)."""
    answered = {decision.account.code for decision in proposed} | set(abstained)
    return tuple(code for code in asked if code not in answered)


def _last_lines(saved: ClientMappings | None) -> dict[str, str] | None:
    if saved is None:
        return None
    return {entry.account_code: entry.target_line_id for entry in saved.entries}


def _propose(  # noqa: PLR0913 (the four inputs, stdout, the progress callback, the switch)
    args: argparse.Namespace,
    tb: TrialBalance,
    approver: str | None,
    ctx: RunContext,
    out: TextIO,
    *,
    progress: Progress | None = None,
    use_saved: bool = True,
) -> Proposed:
    """Saved mappings, then the hand-written file, then the agent; triaged.

    Also returns the agent's reason for each account it abstained on, so the review
    screen can show it. An abstained account has no decision and stays unmapped.
    ``progress(done, total)``, when given, is told how many of the file's accounts are
    resolved before the agent starts, after each of its batches, and at the end.
    ``use_saved=False`` leaves the client's saved mappings unread (they could not be read
    and the accountant chose to go on without them), and says so.
    """
    decisions: list[MappingDecision] = []
    saved = ctx.signed_mappings(args.client) if use_saved else None
    if not use_saved:
        print(
            f"Saved mappings for client {args.client!r} could not be read and were not used.",
            file=out,
        )
    elif saved is None:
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
        if approver is None:
            raise UsageError("--mappings needs --approved-by: these mappings are your decisions")
        hand = _load_hand_mappings(args.mappings, tb, approver)
        covered = {d.account.code for d in hand}
        decisions = [d for d in decisions if d.account.code not in covered] + hand
    # Accounts that change no figure are set aside before the model is asked; an accountant's
    # own hand-written mapping is kept.
    hand_codes = {d.account.code for d in hand} if args.mappings is not None else set()
    set_aside = tuple(c for c in zero_balance_codes(tb, saved) if c not in hand_codes)
    decisions = [d for d in decisions if d.account.code not in set_aside]
    remaining = [c for c in unproposed_codes(tb, decisions) if c not in set_aside]
    abstained: dict[str, str] = {}
    metrics: RunMetrics | None = None
    unanswered: tuple[str, ...] = ()
    total = len({r.account_code for r in tb.rows})
    resolved = total - len(remaining)
    if progress is not None:
        progress(resolved, total)
    if args.agent and remaining:
        on_batch = None if progress is None else (lambda done, _n: progress(resolved + done, total))
        proposed, abstained, metrics = _agent_decisions(tb, remaining, ctx, out, on_batch)
        decisions += proposed
        unanswered = _unanswered(remaining, proposed, abstained)
    if progress is not None:
        progress(total, total)
    return Proposed(
        triage_all(tb, decisions, ctx.rules),
        abstained,
        metrics,
        saved is not None,
        _last_lines(saved),
        unanswered,
        set_aside,
    )


def _report_metrics(args: argparse.Namespace, metrics: RunMetrics | None, err: TextIO) -> None:
    """The one summary line, the ``run_summary`` log record and the metrics file.

    Only when the agent ran: without it there is nothing to measure (ASSUMPTION-6). The
    line and the file hold counts, seconds, tokens, cost and ids, never an account.
    """
    if metrics is None:
        if args.metrics_out is not None:
            print(
                f"metrics: the agent did not run; nothing written to {args.metrics_out}", file=err
            )
        return
    print(metrics.summary_line(), file=err)
    get_logger().info("run_summary", extra={"trace_id": metrics.trace_id, **metrics.summary()})
    if args.metrics_out is not None:
        try:
            args.metrics_out.write_text(json.dumps(metrics.to_dict(), indent=2), encoding="utf-8")
        except OSError as exc:  # the run itself succeeded; say so and keep its exit code
            print(f"metrics: could not write {args.metrics_out}: {exc.strerror}", file=err)


def _prior_year(
    args: argparse.Namespace, tb: TrialBalance, ctx: RunContext, out: TextIO
) -> PriorYear | None:
    release = ctx.releases.latest_before(args.client, tb.period_end)
    if release is None:
        print(
            "No signed prior period for this client: the year-over-year gate is skipped.", file=out
        )
        return None
    print(
        f"Prior period: {release.statements.period_end}, signed by {release.signoff.signed_by} "
        f"on {release.signoff.signed_at.date().isoformat()}.",
        file=out,
    )
    return PriorYear(release.statements)


def _run(
    args: argparse.Namespace, result: IngestResult, ctx: RunContext, out: TextIO, err: TextIO
) -> int:
    tb = result.trial_balance
    proposed = _propose(args, tb, args.approved_by, ctx, out)
    try:
        return _run_rest(args, result, ctx, out, proposed.decisions)
    finally:
        _report_metrics(args, proposed.metrics, err)


def _run_rest(
    args: argparse.Namespace,
    result: IngestResult,
    ctx: RunContext,
    out: TextIO,
    decisions: list[MappingDecision],
) -> int:
    tb = result.trial_balance
    _report_mappings(decisions, tb, out)
    released = try_release(tb, decisions, ctx.taxonomy, _prior_year(args, tb, ctx, out))
    _report_release(released, out)
    if released.statements is None:
        return EXIT_BLOCKED
    if args.export is not None:
        notes = [(n.row, n.message) for n in result.notes]
        export_excel(released.statements, ctx.taxonomy, decisions, args.export, notes=notes)
        print(f"Exported DRAFT {args.export}", file=out)
    print("Not signed off: run `auditor-ai review` to review, sign and save.", file=out)
    return EXIT_READY


def _review(  # noqa: PLR0913 (the four original inputs plus stderr and the reader)
    args: argparse.Namespace,
    result: IngestResult,
    ctx: RunContext,
    out: TextIO,
    *,
    err: TextIO,
    read: Callable[[str], str],
) -> int:
    tb = result.trial_balance
    proposed = _propose(args, tb, args.reviewer, ctx, out)
    session = ReviewSession(
        tb=tb,
        decisions=proposed.decisions,
        taxonomy=ctx.taxonomy,
        reviewer=args.reviewer,
        client_id=args.client,
        prior=_prior_year(args, tb, ctx, out),
        abstained=proposed.abstained,
        rules=ctx.rules,
    )
    try:
        return _review_rest(args, result, ctx, out, err=err, read=read, session=session)
    finally:
        _report_metrics(args, proposed.metrics, err)


def _review_rest(  # noqa: PLR0913 (the review inputs plus stderr and the session)
    args: argparse.Namespace,
    result: IngestResult,
    ctx: RunContext,
    out: TextIO,
    *,
    err: TextIO,
    read: Callable[[str], str],
    session: ReviewSession,
) -> int:
    screen = TerminalReview(session, read, out)
    if not screen.review_mappings():
        print("Review stopped; nothing was saved.", file=out)
        return EXIT_BLOCKED
    released = screen.acknowledge_moves(session.release())
    screen.report_gates(released)
    if released.statements is None:
        print("Blocked: the statements cannot be signed off.", file=out)
        return EXIT_BLOCKED
    if not screen.confirm_sign_off():
        print("Not signed off; nothing was saved.", file=out)
        return EXIT_BLOCKED
    signed = finalize_sign_off(
        session,
        released,
        taxonomy=ctx.taxonomy,
        store=ctx.store,
        releases=ctx.releases,
        now=datetime.now(UTC),
        export_path=args.export,
        notes=[(n.row, n.message) for n in result.notes],
    )
    print(f"Signed off by {args.reviewer}; mapping version {signed.mappings_version}.", file=out)
    for path in (signed.mappings_path, signed.statements_path, signed.signoff_path):
        print(f"Saved {path}", file=out)
    if signed.export_error is not None:
        print(
            f"warning: the signed workbook was not written ({signed.export_error}); the "
            "mappings, the statements and the sign-off are saved",
            file=err,
        )
    elif signed.export_path is not None:
        print(f"Exported {signed.export_path}", file=out)
    return EXIT_READY


def _serve(  # noqa: PLR0913 (the four original inputs plus stderr and the runner)
    args: argparse.Namespace,
    result: IngestResult,
    ctx: RunContext,
    out: TextIO,
    *,
    err: TextIO,
    runner: Callable[..., Any] | None,
) -> int:
    """The pipeline up to the session, then the browser review queue on loopback."""
    if host_kind(f"http://{args.host}:{args.port}/") != "loopback":
        raise UsageError(
            f"--host {args.host!r} is not loopback; the review server binds 127.0.0.1 or "
            "localhost only"
        )
    tb = result.trial_balance
    summary = io.StringIO()
    session, proposed = _session_for(args, tb, ctx, summary)
    out.write(summary.getvalue())
    try:
        return _serve_rest(
            args,
            result,
            ctx,
            out,
            runner=runner,
            session=session,
            summary=summary.getvalue(),
            proposed=proposed,
        )
    finally:
        _report_metrics(args, proposed.metrics, err)


def _session_for(  # noqa: PLR0913 (the pipeline's inputs plus the saved-mappings switch)
    args: argparse.Namespace,
    tb: TrialBalance,
    ctx: RunContext,
    summary: TextIO,
    progress: Progress | None = None,
    *,
    use_saved: bool = True,
) -> tuple[ReviewSession, Proposed]:
    """The pipeline up to the session, for ``serve FILE`` and for an upload alike."""
    proposed = _propose(
        args, tb, args.reviewer, ctx, summary, progress=progress, use_saved=use_saved
    )
    prior = _prior_year(args, tb, ctx, summary)
    session = ReviewSession(
        tb=tb,
        decisions=proposed.decisions,
        taxonomy=ctx.taxonomy,
        reviewer=args.reviewer,
        client_id=args.client,
        prior=prior,
        abstained=proposed.abstained,
        rules=ctx.rules,
    )
    return session, proposed


def _app_state(  # noqa: PLR0913 (every input of the served review, named)
    args: argparse.Namespace,
    result: IngestResult,
    ctx: RunContext,
    *,
    session: ReviewSession,
    summary: str,
    proposed: Proposed,
    token: str,
    file_name: str,
) -> AppState:
    return AppState(
        session=session,
        rules=ctx.rules,
        taxonomy=ctx.taxonomy,
        store=ctx.store,
        releases=ctx.releases,
        events=EventLog(),
        token=token,
        file_name=file_name,
        notes=tuple(result.notes),
        export_path=args.export,
        propose_summary=summary.strip(),
        metrics=proposed.metrics,
        agent_ran=proposed.metrics is not None,
        saved_found=proposed.saved_found,
        last_lines=proposed.last_lines,
        unanswered=proposed.unanswered,
        set_aside=proposed.set_aside,
    )


def _serve_rest(  # noqa: PLR0913 (the serve inputs plus the session and its summary)
    args: argparse.Namespace,
    result: IngestResult,
    ctx: RunContext,
    out: TextIO,
    *,
    runner: Callable[..., Any] | None,
    session: ReviewSession,
    summary: str,
    proposed: Proposed,
) -> int:
    state = _app_state(
        args,
        result,
        ctx,
        session=session,
        summary=summary,
        proposed=proposed,
        token=secrets.token_urlsafe(32),
        file_name=args.file.name,
    )
    config = _start_server(args, state.token, out)
    server.run(create_app(state), config, runner=runner)
    return EXIT_READY if state.signed is not None else EXIT_BLOCKED


def _start_server(args: argparse.Namespace, token: str, out: TextIO) -> server.ServeConfig:
    """Refuse a busy port, print the URL once (the only place the token is shown), open the
    browser when asked. The caller then runs the server."""
    config = server.ServeConfig(args.host, args.port, not args.no_browser)
    _check_port_is_free(args.host, args.port)
    url = server.start_url(config, token)
    print(f"Review queue: {url}", file=out, flush=True)
    print(
        "One process, one trial balance, one reviewer. Stop it with Ctrl+C.", file=out, flush=True
    )
    if config.open_browser:
        webbrowser.open(url)
    return config


@dataclass(frozen=True)
class CliPipeline:
    """The ``serve`` pipeline, run for an uploaded file with the start screen's options.

    ``args`` are the server's own flags (``--agent``, ``--mappings``, ``--export``,
    ``--metrics-out``); the per-file options come from the form. ``review`` runs the same
    functions as ``serve FILE``, so the decisions are the same for the same inputs.
    """

    args: argparse.Namespace
    ctx: RunContext

    def read(self, form: UploadForm, path: Path) -> IngestResult:
        return load_trial_balance(
            path,
            entity=form.entity,
            period_start=form.period_start,
            period_end=form.period_end,
            options=form.ingest_options(),
        )

    def review(
        self, form: UploadForm, result: IngestResult, *, token: str, progress: Progress
    ) -> AppState:
        """The review of an uploaded file. Saved mappings of last period that exist and cannot
        be read stop it with ``LastPeriodUnreadableError``: going on without them is the
        accountant's decision. Unreadable *statements* of last period are not that case: they
        feed the year-over-year check, which must not be skipped quietly."""
        try:
            return self._review(form, result, token, progress, use_saved=True)
        except ReleaseStoreError:
            raise
        except SavedMappingsError as exc:
            raise LastPeriodUnreadableError from exc

    def review_without_last_period(
        self, form: UploadForm, result: IngestResult, *, token: str, progress: Progress
    ) -> AppState:
        return self._review(form, result, token, progress, use_saved=False)

    def _review(
        self,
        form: UploadForm,
        result: IngestResult,
        token: str,
        progress: Progress,
        *,
        use_saved: bool,
    ) -> AppState:
        args = argparse.Namespace(**vars(self.args))
        args.client, args.reviewer = form.client_id, form.reviewer
        summary = io.StringIO()
        session, proposed = _session_for(
            args, result.trial_balance, self.ctx, summary, progress, use_saved=use_saved
        )
        return _app_state(
            args,
            result,
            self.ctx,
            session=session,
            summary=summary.getvalue(),
            proposed=proposed,
            token=token,
            file_name=form.file_name,
        )

    def suggest_again(self, state: AppState, *, progress: Progress) -> None:
        """Ask the model again, only about the accounts it gave no answer for and that nobody
        has decided since. What it answers is triaged and added to the review as suggestions,
        exactly as at the upload; an account with a decision is never touched, and nothing
        changes at all until the model has answered."""
        session = state.session
        codes = missing_suggestions(state)
        proposed, abstained, metrics = _agent_decisions(
            session.tb, codes, self.ctx, io.StringIO(), progress
        )
        triaged = triage_all(session.tb, proposed, self.ctx.rules)
        session.decisions = [*session.decisions, *triaged]
        session.abstained.update(abstained)
        state.proposals = (*state.proposals, *triaged)
        state.unanswered = _unanswered(codes, proposed, abstained)
        state.metrics = metrics
        state.classify_seconds += round(sum(batch.latency_s for batch in metrics.batches))

    def setup_problems(self) -> list[str]:
        """What is missing on this computer before a review can start, as the kinds the page
        turns into sentences (``wording.SETUP_MESSAGES``): the private folder cannot be
        written; and, when the AI was asked for and it is the local model, its program does
        not answer or does not have the configured model. One short request, no account data."""
        settings = get_settings()
        problems = []
        if not _can_write(settings.private_data_dir):
            problems.append("folder_not_writable")
        if self.args.agent and _hosted_key_missing(settings):
            problems.append("ai_key_missing")
        if self.args.agent and settings.llm_backend == "local":
            client = LocalClient.from_settings(settings)
            try:
                installed = client.installed_models()
            except LLMError:
                problems.append("ai_not_answering")
            else:
                if client.model not in installed:
                    problems.append("ai_not_installed")
        return problems

    def resume(self, saved: SavedReview, *, token: str) -> AppState:
        """The saved review as it was when it opened: its trial balance and its suggestions,
        with last year's signed statements read again. No file is read and no model is asked;
        the caller re-applies the recorded actions."""
        args = argparse.Namespace(**vars(self.args))
        args.client, args.reviewer = saved.client_id, saved.reviewer
        session = ReviewSession(
            tb=saved.tb,
            decisions=list(saved.proposals),
            taxonomy=self.ctx.taxonomy,
            reviewer=saved.reviewer,
            client_id=saved.client_id,
            prior=_prior_year(args, saved.tb, self.ctx, io.StringIO()),
            abstained=dict(saved.abstained),
            rules=self.ctx.rules,
        )
        notes = tuple(IngestNote(row=row, message=message) for row, message in saved.notes)
        state = _app_state(
            args,
            IngestResult(trial_balance=saved.tb, notes=notes),
            self.ctx,
            session=session,
            summary=saved.propose_summary,
            proposed=Proposed([], {}, None, saved.saved_found),
            token=token,
            file_name=saved.file_name,
        )
        state.agent_ran = saved.agent_ran
        without = any(event.action == WITHOUT_LAST_PERIOD for event in saved.events)
        last = None if without else self.ctx.signed_mappings(saved.client_id)
        if not without:  # the choice to go on without last period's file holds on resume
            state.last_lines = _last_lines(last)
        # The same accounts as when the review opened; one that has a suggestion (a review
        # saved before accounts were set aside) is reviewed like any other.
        decided = {d.account.code for d in saved.proposals}
        state.set_aside = tuple(c for c in zero_balance_codes(saved.tb, last) if c not in decided)
        return state


def _serve_empty(
    args: argparse.Namespace,
    ctx: RunContext,
    out: TextIO,
    *,
    err: TextIO,
    runner: Callable[..., Any] | None,
) -> int:
    """``serve`` with no file: the start screen, then whatever the accountant uploads."""
    if host_kind(f"http://{args.host}:{args.port}/") != "loopback":
        raise UsageError(
            f"--host {args.host!r} is not loopback; the review server binds 127.0.0.1 or "
            "localhost only"
        )
    if args.agent and not _hosted_key_missing(get_settings()):
        _llm_client()  # a missing backend is refused before the URL, as with a file
    pipeline = CliPipeline(args, ctx)  # a hosted AI with no key is said on the start screen
    workspace = Workspace(
        token=secrets.token_urlsafe(32),
        pipeline=pipeline,
        saves_to=ProgressStore.from_settings(),
        releases=ctx.releases,
        setup=pipeline.setup_problems,
        engagements=EngagementStore.from_settings(),
    )
    config = _start_server(args, workspace.token, out)
    try:
        server.run(create_app(workspace), config, runner=runner)
    finally:
        state = workspace.state
        _report_metrics(args, None if state is None else state.metrics, err)
    signed = workspace.signed_off > 0 or (state is not None and state.signed is not None)
    return EXIT_READY if signed else EXIT_BLOCKED


def _check_port_is_free(host: str, port: int) -> None:
    """Refuse a busy port before the URL and the token are printed.

    A second ``serve`` on the default port used to print its URL and then die on uvicorn's
    bind error, so whoever opened that URL reached the *first* server with the *second*
    token (Audit C, item C9). The probe binds and closes; uvicorn's own bind stays the
    second line of defence for the moment in between.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((host, port))
        except OSError as exc:
            raise PortInUseError(
                f"port {port} is in use on {host}; is another serve running? Pass --port "
                "with a free port"
            ) from exc


def _context() -> RunContext:
    taxonomy = load_framework("ifrs_full")
    return RunContext(
        taxonomy,
        ChartRules.load(taxonomy),
        MappingStore.from_settings(),
        ReleaseStore.from_settings(),
    )


def _serve_start_screen(
    args: argparse.Namespace, out: TextIO, err: TextIO, runner: Callable[..., Any] | None
) -> int:
    """``serve`` with no file, as the desktop shortcut starts it: what could not start is said
    in this window, which the accountant reads."""
    try:
        return _serve_empty(args, _context(), out, err=err, runner=runner)
    except PortInUseError:  # the shortcut was double-clicked again
        # One plain sentence, no port and no option.
        print(
            f"{get_settings().app_name} is already open on this computer. Use its "
            "browser window, or close its black window and start it again.",
            file=err,
        )
    except (UsageError, SavedMappingsError, TaxonomyError, PromptError) as exc:
        print(f"error: {exc}", file=err)
    return EXIT_USAGE


def main(
    argv: Sequence[str] | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    read: Callable[[str], str] = input,
    runner: Callable[..., Any] | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "reconcile":
        return reconcile_command(args, out)
    if args.command == "serve":
        _check_serve_args(parser, args)
        if args.file is None:
            return _serve_start_screen(args, out, err, runner)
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
        return _dispatch(args, result, out, err=err, read=read, runner=runner)
    except (UsageError, SavedMappingsError, TaxonomyError, PromptError) as exc:
        print(f"error: {exc}", file=err)
        return EXIT_USAGE


def _dispatch(  # noqa: PLR0913 (main's inputs, passed on)
    args: argparse.Namespace,
    result: IngestResult,
    out: TextIO,
    *,
    err: TextIO,
    read: Callable[[str], str],
    runner: Callable[..., Any] | None,
) -> int:
    if args.command == "review":
        return _review(args, result, _context(), out, err=err, read=read)
    if args.command == "serve":
        return _serve(args, result, _context(), out, err=err, runner=runner)
    return _run(args, result, _context(), out, err)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
