"""Unit tests for the Anthropic SDK adapter, with a stubbed SDK. No network."""

from dataclasses import dataclass, field
from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.types import Message

from auditor_ai.config import Settings
from auditor_ai.mapping import LLMError, LLMErrorKind, LLMRequest, LLMUsage, response_schema
from auditor_ai.mapping.anthropic_client import AnthropicClient
from auditor_ai.taxonomy import load_framework

REQUEST = LLMRequest(
    system="You map accounts.",
    user='{"accounts": [{"code": "512", "name": "Bank"}]}',
    schema={"type": "object", "properties": {}, "additionalProperties": False},
)
HTTP_REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def message(**overrides: Any) -> Message:
    data: dict[str, Any] = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": '{"mappings": []}'}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 120,
            "output_tokens": 30,
            "cache_read_input_tokens": 100,
            "cache_creation_input_tokens": 0,
        },
    }
    data.update(overrides)
    return Message.model_validate(data)


@dataclass
class StubMessages:
    outcome: Any
    calls: list[dict[str, Any]] = field(default_factory=list)

    def create(self, **kwargs: Any) -> Message:
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        assert isinstance(self.outcome, Message)
        return self.outcome


@dataclass
class StubSDK:
    messages: StubMessages


def client(outcome: Any) -> tuple[AnthropicClient, StubMessages]:
    messages = StubMessages(outcome)
    sdk: Any = StubSDK(messages)
    return AnthropicClient(sdk, "claude-opus-5-5", "medium", 8000), messages


def status_error(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    response = httpx2.Response(status, request=HTTP_REQUEST)
    return cls("error", response=response, body=None)


# --- The request --------------------------------------------------------------------


def test_request_shape() -> None:
    adapter, messages = client(message())
    reply = adapter.complete(REQUEST)
    (call,) = messages.calls
    assert call["model"] == "claude-opus-5-5"
    assert call["max_tokens"] == 8000
    assert call["system"] == [
        {"type": "text", "text": REQUEST.system, "cache_control": {"type": "ephemeral"}}
    ]
    assert call["messages"] == [{"role": "user", "content": REQUEST.user}]
    assert call["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": REQUEST.schema},
    }
    assert set(call) == {"model", "max_tokens", "system", "messages", "output_config"}
    assert reply.text == '{"mappings": []}'
    assert reply.model == "claude-opus-5-5"
    assert reply.usage == LLMUsage(120, 30, 100, 0)


def test_account_names_are_only_in_the_user_message() -> None:
    adapter, messages = client(message())
    adapter.complete(REQUEST)
    (call,) = messages.calls
    assert "Bank" not in call["system"][0]["text"]
    assert "Bank" in call["messages"][0]["content"]


# --- Errors become kinds ------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "kind", "detail"),
    [
        (anthropic.APITimeoutError(request=HTTP_REQUEST), LLMErrorKind.TIMEOUT, ""),
        (anthropic.APIConnectionError(request=HTTP_REQUEST), LLMErrorKind.CONNECTION, ""),
        (status_error(anthropic.RateLimitError, 429), LLMErrorKind.RATE_LIMIT, "after the SDK"),
        (status_error(anthropic.InternalServerError, 500), LLMErrorKind.SERVER_ERROR, "HTTP 500"),
        (status_error(anthropic.InternalServerError, 503), LLMErrorKind.SERVER_ERROR, "HTTP 503"),
        (status_error(anthropic.BadRequestError, 400), LLMErrorKind.CLIENT_ERROR, "HTTP 400"),
        (status_error(anthropic.AuthenticationError, 401), LLMErrorKind.CLIENT_ERROR, "HTTP 401"),
    ],
)
def test_sdk_errors_become_llm_errors(error: Exception, kind: LLMErrorKind, detail: str) -> None:
    adapter, _ = client(error)
    with pytest.raises(LLMError) as exc_info:
        adapter.complete(REQUEST)
    assert exc_info.value.kind is kind
    assert detail in str(exc_info.value)
    assert exc_info.value.__cause__ is error


def test_error_messages_carry_no_prompt_text() -> None:
    adapter, _ = client(status_error(anthropic.BadRequestError, 400))
    with pytest.raises(LLMError) as exc_info:
        adapter.complete(REQUEST)
    assert "Bank" not in str(exc_info.value)


def test_refusal_is_reported_with_its_category() -> None:
    refused = message(
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "no"},
        content=[],
    )
    adapter, _ = client(refused)
    with pytest.raises(LLMError, match="refusal: category cyber"):
        adapter.complete(REQUEST)


def test_refusal_without_details() -> None:
    adapter, _ = client(message(stop_reason="refusal", content=[]))
    with pytest.raises(LLMError, match="refusal: category unknown"):
        adapter.complete(REQUEST)


def test_truncated_answer_is_an_error() -> None:
    adapter, _ = client(message(stop_reason="max_tokens"))
    with pytest.raises(LLMError, match="truncated"):
        adapter.complete(REQUEST)


def test_answer_without_text_is_an_error() -> None:
    adapter, _ = client(message(content=[]))
    with pytest.raises(LLMError, match="invalid_json: answer has no text block"):
        adapter.complete(REQUEST)


def test_missing_cache_counts_default_to_zero() -> None:
    adapter, _ = client(message(usage={"input_tokens": 5, "output_tokens": 1}))
    assert adapter.complete(REQUEST).usage == LLMUsage(5, 1, 0, 0)


# --- The cloud switch ---------------------------------------------------------------


