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
    monkeypatch.setattr(local_start, "free_port", lambda *_args: True)
    monkeypatch.setattr(sys, "argv", ["local_start", "--no-browser"])
    seen = []
    monkeypatch.setattr(cli, "main", lambda args: seen.append(args) or 0)
    assert local_start.main() == 0
    assert seen == [["serve", "--agent", "--no-browser"]]
    monkeypatch.setattr(local_start, "prepare_local_model", lambda *_args: False)
    assert local_start.main() == 3
    assert len(seen) == 1


def test_busy_port_that_is_not_ours_stops_the_launch_before_serve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_start, "prepare_local_model", lambda *_args: True)
    monkeypatch.setattr(local_start, "free_port", lambda *_args: False)
    monkeypatch.setattr(sys, "argv", ["local_start"])
    monkeypatch.setattr(cli, "main", lambda args: pytest.fail("port not freed"))
    assert local_start.main() == 3


@pytest.mark.parametrize(
    ("argv", "port"),
    [
        ([], 8765),
        (["--port", "9001"], 9001),
        (["--no-browser", "--port=9002"], 9002),
        (["--port", "abc"], 8765),
        (["--port"], 8765),
    ],
)
def test_port_is_read_from_the_arguments_forwarded_to_serve(argv: list[str], port: int) -> None:
    assert local_start._port_from_argv(argv) == port


NETSTAT = """
  Proto  Local Address          Foreign Address        State           PID
  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       900
  TCP    127.0.0.1:8765         0.0.0.0:0              LISTENING       4242
  TCP    127.0.0.1:87650        0.0.0.0:0              LISTENING       5000
  TCP    127.0.0.1:8765         127.0.0.1:50000        ESTABLISHED     4242
"""


def fake_run(monkeypatch: pytest.MonkeyPatch, replies: dict[str, str | None]) -> list[list[str]]:
    """Answer each Windows tool by its name; record every call."""
    calls: list[list[str]] = []

    def run(args: list[str], *, encoding: str | None = None) -> str | None:
        calls.append(args)
        return replies.get(args[0])

    monkeypatch.setattr(local_start, "_run", run)
    return calls


def test_port_owner_reads_only_the_loopback_listener_of_that_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_run(monkeypatch, {"netstat": NETSTAT})
    assert local_start._port_owner(8765) == 4242
    assert local_start._port_owner(9999) is None


def test_port_owner_is_none_when_netstat_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_run(monkeypatch, {"netstat": None})
    assert local_start._port_owner(8765) is None


def process_rows(*rows: tuple[int, Path | str, str]) -> str:
    return "\n".join(f"{pid}\t{exe}\t{command}" for pid, exe, command in rows)


def test_launcher_pair_is_recognised_and_the_parent_is_the_one_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = f'"{local_start.VENV_PYTHON}" {local_start.MODULE_MARK}'
    rows = process_rows(
        (4242, "C:/base/python.exe", f'"C:/base/python.exe" {local_start.MODULE_MARK}'),
        (4100, str(local_start.VENV_PYTHON).upper(), command),
    )
    fake_run(monkeypatch, {"powershell": rows})
    assert local_start._ours(4242) == 4100


@pytest.mark.parametrize(
    "rows",
    [
        process_rows((4242, "C:/other/.venv/Scripts/python.exe", local_start.MODULE_MARK)),
        process_rows((4242, local_start.VENV_PYTHON, "python -m http.server")),
        process_rows((4242, "C:/Windows/notepad.exe", "notepad")),
        "",
        "not-a-pid\tC:/x.exe\tx",
        "4242\tonly two fields",
    ],
)
def test_other_programs_and_odd_rows_are_not_ours(
    monkeypatch: pytest.MonkeyPatch, rows: str
) -> None:
    fake_run(monkeypatch, {"powershell": rows})
    assert local_start._ours(4242) is None


def test_listener_that_is_itself_the_venv_python_is_the_one_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = f'"{local_start.VENV_PYTHON}" {local_start.MODULE_MARK}'
    rows = process_rows((4242, local_start.VENV_PYTHON, command), (4100, "C:/x/cmd.exe", "cmd"))
    fake_run(monkeypatch, {"powershell": rows})
    assert local_start._ours(4242) == 4242


def test_a_query_windows_cannot_answer_raises_instead_of_saying_not_ours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_run(monkeypatch, {"powershell": None})
    with pytest.raises(local_start.ProcessInfoUnavailable):
        local_start._ours(4242)


def test_tool_output_is_returned_on_success_and_undecodable_bytes_are_replaced() -> None:
    code = "import sys; sys.stdout.buffer.write(b'ab' + bytes([255]) + b'cd')"
    assert local_start._run([sys.executable, "-c", code], encoding="utf-8") == "ab\ufffdcd"
    assert local_start._run([sys.executable, "-c", "print('ok')"]) is not None


