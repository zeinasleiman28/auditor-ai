"""The local model client: the production path of the mapping agent (ADR 0006).

``LocalClient`` talks to a model served on this machine or the firm's own
network (Ollama, llama.cpp, vLLM) with the standard library only. It sends the
frozen system prompt, the accounts as data and the batch's JSON schema, and
makes exactly one HTTP request per batch: there is no retry, so a slow model is
never billed in time twice. The host is checked before any socket is opened
(``auditor_ai.netguard``), so client data cannot leave the local network.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Literal

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping.llm import LLMError, LLMErrorKind, LLMReply, LLMRequest, LLMUsage
from auditor_ai.netguard import host_kind

_SERVER_ERROR = 500
"""First HTTP status that is the server's fault, not the request's."""

_ALLOWED_HOSTS = "localhost, 127.0.0.0/8, ::1, 10/8, 172.16/12, 192.168/16"

PROBE_TIMEOUT_SECONDS = 5.0
"""How long the start screen waits to learn which models the server has."""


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
class LocalClient:
    """A local model behind ``POST {base_url}/chat/completions`` (OpenAI wire format)."""

    base_url: str
    model: str
    timeout_seconds: float = 300.0
    max_output_tokens: int = 8000
    api: Literal["openai", "ollama"] = "openai"

    def __post_init__(self) -> None:
        """Refuse any host outside the local network before a socket exists. No override."""
        if not self.base_url.startswith(("http://", "https://")):
            raise LLMError(LLMErrorKind.CLIENT_ERROR, "base URL must be http or https")
        if host_kind(self.base_url) not in ("loopback", "private"):
            host = urllib.parse.urlsplit(self.base_url).hostname or self.base_url
            raise LLMError(
                LLMErrorKind.CLIENT_ERROR, f"{host} is not local; allowed: {_ALLOWED_HOSTS}"
            )

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "LocalClient":
        s = settings or get_settings()
        if s.local_llm_model is None:
            raise LLMError(
                LLMErrorKind.CLIENT_ERROR,
                "no local model configured; set AUDITOR_AI_LOCAL_LLM_MODEL",
            )
        return cls(
            s.local_llm_base_url,
            s.local_llm_model,
            s.local_llm_timeout_seconds,
            s.llm_max_output_tokens,
            s.local_llm_api,
        )

    def complete(self, request: LLMRequest) -> LLMReply:
        """One HTTP request, in the wire shape ``api`` names; no retry on any outcome."""
        messages = [
            {"role": "system", "content": request.system},
            {"role": "user", "content": request.user},
        ]
        if self.api == "ollama":
            url = f"{_without_v1(self.base_url)}/api/chat"
            body: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "format": dict(request.schema),
                "options": {"temperature": 0, "num_predict": self.max_output_tokens},
            }
        else:
            url = f"{self.base_url.rstrip('/')}/chat/completions"
            body = {
                "model": self.model,
                "messages": messages,
                "max_tokens": self.max_output_tokens,
                "temperature": 0,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "mappings",
                        "strict": True,
                        "schema": dict(request.schema),
                    },
                },
            }
        http = urllib.request.Request(  # noqa: S310 (scheme and host checked; http-only opener)
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        data = self._open(http, self.timeout_seconds)
        if self.api == "ollama":
            return _ollama_reply(data, self.model)
        return _reply(data, self.model)

    def installed_models(self) -> list[str]:
        """The model tags the server says it has, for the first-run checks (increment 7): one
        GET with a short wait and no body, to the host checked at construction. Nothing about
        any account is sent. Fails as a request does; a body that lists no models is
        ``SCHEMA``."""
        if self.api == "ollama":
            url, key, name = f"{_without_v1(self.base_url)}/api/tags", "models", "name"
        else:
            url, key, name = f"{self.base_url.rstrip('/')}/models", "data", "id"
        http = urllib.request.Request(url, method="GET")  # noqa: S310 (as in ``complete``)
        data = self._open(http, PROBE_TIMEOUT_SECONDS)
        try:
            return [str(item[name]) for item in data[key]]
        except (KeyError, TypeError) as exc:
            raise LLMError(LLMErrorKind.SCHEMA, "response lists no models") from exc

    def _open(self, http: urllib.request.Request, timeout: float) -> Any:
        """One request, its JSON body back; every failure as an ``LLMError`` kind."""
        try:
            with _HTTP_ONLY.open(http, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc.code) from exc
        except TimeoutError as exc:
            raise LLMError(LLMErrorKind.TIMEOUT) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise LLMError(LLMErrorKind.CONNECTION) from exc
        except json.JSONDecodeError as exc:
            raise LLMError(LLMErrorKind.INVALID_JSON, "response body is not JSON") from exc

    def _http_error(self, status: int) -> LLMError:
        if status == _NOT_FOUND:
            return LLMError(
                LLMErrorKind.CLIENT_ERROR,
                f"model {self.model} not found; run `ollama pull {self.model}`",
            )
        kind = LLMErrorKind.SERVER_ERROR if status >= _SERVER_ERROR else LLMErrorKind.CLIENT_ERROR
        return LLMError(kind, f"HTTP {status}")


_NOT_FOUND = 404


def _without_v1(base_url: str) -> str:
    """Ollama's native API lives beside ``/v1``, not under it."""
    base = base_url.rstrip("/")
    return base.removesuffix("/v1")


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
    return _text(data, model, text, finish == "length", usage)


def _ollama_reply(data: Any, model: str) -> LLMReply:
    usage = _ollama_usage(data)
    try:
        text = data["message"]["content"]
        done_reason = data.get("done_reason")
    except (KeyError, TypeError, AttributeError) as exc:
        raise LLMError(LLMErrorKind.SCHEMA, "response lacks message.content", usage) from exc
    return _text(data, model, text, done_reason == "length", usage)


def _text(data: Any, model: str, text: Any, truncated: bool, usage: LLMUsage) -> LLMReply:
    if truncated:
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


def _ollama_usage(data: Any) -> LLMUsage:
    """Ollama reports counts at the top level; zero when the body carries none."""
    if not isinstance(data, dict):
        return LLMUsage()
    return LLMUsage(
        input_tokens=int(data.get("prompt_eval_count", 0)),
        output_tokens=int(data.get("eval_count", 0)),
    )
