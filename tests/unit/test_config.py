"""Unit tests for centralised settings."""

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from auditor_ai.config import Settings, get_settings


def test_defaults_load_without_env_file() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_name  # defined in exactly one place: auditor_ai.config
    assert settings.environment == "dev"
    assert settings.llm_api_key is None
    assert settings.taxonomy_dir == Path("taxonomies")
    assert settings.chart_rules == "lebanese"
    assert settings.synthetic_dir == Path("data/synthetic")


def test_env_vars_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_ENVIRONMENT", "test")
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "DEBUG")
    settings = Settings(_env_file=None)
    assert settings.environment == "test"
    assert settings.log_level == "DEBUG"


def test_invalid_environment_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_ENVIRONMENT", "staging")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_secret_is_not_exposed_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_API_KEY", "sk-test-not-a-real-key")
    settings = Settings(_env_file=None)
    assert "sk-test-not-a-real-key" not in repr(settings)
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "sk-test-not-a-real-key"


def test_get_settings_is_cached() -> None:
    get_settings.cache_clear()
    assert get_settings() is get_settings()


def test_threshold_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.auto_pass_confidence == 0.90
    assert settings.material_share == Decimal("0.05")
    assert settings.yoy_change_threshold == Decimal("0.25")


def test_thresholds_can_be_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_MATERIAL_SHARE", "0.10")
    monkeypatch.setenv("AUDITOR_AI_YOY_CHANGE_THRESHOLD", "0.5")
    settings = Settings(_env_file=None)
    assert settings.material_share == Decimal("0.10")
    assert settings.yoy_change_threshold == Decimal("0.5")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUDITOR_AI_AUTO_PASS_CONFIDENCE", "1.5"),
        ("AUDITOR_AI_AUTO_PASS_CONFIDENCE", "-0.1"),
        ("AUDITOR_AI_MATERIAL_SHARE", "0"),
        ("AUDITOR_AI_MATERIAL_SHARE", "5"),
        ("AUDITOR_AI_YOY_CHANGE_THRESHOLD", "0"),
        ("AUDITOR_AI_YOY_CHANGE_THRESHOLD", "abc"),
    ],
)
def test_out_of_range_thresholds_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_local_model_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.llm_backend == "none"
    assert settings.local_llm_base_url == "http://127.0.0.1:11434/v1"
    assert settings.local_llm_model is None  # no default: fail closed
    assert settings.local_llm_timeout_seconds == 900.0  # was 300: too short on a CPU (inc. 7)
    assert settings.local_llm_api == "openai"
    assert settings.eval_machine == "unspecified"


def test_the_local_model_gets_smaller_requests_unless_the_batch_size_is_set() -> None:
    """Increment 7, step 7: 40 accounts per request and 300 s failed on a CPU. With the local
    model the default is 10 accounts per request; every other backend keeps 40; an explicit
    AUDITOR_AI_LLM_BATCH_SIZE wins whatever the backend."""
    assert Settings(_env_file=None).agent_batch_size == 40  # backend none: unchanged
    assert Settings(_env_file=None, llm_backend="anthropic").agent_batch_size == 40
    assert Settings(_env_file=None, llm_backend="anthropic").llm_batch_size == 40
    local = Settings(_env_file=None, llm_backend="local")
    assert local.agent_batch_size == 10
    assert local.llm_batch_size == 40  # the general setting itself is untouched (the eval reads it)
    assert Settings(_env_file=None, llm_backend="local", llm_batch_size=25).agent_batch_size == 25
    assert Settings(_env_file=None, llm_backend="local", llm_batch_size=40).agent_batch_size == 40
    smaller = Settings(_env_file=None, llm_backend="local", local_llm_batch_size=5)
    assert smaller.agent_batch_size == 5
    assert Settings(_env_file=None, local_llm_batch_size=5).agent_batch_size == 40  # not local


def test_the_batch_size_from_the_environment_wins_for_the_local_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
    assert Settings(_env_file=None).agent_batch_size == 10
    monkeypatch.setenv("AUDITOR_AI_LLM_BATCH_SIZE", "7")
    assert Settings(_env_file=None).agent_batch_size == 7
    monkeypatch.delenv("AUDITOR_AI_LLM_BATCH_SIZE")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_BATCH_SIZE", "3")
    assert Settings(_env_file=None).agent_batch_size == 3


