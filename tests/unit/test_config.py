"""Unit tests for centralised settings."""

import pytest
from pydantic import ValidationError

from auditor_ai.config import Settings, get_settings


def test_defaults_load_without_env_file() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_name  # defined in exactly one place: auditor_ai.config
    assert settings.environment == "dev"
    assert settings.llm_api_key is None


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
