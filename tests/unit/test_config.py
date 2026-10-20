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
