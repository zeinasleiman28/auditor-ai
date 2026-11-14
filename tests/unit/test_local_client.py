"""Unit tests for the local model client, the production path of the agent.

The request tests are the former ``OpenAICompatibleClient`` tests from ``test_evals.py``,
copied here against ``LocalClient``; the alias and its tests go away next release.
"""

import ast
import contextlib
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from auditor_ai.config import Settings
from auditor_ai.mapping import (
    LLMError,
    LLMErrorKind,
    LLMReply,
    LLMRequest,
    LLMUsage,
    LocalClient,
    response_schema,
)
from auditor_ai.mapping import local_client as local_client_module
from auditor_ai.taxonomy import load_framework

SRC = Path(__file__).parents[2] / "src" / "auditor_ai"
REQUEST = LLMRequest(
    "system", json.dumps({"accounts": [{"code": "512", "name": "Bank"}]}), {"type": "object"}
)


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        pass


def fake_opener(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> list[Any]:
    """Replace the module's opener; returns the list every call is appended to."""
    calls: list[Any] = []

    class FakeOpener:
        def open(self, http: Any, timeout: float) -> FakeResponse:
            calls.append((http, timeout))
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, bytes):
                return FakeResponse(outcome)
            return FakeResponse(json.dumps(outcome).encode("utf-8"))

    monkeypatch.setattr(local_client_module, "_HTTP_ONLY", FakeOpener())
    return calls


