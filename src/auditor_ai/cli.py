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
  browser shows the statements and offers a draft Excel download once mappings are complete.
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
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, TextIO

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
    ChartRules,
    LLMError,
    MappingStore,
    PriorYearProposer,
    PromptError,
    SavedMappingsError,
    unproposed_codes,
)
from auditor_ai.mapping.factory import make_llm_client
from auditor_ai.mapping.overrides import MappingOverride, OverrideStore
from auditor_ai.mapping.reference import propose_reference
from auditor_ai.mapping.saved import MAPPINGS_SUBDIR
from auditor_ai.netguard import host_kind
from auditor_ai.observability import RunMetrics, get_logger
from auditor_ai.review import ReleaseStore, ReviewSession, TerminalReview, finalize_sign_off
from auditor_ai.review.store import RELEASES_SUBDIR
from auditor_ai.statements import PriorYear, ReleaseResult, triage_all, try_release
from auditor_ai.statements.categories import CATEGORIES
from auditor_ai.taxonomy import Taxonomy, TaxonomyError, UniqueKeySafeLoader, load_framework
from auditor_ai.web import server
from auditor_ai.web.app import AppState, create_app
from auditor_ai.web.events import EventLog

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
        sub.add_argument("file", type=Path, help="CSV, XLS, XLSX or XLSM trial balance export")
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

    def pipeline_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--client", required=True, help="client id: lowercase letters, digits, _ and -"
        )
        sub.add_argument(
            "--mappings", type=Path, help="YAML of quoted code: line id pairs, approved by you"
        )
        sub.add_argument(
            "--chart-map", action="store_true", help="suggest statement lines from chart codes"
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
    file_options(serve)
    pipeline_options(serve)
    serve.add_argument("--reviewer", required=True, help="your name, recorded on every decision")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--host", default="127.0.0.1", help="loopback only (127.0.0.1 or localhost)")
    serve.add_argument("--no-browser", action="store_true", help="print the URL, do not open it")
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
    releases: ReleaseStore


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


def _agent_decisions(
    tb: TrialBalance, codes: Sequence[str], ctx: RunContext, out: TextIO
) -> tuple[list[MappingDecision], dict[str, str], RunMetrics]:
    """The agent's proposals, its reason for each account it abstained on, and the run's metrics."""
    try:
        client = make_llm_client()
    except LLMError as exc:
        raise UsageError(f"the agent cannot run: {exc}") from exc
    started = datetime.now(UTC)
    result = AgentProposer.create(client, ctx.taxonomy, ctx.rules).propose_accounts(tb, codes)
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
    overrides: dict[str, MappingOverride] = field(default_factory=dict)


def _override_store(ctx: RunContext) -> OverrideStore:
    return OverrideStore(ctx.store.root.parent / "statement-overrides.sqlite3")


def _restore_overrides(
    overrides: dict[str, MappingOverride], tb: TrialBalance, taxonomy: Taxonomy
) -> list[MappingDecision]:
    names = {row.account_code: row.account_name for row in tb.rows}
    lines = taxonomy.lines_by_id()
    decisions = []
    for code, entry in overrides.items():
        if code not in names or entry.target is None or entry.target in CATEGORIES:
            continue
        line = lines.get(entry.target)
        if line is None or line.sign is None:
            raise SavedMappingsError(
                f"Saved override refers to an unavailable line: {entry.target}"
            )
        decisions.append(
            MappingDecision(
                account=AccountRef(code=code, name=names[code]),
                target_line_id=entry.target,
                confidence=1.0,
                rationale=entry.note,
                source=MappingSource.HUMAN,
                status=MappingStatus.APPROVED,
            )
        )
    return decisions


def _propose(
    args: argparse.Namespace, tb: TrialBalance, approver: str | None, ctx: RunContext, out: TextIO
) -> Proposed:
    """Saved and hand-written mappings, chart suggestions, then optional AI; triaged.

    Also returns the agent's reason for each account it abstained on, so the review
    screen can show it. An abstained account has no decision and stays unmapped.
    """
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
        if approver is None:
            raise UsageError("--mappings needs --approved-by: these mappings are your decisions")
        hand = _load_hand_mappings(args.mappings, tb, approver)
        covered = {d.account.code for d in hand}
        decisions = [d for d in decisions if d.account.code not in covered] + hand
    overrides = _override_store(ctx).load(args.client)
    decisions = [d for d in decisions if d.account.code not in overrides]
    decisions += _restore_overrides(overrides, tb, ctx.taxonomy)
    remaining = unproposed_codes(tb, decisions)
    abstained: dict[str, str] = {}
    metrics: RunMetrics | None = None
    chart_codes = [
        code
        for code in remaining
        if (code in overrides and overrides[code].target is None)
        or (args.chart_map and code not in overrides)
    ]
    if chart_codes:
        reference, abstained = propose_reference(tb, ctx.rules, chart_codes)
        decisions += reference
        print(f"Chart reference suggested {len(reference)} mapping(s).", file=out)
        remaining = unproposed_codes(tb, decisions)
    remaining = [code for code in remaining if code not in overrides]
    if args.agent and not args.chart_map and remaining:
        proposed, agent_abstained, metrics = _agent_decisions(tb, remaining, ctx, out)
        decisions += proposed
        abstained.update(agent_abstained)
        for decision in proposed:
            abstained.pop(decision.account.code, None)
    return Proposed(
        triage_all(tb, decisions, ctx.rules), abstained, metrics, saved is not None, overrides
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
        overrides=proposed.overrides,
        override_store=_override_store(ctx),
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
        message = "Draft overrides were saved." if session.saved_edits else "nothing was saved."
        print(f"Review stopped; {message}", file=out)
        return EXIT_BLOCKED
    released = screen.acknowledge_moves(session.release())
    screen.report_gates(released)
    if released.statements is None:
        print("Blocked: the statements cannot be signed off.", file=out)
        return EXIT_BLOCKED
    if not screen.confirm_sign_off():
        message = "Draft overrides were saved." if session.saved_edits else "nothing was saved."
        print(f"Not signed off; {message}", file=out)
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
    if get_settings().auth_provider != "none":
        raise UsageError(
            "sign-in is on (AUDITOR_AI_AUTH_PROVIDER) and serve has no sign-in; run "
            "auditor-ai with no arguments and upload the file there"
        )
    if host_kind(f"http://{args.host}:{args.port}/") != "loopback":
        raise UsageError(
            f"--host {args.host!r} is not loopback; the review server binds 127.0.0.1 or "
            "localhost only"
        )
    state = prepare_browser_review(args, result, ctx, out)
    try:
        return _start_review(args, state, out, runner)
    finally:
        _report_metrics(args, state.metrics, err)


def prepare_browser_review(
    args: argparse.Namespace,
    result: IngestResult,
    ctx: RunContext,
    out: TextIO,
) -> AppState:
    tb = result.trial_balance
    summary = io.StringIO()
    proposed = _propose(args, tb, args.reviewer, ctx, summary)
    prior = _prior_year(args, tb, ctx, summary)
    out.write(summary.getvalue())
    session = ReviewSession(
        tb=tb,
        decisions=proposed.decisions,
        taxonomy=ctx.taxonomy,
        reviewer=args.reviewer,
        client_id=args.client,
        prior=prior,
        abstained=proposed.abstained,
        rules=ctx.rules,
        overrides=proposed.overrides,
        override_store=_override_store(ctx),
        catalog_mapping=args.chart_map,
    )
    return AppState(
        session=session,
        rules=ctx.rules,
        taxonomy=ctx.taxonomy,
        store=ctx.store,
        releases=ctx.releases,
        events=EventLog(),
        token=secrets.token_urlsafe(32),
        file_name=args.file.name,
        notes=tuple(result.notes),
        export_path=args.export,
        propose_summary=summary.getvalue().strip(),
        metrics=proposed.metrics,
        agent_ran=proposed.metrics is not None,
        saved_found=proposed.saved_found,
    )


def _start_review(
    args: argparse.Namespace,
    state: AppState,
    out: TextIO,
    runner: Callable[..., Any] | None,
) -> int:
    config = server.ServeConfig(args.host, args.port, not args.no_browser)
    _check_port_is_free(args.host, args.port)
    url = server.start_url(config, state.token)
    print(f"Review queue: {url}", file=out, flush=True)
    print(
        "One process, one trial balance, one reviewer. Stop it with Ctrl+C.", file=out, flush=True
    )
    if config.open_browser:
        webbrowser.open(url)
    server.run(create_app(state), config, runner=runner)
    return EXIT_READY if state.signed is not None else EXIT_BLOCKED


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
            raise UsageError(
                f"port {port} is in use on {host}; is another serve running? Pass --port "
                "with a free port"
            ) from exc


def _context(root: Path | None = None) -> RunContext:
    """The stores under ``root`` (one firm's folder, ADR 0009), or the configured ones."""
    taxonomy = load_framework("ifrs_full")
    if root is None:
        store, releases = MappingStore.from_settings(), ReleaseStore.from_settings()
    else:
        store, releases = MappingStore(root / MAPPINGS_SUBDIR), ReleaseStore(root / RELEASES_SUBDIR)
    return RunContext(taxonomy, ChartRules.load(taxonomy), store, releases)


def main(  # noqa: PLR0911 (one exit per command or error)
    argv: Sequence[str] | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    read: Callable[[str], str] = input,
    runner: Callable[..., Any] | None = None,
) -> int:
    if not (sys.argv[1:] if argv is None else argv):
        from auditor_ai.web.upload import launch  # noqa: PLC0415

        return launch(out)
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
        if args.command == "review":
            return _review(args, result, _context(), out, err=err, read=read)
        if args.command == "serve":
            return _serve(args, result, _context(), out, err=err, runner=runner)
        return _run(args, result, _context(), out, err)
    except (UsageError, SavedMappingsError, TaxonomyError, PromptError) as exc:
        print(f"error: {exc}", file=err)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
