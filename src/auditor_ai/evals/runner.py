"""Run the mapping agent over the synthetic set and report the metrics.

One command reproduces the numbers::

    uv run auditor-ai-eval --client oracle            # harness check, no model
    uv run auditor-ai-eval --client prior-year        # saved mappings reused, no model
    uv run auditor-ai-eval --client local --smoke     # two accounts: is the schema honoured?
    uv run auditor-ai-eval --client local             # the local model from the settings
    uv run auditor-ai-eval --client anthropic         # cloud (needs the cloud switch)

For every fixture whose truth maps accounts, the run ingests the file, asks
the client for every mapped account (no saved mappings: this measures the
agent alone), triages the proposals, scores them against the truth, and runs
the truth itself through the gates. The report holds metrics, counts, tokens,
cost and latency per fixture and in total, plus what is needed to reproduce
it: the git commit, the taxonomy version, the model, a hash of the system
prompt, a hash of the truth files, the wire shape and the machine. It never
holds account names or amounts, so a report on private data is safe to keep.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import TrialBalance, TrialBalanceRow
from auditor_ai.evals.agreement import (
    AutoAccept,
    SecondSources,
    auto_accept,
    rule_decisions,
    summed,
)
from auditor_ai.evals.clients import LOCAL_PRICE_KEY, OracleClient, Timed, cost_usd
from auditor_ai.evals.errors import ErrorRow, error_rows, is_synthetic, write_errors
from auditor_ai.evals.metrics import FixtureScore, Totals, rare_lines, score_fixture, totals
from auditor_ai.ingest import load_trial_balance
from auditor_ai.mapping import (
    PROMPT_VERSION,
    AgentProposer,
    Approval,
    ChartRules,
    ClientMappings,
    LLMClient,
    LLMError,
    LLMReply,
    LLMRequest,
    LLMUsage,
    LocalClient,
    PriorYearProposer,
    PromptError,
    PromptSpec,
    default_prompt,
    save_final_mappings,
    system_prompt,
)
from auditor_ai.mapping.factory import make_llm_client
from auditor_ai.observability import BatchMetrics, RunMetrics
from auditor_ai.statements import triage_all, try_release
from auditor_ai.synthetic import (
    FixtureTruth,
    Outcome,
    check_against_taxonomy,
    discover_truths,
    load_truth,
    mapping_decisions,
)
from auditor_ai.taxonomy import Taxonomy, load_framework

EXIT_OK = 0
EXIT_UNDETECTED = 1
"""The run finished but at least one wrong mapping would have gone undetected."""
EXIT_SMOKE_FAILED = 1
"""The smoke test got no schema-valid answer; the eval did not run."""
EXIT_USAGE = 3

PRIOR_YEAR_FROM = "tb_prior_year_2024"
PRIOR_YEAR_TO = "tb_current_year_2025"
PRIOR_YEAR_CLIENT = "two_years_sal"
"""The two-year fixture pair behind ``--client prior-year``."""
ERRORS_DIR = Path("evals/errors")
"""Where the per-account error file of a synthetic run goes: committed, one per client name."""


class EvalUsageError(ValueError):
    """A problem with the arguments or the configuration, reported with exit code 3."""


@dataclass(frozen=True)
class FixtureRun:
    """Everything recorded for one fixture: the score, the gates on the truth, and cost."""

    score: FixtureScore
    truth_outcome: str
    truth_gates_failed: tuple[str, ...]
    requests: int
    failures: tuple[str, ...]
    usage: LLMUsage
    cost_usd: Decimal | None
    seconds: float
    """The sum of the batches' latency: the agent's own measurement, not a second one."""
    batches: tuple[BatchMetrics, ...] = ()
    """The agent's record per request (``AgentResult.metrics``)."""
    auto_accept: AutoAccept | None = None
    """Review load and unseen errors with automatic acceptance on agreement off and on
    (``evals/agreement.py``; the flag itself stays off)."""