def test_adapter_refuses_to_start_when_the_cloud_switch_is_off() -> None:
    settings = Settings(_env_file=None, llm_api_key="sk-test-not-a-real-key")
    assert settings.cloud_llm_enabled is False
    with pytest.raises(LLMError, match="disabled: the cloud model is switched off"):
        AnthropicClient.from_settings(settings)


def test_adapter_refuses_to_start_without_a_key() -> None:
    settings = Settings(_env_file=None, cloud_llm_enabled=True)
    with pytest.raises(LLMError, match="disabled: no API key configured"):
        AnthropicClient.from_settings(settings)


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_adapter_refuses_to_start_with_a_blank_key(blank: str) -> None:
    # An empty AUDITOR_AI_LLM_API_KEY= line in .env is no key, not a key to send.
    settings = Settings(_env_file=None, cloud_llm_enabled=True, llm_api_key=blank)
    with pytest.raises(LLMError, match="disabled: no API key configured"):
        AnthropicClient.from_settings(settings)


def test_adapter_builds_from_settings_when_enabled() -> None:
    settings = Settings(
        _env_file=None,
        cloud_llm_enabled=True,
        llm_api_key="sk-test-not-a-real-key",
        llm_model="claude-opus-5-5",
        llm_effort="high",
        llm_max_output_tokens=4096,
        llm_timeout_seconds=12.5,
        llm_max_retries=1,
    )
    adapter = AnthropicClient.from_settings(settings)
    assert adapter.model == "claude-opus-5-5"
    assert adapter.effort == "high"
    assert adapter.max_output_tokens == 4096
    assert isinstance(adapter.sdk, anthropic.Anthropic)
    assert adapter.sdk.max_retries == 1
    assert adapter.sdk.timeout == 12.5
    assert "sk-test-not-a-real-key" not in repr(adapter)


def test_posted_schema_uses_only_what_the_api_supports(api_schema_check: Any) -> None:
    """Checked on the schema as the adapter posts it, after any wrapping, not on the constant."""
    leaves = sorted(
        i for i, line in load_framework("ifrs_full").lines_by_id().items() if line.sign is not None
    )
    request = LLMRequest(system="s", user="{}", schema=response_schema(["512", "701"], leaves))
    adapter, messages = client(message())
    adapter.complete(request)
    (call,) = messages.calls
    posted = call["output_config"]["format"]["schema"]
    assert posted == request.schema  # posted verbatim: nothing is stripped on this path
    api_schema_check(posted)


# --- Usage survives a rejected answer; nothing is reported when nothing came back ----------


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (message(stop_reason="refusal", content=[]), LLMErrorKind.REFUSAL),
        (message(stop_reason="max_tokens"), LLMErrorKind.TRUNCATED),
        (message(content=[]), LLMErrorKind.INVALID_JSON),
    ],
    ids=["refusal", "truncated", "no-text-block"],
)
def test_a_rejected_answer_carries_its_real_usage(outcome: Message, kind: LLMErrorKind) -> None:
    adapter, _ = client(outcome)
    with pytest.raises(LLMError) as exc_info:
        adapter.complete(REQUEST)
    assert exc_info.value.kind == kind
    assert exc_info.value.usage == LLMUsage(120, 30, 100, 0)


@pytest.mark.parametrize(
    "outcome",
    [
        anthropic.APITimeoutError(request=HTTP_REQUEST),
        anthropic.APIConnectionError(request=HTTP_REQUEST),
        status_error(anthropic.RateLimitError, 429),
        status_error(anthropic.InternalServerError, 500),
        status_error(anthropic.BadRequestError, 400),
    ],
    ids=["timeout", "connection", "rate-limit", "server-error", "client-error"],
)
def test_an_sdk_failure_reports_no_usage_so_the_agent_charges_the_worst_case(
    outcome: Exception,
) -> None:
    adapter, _ = client(outcome)
    with pytest.raises(LLMError) as exc_info:
        adapter.complete(REQUEST)
    assert exc_info.value.usage is None


def test_thinking_tokens_are_kept_from_the_usage_breakdown() -> None:
    usage = {
        "input_tokens": 120,
        "output_tokens": 30,
        "cache_read_input_tokens": 100,
        "cache_creation_input_tokens": 0,
        "output_tokens_details": {"thinking_tokens": 12},
    }
    adapter, _ = client(message(usage=usage))
    assert adapter.complete(REQUEST).usage == LLMUsage(120, 30, 100, 0, thinking_tokens=12)
    adapter, _ = client(message())  # no breakdown in the reply
    assert adapter.complete(REQUEST).usage.thinking_tokens == 0


@pytest.mark.parametrize(
    ("category", "reported"),
    [
        ("cyber", "cyber"),
        ("reasoning_extraction", "reasoning_extraction"),
        ("", "unknown"),
        ("\x1b[31mAPPROVE\x1b[0m", "unknown"),
        ("Cyber Attack!", "unknown"),
    ],
    ids=["documented", "documented-underscore", "empty", "ansi", "free-text"],
)
def test_a_refusal_category_is_passed_on_only_as_an_identifier(
    category: str, reported: str
) -> None:
    """The category is API text. The installed SDK already pins it to a closed Literal, so
    the unexpected values are set after construction, as a future SDK with a wider type
    would deliver them: one lowercase identifier gets through, anything else is unknown."""
    refused = message(
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "x"},
        content=[],
    )
    assert refused.stop_details is not None
    refused.stop_details.category = category  # type: ignore[assignment]
    adapter, _ = client(refused)
    with pytest.raises(LLMError) as exc_info:
        adapter.complete(REQUEST)
    assert exc_info.value.detail == f"category {reported}"
    assert "\x1b" not in str(exc_info.value)
