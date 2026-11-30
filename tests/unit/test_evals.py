"""Unit tests for the evaluation package: metrics, clients, and the runner on the synthetic set."""

import io
import json
import shutil
import urllib.error
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import AccountRef, MappingDecision, MappingSource, MappingStatus
from auditor_ai.evals import (
    EvalReport,
    FixtureRun,
    OpenAICompatibleClient,
    OracleClient,
    cost_usd,
    rare_lines,
    run_evals,
    score_fixture,
    totals,
)
from auditor_ai.evals import runner as runner_module
from auditor_ai.evals.clients import PRICES_PER_MILLION, Timed
from auditor_ai.evals.metrics import Calibration, bucket
from auditor_ai.evals.runner import (
    EXIT_OK,
    EXIT_UNDETECTED,
    EXIT_USAGE,
    dataset_hash,
    git_commit,
    main,
    oracle_per_fixture,
    print_summary,
    same_client,
)
from auditor_ai.mapping import (
    FIRST_SIGHT_FLAG,
    PROMPT_VERSION,
    LLMError,
    LLMErrorKind,
    LLMReply,
    LLMRequest,
    LLMUsage,
    response_schema,
)
from auditor_ai.mapping import anthropic_client as adapter_module
from auditor_ai.mapping import local_client as clients_module  # the opener lives here now
from auditor_ai.taxonomy import load_framework

FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"