def local_client(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> tuple[LocalClient, list[Any]]:
    calls = fake_opener(monkeypatch, outcome)
    return LocalClient("http://localhost:11434/v1/", "qwen3", timeout_seconds=7.5), calls


# --- Construction -----------------------------------------------------------------------


def test_defaults_follow_the_decision() -> None:
    client = LocalClient("http://127.0.0.1:11434/v1", "m")
    assert client.timeout_seconds == 300.0
    assert client.max_output_tokens == 8000
    assert client.api == "openai"


def test_from_settings_without_a_model_names_the_variable() -> None:
    with pytest.raises(LLMError) as exc_info:
        LocalClient.from_settings(Settings(_env_file=None))
    assert exc_info.value.kind is LLMErrorKind.CLIENT_ERROR
    assert "AUDITOR_AI_LOCAL_LLM_MODEL" in str(exc_info.value)


def test_from_settings_reads_every_local_field(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_BASE_URL", "http://10.0.0.5:8000/v1")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "qwen2.5:7b-instruct")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS", "42")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_API", "ollama")
    monkeypatch.setenv("AUDITOR_AI_LLM_MAX_OUTPUT_TOKENS", "512")
    client = LocalClient.from_settings(Settings(_env_file=None))
    assert client == LocalClient(
        "http://10.0.0.5:8000/v1", "qwen2.5:7b-instruct", 42.0, 512, "ollama"
    )


def test_other_url_schemes_are_refused_at_construction() -> None:
    with pytest.raises(LLMError) as exc_info:
        LocalClient("ftp://localhost/v1", "m")
    assert exc_info.value.kind is LLMErrorKind.CLIENT_ERROR
    assert "http or https" in str(exc_info.value)


# --- Host guard: client data never leaves the local network --------------------------------

LOCAL_URLS = [
    "http://localhost:11434/v1",
    "http://127.0.0.1:11434/v1",
    "http://127.4.5.6/v1",
    "http://[::1]:11434/v1",
    "http://192.168.1.20:11434/v1",
    "http://10.0.0.5:8000/v1",
    "http://172.16.0.1/v1",
    "http://172.31.255.254/v1",
]
NON_LOCAL_URLS = [
    "http://8.8.8.8/v1",
    "http://172.32.0.1/v1",
    "http://169.254.1.1/v1",
    "https://api.openai.com/v1",
    "http://ollama.example.com/v1",
    "http://",
]


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_local_hosts_construct(url: str) -> None:
    assert LocalClient(url, "m").base_url == url


@pytest.mark.parametrize("url", NON_LOCAL_URLS)
def test_non_local_hosts_are_refused_before_any_request(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    calls = fake_opener(monkeypatch, {"choices": []})
    with pytest.raises(LLMError) as exc_info:
        LocalClient(url, "m")
    assert exc_info.value.kind is LLMErrorKind.CLIENT_ERROR
    assert "is not local; allowed: localhost, 127.0.0.0/8, ::1, 10/8, 172.16/12, 192.168/16" in str(
        exc_info.value
    )
    assert calls == []


def test_the_refusal_names_the_host_and_nothing_else() -> None:
    with pytest.raises(LLMError, match=r"^client_error: api\.openai\.com is not local"):
        LocalClient("https://api.openai.com/v1/secret-path", "m")


def test_from_settings_applies_the_host_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("AUDITOR_AI_LOCAL_LLM_MODEL", "m")
    with pytest.raises(LLMError, match="not local"):
        LocalClient.from_settings(Settings(_env_file=None))


# --- Requests and replies (OpenAI shape) -----------------------------------------------------


def test_request_and_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "model": "qwen3:8b",
        "choices": [{"message": {"content": '{"mappings": []}'}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 9},
    }
    client, calls = local_client(monkeypatch, body)
    reply = client.complete(REQUEST)
    ((http, timeout),) = calls
    assert http.full_url == "http://localhost:11434/v1/chat/completions"
    assert http.get_method() == "POST"
    assert timeout == 7.5
    assert json.loads(http.data.decode("utf-8")) == {
        "model": "qwen3",
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": REQUEST.user},
        ],
        "max_tokens": 8000,
        "temperature": 0,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "mappings", "strict": True, "schema": {"type": "object"}},
        },
    }
    assert reply == LLMReply('{"mappings": []}', "qwen3:8b", LLMUsage(50, 9, 0, 0))


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (urllib.error.HTTPError("u", 500, "boom", {}, None), LLMErrorKind.SERVER_ERROR),  # type: ignore[arg-type]
        (urllib.error.HTTPError("u", 404, "nope", {}, None), LLMErrorKind.CLIENT_ERROR),  # type: ignore[arg-type]
        (TimeoutError(), LLMErrorKind.TIMEOUT),
        (urllib.error.URLError("refused"), LLMErrorKind.CONNECTION),
        (ConnectionResetError(), LLMErrorKind.CONNECTION),
        (b"<html>", LLMErrorKind.INVALID_JSON),
        ({"choices": []}, LLMErrorKind.SCHEMA),
        ({"choices": [{"message": {"content": None}}]}, LLMErrorKind.INVALID_JSON),
        (
            {"choices": [{"message": {"content": "{}"}, "finish_reason": "length"}]},
            LLMErrorKind.TRUNCATED,
        ),
    ],
)
def test_failures_become_kinds(
    monkeypatch: pytest.MonkeyPatch, outcome: Any, kind: LLMErrorKind
) -> None:
    client, _ = local_client(monkeypatch, outcome)
    with pytest.raises(LLMError) as exc_info:
        client.complete(REQUEST)
    assert exc_info.value.kind is kind


def test_a_truncated_answer_carries_its_real_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "length"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 8000},
    }
    client, _ = local_client(monkeypatch, body)
    with pytest.raises(LLMError) as exc_info:
        client.complete(REQUEST)
    assert exc_info.value.kind == LLMErrorKind.TRUNCATED
    assert exc_info.value.usage == LLMUsage(50, 8000, 0, 0)


def test_posts_a_schema_the_api_supports(
    monkeypatch: pytest.MonkeyPatch, api_schema_check: Any
) -> None:
    """Checked on the body as posted, inside the OpenAI strict-mode wrapper."""
    leaves = sorted(
        i for i, line in load_framework("ifrs_full").lines_by_id().items() if line.sign is not None
    )
    request = LLMRequest("s", "{}", response_schema(["512", "701"], leaves))
    body = {"choices": [{"message": {"content": '{"mappings": []}'}, "finish_reason": "stop"}]}
    client, calls = local_client(monkeypatch, body)
    client.complete(request)
    ((http, _),) = calls
    wrapper = json.loads(http.data.decode("utf-8"))["response_format"]["json_schema"]
    assert wrapper["strict"] is True
    assert wrapper["schema"] == request.schema  # posted verbatim
    api_schema_check(wrapper["schema"])


