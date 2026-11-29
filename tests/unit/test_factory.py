"""Unit tests for the client factory: one place turns ``Settings.llm_backend`` into a client."""

import subprocess
import sys
from typing import Any

import pytest

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping import LLMError, LLMErrorKind, LLMReply, LLMRequest, LLMUsage, LocalClient
from auditor_ai.mapping import anthropic_client as adapter_module
from auditor_ai.mapping.factory import make_llm_client


def settings(**env: str) -> Settings:
    return Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_backend_none_is_refused_naming_the_variable() -> None:
    with pytest.raises(LLMError) as exc_info:
        make_llm_client(settings())
    assert exc_info.value.kind is LLMErrorKind.DISABLED
    assert "AUDITOR_AI_LLM_BACKEND=local" in str(exc_info.value)
    assert "synthetic data only" in str(exc_info.value)


def test_backend_local_builds_the_local_client_from_settings() -> None:
    client = make_llm_client(
        settings(
            llm_backend="local",
            local_llm_model="qwen2.5:7b-instruct",
            local_llm_base_url="http://192.168.1.20:11434/v1",
            local_llm_api="ollama",
        )
    )
    assert client == LocalClient(  # 900 s: the local default since increment 7 (was 300)
        "http://192.168.1.20:11434/v1", "qwen2.5:7b-instruct", 900.0, 8000, "ollama"
    )


def test_backend_local_without_a_model_names_the_variable() -> None:
    with pytest.raises(LLMError, match="AUDITOR_AI_LOCAL_LLM_MODEL"):
        make_llm_client(settings(llm_backend="local"))


def test_backend_local_refuses_a_non_local_host() -> None:
    with pytest.raises(LLMError, match="not local"):
        make_llm_client(
            settings(
                llm_backend="local",
                local_llm_model="m",
                local_llm_base_url="https://api.openai.com",
            )
        )


def test_backend_anthropic_without_the_cloud_switch_is_the_existing_refusal() -> None:
    with pytest.raises(LLMError) as exc_info:
        make_llm_client(settings(llm_backend="anthropic"))
    assert exc_info.value.kind is LLMErrorKind.DISABLED
    assert "AUDITOR_AI_CLOUD_LLM_ENABLED" in str(exc_info.value)


def test_backend_anthropic_goes_through_the_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeAdapter:
        def complete(self, request: LLMRequest) -> LLMReply:
            return LLMReply("{}", "fake", LLMUsage())

    seen: list[Any] = []

    def fake_from_settings(cls: Any, s: Any = None) -> FakeAdapter:
        seen.append(s)
        return FakeAdapter()

    monkeypatch.setattr(
        adapter_module.AnthropicClient, "from_settings", classmethod(fake_from_settings)
    )
    s = settings(llm_backend="anthropic")
    assert isinstance(make_llm_client(s), FakeAdapter)
    assert seen == [s]  # the settings given are the settings used, not get_settings()


def test_the_default_settings_are_used_when_none_are_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "m")
    get_settings.cache_clear()
    try:
        assert isinstance(make_llm_client(), LocalClient)
    finally:
        get_settings.cache_clear()


def test_importing_the_factory_does_not_load_the_sdk() -> None:
    """The SDK costs seconds to import; only the anthropic branch may pay it."""
    code = (
        "import sys, auditor_ai.mapping.factory; sys.exit(1 if 'anthropic' in sys.modules else 0)"
    )
    completed = subprocess.run(  # noqa: S603 (fixed interpreter, fixed code)
        [sys.executable, "-c", code], check=False, capture_output=True, text=True
    )
    assert completed.returncode == 0, completed.stderr