@dataclass(frozen=True)
class EvalReport:
    client: str
    model: str
    started_at: str
    git_commit: str | None
    taxonomy: str
    prompt_sha256: str
    prompt_version: str
    """``PROMPT_VERSION`` of the agent that produced the run; the hash identifies the text."""
    dataset_sha256: str
    fixtures: tuple[FixtureRun, ...]
    totals: Totals
    total_usage: LLMUsage
    total_cost_usd: Decimal | None
    total_seconds: float
    settings: dict[str, Any] = field(default_factory=dict)
    local_llm_api: str | None = None
    """The wire shape a local model was asked in; None for every other client."""
    machine: str = "unspecified"
    """``Settings.eval_machine``: free text, so latency figures can be compared."""
    p50_latency_s: float | None = None
    p95_latency_s: float | None = None
    tool_failures: int = 0
    """From one ``RunMetrics`` over every fixture's batches; None/0 when no request was made."""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["totals"] |= {
            "accuracy": self.totals.accuracy,
            "rare_accuracy": self.totals.rare_accuracy,
            "review_rate": self.totals.review_rate,
            "review_rate_for_cause": self.totals.review_rate_for_cause,
            "abstention_rate": self.totals.abstention_rate,
            "review_load": self.totals.review_load,
            "calibration_accuracy": self.totals.calibration.accuracy(),
            "accuracy_by_split": self.totals.accuracy_by_split(),
        }
        parts = [f.auto_accept for f in self.fixtures if f.auto_accept is not None]
        data["auto_accept"] = summed(parts).as_dict() if parts else None
        data["total_cost_usd"] = _money_text(self.total_cost_usd)
        for run, fixture in zip(data["fixtures"], self.fixtures, strict=True):
            run["score"]["accuracy"] = fixture.score.accuracy
            run["cost_usd"] = _money_text(fixture.cost_usd)
        return data


def _money_text(amount: Decimal | None) -> str | None:
    """Cost in the JSON as text, never a float."""
    return None if amount is None else str(amount)


