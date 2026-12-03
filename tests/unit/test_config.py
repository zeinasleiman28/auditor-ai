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
    assert settings.local_llm_timeout_seconds == 300.0
    assert settings.local_llm_api == "openai"
    assert settings.eval_machine == "unspecified"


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


def test_sign_in_defaults_off_and_reads_its_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    defaults = Settings()
    assert defaults.auth_provider == "none"
    assert defaults.supabase_url is None
    assert defaults.supabase_anon_key is None
    assert defaults.auth_session_hours == 8
    monkeypatch.setenv("AUDITOR_AI_AUTH_PROVIDER", "supabase")
    monkeypatch.setenv("AUDITOR_AI_SUPABASE_URL", "https://abc.supabase.co")
    monkeypatch.setenv("AUDITOR_AI_SUPABASE_ANON_KEY", "anon-key-value")
    monkeypatch.setenv("AUDITOR_AI_AUTH_SESSION_HOURS", "4")
    configured = Settings()
    assert configured.auth_provider == "supabase"
    assert configured.auth_session_hours == 4
    assert "anon-key-value" not in repr(configured)


@pytest.mark.parametrize(
    ("name", "value"),
    [("AUDITOR_AI_AUTH_PROVIDER", "firebase"), ("AUDITOR_AI_AUTH_SESSION_HOURS", "25")],
)
def test_bad_sign_in_settings_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()
