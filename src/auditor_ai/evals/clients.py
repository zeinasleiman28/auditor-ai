"""Model clients for evaluation runs.

* ``OracleClient`` answers from the fixtures' ground truth. It validates the
  harness (a perfect model must score 100% with zero undetected errors) and
  gives the cost floor: zero tokens.
* ``OpenAICompatibleClient`` talks to a local model behind an OpenAI-style
  ``/v1/chat/completions`` endpoint (Ollama, llama.cpp, vLLM) with the
  standard library only, so the local-versus-cloud comparison needs no new
  dependency. Nothing leaves the machine when the base URL is local.
* The cloud client is ``auditor_ai.mapping.anthropic_client.AnthropicClient``,
  behind the cloud switch.

``PRICES_PER_MILLION`` turns token counts into cost. Prices are data to update,
not facts the code knows; an unknown model gets no cost, never a guess.
"""

import json
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from auditor_ai.mapping import LLMClient, LLMError, LLMErrorKind, LLMReply, LLMRequest, LLMUsage

_SERVER_ERROR = 500
"""First HTTP status that is the server's fault, not the request's."""


def _http_only_opener() -> urllib.request.OpenerDirector:
    """An opener that knows http and https only, so a file:// or ftp:// URL cannot be opened.

    ``build_opener`` would add the default handlers (file, ftp, data) back in; a bare
    ``OpenerDirector`` holds exactly the handlers it is given.
    """
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
        urllib.request.UnknownHandler(),  # any other scheme raises "unknown url type"
    ):
        opener.add_handler(handler)
    return opener


_HTTP_ONLY = _http_only_opener()


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float = 0.0
    cache_write: float = 0.0


PRICES_PER_MILLION: Mapping[str, Price] = {
    # Anthropic list prices as cached on 2026-10-06; update when they change.
    "claude-opus-5-5": Price(input=4.0, output=20.0, cache_read=0.20, cache_write=5.0),
    "claude-sonnet-5-5": Price(input=2.0, output=10.0, cache_read=0.20, cache_write=2.5),
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01, cache_write=0.125),
    "oracle": Price(input=0.0, output=0.0),
}


def cost_usd(model: str, usage: LLMUsage) -> float | None:
    """Cost of ``usage`` on ``model``, or None when the model's price is not known."""
    price = PRICES_PER_MILLION.get(model)
    if price is None:
        return None
    return (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
    ) / 1_000_000


@dataclass
class OracleClient:
    """Answers every account from the truth it was given, at confidence 1.0."""

    truth: Mapping[str, str]
    model: str = "oracle"
    requests: int = field(default=0)

    def complete(self, request: LLMRequest) -> LLMReply:
        self.requests += 1
        accounts = json.loads(request.user)["accounts"]
        mappings = [
            {
                "code": a["code"],
                "abstain": False,
                "line_id": self.truth[a["code"]],
                "confidence": 1.0,
                "rationale": "ground truth",
            }
            for a in accounts
        ]
        return LLMReply(json.dumps({"mappings": mappings}), self.model, LLMUsage())


@dataclass(frozen=True)
class OpenAICompatibleClient:
    """A local model behind ``POST {base_url}/chat/completions`` (OpenAI wire format)."""

    base_url: str
    model: str
    timeout_seconds: float = 120.0
    max_output_tokens: int = 8000

    def complete(self, request: LLMRequest) -> LLMReply:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "max_tokens": self.max_output_tokens,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "mappings", "strict": True, "schema": dict(request.schema)},
            },
        }
        if not self.base_url.startswith(("http://", "https://")):
            raise LLMError(LLMErrorKind.CLIENT_ERROR, "base URL must be http or https")
        http = urllib.request.Request(  # noqa: S310 (scheme checked; http-only opener)
            f"{self.base_url.rstrip('/')}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with _HTTP_ONLY.open(http, timeout=self.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            server = exc.code >= _SERVER_ERROR
            kind = LLMErrorKind.SERVER_ERROR if server else LLMErrorKind.CLIENT_ERROR
            raise LLMError(kind, f"HTTP {exc.code}") from exc
        except TimeoutError as exc:
            raise LLMError(LLMErrorKind.TIMEOUT) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise LLMError(LLMErrorKind.CONNECTION) from exc
        except json.JSONDecodeError as exc:
            raise LLMError(LLMErrorKind.INVALID_JSON, "response body is not JSON") from exc
        return _reply(data, self.model)


def _reply(data: Any, model: str) -> LLMReply:
    # Usage first, so a rejected answer still carries what it cost.
    usage = _usage(data)
    try:
        choice = data["choices"][0]
        text = choice["message"]["content"]
        finish = choice.get("finish_reason")
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(
            LLMErrorKind.SCHEMA, "response lacks choices[0].message.content", usage
        ) from exc
    if finish == "length":
        raise LLMError(LLMErrorKind.TRUNCATED, "answer hit the output token limit", usage)
    if not isinstance(text, str):
        raise LLMError(LLMErrorKind.INVALID_JSON, "answer has no text", usage)
    served: str = str(data.get("model", model))
    return LLMReply(text=text, model=served, usage=usage)


def _usage(data: Any) -> LLMUsage:
    """The OpenAI-style usage block as counts; zero when the body carries none."""
    raw = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return LLMUsage()
    return LLMUsage(
        input_tokens=int(raw.get("prompt_tokens", 0)),
        output_tokens=int(raw.get("completion_tokens", 0)),
    )


@dataclass
class Timed:
    """Wraps a client and records wall-clock seconds per request."""

    inner: LLMClient
    seconds: list[float] = field(default_factory=list)

    def complete(self, request: LLMRequest) -> LLMReply:
        start = time.perf_counter()
        try:
            return self.inner.complete(request)
        finally:
            self.seconds.append(time.perf_counter() - start)