def git_commit() -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    completed = subprocess.run(  # noqa: S603 (fixed executable, fixed arguments)
        [git, "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    return completed.stdout.strip() if completed.returncode == 0 else None


def dataset_hash(paths: Sequence[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def evaluable(truths: Sequence[FixtureTruth]) -> list[FixtureTruth]:
    """Fixtures that ingest and map at least one account."""
    return [t for t in truths if t.outcome is not Outcome.INGEST_ERROR and t.mappings]


def _ingest(truth: FixtureTruth, directory: Path) -> Any:
    return load_trial_balance(
        directory / truth.file,
        entity=truth.entity,
        period_start=truth.period_start,
        period_end=truth.period_end,
        options=truth.ingest.options(),
    ).trial_balance


@dataclass(frozen=True)
class Harness:
    """What every fixture run shares."""

    directory: Path
    taxonomy: Taxonomy
    rules: ChartRules
    rare: frozenset[str]
    batch_size: int
    max_output_tokens: int
    prompt: PromptSpec
    """Read once from the run's settings, so every fixture and the report's hash use it."""
    priced_as: str
    """The key in ``PRICES_PER_MILLION``: the model, or ``local`` for a local model."""
    backend: str = ""
    """The client's name, recorded on every batch record."""
    saved_lines: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    """Per fixture name: the line approved last period per account (the two-year pair). Read
    only by the "accept on agreement" figures; the agent never sees it."""


def run_fixture(
    truth: FixtureTruth,
    client: LLMClient,
    model: str,
    harness: Harness,
    errors: list[ErrorRow] | None = None,
) -> FixtureRun:
    """One fixture through the agent. ``errors``, when given, receives the accounts it got
    wrong: kept out of the returned record, which goes into a report that holds no name."""
    tb = _ingest(truth, harness.directory)
    proposer = AgentProposer(
        client,
        harness.taxonomy,
        harness.rules,
        harness.batch_size,
        harness.max_output_tokens,
        harness.prompt,
        backend=harness.backend,
    )
    result = proposer.propose_accounts(tb, list(truth.mappings))
    triaged = triage_all(tb, result.decisions, harness.rules)
    score = score_fixture(
        truth.name,
        truth.mappings,
        truth.acceptable,
        triaged,
        harness.rare,
        abstained={a.code for a in result.abstained},
        split=truth.split,
    )
    if errors is not None:
        names = {row.account_code: row.account_name for row in tb.rows}
        errors += error_rows(truth.mappings, truth.acceptable, names, triaged)
    released = try_release(tb, mapping_decisions(truth, tb), harness.taxonomy)
    return FixtureRun(
        score=score,
        truth_outcome=truth.outcome.value,
        truth_gates_failed=tuple(sorted(f.gate for f in released.report.failures)),
        requests=result.requests,
        failures=tuple(f.kind.value for f in result.failures),
        usage=result.usage,
        cost_usd=cost_usd(harness.priced_as, result.usage),
        seconds=sum(b.latency_s for b in result.metrics),
        batches=result.metrics,
        auto_accept=auto_accept(
            score,
            truth.mappings,
            truth.acceptable,
            triaged,
            SecondSources(harness.rules, harness.saved_lines.get(truth.name, {})),
        ),
    )


ClientFor = Callable[[FixtureTruth], LLMClient]
"""Gives the client for one fixture: the same model for all, or an oracle per fixture."""


def same_client(client: LLMClient) -> ClientFor:
    return lambda _truth: client


def oracle_per_fixture(truth: FixtureTruth) -> LLMClient:
    return OracleClient(truth.mappings)


@dataclass(frozen=True)
class _Corpus:
    """The settings, taxonomy, rules and truths one run reads, loaded once."""

    settings: Settings
    taxonomy: Taxonomy
    rules: ChartRules
    folder: Path
    paths: list[Path]
    truths: list[FixtureTruth]


def _load_corpus(s: Settings, directory: Path | None) -> _Corpus:
    taxonomy = load_framework("ifrs_full", s)
    rules = ChartRules.load(taxonomy, settings=s)
    folder = directory if directory is not None else s.synthetic_dir
    paths = discover_truths(folder, s)
    truths = [load_truth(p) for p in paths]
    for truth in truths:
        check_against_taxonomy(truth, taxonomy)
    return _Corpus(s, taxonomy, rules, folder, paths, truths)


@dataclass(frozen=True)
class _Provenance:
    """What produced the run: the prompt (none for the prior-year row) and the wire shape."""

    system: str | None
    local_llm_api: str | None

    @property
    def prompt_sha256(self) -> str:
        if self.system is None:
            return ""
        return hashlib.sha256(self.system.encode("utf-8")).hexdigest()

    @property
    def prompt_version(self) -> str:
        return "none" if self.system is None else PROMPT_VERSION


def _report(
    client_name: str,
    model: str,
    corpus: _Corpus,
    runs: Sequence[FixtureRun],
    provenance: _Provenance,
) -> EvalReport:
    s = corpus.settings
    usage = sum((r.usage for r in runs), LLMUsage())
    costs = [r.cost_usd for r in runs]
    metrics = RunMetrics("", datetime.now(UTC), tuple(b for r in runs for b in r.batches))
    return EvalReport(
        client=client_name,
        model=model,
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        git_commit=git_commit(),
        taxonomy=f"{corpus.taxonomy.framework} {corpus.taxonomy.version}",
        prompt_sha256=provenance.prompt_sha256,
        prompt_version=provenance.prompt_version,
        dataset_sha256=dataset_hash(corpus.paths),
        fixtures=tuple(runs),
        totals=totals([r.score for r in runs]),
        total_usage=usage,
        total_cost_usd=(
            None
            if any(c is None for c in costs)
            else sum((c for c in costs if c is not None), Decimal(0))
        ),
        total_seconds=sum(r.seconds for r in runs),
        settings={
            "llm_batch_size": s.llm_batch_size,
            "llm_max_output_tokens": s.llm_max_output_tokens,
            "auto_pass_confidence": s.auto_pass_confidence,
            "material_share": str(s.material_share),
        },
        local_llm_api=provenance.local_llm_api,
        machine=s.eval_machine,
        p50_latency_s=metrics.p50_latency_s,
        p95_latency_s=metrics.p95_latency_s,
        tool_failures=metrics.tool_failures,
    )


def run_evals(  # noqa: PLR0913 (the five original inputs plus two keyword-only extras)
    client_for: ClientFor,
    client_name: str,
    model: str,
    settings: Settings | None = None,
    directory: Path | None = None,
    *,
    local: LocalClient | None = None,
    errors: list[ErrorRow] | None = None,
) -> EvalReport:
    """Every evaluable fixture through ``client_for``; ``local`` names the local client when
    that is what ``client_for`` returns, so the report records its wire shape and zero cost.
    ``errors``, when given, receives the accounts the run got wrong (see ``evals/errors.py``)."""
    s = settings or get_settings()
    corpus = _load_corpus(s, directory)
    chosen = evaluable(corpus.truths)
    harness = Harness(
        corpus.folder,
        corpus.taxonomy,
        corpus.rules,
        rare_lines(t.mappings for t in chosen),
        s.llm_batch_size,
        s.llm_max_output_tokens,
        default_prompt(corpus.taxonomy, s),
        model if local is None else LOCAL_PRICE_KEY,
        backend=client_name,
        saved_lines=_saved_lines(corpus),
    )
    system = system_prompt(corpus.taxonomy, corpus.rules, harness.prompt)
    runs = [run_fixture(t, client_for(t), model, harness, errors) for t in chosen]
    api = None if local is None else local.api
    return _report(client_name, model, corpus, runs, _Provenance(system, api))


# --- The prior-year row: saved mappings reused, no model --------------------------------------


def run_prior_year(settings: Settings | None = None, directory: Path | None = None) -> EvalReport:
    """Score ``PriorYearProposer`` on the two-year fixture: 2024 truth saved, 2025 proposed.

    The baseline every model is compared with: deterministic, zero tokens, and it shows
    how much of a second period the agent never sees (principle 4).
    """
    s = settings or get_settings()
    corpus = _load_corpus(s, directory)
    current = {t.name: t for t in corpus.truths}[PRIOR_YEAR_TO]
    tb = _ingest(current, corpus.folder)
    saved = _saved_prior_year(corpus)
    start = time.perf_counter()
    proposals = PriorYearProposer(saved, corpus.taxonomy).propose(tb)
    seconds = time.perf_counter() - start
    triaged = triage_all(tb, proposals, corpus.rules)
    score = score_fixture(
        current.name,
        current.mappings,
        current.acceptable,
        triaged,
        rare_lines(t.mappings for t in evaluable(corpus.truths)),
        split=current.split,
    )
    released = try_release(tb, mapping_decisions(current, tb), corpus.taxonomy)
    run = FixtureRun(
        score=score,
        truth_outcome=current.outcome.value,
        truth_gates_failed=tuple(sorted(f.gate for f in released.report.failures)),
        requests=0,
        failures=(),
        usage=LLMUsage(),
        cost_usd=Decimal(0),
        seconds=seconds,
        auto_accept=auto_accept(
            score, current.mappings, current.acceptable, triaged, SecondSources(corpus.rules)
        ),
    )
    return _report("prior-year", "prior-year", corpus, [run], _Provenance(None, None))


def _saved_lines(corpus: "_Corpus") -> dict[str, dict[str, str]]:
    """What last period's approved mappings say for the pair's second year, by fixture name;
    empty when the dataset has no pair."""
    names = {t.name for t in corpus.truths}
    if not {PRIOR_YEAR_FROM, PRIOR_YEAR_TO} <= names:
        return {}
    current = {t.name: t for t in corpus.truths}[PRIOR_YEAR_TO]
    tb = _ingest(current, corpus.folder)
    proposals = PriorYearProposer(_saved_prior_year(corpus), corpus.taxonomy).propose(tb)
    return {PRIOR_YEAR_TO: {d.account.code: d.target_line_id for d in proposals}}


def _saved_prior_year(corpus: "_Corpus") -> ClientMappings:
    """The two-year pair's 2024 truth, saved as the client's approved mappings."""
    prior = {t.name: t for t in corpus.truths}[PRIOR_YEAR_FROM]
    prior_tb = _ingest(prior, corpus.folder)
    approved_at = datetime.combine(prior.period_end, _MIDNIGHT).isoformat()
    approval = Approval.model_validate({"by": "eval: fixture truth", "at": approved_at})
    return save_final_mappings(
        triage_all(prior_tb, mapping_decisions(prior, prior_tb), corpus.rules),
        prior_tb,
        PRIOR_YEAR_CLIENT,
        corpus.taxonomy,
        approval,
    )


# --- The rules-only row: saved mappings, then chart rules with one line; no model --------------


def run_rules(settings: Settings | None = None, directory: Path | None = None) -> EvalReport:
    """Every evaluable fixture through the deterministic sources alone: the client's saved
    mappings (the two-year pair's second year) first, then a chart rule that allows one line.
    Whatever they leave is unproposed: the share the model, or the accountant, must map."""
    s = settings or get_settings()
    corpus = _load_corpus(s, directory)
    chosen = evaluable(corpus.truths)
    rare = rare_lines(t.mappings for t in chosen)
    runs = []
    for truth in chosen:
        tb = _ingest(truth, corpus.folder)
        start = time.perf_counter()
        saved = (
            list(PriorYearProposer(_saved_prior_year(corpus), corpus.taxonomy).propose(tb))
            if truth.name == PRIOR_YEAR_TO
            else []
        )
        done = frozenset(d.account.code for d in saved)
        triaged = triage_all(tb, saved + rule_decisions(tb, corpus.rules, done), corpus.rules)
        seconds = time.perf_counter() - start
        score = score_fixture(
            truth.name, truth.mappings, truth.acceptable, triaged, rare, split=truth.split
        )
        released = try_release(tb, mapping_decisions(truth, tb), corpus.taxonomy)
        runs.append(
            FixtureRun(
                score=score,
                truth_outcome=truth.outcome.value,
                truth_gates_failed=tuple(sorted(f.gate for f in released.report.failures)),
                requests=0,
                failures=(),
                usage=LLMUsage(),
                cost_usd=Decimal(0),
                seconds=seconds,
                auto_accept=auto_accept(
                    score,
                    truth.mappings,
                    truth.acceptable,
                    triaged,
                    SecondSources(corpus.rules, {d.account.code: d.target_line_id for d in saved}),
                ),
            )
        )
    return _report("rules", "rules", corpus, runs, _Provenance(None, None))


_MIDNIGHT = datetime.min.replace(tzinfo=UTC).timetz()


# --- The smoke test: two invented accounts, one request --------------------------------------

SMOKE_ROWS = (("512", "Bank current account", "100", "0"), ("701", "Sales of goods", "0", "100"))
"""Invented, balanced, USD. Not client data: the smoke test may run anywhere."""


def smoke_trial_balance() -> TrialBalance:
    return TrialBalance(
        entity="Smoke test",
        period_start=datetime(2025, 1, 1, tzinfo=UTC).date(),
        period_end=datetime(2025, 12, 31, tzinfo=UTC).date(),
        rows=tuple(
            TrialBalanceRow(
                account_code=code,
                account_name=name,
                debit=Decimal(debit),
                credit=Decimal(credit),
                currency="USD",
            )
            for code, name, debit, credit in SMOKE_ROWS
        ),
    )


@dataclass
class _Served:
    """Wraps a client and records the model name the server says it used."""

    inner: LLMClient
    models: list[str] = field(default_factory=list)

    def complete(self, request: LLMRequest) -> LLMReply:
        reply = self.inner.complete(request)
        self.models.append(reply.model)
        return reply


def run_smoke(client: LocalClient, settings: Settings, out: TextIO) -> int:
    """Ask the local model about two invented accounts and say whether it honoured the schema."""
    taxonomy = load_framework("ifrs_full", settings)
    rules = ChartRules.load(taxonomy, settings=settings)
    served = _Served(client)
    timed = Timed(served)
    proposer = AgentProposer(
        timed,
        taxonomy,
        rules,
        settings.llm_batch_size,
        settings.llm_max_output_tokens,
        default_prompt(taxonomy, settings),
    )
    tb = smoke_trial_balance()
    result = proposer.propose_accounts(tb)
    accepted = not result.failures and len(result.decisions) + len(result.abstained) == len(tb.rows)
    detail = ", ".join(
        f"{f.kind.value}: {f.detail}" if f.detail else f.kind.value for f in result.failures
    )
    print(f"Smoke: local ({client.model}) via {client.api}", file=out)
    print(f"  served model        {served.models[0] if served.models else 'n/a'}", file=out)
    print(f"  PROMPT_VERSION      {PROMPT_VERSION}", file=out)
    print(f"  local_llm_api       {client.api}", file=out)
    print(f"  schema accepted     {'yes' if accepted else f'no ({detail})'}", file=out)
    print(
        f"  latency             {sum(timed.seconds):.2f}s for {result.requests} request(s), "
        f"{result.usage.input_tokens} in / {result.usage.output_tokens} out",
        file=out,
    )
    return EXIT_OK if accepted else EXIT_SMOKE_FAILED


# --- Command line --------------------------------------------------------------------------


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def print_summary(report: EvalReport, out: TextIO) -> None:
    t = report.totals
    print(
        f"Eval: {report.client} ({report.model}) on {t.fixtures} fixtures, {t.accounts} accounts",
        file=out,
    )
    print(f"  accuracy            {_percent(t.accuracy)} ({t.correct}/{t.accounts})", file=out)
    for name, accuracy in t.accuracy_by_split().items():
        count = f"({t.split_correct.get(name, 0)}/{t.split_accounts[name]})"
        print(f"  accuracy {name:<11}{_percent(accuracy)} {count}", file=out)
    print(
        f"  rare-line accuracy  {_percent(t.rare_accuracy)} ({t.rare_correct}/{t.rare_accounts})",
        file=out,
    )
    print(
        f"  review rate         {_percent(t.review_rate)}; "
        f"for cause {_percent(t.review_rate_for_cause)}",
        file=out,
    )
    print(f"  undetected errors   {t.undetected_errors} (target 0)", file=out)
    print(
        f"  abstained           {_percent(t.abstention_rate)} ({t.abstained}/{t.accounts})",
        file=out,
    )
    print(f"  review load         {_percent(t.review_load)}", file=out)
    print(f"  unproposed          {t.unproposed}", file=out)
    parts = [f.auto_accept for f in report.fixtures if f.auto_accept is not None]
    if parts:
        a = summed(parts)
        off = a.load_off / a.accounts if a.accounts else None
        on = a.load_on / a.accounts if a.accounts else None
        print(
            f"  accept on agreement review load off {_percent(off)} / on {_percent(on)} "
            f"({a.accepted_on} accepted unseen, {a.wrong_accepted_on} of them wrong)",
            file=out,
        )
    for name, accuracy in sorted(t.calibration.accuracy().items()):
        print(
            f"  confidence {name}: {_percent(accuracy)} of {t.calibration.counts[name]}", file=out
        )
    blocked = [f.score.name for f in report.fixtures if f.truth_gates_failed]
    print(
        f"  truth through gates: {len(report.fixtures) - len(blocked)} ready, "
        f"{len(blocked)} blocked",
        file=out,
    )
    u = report.total_usage
    cost = "n/a" if report.total_cost_usd is None else f"${report.total_cost_usd:.4f}"
    print(
        f"  tokens {u.input_tokens} in / {u.output_tokens} out "
        f"(thinking {u.thinking_tokens}, cache read {u.cache_read_tokens}), "
        f"cost {cost}, {report.total_seconds:.2f}s",
        file=out,
    )
    if u.estimated_requests:
        print(
            f"  {u.estimated_requests} request(s) returned nothing and are charged at the "
            f"worst case (output limit plus an input estimate)",
            file=out,
        )
    p50 = "n/a" if report.p50_latency_s is None else f"{report.p50_latency_s:.2f}s"
    p95 = "n/a" if report.p95_latency_s is None else f"{report.p95_latency_s:.2f}s"
    print(
        f"  latency per batch   p50 {p50} / p95 {p95}, tool failures {report.tool_failures}",
        file=out,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auditor-ai-eval", description="Evaluate the mapping agent on the synthetic set."
    )
    parser.add_argument(
        "--client",
        choices=["oracle", "prior-year", "rules", "anthropic", "local"],
        default="oracle",
    )
    parser.add_argument(
        "--base-url", help="local: the server (default: AUDITOR_AI_LOCAL_LLM_BASE_URL)"
    )
    parser.add_argument(
        "--model",
        help="local: model tag (default: AUDITOR_AI_LOCAL_LLM_MODEL); anthropic: overrides it",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="local: ask about two invented accounts and stop; exit 1 if the schema is ignored",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="write the JSON report here (default: evals/results/<client>-<time>.json)",
    )
    return parser


@dataclass(frozen=True)
class _Chosen:
    client_for: ClientFor
    model: str
    local: LocalClient | None = None


def _local_client(args: argparse.Namespace, settings: Settings) -> LocalClient:
    """The flags win over the settings; the host guard and the factory apply either way."""
    overrides: dict[str, Any] = {"llm_backend": "local"}
    if args.model:
        overrides["local_llm_model"] = args.model
    if args.base_url:
        overrides["local_llm_base_url"] = args.base_url
    derived = settings.model_copy(update=overrides)
    if derived.local_llm_model is None:
        raise EvalUsageError("--client local needs --model or AUDITOR_AI_LOCAL_LLM_MODEL")
    client = make_llm_client(derived)
    if not isinstance(client, LocalClient):  # pragma: no cover (the factory maps local here)
        raise EvalUsageError("the local backend did not give a local client")
    return client


def _choose(args: argparse.Namespace, settings: Settings) -> _Chosen:
    if args.client == "oracle":
        return _Chosen(oracle_per_fixture, "oracle")
    if args.client == "local":
        client = _local_client(args, settings)
        return _Chosen(same_client(client), client.model, client)
    # Imported here because loading the SDK costs seconds and most runs never need it.
    from auditor_ai.mapping.anthropic_client import AnthropicClient  # noqa: PLC0415

    adapter = AnthropicClient.from_settings(settings)
    if args.model:
        adapter = AnthropicClient(
            adapter.sdk, args.model, adapter.effort, adapter.max_output_tokens
        )
    return _Chosen(same_client(adapter), adapter.model)


def _run(
    args: argparse.Namespace, settings: Settings, out: TextIO, errors: list[ErrorRow]
) -> EvalReport | int:
    if args.smoke and args.client != "local":
        raise EvalUsageError("--smoke needs --client local")
    if args.client == "prior-year":
        return run_prior_year(settings)
    if args.client == "rules":
        return run_rules(settings)
    chosen = _choose(args, settings)
    if args.smoke and chosen.local is not None:
        return run_smoke(chosen.local, settings, out)
    return run_evals(
        chosen.client_for,
        args.client,
        chosen.model,
        settings,
        local=chosen.local,
        errors=errors,
    )


def _write_error_file(
    client: str, report: EvalReport, settings: Settings, rows: list[ErrorRow], out: TextIO
) -> None:
    """The committed list of wrong accounts, for a dataset that says it is synthetic only."""
    if not is_synthetic(settings.synthetic_dir):
        print("No error file: this dataset is not marked synthetic.", file=out)
        return
    target = ERRORS_DIR / f"{client}.json"
    write_errors(
        target,
        client=client,
        model=report.model,
        prompt_version=report.prompt_version,
        dataset_sha256=report.dataset_sha256,
        rows=rows,
    )
    noun = "account" if len(rows) == 1 else "accounts"
    print(f"Error file written to {target} ({len(rows)} {noun})", file=out)


def main(
    argv: Sequence[str] | None = None, out: TextIO = sys.stdout, err: TextIO = sys.stderr
) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    errors: list[ErrorRow] = []
    try:
        outcome = _run(args, settings, out, errors)
    except (EvalUsageError, LLMError, PromptError) as exc:
        print(f"error: {exc}", file=err)
        return EXIT_USAGE
    if isinstance(outcome, int):
        return outcome
    report = outcome
    print_summary(report, out)
    target = (
        args.out
        or Path("evals/results") / f"{args.client}-{report.started_at.replace(':', '')}.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Report written to {target}", file=out)
    if args.client != "prior-year":  # that row scores saved mappings, not a model
        _write_error_file(args.client, report, settings, errors, out)
    return EXIT_UNDETECTED if report.totals.undetected_errors else EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