@pytest.fixture(autouse=True)
def error_files_go_to_a_scratch_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The command writes a per-account error file for a synthetic dataset (increment 8); a
    test run with a fake model must never overwrite the committed one."""
    monkeypatch.setattr(runner_module, "ERRORS_DIR", tmp_path / "errors")


REQUEST = LLMRequest(
    "system", json.dumps({"accounts": [{"code": "512", "name": "Bank"}]}), {"type": "object"}
)


def decision(
    code: str, line: str, confidence: float = 0.95, flags: tuple[str, ...] = (FIRST_SIGHT_FLAG,)
) -> MappingDecision:
    status = MappingStatus.NEEDS_REVIEW if flags else MappingStatus.AUTO_PASSED
    return MappingDecision(
        account=AccountRef(code=code, name=f"account {code}"),
        target_line_id=line,
        confidence=confidence,
        rationale="r",
        source=MappingSource.AGENT,
        status=status,
        flags=flags,
    )


# --- Metrics ----------------------------------------------------------------------------


def test_rare_lines_count_across_fixtures() -> None:
    rare = rare_lines([{"1": "a", "2": "a", "3": "b"}, {"4": "a", "5": "c"}])
    assert rare == {"b", "c"}  # a has 3 accounts, b and c have 1


@pytest.mark.parametrize(
    ("confidence", "name"),
    [(0.0, "0.0-0.5"), (0.49, "0.0-0.5"), (0.5, "0.5-0.7"), (0.9, "0.9-1.0"), (1.0, "0.9-1.0")],
)
def test_confidence_buckets(confidence: float, name: str) -> None:
    assert bucket(confidence) == name


def test_score_counts_correct_rare_reviewed_and_undetected() -> None:
    truth = {"512": "sofp.cash", "701": "pl.revenue", "641": "pl.admin", "999": "pl.other"}
    acceptable = {"641": ("pl.cost_of_sales",)}
    triaged = [
        decision("512", "sofp.cash", 0.95),  # correct, reviewed only for first sight
        decision("701", "sofp.cash", 0.95),  # wrong and nothing but first sight: undetected
        decision(
            "641", "pl.cost_of_sales", 0.6, (FIRST_SIGHT_FLAG, "low confidence (0.60)")
        ),  # acceptable
        # 999: no proposal
    ]
    score = score_fixture(
        "demo", truth, acceptable, triaged, rare=frozenset({"pl.other", "pl.admin"})
    )
    assert score.accounts == 4
    assert score.proposed == 3
    assert score.correct == 2
    assert score.accuracy == 0.5
    assert score.rare_accounts == 2
    assert score.rare_correct == 1  # 641 counts as correct via acceptable
    assert score.reviewed == 3
    assert score.reviewed_for_cause == 1
    assert score.undetected_errors == 1
    assert score.unproposed == 1
    assert score.calibration.counts == {"0.9-1.0": 2, "0.5-0.7": 1}
    assert score.calibration.accuracy() == {"0.9-1.0": 0.5, "0.5-0.7": 1.0}


def test_wrong_proposal_flagged_for_cause_is_not_undetected() -> None:
    triaged = [
        decision(
            "701",
            "sofp.cash",
            1.0,
            (FIRST_SIGHT_FLAG, "RULE: class 7 account cannot map to 'sofp.cash'"),
        )
    ]
    score = score_fixture("demo", {"701": "pl.revenue"}, {}, triaged, frozenset())
    assert score.undetected_errors == 0
    assert score.reviewed_for_cause == 1


def test_auto_passed_wrong_proposal_without_flags_is_undetected() -> None:
    triaged = [decision("701", "sofp.cash", 1.0, ())]
    score = score_fixture("demo", {"701": "pl.revenue"}, {}, triaged, frozenset())
    assert score.undetected_errors == 1
    assert score.reviewed == 0


def test_totals_sum_fixtures_and_rates() -> None:
    a = score_fixture("a", {"1": "x"}, {}, [decision("1", "x")], frozenset())
    b = score_fixture(
        "b", {"2": "y", "3": "y"}, {}, [decision("2", "z", 0.3, ())], frozenset({"y"})
    )
    t = totals([a, b])
    assert (t.fixtures, t.accounts, t.proposed, t.correct) == (2, 3, 2, 1)
    assert t.accuracy == pytest.approx(1 / 3)
    assert t.rare_accounts == 2
    assert t.rare_accuracy == 0.0
    assert t.review_rate == 0.5
    assert t.review_rate_for_cause == 0.0
    assert t.undetected_errors == 1
    assert t.unproposed == 1
    assert t.calibration.accuracy() == {"0.9-1.0": 1.0, "0.0-0.5": 0.0}


def test_a_held_out_fixture_is_counted_only_in_its_bucket() -> None:
    dev = score_fixture(
        "a", {"1": "x", "2": "x"}, {}, [decision("1", "x"), decision("2", "y")], frozenset()
    )
    held = score_fixture("b", {"3": "x"}, {}, [decision("3", "x")], frozenset(), split="held_out")
    assert (dev.split, held.split) == ("dev", "held_out")
    t = totals([dev, held])
    assert t.split_accounts == {"dev": 2, "held_out": 1}
    assert t.split_correct == {"dev": 1, "held_out": 1}
    assert t.accuracy_by_split() == {"dev": 0.5, "held_out": 1.0}
    assert t.accuracy == pytest.approx(2 / 3)  # the overall figure still counts every account


def test_empty_totals_have_no_rates() -> None:
    t = totals([])
    assert t.accuracy is None
    assert t.rare_accuracy is None
    assert t.review_rate is None
    assert t.review_rate_for_cause is None
    assert Calibration().accuracy() == {}


# --- Clients ------------------------------------------------------------------------------


def test_cost_from_prices() -> None:
    usage = LLMUsage(
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=500_000,
        cache_write_tokens=0,
    )
    assert cost_usd("claude-opus-5-5", usage) == Decimal("6.10")
    # Fable 5.2 at 8 / 40 / 0.20 / 10 per million: the same usage, priced from its own row.
    assert PRICES_PER_MILLION["claude-fable-5-2"].input == Decimal("8")
    assert PRICES_PER_MILLION["claude-fable-5-2"].output == Decimal("40")
    assert cost_usd("claude-fable-5-2", usage) == Decimal("12.10")  # 8 + 4 + 0.10
    assert cost_usd("oracle", usage) == Decimal("0")
    assert cost_usd("unknown-model", usage) is None


def test_oracle_answers_from_truth() -> None:
    oracle = OracleClient({"512": "sofp.cash_and_cash_equivalents"})
    reply = oracle.complete(REQUEST)
    assert json.loads(reply.text) == {
        "mappings": [
            {
                "code": "512",
                "abstain": False,
                "line_id": "sofp.cash_and_cash_equivalents",
                "confidence": 1.0,
                "rationale": "ground truth",
            }
        ]
    }
    assert reply.model == "oracle"
    assert reply.usage == LLMUsage()
    assert oracle.requests == 1


def test_timed_records_seconds_even_on_failure() -> None:
    class Failing:
        def complete(self, request: LLMRequest) -> LLMReply:
            raise LLMError(LLMErrorKind.TIMEOUT)

    timed = Timed(Failing())
    with pytest.raises(LLMError):
        timed.complete(REQUEST)
    assert len(timed.seconds) == 1
    assert timed.seconds[0] >= 0


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        pass


def local_client(
    monkeypatch: pytest.MonkeyPatch, outcome: Any
) -> tuple[OpenAICompatibleClient, list[Any]]:
    calls: list[Any] = []

    class FakeOpener:
        def open(self, http: Any, timeout: float) -> FakeResponse:
            calls.append((http, timeout))
            if isinstance(outcome, Exception):
                raise outcome
            return FakeResponse(json.dumps(outcome).encode("utf-8"))

    monkeypatch.setattr(clients_module, "_HTTP_ONLY", FakeOpener())
    return OpenAICompatibleClient("http://localhost:11434/v1/", "qwen3", timeout_seconds=7.5), calls


def test_local_client_request_and_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "model": "qwen3:8b",
        "choices": [{"message": {"content": '{"mappings": []}'}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 9},
    }
    client, calls = local_client(monkeypatch, body)
    reply = client.complete(REQUEST)
    ((http, timeout),) = calls
    assert http.full_url == "http://localhost:11434/v1/chat/completions"
    assert timeout == 7.5
    sent = json.loads(http.data.decode("utf-8"))
    assert sent["model"] == "qwen3"
    assert sent["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": REQUEST.user},
    ]
    assert sent["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert sent["temperature"] == 0
    assert reply.text == '{"mappings": []}'
    assert reply.model == "qwen3:8b"
    assert reply.usage == LLMUsage(50, 9, 0, 0)


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (urllib.error.HTTPError("u", 500, "boom", {}, None), LLMErrorKind.SERVER_ERROR),  # type: ignore[arg-type]
        (urllib.error.HTTPError("u", 404, "nope", {}, None), LLMErrorKind.CLIENT_ERROR),  # type: ignore[arg-type]
        (TimeoutError(), LLMErrorKind.TIMEOUT),
        (urllib.error.URLError("refused"), LLMErrorKind.CONNECTION),
        (ConnectionResetError(), LLMErrorKind.CONNECTION),
        ({"choices": []}, LLMErrorKind.SCHEMA),
        ({"choices": [{"message": {"content": None}}]}, LLMErrorKind.INVALID_JSON),
        (
            {"choices": [{"message": {"content": "{}"}, "finish_reason": "length"}]},
            LLMErrorKind.TRUNCATED,
        ),
    ],
)
def test_local_client_failures_become_kinds(
    monkeypatch: pytest.MonkeyPatch, outcome: Any, kind: LLMErrorKind
) -> None:
    client, _ = local_client(monkeypatch, outcome)
    with pytest.raises(LLMError) as exc_info:
        client.complete(REQUEST)
    assert exc_info.value.kind is kind


def test_local_client_rejects_non_json_body(monkeypatch: pytest.MonkeyPatch) -> None:
    class HtmlOpener:
        def open(self, http: Any, timeout: float) -> FakeResponse:
            return FakeResponse(b"<html>")

    monkeypatch.setattr(clients_module, "_HTTP_ONLY", HtmlOpener())
    with pytest.raises(LLMError) as exc_info:
        OpenAICompatibleClient("http://localhost:1", "m").complete(REQUEST)
    assert exc_info.value.kind is LLMErrorKind.INVALID_JSON


# --- The runner on the real synthetic set ---------------------------------------------------


def test_oracle_scores_perfectly_on_the_synthetic_set() -> None:
    report = run_evals(oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None))
    t = report.totals
    assert t.fixtures >= 10
    assert t.accuracy == 1.0
    assert t.rare_accuracy == 1.0
    assert t.undetected_errors == 0
    assert t.unproposed == 0
    assert t.review_rate == 1.0  # every agent proposal is reviewed on first sight
    assert t.review_rate_for_cause is not None
    assert t.review_rate_for_cause < 1.0
    assert report.total_usage == LLMUsage()
    assert report.total_cost_usd == Decimal("0")
    assert report.taxonomy.startswith("ifrs_full ")
    assert len(report.prompt_sha256) == 64
    assert report.prompt_version == PROMPT_VERSION
    written = report.to_dict()
    assert written["prompt_version"] == PROMPT_VERSION
    assert written["prompt_sha256"] == report.prompt_sha256
    assert len(report.dataset_sha256) == 64
    names = {f.score.name for f in report.fixtures}
    assert "tb_small_usd" in names
    assert "tb_unbalanced" not in names  # an ingest-error fixture is not evaluable
    blocked = {f.score.name: f.truth_gates_failed for f in report.fixtures if f.truth_gates_failed}
    # Two currencies are refused by design (ADR 0004); the wrong-mapping fixture feeds a
    # deliberately wrong untriaged proposal. 2025 releases: without a prior year, yoy skips.
    assert set(blocked) == {"tb_lbp_usd_two_currency", "tb_wrong_mapping"}
    data = report.to_dict()
    assert data["totals"]["accuracy"] == 1.0
    assert data["fixtures"][0]["score"]["accuracy"] == 1.0
    json.dumps(data)  # serialisable
    # The held-out bucket: the two fixtures marked `split: "held_out"`, scored apart from dev.
    held_out = {f.score.name for f in report.fixtures if f.score.split == "held_out"}
    assert held_out == {"tb_ar_mixed_usd", "tb_xlsx_numeric_codes"}
    assert set(t.split_accounts) == {"dev", "held_out"}
    assert sum(t.split_accounts.values()) == t.accounts
    assert data["totals"]["accuracy_by_split"] == {"dev": 1.0, "held_out": 1.0}


def test_a_wrong_model_is_scored_and_detected() -> None:
    class AlwaysCash:
        def complete(self, request: LLMRequest) -> LLMReply:
            accounts = json.loads(request.user)["accounts"]
            mappings = [
                {
                    "code": a["code"],
                    "abstain": False,
                    "line_id": "sofp.cash_and_cash_equivalents",
                    "confidence": 0.99,
                    "rationale": "cash",
                }
                for a in accounts
            ]
            return LLMReply(
                json.dumps({"mappings": mappings}), "always-cash", LLMUsage(10, 2, 0, 0)
            )

    report = run_evals(same_client(AlwaysCash()), "fake", "always-cash", Settings(_env_file=None))
    t = report.totals
    assert t.accuracy is not None
    assert 0 < t.accuracy < 0.5
    assert t.review_rate_for_cause is not None
    assert t.review_rate_for_cause > 0.5  # chart rules catch most of it
    assert t.undetected_errors > 0  # a class 4 receivable mapped to cash passes the chart rule
    assert report.total_cost_usd is None  # unknown model, no guess
    assert report.total_usage.input_tokens == 10 * sum(f.requests for f in report.fixtures)


def test_dataset_hash_is_order_independent_and_content_sensitive(tmp_path: Path) -> None:
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_text("x", encoding="utf-8")
    b.write_text("y", encoding="utf-8")
    assert dataset_hash([a, b]) == dataset_hash([b, a])
    before = dataset_hash([a, b])
    b.write_text("z", encoding="utf-8")
    assert dataset_hash([a, b]) != before
    assert len(dataset_hash([a])) == 64


def test_git_commit_is_a_hash_or_none() -> None:
    commit = git_commit()
    assert commit is None or len(commit) == 40


# --- The command ------------------------------------------------------------------------------


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_command_writes_a_report(tmp_path: Path) -> None:
    target = tmp_path / "oracle.json"
    code, out, err = run("--client", "oracle", "--out", str(target))
    assert code == EXIT_OK, err
    assert "accuracy            100.0%" in out
    assert "undetected errors   0 (target 0)" in out
    assert f"Report written to {target}" in out
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["client"] == "oracle"
    assert data["totals"]["undetected_errors"] == 0


def test_command_default_report_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUDITOR_AI_SYNTHETIC_DIR", str(FIXTURES))
    monkeypatch.setenv("AUDITOR_AI_TAXONOMY_DIR", str(FIXTURES.parents[1] / "taxonomies"))
    get_settings.cache_clear()
    try:
        code, _, _ = run("--client", "oracle")
    finally:
        get_settings.cache_clear()
    assert code == EXIT_OK
    written = list((tmp_path / "evals" / "results").glob("oracle-*.json"))
    assert len(written) == 1


def test_local_without_any_model_exits_3(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUDITOR_AI_LOCAL_LLM_MODEL", raising=False)
    get_settings.cache_clear()
    try:
        code, _, err = run("--client", "local")
    finally:
        get_settings.cache_clear()
    assert code == EXIT_USAGE
    assert "--client local needs --model or AUDITOR_AI_LOCAL_LLM_MODEL" in err


def test_anthropic_is_refused_while_the_cloud_switch_is_off() -> None:
    code, _, err = run("--client", "anthropic")
    assert code == EXIT_USAGE
    assert "switched off" in err


def copy_taxonomies(tmp_path: Path) -> Path:
    target = tmp_path / "taxonomies"
    shutil.copytree(FIXTURES.parents[1] / "taxonomies", target)
    return target


def test_a_broken_prompt_file_exits_3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    taxonomies = copy_taxonomies(tmp_path)
    (taxonomies / "prompts" / "mapping.yaml").write_text("anchors: [\n", encoding="utf-8")
    monkeypatch.setenv("AUDITOR_AI_TAXONOMY_DIR", str(taxonomies))
    get_settings.cache_clear()
    try:
        code, out, err = run("--client", "oracle", "--out", str(tmp_path / "report.json"))
    finally:
        get_settings.cache_clear()
    assert code == EXIT_USAGE
    assert err.startswith("error: ")
    assert "mapping.yaml: not valid YAML" in err
    assert "Traceback" not in out + err
    assert not (tmp_path / "report.json").exists()


def test_run_evals_reads_the_prompt_from_the_configured_taxonomy_dir(tmp_path: Path) -> None:
    sentence = "Only a zebra would doubt this mapping."
    taxonomies = copy_taxonomies(tmp_path)
    prompt_file = taxonomies / "prompts" / "mapping.yaml"
    text = prompt_file.read_text(encoding="utf-8")
    marker = "      The name says what the line is"
    assert marker in text
    prompt_file.write_text(text.replace(marker, f"      {sentence}\n{marker}", 1), encoding="utf-8")
    seen: list[str] = []

    class Recording:
        def complete(self, request: LLMRequest) -> LLMReply:
            seen.append(request.system)
            return AlwaysAbstains().complete(request)

    report = run_evals(
        same_client(Recording()),
        "fake",
        "recording",
        Settings(_env_file=None, taxonomy_dir=taxonomies),
        FIXTURES,
    )
    assert seen
    assert all(sentence in system for system in seen)
    default = run_evals(oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None))
    assert report.prompt_sha256 != default.prompt_sha256


def test_undetected_errors_set_the_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class AlwaysCash:
        def complete(self, request: LLMRequest) -> LLMReply:
            accounts = json.loads(request.user)["accounts"]
            mappings = [
                {
                    "code": a["code"],
                    "abstain": False,
                    "line_id": "sofp.cash_and_cash_equivalents",
                    "confidence": 0.99,
                    "rationale": "c",
                }
                for a in accounts
            ]
            return LLMReply(json.dumps({"mappings": mappings}), "always-cash", LLMUsage())

    monkeypatch.setattr(runner_module, "oracle_per_fixture", lambda truth: AlwaysCash())
    code, out, _ = run("--client", "oracle", "--out", str(tmp_path / "r.json"))
    assert code == EXIT_UNDETECTED
    assert "undetected errors" in out


def test_local_client_rejects_other_url_schemes() -> None:
    with pytest.raises(LLMError) as exc_info:
        OpenAICompatibleClient("ftp://localhost/v1", "m").complete(REQUEST)
    assert exc_info.value.kind is LLMErrorKind.CLIENT_ERROR
    assert "http or https" in str(exc_info.value)


def test_git_commit_is_none_without_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_module.shutil, "which", lambda name: None)
    assert git_commit() is None


def test_command_runs_a_local_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class RefusingOpener:
        def open(self, http: Any, timeout: float) -> FakeResponse:
            raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(clients_module, "_HTTP_ONLY", RefusingOpener())
    target = tmp_path / "local.json"
    code, _, err = run("--client", "local", "--model", "qwen3", "--out", str(target))
    assert code == EXIT_OK, (
        err
    )  # every batch failed, so nothing was proposed and nothing undetected
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["client"] == "local"
    assert data["model"] == "qwen3"
    assert data["totals"]["unproposed"] == data["totals"]["accounts"]
    assert {kind for f in data["fixtures"] for kind in f["failures"]} == {"connection"}
    assert data["total_cost_usd"] == "0"  # a local model costs nothing, whatever its tag
    assert data["local_llm_api"] == "openai"
    assert data["machine"] == "unspecified"


@pytest.mark.parametrize("override", [None, "claude-haiku-5-5"])
def test_command_runs_the_cloud_adapter_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, override: str | None
) -> None:
    class FakeAdapter:
        def __init__(self, sdk: Any, model: str, effort: str, max_output_tokens: int) -> None:
            self.sdk, self.model, self.effort, self.max_output_tokens = (
                sdk,
                model,
                effort,
                max_output_tokens,
            )

        @classmethod
        def from_settings(cls, settings: Any = None) -> "FakeAdapter":
            return cls("stub-sdk", "claude-opus-5-5", "medium", 8000)

        def complete(self, request: LLMRequest) -> LLMReply:
            accounts = json.loads(request.user)["accounts"]
            mappings = [
                {
                    "code": a["code"],
                    "abstain": False,
                    "line_id": "pl.revenue",
                    "confidence": 0.8,
                    "rationale": "r",
                }
                for a in accounts
            ]
            return LLMReply(json.dumps({"mappings": mappings}), self.model, LLMUsage(100, 10, 0, 0))

    monkeypatch.setattr(adapter_module, "AnthropicClient", FakeAdapter)
    target = tmp_path / "cloud.json"
    argv = ["--client", "anthropic", "--out", str(target)]
    if override:
        argv += ["--model", override]
    code, out, _ = run(*argv)
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["model"] == (override or "claude-opus-5-5")  # the override reached the adapter
    assert data["total_cost_usd"] is not None  # a priced model
    assert code in (EXIT_OK, EXIT_UNDETECTED)
    assert "cost $" in out


def test_the_real_opener_cannot_open_file_urls() -> None:
    with pytest.raises(urllib.error.URLError, match="unknown url type"):
        clients_module._HTTP_ONLY.open("file:///etc/hosts", timeout=1)


def test_local_client_posts_a_schema_the_api_supports(
    monkeypatch: pytest.MonkeyPatch, api_schema_check: Any
) -> None:
    """Checked on the body as posted, inside the OpenAI strict-mode wrapper."""
    leaves = sorted(
        i for i, line in load_framework("ifrs_full").lines_by_id().items() if line.sign is not None
    )
    request = LLMRequest("s", "{}", response_schema(["512", "701"], leaves))
    body = {"choices": [{"message": {"content": '{"mappings": []}'}, "finish_reason": "stop"}]}
    client, calls = local_client(monkeypatch, body)
    client.complete(request)
    ((http, _),) = calls
    wrapper = json.loads(http.data.decode("utf-8"))["response_format"]["json_schema"]
    assert wrapper["strict"] is True
    assert wrapper["schema"] == request.schema  # posted verbatim
    api_schema_check(wrapper["schema"])


def test_a_truncated_local_answer_carries_its_real_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "length"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 8000},
    }
    client, _ = local_client(monkeypatch, body)
    with pytest.raises(LLMError) as exc_info:
        client.complete(REQUEST)
    assert exc_info.value.kind == LLMErrorKind.TRUNCATED
    assert exc_info.value.usage == LLMUsage(50, 8000, 0, 0)


# --- Abstentions are their own bucket -----------------------------------------------------------


def test_abstained_is_its_own_bucket_and_the_buckets_add_up() -> None:
    truth = {"1": "a", "2": "b", "3": "c", "4": "d"}
    triaged = [decision("1", "a", 0.95, ()), decision("2", "x", 0.95)]  # auto-passed, needs review
    score = score_fixture("demo", truth, {}, triaged, frozenset(), abstained={"3"})
    assert (score.auto_passed, score.needs_review, score.abstained, score.unproposed) == (
        1,
        1,
        1,
        1,
    )
    assert score.auto_passed + score.needs_review + score.abstained + score.unproposed == 4
    assert score.abstention_rate == 0.25
    assert score.review_load == 0.75  # needs review + abstained + unproposed, over accounts
    assert score.review_rate == 0.5  # unchanged: over proposals


def test_an_account_both_decided_and_abstained_fails_the_builder() -> None:
    with pytest.raises(ValueError, match="buckets"):
        score_fixture("demo", {"1": "a"}, {}, [decision("1", "a")], frozenset(), abstained={"1"})


def test_an_abstention_outside_the_truth_is_ignored() -> None:
    score = score_fixture("demo", {"1": "a"}, {}, [], frozenset(), abstained={"zzz"})
    assert (score.abstained, score.unproposed) == (0, 1)


def test_totals_carry_abstention_rate_and_review_load() -> None:
    a = score_fixture(
        "a", {"1": "x", "2": "x"}, {}, [decision("1", "x")], frozenset(), abstained={"2"}
    )
    b = score_fixture("b", {"3": "y"}, {}, [], frozenset())
    t = totals([a, b])
    assert (t.auto_passed, t.needs_review, t.abstained, t.unproposed, t.accounts) == (0, 1, 1, 1, 3)
    assert t.abstention_rate == pytest.approx(1 / 3)
    assert t.review_load == 1.0
    assert t.unproposed == 1  # still its own number
    assert totals([]).abstention_rate is None
    assert totals([]).review_load is None


class AlwaysAbstains:
    def complete(self, request: LLMRequest) -> LLMReply:
        accounts = json.loads(request.user)["accounts"]
        mappings = [
            {
                "code": a["code"],
                "rationale": "The name gives no information.",
                "abstain": True,
                "line_id": None,
                "confidence": 0.3,
            }
            for a in accounts
        ]
        return LLMReply(json.dumps({"mappings": mappings}), "fake", LLMUsage(10, 5, 0, 0))


def test_the_report_records_abstentions_as_their_own_field() -> None:
    report = run_evals(same_client(AlwaysAbstains()), "fake", "abstainer", Settings(_env_file=None))
    t = report.totals
    assert t.accounts == 111  # 109 until tb_subtotal_rows imported (ADR 0018)
    assert (t.auto_passed, t.needs_review, t.abstained, t.unproposed) == (0, 0, 111, 0)
    assert t.accuracy == 0.0
    assert t.abstention_rate == 1.0
    assert t.review_load == 1.0
    assert t.review_rate is None  # no proposals
    assert t.undetected_errors == 0
    written = report.to_dict()["totals"]
    assert written["abstained"] == 111
    assert written["abstention_rate"] == 1.0
    assert written["review_load"] == 1.0
    assert written["unproposed"] == 0


def test_summary_prints_abstained_review_load_and_unproposed_alone() -> None:
    report = run_evals(same_client(AlwaysAbstains()), "fake", "abstainer", Settings(_env_file=None))
    out = io.StringIO()
    print_summary(report, out)
    text = out.getvalue()
    assert "  abstained           100.0% (111/111)" in text
    assert "  review load         100.0%" in text
    assert "  unproposed          0" in text
    assert "  accuracy dev        0.0% (0/" in text
    assert "  accuracy held_out   0.0% (0/" in text


# --- Increment 4: Decimal cost, local settings, smoke, the prior-year row ------------------


def test_cost_is_decimal_never_float() -> None:
    usage = LLMUsage(1_000_000, 100_000, 500_000, 200_000)
    cost = cost_usd("claude-opus-5-5", usage)
    assert isinstance(cost, Decimal)
    assert cost == Decimal("4") + Decimal("2") + Decimal("0.10") + Decimal("1.0")
    assert cost_usd("local", LLMUsage(5, 5)) == Decimal("0")
    for price in PRICES_PER_MILLION.values():
        assert all(
            isinstance(getattr(price, f), Decimal)
            for f in ("input", "output", "cache_read", "cache_write")
        )
    for cls, name in ((FixtureRun, "cost_usd"), (EvalReport, "total_cost_usd")):
        assert "float" not in str(cls.__dataclass_fields__[name].type)
    report = run_evals(oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None))
    data = report.to_dict()
    assert data["total_cost_usd"] == "0"  # a string in the JSON, never a number
    assert data["fixtures"][0]["cost_usd"] == "0"
    json.dumps(data)


def test_report_records_local_api_and_machine() -> None:
    report = run_evals(
        oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None, eval_machine="test box")
    )
    assert report.local_llm_api is None
    assert report.machine == "test box"
    data = report.to_dict()
    assert data["local_llm_api"] is None
    assert data["machine"] == "test box"


class RefusingServer:
    """Records every URL and timeout it is asked for, then refuses the connection."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []

    def open(self, http: Any, timeout: float) -> FakeResponse:
        self.calls.append((http.full_url, timeout))
        raise urllib.error.URLError("connection refused")