def test_a_missing_model_is_named_with_the_pull_command(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = local_client(
        monkeypatch,
        urllib.error.HTTPError("u", 404, "nope", {}, None),  # type: ignore[arg-type]
    )
    with pytest.raises(LLMError) as exc_info:
        client.complete(REQUEST)
    assert exc_info.value.kind is LLMErrorKind.CLIENT_ERROR
    assert "model qwen3 not found; run `ollama pull qwen3`" in str(exc_info.value)


# --- Native Ollama shape ------------------------------------------------------------------


def ollama_client(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> tuple[LocalClient, list[Any]]:
    calls = fake_opener(monkeypatch, outcome)
    client = LocalClient(
        "http://localhost:11434/v1/",
        "qwen3",
        timeout_seconds=7.5,
        max_output_tokens=512,
        api="ollama",
    )
    return client, calls


def test_ollama_request_and_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "model": "qwen3:8b",
        "message": {"role": "assistant", "content": '{"mappings": []}'},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 50,
        "eval_count": 9,
    }
    client, calls = ollama_client(monkeypatch, body)
    reply = client.complete(REQUEST)
    ((http, timeout),) = calls
    assert http.full_url == "http://localhost:11434/api/chat"  # the /v1 suffix is dropped
    assert http.get_method() == "POST"
    assert timeout == 7.5
    assert json.loads(http.data.decode("utf-8")) == {
        "model": "qwen3",
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": REQUEST.user},
        ],
        "stream": False,
        "format": {"type": "object"},
        "options": {"temperature": 0, "num_predict": 512},
    }
    assert reply == LLMReply('{"mappings": []}', "qwen3:8b", LLMUsage(50, 9, 0, 0))


@pytest.mark.parametrize(
    "base_url", ["http://127.0.0.1:11434", "http://127.0.0.1:11434/", "http://127.0.0.1:11434/v1"]
)
def test_ollama_endpoint_from_any_base_url_spelling(
    monkeypatch: pytest.MonkeyPatch, base_url: str
) -> None:
    calls = fake_opener(monkeypatch, {"message": {"content": "{}"}})
    LocalClient(base_url, "m", api="ollama").complete(REQUEST)
    assert calls[0][0].full_url == "http://127.0.0.1:11434/api/chat"


def test_ollama_truncation_carries_its_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "message": {"content": "{"},
        "done_reason": "length",
        "prompt_eval_count": 50,
        "eval_count": 512,
    }
    client, _ = ollama_client(monkeypatch, body)
    with pytest.raises(LLMError) as exc_info:
        client.complete(REQUEST)
    assert exc_info.value.kind is LLMErrorKind.TRUNCATED
    assert exc_info.value.usage == LLMUsage(50, 512, 0, 0)


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (urllib.error.HTTPError("u", 500, "boom", {}, None), LLMErrorKind.SERVER_ERROR),  # type: ignore[arg-type]
        (urllib.error.HTTPError("u", 404, "nope", {}, None), LLMErrorKind.CLIENT_ERROR),  # type: ignore[arg-type]
        (TimeoutError(), LLMErrorKind.TIMEOUT),
        (urllib.error.URLError("refused"), LLMErrorKind.CONNECTION),
        (b"<html>", LLMErrorKind.INVALID_JSON),
        ({"done": True}, LLMErrorKind.SCHEMA),
        ({"message": {"content": None}}, LLMErrorKind.INVALID_JSON),
        ([], LLMErrorKind.SCHEMA),
    ],
)
def test_ollama_failures_become_kinds(
    monkeypatch: pytest.MonkeyPatch, outcome: Any, kind: LLMErrorKind
) -> None:
    client, _ = ollama_client(monkeypatch, outcome)
    with pytest.raises(LLMError) as exc_info:
        client.complete(REQUEST)
    assert exc_info.value.kind is kind


def test_ollama_missing_model_is_named_with_the_pull_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = ollama_client(
        monkeypatch,
        urllib.error.HTTPError("u", 404, "nope", {}, None),  # type: ignore[arg-type]
    )
    with pytest.raises(LLMError, match="model qwen3 not found; run `ollama pull qwen3`"):
        client.complete(REQUEST)


# --- Exactly one request per complete(), whatever happens ----------------------------------