def test_main_hands_the_port_it_was_given_to_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_start, "prepare_local_model", lambda *_args: True)
    monkeypatch.setattr(sys, "argv", ["local_start", "--port", "9123"])
    seen: list[int] = []
    monkeypatch.setattr(local_start, "free_port", lambda port, _out: seen.append(port) or True)
    monkeypatch.setattr(cli, "main", lambda _args: 0)
    assert local_start.main() == 0
    assert seen == [9123]


def test_free_port_with_no_listener_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_run(monkeypatch, {"netstat": ""})
    out = io.StringIO()
    assert local_start.free_port(8765, out)
    assert [c[0] for c in calls] == ["netstat"]
    assert out.getvalue() == ""


def test_stale_copy_is_stopped_the_port_is_awaited_and_the_notice_is_printed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owners = iter([4242, 4242, 4242, None])  # found, re-checked before the stop, still there, gone
    monkeypatch.setattr(local_start, "_port_owner", lambda _port: next(owners))
    monkeypatch.setattr(local_start, "_ours", lambda _pid: 4100)
    calls = fake_run(monkeypatch, {"taskkill": "SUCCESS"})
    naps: list[float] = []
    out = io.StringIO()
    assert local_start.free_port(8765, out, sleep=naps.append, clock=lambda: 0.0)
    assert calls == [["taskkill", "/PID", "4100", "/T", "/F"]]
    assert naps == [local_start.PORT_POLL_SECONDS]
    assert out.getvalue().strip() == local_start.STOPPED_NOTICE


def test_other_program_on_the_port_is_left_alone_and_the_launch_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_start, "_port_owner", lambda _port: 4242)
    monkeypatch.setattr(local_start, "_ours", lambda _pid: None)
    calls = fake_run(monkeypatch, {})
    out = io.StringIO()
    assert not local_start.free_port(8765, out)
    assert "Port 8765 is used by another program" in out.getvalue()
    assert all(c[0] != "taskkill" for c in calls)


def test_unreadable_process_info_stops_nothing_and_lets_serve_report_the_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreadable(_pid: int) -> int | None:
        raise local_start.ProcessInfoUnavailable

    monkeypatch.setattr(local_start, "_port_owner", lambda _port: 4242)
    monkeypatch.setattr(local_start, "_ours", unreadable)
    calls = fake_run(monkeypatch, {})
    out = io.StringIO()
    assert local_start.free_port(8765, out)
    assert out.getvalue() == ""
    assert calls == []


def test_a_port_that_changed_hands_before_the_stop_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owners = iter([4242, 5555])  # a second launcher's fresh server took the port meanwhile
    monkeypatch.setattr(local_start, "_port_owner", lambda _port: next(owners))
    monkeypatch.setattr(local_start, "_ours", lambda _pid: 4100)
    calls = fake_run(monkeypatch, {})
    out = io.StringIO()
    assert local_start.free_port(8765, out)
    assert out.getvalue() == ""
    assert calls == []


def test_taskkill_failure_stops_the_launch_in_words(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_start, "_port_owner", lambda _port: 4242)
    monkeypatch.setattr(local_start, "_ours", lambda _pid: 4100)
    fake_run(monkeypatch, {"taskkill": None})
    out = io.StringIO()
    assert not local_start.free_port(8765, out)
    assert "could not be closed" in out.getvalue()


def test_port_that_never_frees_is_left_to_serve_without_the_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_start, "_port_owner", lambda _port: 4242)
    monkeypatch.setattr(local_start, "_ours", lambda _pid: 4100)
    fake_run(monkeypatch, {"taskkill": "SUCCESS"})
    now = [0.0]

    def nap(seconds: float) -> None:
        now[0] += seconds

    out = io.StringIO()
    assert local_start.free_port(8765, out, sleep=nap, clock=lambda: now[0])
    assert out.getvalue() == ""
    assert now[0] >= local_start.PORT_WAIT_SECONDS


@pytest.mark.parametrize("failure", [OSError("synthetic"), subprocess.TimeoutExpired("x", 10)])
def test_tool_that_fails_or_times_out_is_unreadable(
    monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise failure

    monkeypatch.setattr(local_start.subprocess, "run", broken)
    assert local_start._run(["netstat"]) is None


def test_tool_runs_without_shell_window_and_with_a_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs)
        return subprocess.CompletedProcess(args, 1, stdout="partial", stderr="")

    monkeypatch.setattr(local_start.subprocess, "run", run)
    assert local_start._run(["netstat"]) is None  # a non-zero exit is unreadable
    assert seen["timeout"] == local_start.QUERY_TIMEOUT_SECONDS
    assert seen["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert "shell" not in seen
