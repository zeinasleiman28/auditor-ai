"""``LLMClient`` over the Anthropic SDK.

The adapter refuses to start unless ``Settings.cloud_llm_enabled`` is true and
an API key is set (principle 8: no client data to a cloud model until the
privacy design allows it). It sends the frozen system prompt with a cache
breakpoint, the accounts as the user message, and the batch's JSON schema as
the required output format, so the model cannot answer with a line id outside
the taxonomy. It adds no retries of its own: the SDK retries rate limits and
server errors ``max_retries`` times, and after that the batch fails.

SDK exceptions become ``LLMError`` kinds. The error message never carries the
request, the response or the key. Nothing here logs.
"""

import re
from dataclasses import dataclass
from typing import Literal

import anthropic
from anthropic.types import (
    JSONOutputFormatParam,
    MessageParam,
    OutputConfigParam,
    TextBlockParam,
)

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping.llm import LLMError, LLMErrorKind, LLMReply, LLMRequest, LLMUsage

_SERVER_ERROR = 500
"""First HTTP status that is the provider's fault, not the request's."""


@dataclass(frozen=True)
class AnthropicClient:
    """Completes requests through the Anthropic Messages API."""

    sdk: anthropic.Anthropic
    """The SDK client. Tests pass a stub exposing ``messages.create``."""
    model: str
    effort: Literal["low", "medium", "high", "xhigh", "max"]
    max_output_tokens: int

    @classmethod
    def from_settings(
        cls,
        settings: Settings | None = None,
        *,
        model_override: str | None = None,
        effort_override: Literal["low", "medium", "high", "xhigh", "max"] | None = None,
        max_output_tokens_override: int | None = None,
    ) -> "AnthropicClient":
        s = settings or get_settings()
        if not s.cloud_llm_enabled:
            raise LLMError(
                LLMErrorKind.DISABLED,
                "the cloud model is switched off (AUDITOR_AI_CLOUD_LLM_ENABLED); no client "
                "data leaves the machine until the privacy design allows it",
            )
        if s.llm_api_key is None or not s.llm_api_key.get_secret_value().strip():
            raise LLMError(LLMErrorKind.DISABLED, "no API key configured (AUDITOR_AI_LLM_API_KEY)")
        sdk = anthropic.Anthropic(
            api_key=s.llm_api_key.get_secret_value(),
            timeout=s.llm_timeout_seconds,
            max_retries=s.llm_max_retries,
        )
        return cls(
            sdk,
            model_override or s.llm_model,
            effort_override or s.llm_effort,
            max_output_tokens_override or s.llm_max_output_tokens,
        )

    def complete(self, request: LLMRequest) -> LLMReply:
        system = TextBlockParam(
            type="text", text=request.system, cache_control={"type": "ephemeral"}
        )
        user = MessageParam(role="user", content=request.user)
        output = OutputConfigParam(
            effort=self.effort,
            format=JSONOutputFormatParam(type="json_schema", schema=dict(request.schema)),
        )
        try:
            message = self.sdk.messages.create(
                model=self.model,
                max_tokens=self.max_output_tokens,
                system=[system],
                messages=[user],
                output_config=output,
            )
        except anthropic.APITimeoutError as exc:
            raise LLMError(LLMErrorKind.TIMEOUT) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(LLMErrorKind.CONNECTION) from exc
        except anthropic.RateLimitError as exc:
            raise LLMError(LLMErrorKind.RATE_LIMIT, "after the SDK's retries") from exc
        except anthropic.APIStatusError as exc:
            kind = (
                LLMErrorKind.SERVER_ERROR
                if exc.status_code >= _SERVER_ERROR
                else LLMErrorKind.CLIENT_ERROR
            )
            raise LLMError(kind, f"HTTP {exc.status_code}") from exc
        return _reply(message)


def _reply(message: anthropic.types.Message) -> LLMReply:
    # Usage first: a refused, truncated or unreadable answer was still billed, and the
    # error carries its usage so the agent records it before anything else is judged.
    usage = _usage(message.usage)
    if message.stop_reason == "refusal":
        raise LLMError(LLMErrorKind.REFUSAL, f"category {_category(message)}", usage)
    if message.stop_reason == "max_tokens":
        raise LLMError(LLMErrorKind.TRUNCATED, "answer hit the output token limit", usage)
    text = next((block.text for block in message.content if block.type == "text"), None)
    if text is None:
        raise LLMError(LLMErrorKind.INVALID_JSON, "answer has no text block", usage)
    return LLMReply(text=text, model=message.model, usage=usage)


_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
"""A refusal category as the API documents them (``cyber``, ``bio``, ...): one lowercase
identifier. Anything else is API text we did not expect and is reported as ``unknown``."""


def _category(message: anthropic.types.Message) -> str:
    category = message.stop_details.category if message.stop_details else None
    return category if category and _CATEGORY.match(category) else "unknown"


def _usage(usage: anthropic.types.Usage) -> LLMUsage:
    """Counts only. ``output_tokens`` is the billed total; the thinking share is a breakdown."""
    details = usage.output_tokens_details
    return LLMUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
        thinking_tokens=details.thinking_tokens if details is not None else 0,
    )
