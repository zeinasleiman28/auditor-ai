"""Stopped local service recovery; no installations, downloads or external fallback."""

import io
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from auditor_ai import cli, local_start
from auditor_ai.config import Settings
from auditor_ai.mapping.llm import LLMError, LLMErrorKind


@pytest.fixture
def local_settings() -> Settings:
    return Settings(llm_backend="local", local_llm_model="synthetic-model")


def probe(monkeypatch: pytest.MonkeyPatch, replies: list[Any]) -> None:
    def installed(_self: Any) -> list[str]:
        result = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(result, Exception):
            raise result
        return result  # type: ignore[no-any-return]

    monkeypatch.setattr(local_start.LocalClient, "installed_models", installed)
    monkeypatch.setattr(local_start.time, "sleep", lambda _seconds: None)


def test_running_model_needs_no_new_service(
    monkeypatch: pytest.MonkeyPatch, local_settings: Settings
) -> None:
    probe(monkeypatch, [["synthetic-model"]])
    monkeypatch.setattr(local_start, "_start_ollama", lambda: pytest.fail("already running"))
    out = io.StringIO()
    assert local_start.prepare_local_model(local_settings, out)
    assert "Local model ready" in out.getvalue()


def test_stopped_service_is_started_and_probed_before_review(
    monkeypatch: pytest.MonkeyPatch, local_settings: Settings
) -> None:
    probe(monkeypatch, [LLMError(LLMErrorKind.CONNECTION), ["synthetic-model"]])
    started = []
    monkeypatch.setattr(local_start, "_start_ollama", lambda: started.append(True) or True)
    out = io.StringIO()
    assert local_start.prepare_local_model(local_settings, out)
    assert started == [True]
    assert "Starting the installed" in out.getvalue()


@pytest.mark.parametrize("kind", [LLMErrorKind.SCHEMA, LLMErrorKind.CLIENT_ERROR])
def test_incompatible_endpoint_does_not_start_another_service(
    monkeypatch: pytest.MonkeyPatch, local_settings: Settings, kind: LLMErrorKind
) -> None:
    probe(monkeypatch, [LLMError(kind)])
    monkeypatch.setattr(local_start, "_start_ollama", lambda: pytest.fail("not a stopped service"))
    assert not local_start.prepare_local_model(local_settings, io.StringIO())


@pytest.mark.parametrize("url", ["http://192.168.1.2:11434/v1", "http://127.0.0.1:9999/v1"])
def test_custom_server_is_not_replaced_by_local_ollama(
    monkeypatch: pytest.MonkeyPatch, local_settings: Settings, url: str
) -> None:
    probe(monkeypatch, [LLMError(LLMErrorKind.CONNECTION)])
    monkeypatch.setattr(local_start, "_start_ollama", lambda: pytest.fail("custom server"))
    settings = local_settings.model_copy(update={"local_llm_base_url": url})
    assert not local_start.prepare_local_model(settings, io.StringIO())


def test_missing_model_is_reported_without_a_pull(
    monkeypatch: pytest.MonkeyPatch, local_settings: Settings
) -> None:
    probe(monkeypatch, [["other-model"]])
    monkeypatch.setattr(local_start, "_start_ollama", lambda: pytest.fail("no downloads"))
    out = io.StringIO()
    assert not local_start.prepare_local_model(local_settings, out)
    assert "synthetic-model is not installed. Nothing was downloaded" in out.getvalue()


@pytest.mark.parametrize("startable", [False, True])
def test_service_that_cannot_start_or_remains_off_blocks_the_launch(
    monkeypatch: pytest.MonkeyPatch, local_settings: Settings, startable: bool
) -> None:
    probe(monkeypatch, [LLMError(LLMErrorKind.CONNECTION)])
    monkeypatch.setattr(local_start, "_start_ollama", lambda: startable)
    assert not local_start.prepare_local_model(local_settings, io.StringIO())


@pytest.mark.parametrize("backend", ["none", "anthropic"])
def test_launcher_never_switches_to_external_provider(backend: str) -> None:
    settings = Settings(llm_backend=backend)  # type: ignore[arg-type]
    assert not local_start.prepare_local_model(settings, io.StringIO())


def test_missing_model_setting_is_explained() -> None:
    assert not local_start.prepare_local_model(Settings(llm_backend="local"), io.StringIO())


@pytest.mark.parametrize("in_path", [True, False])
def test_service_process_is_hidden_loopback_only_and_cannot_pull(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, in_path: bool
) -> None:
    binary = tmp_path / "Programs/Ollama/ollama.exe"
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(local_start.shutil, "which", lambda _name: str(binary) if in_path else None)
    calls = []
    monkeypatch.setattr(local_start.subprocess, "Popen", lambda *a, **kw: calls.append((a, kw)))
    assert local_start._start_ollama()
    args, kwargs = calls[0]
    assert args[0] == [str(binary), "serve"]
    assert kwargs["env"]["OLLAMA_HOST"] == "127.0.0.1:11434"
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert kwargs["stdout"] == subprocess.DEVNULL


def test_missing_ollama_does_not_install_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(local_start.shutil, "which", lambda _name: None)
    assert not local_start._start_ollama()


def test_process_start_failure_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_start.shutil, "which", lambda _name: "synthetic-ollama.exe")

    def refused(*args: Any, **kwargs: Any) -> None:
        raise OSError("synthetic process refusal")

    monkeypatch.setattr(local_start.subprocess, "Popen", refused)
    assert not local_start._start_ollama()


def test_main_starts_normal_agent_entry_only_after_readiness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_start, "prepare_local_model", lambda *_args: True)
    monkeypatch.setattr(sys, "argv", ["local_start", "--no-browser"])
    seen = []
    monkeypatch.setattr(cli, "main", lambda args: seen.append(args) or 0)
    assert local_start.main() == 0
    assert seen == [["serve", "--agent", "--no-browser"]]
    monkeypatch.setattr(local_start, "prepare_local_model", lambda *_args: False)
    assert local_start.main() == 3
    assert len(seen) == 1