def test_local_reads_the_model_and_url_from_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = RefusingServer()
    monkeypatch.setattr(clients_module, "_HTTP_ONLY", server)
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "qwen2.5:7b-instruct")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_BASE_URL", "http://10.0.0.5:8000/v1")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS", "9")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_API", "ollama")
    monkeypatch.setenv("AUDITOR_AI_EVAL_MACHINE", "test box")
    get_settings.cache_clear()
    target = tmp_path / "local.json"
    try:
        code, _, err = run("--client", "local", "--out", str(target))
    finally:
        get_settings.cache_clear()
    assert code == EXIT_OK, err
    assert server.calls
    assert all(call == ("http://10.0.0.5:8000/api/chat", 9.0) for call in server.calls)
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["model"] == "qwen2.5:7b-instruct"
    assert data["local_llm_api"] == "ollama"
    assert data["machine"] == "test box"
    assert data["total_cost_usd"] == "0"


def test_local_flags_override_the_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = RefusingServer()
    monkeypatch.setattr(clients_module, "_HTTP_ONLY", server)
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "from-settings")
    get_settings.cache_clear()
    target = tmp_path / "local.json"
    try:
        code, _, _ = run(
            "--client",
            "local",
            "--model",
            "flag",
            "--base-url",
            "http://127.0.0.1:1/v1",
            "--out",
            str(target),
        )
    finally:
        get_settings.cache_clear()
    assert code == EXIT_OK
    assert server.calls[0][0] == "http://127.0.0.1:1/v1/chat/completions"
    assert json.loads(target.read_text(encoding="utf-8"))["model"] == "flag"


