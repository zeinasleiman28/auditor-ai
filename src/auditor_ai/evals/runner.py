"""Run the mapping agent over the synthetic set and report the metrics.

One command reproduces the numbers::

    uv run auditor-ai-eval --client oracle            # harness check, no model
    uv run auditor-ai-eval --client anthropic         # cloud (needs the cloud switch)
    uv run auditor-ai-eval --client local --base-url http://localhost:11434/v1 --model qwen3

For every fixture whose truth maps accounts, the run ingests the file, asks
the client for every mapped account (no saved mappings: this measures the
agent alone), triages the proposals, scores them against the truth, and runs
the truth itself through the gates. The report holds metrics, counts, tokens,
cost and latency per fixture and in total, plus what is needed to reproduce
it: the git commit, the taxonomy version, the model, a hash of the system
prompt and a hash of the truth files. It never holds account names or
amounts, so a report on private data is safe to keep.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from auditor_ai.config import Settings, get_settings
from auditor_ai.evals.clients import OpenAICompatibleClient, OracleClient, Timed, cost_usd
from auditor_ai.evals.metrics import FixtureScore, Totals, rare_lines, score_fixture, totals
from auditor_ai.ingest import load_trial_balance
from auditor_ai.mapping import (
    PROMPT_VERSION,
    AgentProposer,
    ChartRules,
    LLMClient,
    LLMError,
    LLMUsage,
    PromptError,
    PromptSpec,
    default_prompt,
    system_prompt,
)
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
EXIT_USAGE = 3


@dataclass(frozen=True)
class FixtureRun:
    """Everything recorded for one fixture: the score, the gates on the truth, and cost."""

    score: FixtureScore
    truth_outcome: str
    truth_gates_failed: tuple[str, ...]
    requests: int
    failures: tuple[str, ...]
    usage: LLMUsage
    cost_usd: float | None
    seconds: float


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
    total_cost_usd: float | None
    total_seconds: float
    settings: dict[str, Any] = field(default_factory=dict)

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
        }
        for run, fixture in zip(data["fixtures"], self.fixtures, strict=True):
            run["score"]["accuracy"] = fixture.score.accuracy
        return data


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


def run_fixture(truth: FixtureTruth, client: LLMClient, model: str, harness: Harness) -> FixtureRun:
    tb = _ingest(truth, harness.directory)
    timed = Timed(client)
    proposer = AgentProposer(
        timed,
        harness.taxonomy,
        harness.rules,
        harness.batch_size,
        harness.max_output_tokens,
        harness.prompt,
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
    )
    released = try_release(tb, mapping_decisions(truth, tb), harness.taxonomy)
    return FixtureRun(
        score=score,
        truth_outcome=truth.outcome.value,
        truth_gates_failed=tuple(sorted(f.gate for f in released.report.failures)),
        requests=result.requests,
        failures=tuple(f.kind.value for f in result.failures),
        usage=result.usage,
        cost_usd=cost_usd(model, result.usage),
        seconds=sum(timed.seconds),
    )


ClientFor = Callable[[FixtureTruth], LLMClient]
"""Gives the client for one fixture: the same model for all, or an oracle per fixture."""


def same_client(client: LLMClient) -> ClientFor:
    return lambda _truth: client


def oracle_per_fixture(truth: FixtureTruth) -> LLMClient:
    return OracleClient(truth.mappings)


def run_evals(
    client_for: ClientFor,
    client_name: str,
    model: str,
    settings: Settings | None = None,
    directory: Path | None = None,
) -> EvalReport:
    s = settings or get_settings()
    taxonomy = load_framework("ifrs_full", s)
    rules = ChartRules.load(taxonomy, settings=s)
    folder = directory if directory is not None else s.synthetic_dir
    paths = discover_truths(folder, s)
    truths = [load_truth(p) for p in paths]
    for truth in truths:
        check_against_taxonomy(truth, taxonomy)
    chosen = evaluable(truths)
    harness = Harness(
        folder,
        taxonomy,
        rules,
        rare_lines(t.mappings for t in chosen),
        s.llm_batch_size,
        s.llm_max_output_tokens,
        default_prompt(taxonomy, s),
    )
    system = system_prompt(taxonomy, rules, harness.prompt)
    runs = [run_fixture(t, client_for(t), model, harness) for t in chosen]
    usage = sum((r.usage for r in runs), LLMUsage())
    costs = [r.cost_usd for r in runs]
    return EvalReport(
        client=client_name,
        model=model,
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        git_commit=git_commit(),
        taxonomy=f"{taxonomy.framework} {taxonomy.version}",
        prompt_sha256=hashlib.sha256(system.encode("utf-8")).hexdigest(),
        prompt_version=PROMPT_VERSION,
        dataset_sha256=dataset_hash(paths),
        fixtures=tuple(runs),
        totals=totals([r.score for r in runs]),
        total_usage=usage,
        total_cost_usd=None if any(c is None for c in costs) else sum(c for c in costs if c),
        total_seconds=sum(r.seconds for r in runs),
        settings={
            "llm_batch_size": s.llm_batch_size,
            "llm_max_output_tokens": s.llm_max_output_tokens,
            "auto_pass_confidence": s.auto_pass_confidence,
            "material_share": str(s.material_share),
        },
    )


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auditor-ai-eval", description="Evaluate the mapping agent on the synthetic set."
    )
    parser.add_argument("--client", choices=["oracle", "anthropic", "local"], default="oracle")
    parser.add_argument(
        "--base-url", default="http://localhost:11434/v1", help="local: OpenAI-compatible endpoint"
    )
    parser.add_argument("--model", help="local: model name; anthropic: overrides the setting")
    parser.add_argument(
        "--out",
        type=Path,
        help="write the JSON report here (default: evals/results/<client>-<time>.json)",
    )
    return parser


def main(
    argv: Sequence[str] | None = None, out: TextIO = sys.stdout, err: TextIO = sys.stderr
) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    client_for: ClientFor
    if args.client == "oracle":
        client_for, model = oracle_per_fixture, "oracle"
    elif args.client == "local":
        if not args.model:
            print("error: --client local needs --model", file=err)
            return EXIT_USAGE
        client_for = same_client(OpenAICompatibleClient(args.base_url, args.model))
        model = args.model
    else:
        # Imported here because loading the SDK costs seconds and most runs never need it.
        from auditor_ai.mapping.anthropic_client import AnthropicClient  # noqa: PLC0415

        try:
            adapter = AnthropicClient.from_settings(settings)
        except LLMError as exc:
            print(f"error: {exc}", file=err)
            return EXIT_USAGE
        if args.model:
            adapter = AnthropicClient(
                adapter.sdk, args.model, adapter.effort, adapter.max_output_tokens
            )
        client_for, model = same_client(adapter), adapter.model
    try:
        report = run_evals(client_for, args.client, model, settings)
    except PromptError as exc:
        print(f"error: {exc}", file=err)
        return EXIT_USAGE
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
    return EXIT_UNDETECTED if report.totals.undetected_errors else EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
