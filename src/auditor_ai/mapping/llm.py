"""The seam between the mapping agent and a language model.

An ``LLMClient`` does one thing: given a frozen system prompt, a user message
and a JSON schema the answer must follow, it returns the model's text and the
token usage. Everything else (what goes in the prompt, how the answer is
checked, what happens when it fails) lives in ``auditor_ai.mapping.agent`` and
is tested with a fake client. The Anthropic SDK adapter is one implementation;
a local model is another (roadmap step 7).

Every failure is an ``LLMError`` with a ``kind``, so the agent can route the
affected accounts to the accountant and report what happened without ever
carrying the request or the response text.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol


class LLMErrorKind(StrEnum):
    """Why a request produced no usable answer. Safe to log."""

    DISABLED = "disabled"
    """The cloud switch is off (``Settings.cloud_llm_enabled``) or no key is set."""
    TIMEOUT = "timeout"
    CONNECTION = "connection"
    RATE_LIMIT = "rate_limit"
    SERVER_ERROR = "server_error"
    CLIENT_ERROR = "client_error"
    """A 4xx other than rate limiting: a bad request, key or model."""
    REFUSAL = "refusal"
    """The model declined the request (``stop_reason`` refusal)."""
    TRUNCATED = "truncated"
    """The answer hit the output token limit and is incomplete."""
    INVALID_JSON = "invalid_json"
    SCHEMA = "schema"
    """Valid JSON that does not describe the accounts asked about."""


class LLMError(Exception):
    """A request that produced no usable answer. The message never holds prompt text."""

    def __init__(self, kind: LLMErrorKind, detail: str = "") -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(f"{kind.value}: {detail}" if detail else kind.value)


@dataclass(frozen=True)
class LLMRequest:
    """One call: a stable system prompt, the accounts as data, and the answer's schema."""

    system: str
    user: str
    schema: Mapping[str, Any]


@dataclass(frozen=True)
class LLMUsage:
    """Token counts of one or several calls. Counts only; safe to log."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: "LLMUsage") -> "LLMUsage":
        return LLMUsage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True)
class LLMReply:
    """The model's answer text (expected to be JSON) and what it cost."""

    text: str
    model: str
    usage: LLMUsage


class LLMClient(Protocol):
    """Something that answers one request or raises ``LLMError``."""

    def complete(self, request: LLMRequest) -> LLMReply: ...
