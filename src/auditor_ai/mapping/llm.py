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

import json
import math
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
    """A request that produced no usable answer. The message never holds prompt text.

    ``usage`` is what the provider reported for the request when an answer came back
    and was then rejected (refused, truncated, unreadable); it is None when nothing came
    back, and the agent then charges the worst case. ``DISABLED`` never leaves the
    process and is charged nothing.
    """

    def __init__(
        self, kind: LLMErrorKind, detail: str = "", usage: "LLMUsage | None" = None
    ) -> None:
        self.kind = kind
        self.detail = detail
        self.usage = usage
        super().__init__(f"{kind.value}: {detail}" if detail else kind.value)


@dataclass(frozen=True)
class LLMRequest:
    """One call: a stable system prompt, the accounts as data, and the answer's schema."""

    system: str
    user: str
    schema: Mapping[str, Any]


@dataclass(frozen=True)
class LLMUsage:
    """Token counts of one or several calls. Counts only; safe to log.

    ``output_tokens`` is the provider's billed total and already includes
    ``thinking_tokens``, which is a breakdown, not an addition. ``estimated_requests``
    is how many requests are counted at the worst case (``estimate_input_tokens`` in,
    the output limit out) because nothing came back from them.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    thinking_tokens: int = 0
    estimated_requests: int = 0

    def __add__(self, other: "LLMUsage") -> "LLMUsage":
        return LLMUsage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            self.thinking_tokens + other.thinking_tokens,
            self.estimated_requests + other.estimated_requests,
        )


BYTES_PER_TOKEN_ESTIMATE = 3
"""Deliberately generous: English runs about four characters a token, JSON about three,
and Arabic more bytes a token, so bytes divided by three overstates every script."""


def estimate_input_tokens(request: LLMRequest) -> int:
    """A generous upper estimate of the input tokens ``request`` costs, for a request that
    left the process and returned no usage. Counts everything sent (system prompt, user
    message and schema) as fresh input: cache reads are ignored, so the estimate stays an
    upper bound. A real count needs the provider."""
    sent = request.system + request.user + json.dumps(request.schema, sort_keys=True)
    return math.ceil(len(sent.encode("utf-8")) / BYTES_PER_TOKEN_ESTIMATE)


@dataclass(frozen=True)
class LLMReply:
    """The model's answer text (expected to be JSON) and what it cost."""

    text: str
    model: str
    usage: LLMUsage


class LLMClient(Protocol):
    """Something that answers one request or raises ``LLMError``."""

    def complete(self, request: LLMRequest) -> LLMReply: ...