class SmokeServer:
    """Answers the OpenAI shape for whatever accounts it is asked about, one request counted."""

    def __init__(self, valid: bool) -> None:
        self.valid = valid
        self.requests = 0

    def open(self, http: Any, timeout: float) -> FakeResponse:
        self.requests += 1
        sent = json.loads(http.data.decode("utf-8"))
        accounts = json.loads(sent["messages"][1]["content"])["accounts"]
        mappings: list[dict[str, Any]] = [
            {"code": a["code"], "line_id": "pl.revenue", "confidence": 0.7, "rationale": "r"}
            for a in accounts
        ]
        if self.valid:
            for m in mappings:
                m["abstain"] = False
        answer = {"message": {"content": json.dumps({"mappings": mappings})}}
        body = {
            "model": "qwen3:served",
            "choices": [answer | {"finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        }
        return FakeResponse(json.dumps(body).encode("utf-8"))


def test_smoke_reports_the_served_model_and_runs_no_eval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = SmokeServer(valid=True)
    monkeypatch.setattr(clients_module, "_HTTP_ONLY", server)
    target = tmp_path / "never.json"
    code, out, err = run("--client", "local", "--model", "qwen3", "--smoke", "--out", str(target))
    assert code == EXIT_OK, err
    assert server.requests == 1  # two accounts, one batch; the eval loop never ran
    assert "  served model        qwen3:served" in out
    assert f"  PROMPT_VERSION      {PROMPT_VERSION}" in out
    assert "  local_llm_api       openai" in out
    assert "  schema accepted     yes" in out
    assert "  latency             " in out
    assert not target.exists()


def test_smoke_stops_on_a_schema_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = SmokeServer(valid=False)
    monkeypatch.setattr(clients_module, "_HTTP_ONLY", server)
    target = tmp_path / "never.json"
    code, out, _ = run("--client", "local", "--model", "qwen3", "--smoke", "--out", str(target))
    assert code == EXIT_UNDETECTED
    assert server.requests == 1
    assert "  schema accepted     no (schema: field error(s): abstain (missing))" in out
    assert not target.exists()


def test_local_refuses_a_non_local_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    server = RefusingServer()
    monkeypatch.setattr(clients_module, "_HTTP_ONLY", server)
    code, _, err = run(
        "--client", "local", "--model", "m", "--base-url", "https://api.openai.com/v1"
    )
    assert code == EXIT_USAGE
    assert "api.openai.com is not local" in err
    assert server.calls == []


def test_smoke_needs_the_local_client() -> None:
    code, _, err = run("--client", "oracle", "--smoke")
    assert code == EXIT_USAGE
    assert "--smoke needs --client local" in err


def test_prior_year_row_is_reproducible(tmp_path: Path) -> None:
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    code, out, err = run("--client", "prior-year", "--out", str(first))
    assert code == EXIT_OK, err
    assert run("--client", "prior-year", "--out", str(second))[0] == EXIT_OK
    a = json.loads(first.read_text(encoding="utf-8"))
    b = json.loads(second.read_text(encoding="utf-8"))
    assert a["totals"] == b["totals"]
    assert a["client"] == a["model"] == "prior-year"
    t = a["totals"]
    assert t["fixtures"] == 1
    assert t["accounts"] > 1
    assert t["unproposed"] == 1  # the new bank loan has no prior-year mapping
    assert t["undetected_errors"] == 0
    assert a["total_usage"]["input_tokens"] == 0
    assert a["total_cost_usd"] == "0"
    assert a["fixtures"][0]["requests"] == 0
    assert a["prompt_version"] == "none"
    assert "Eval: prior-year (prior-year)" in out


# --- Observability: the report reuses the agent's RunMetrics (no second measurement) -----------


def test_the_report_takes_latency_and_tool_failures_from_the_batch_records() -> None:
    report = run_evals(oracle_per_fixture, "oracle", "oracle", Settings(_env_file=None))
    assert report.tool_failures == 0
    assert report.p50_latency_s is not None
    assert report.p95_latency_s is not None
    assert 0 <= report.p50_latency_s <= report.p95_latency_s
    for fixture in report.fixtures:
        assert len(fixture.batches) == fixture.requests
        assert fixture.seconds == sum(b.latency_s for b in fixture.batches)
        assert all(b.outcome == "ok" and b.backend == "oracle" for b in fixture.batches)
    data = report.to_dict()
    assert data["tool_failures"] == 0
    assert data["fixtures"][0]["batches"][0]["outcome"] == "ok"
    json.dumps(data)
    out = io.StringIO()
    print_summary(report, out)
    assert "  latency per batch   p50 " in out.getvalue()
    assert ", tool failures 0" in out.getvalue()


def test_a_timing_out_client_is_counted_as_tool_failures_and_unproposed() -> None:
    class TimesOut:
        def complete(self, request: LLMRequest) -> LLMReply:
            raise LLMError(LLMErrorKind.TIMEOUT)

    report = run_evals(same_client(TimesOut()), "fake", "slow", Settings(_env_file=None))
    requests = sum(f.requests for f in report.fixtures)
    assert requests > 0
    assert report.tool_failures == requests
    assert report.totals.unproposed == report.totals.accounts
    records = [b for f in report.fixtures for b in f.batches]
    assert all(b.outcome == "timeout" and b.retries == 0 for b in records)
    assert all(f.failures == ("timeout",) * f.requests for f in report.fixtures)