OUTCOMES = [
    {"choices": [{"message": {"content": "{}"}}], "message": {"content": "{}"}},  # success, both
    urllib.error.HTTPError("u", 404, "nope", {}, None),  # type: ignore[arg-type]
    urllib.error.HTTPError("u", 503, "busy", {}, None),  # type: ignore[arg-type]
    TimeoutError(),
    urllib.error.URLError("refused"),
    b"<html>",
    {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "length"}],
        "done_reason": "length",
    },
]


@pytest.mark.parametrize("api", ["openai", "ollama"])
@pytest.mark.parametrize("outcome", OUTCOMES, ids=type)
def test_exactly_one_request_per_complete(
    monkeypatch: pytest.MonkeyPatch, api: Any, outcome: Any
) -> None:
    """No retry exists: a slow or failing model is never asked twice for one batch."""
    calls = fake_opener(monkeypatch, outcome)
    client = LocalClient("http://localhost:11434/v1", "m", api=api)
    with contextlib.suppress(LLMError):
        client.complete(REQUEST)
    assert len(calls) == 1


def test_the_real_opener_follows_no_redirect_and_uses_no_proxy() -> None:
    """A 3xx to another host, or an HTTP_PROXY variable, must not move the request."""
    handlers = {type(h) for h in local_client_module._HTTP_ONLY.handlers}
    assert urllib.request.HTTPRedirectHandler not in handlers
    assert urllib.request.ProxyHandler not in handlers
    assert urllib.request.HTTPHandler in handlers


def test_the_real_opener_cannot_open_file_urls() -> None:
    with pytest.raises(urllib.error.URLError, match="unknown url type"):
        local_client_module._HTTP_ONLY.open("file:///etc/hosts", timeout=1)


# --- What the server has installed (the first-run checks, increment 7) -------------------------


def test_installed_models_asks_the_server_once_with_a_short_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listed = {"object": "list", "data": [{"id": "qwen3"}, {"id": "bge-m3"}]}
    client, calls = local_client(monkeypatch, listed)
    assert client.installed_models() == ["qwen3", "bge-m3"]
    ((http, timeout),) = calls
    assert http.full_url == "http://localhost:11434/v1/models"
    assert http.get_method() == "GET"
    assert http.data is None  # nothing about any account is sent
    assert timeout == 5.0  # a start-screen check waits seconds, not the 7.5 of a request


def test_installed_models_in_the_ollama_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_opener(monkeypatch, {"models": [{"name": "qwen2.5:7b-instruct"}]})
    client = LocalClient("http://127.0.0.1:11434/v1", "m", api="ollama")
    assert client.installed_models() == ["qwen2.5:7b-instruct"]
    assert calls[0][0].full_url == "http://127.0.0.1:11434/api/tags"


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (urllib.error.URLError("refused"), LLMErrorKind.CONNECTION),
        (TimeoutError(), LLMErrorKind.TIMEOUT),
        (urllib.error.HTTPError("u", 500, "boom", {}, None), LLMErrorKind.SERVER_ERROR),  # type: ignore[arg-type]
        (b"<html>not json", LLMErrorKind.INVALID_JSON),
        ({"data": "not a list of models"}, LLMErrorKind.SCHEMA),
        ({"something": "else"}, LLMErrorKind.SCHEMA),
        ([1, 2], LLMErrorKind.SCHEMA),
    ],
)
def test_installed_models_fails_as_a_request_does(
    monkeypatch: pytest.MonkeyPatch, outcome: Any, kind: LLMErrorKind
) -> None:
    client, calls = local_client(monkeypatch, outcome)
    with pytest.raises(LLMError) as exc_info:
        client.installed_models()
    assert exc_info.value.kind is kind
    assert len(calls) == 1  # asked once, never retried


# --- Import direction ---------------------------------------------------------------------


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_the_mapping_package_never_imports_evals() -> None:
    """The client moved from evals to mapping; nothing may point back the other way."""
    offenders = {
        path.name: sorted(n for n in imported_modules(path) if n.startswith("auditor_ai.evals"))
        for path in (SRC / "mapping").glob("*.py")
    }
    assert {k: v for k, v in offenders.items() if v} == {}
    assert "auditor_ai.mapping.local_client" in imported_modules(SRC / "evals" / "clients.py")