def test_the_local_defaults_finish_a_request_inside_the_timeout_at_the_recorded_speed() -> None:
    """The seconds come from docs/eval-results.md (qwen2.5:7b-instruct on a CPU): the slower
    of its two full runs took 236.92 s at the 95th percentile for a request of up to 10
    accounts; the 14B model's slowest request took 462 s. The old defaults (40 accounts,
    300 s) could not finish one request at the average speed of 12.4 s per account."""
    text = (Path(__file__).parents[2] / "docs" / "eval-results.md").read_text(encoding="utf-8")
    assert "110.56 / 236.92 (14 batches of up to 10)" in text  # the recorded p50 / p95
    assert "1,353 s for 109 accounts" in text
    assert "max 462 s per batch" in text
    p95_per_account = 236.92 / 10
    average_per_account = 1353 / 109
    local = Settings(_env_file=None, llm_backend="local")
    one_request = local.agent_batch_size * p95_per_account
    assert one_request < local.local_llm_timeout_seconds
    assert local.local_llm_timeout_seconds / one_request > 3  # room for a slower machine
    assert local.local_llm_timeout_seconds > 462  # the slowest request ever recorded
    assert 40 * average_per_account > 300  # why the old defaults produced no suggestion


def test_local_fields_load_from_a_dotenv_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "AUDITOR_AI_LLM_BACKEND=local\n"
        "AUDITOR_AI_LOCAL_LLM_BASE_URL=http://192.168.1.20:11434/v1\n"
        "AUDITOR_AI_LOCAL_LLM_MODEL=qwen2.5:7b-instruct\n"
        "AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS=45\n"
        "AUDITOR_AI_LOCAL_LLM_API=ollama\n"
        "AUDITOR_AI_EVAL_MACHINE=laptop, 32 GB, CPU\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env)
    assert settings.llm_backend == "local"
    assert settings.local_llm_base_url == "http://192.168.1.20:11434/v1"
    assert settings.local_llm_model == "qwen2.5:7b-instruct"
    assert settings.local_llm_timeout_seconds == 45.0
    assert settings.local_llm_api == "ollama"
    assert settings.eval_machine == "laptop, 32 GB, CPU"


def test_local_timeout_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS", "12")
    assert Settings(_env_file=None).local_llm_timeout_seconds == 12.0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUDITOR_AI_LLM_BACKEND", "openai"),
        ("AUDITOR_AI_LOCAL_LLM_API", "vllm"),
        ("AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS", "0"),
    ],
)
def test_unknown_backend_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_a_dotenv_selecting_the_local_backend_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The suite never reads the developer's ``.env``: with one in the working directory that
    selects the local backend and a model, the settings are still the defaults (FINDING-3 of
    obs-log: three tests once built a real client from it and sent the fixture to the model)."""
    (tmp_path / ".env").write_text(
        "AUDITOR_AI_LLM_BACKEND=local\nAUDITOR_AI_LOCAL_LLM_MODEL=qwen2.5:7b-instruct\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    assert get_settings().llm_backend == "none"
    assert get_settings().local_llm_model is None
    assert Settings().llm_backend == "none"


def test_fairly_sure_threshold_defaults_and_must_stay_below_sure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The page's three words (increment 6): "Sure" at the auto-pass threshold, "Fairly sure" at
    this one, "Unsure" below. 0.70 is a placeholder until the firm confirms it."""
    assert Settings(_env_file=None).fairly_sure_confidence == 0.70
    monkeypatch.setenv("AUDITOR_AI_FAIRLY_SURE_CONFIDENCE", "0.6")
    assert Settings(_env_file=None).fairly_sure_confidence == 0.6
    with pytest.raises(ValidationError, match="fairly_sure"):
        Settings(_env_file=None, fairly_sure_confidence=0.95)  # above the auto-pass 0.90
    with pytest.raises(ValidationError, match="fairly_sure"):
        Settings(_env_file=None, auto_pass_confidence=0.5)  # now below the fairly-sure 0.70
