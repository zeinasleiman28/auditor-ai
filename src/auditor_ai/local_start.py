"""Windows AI launch: start an installed, loopback-only Ollama when it is stopped, and replace
an older copy of this program that still holds the port.

No installation, model pull, provider fallback or account data belongs here. Custom local
network servers remain their administrator's responsibility. The normal CLI still owns the
review, validation, persistence and sign-off workflow.
"""

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping.llm import LLMError, LLMErrorKind
from auditor_ai.mapping.local_client import LocalClient
from auditor_ai.netguard import host_kind

OLLAMA_PORT = 11434
DEFAULT_PORT = 8765
NETSTAT_COLUMNS = 5
QUERY_TIMEOUT_SECONDS = 10
PORT_WAIT_SECONDS = 5.0
PORT_POLL_SECONDS = 0.25
MODULE_MARK = "-m auditor_ai.local_start"
VENV_PYTHON = Path(__file__).resolve().parents[2] / ".venv" / "Scripts" / "python.exe"
STOPPED_NOTICE = (
    "The previous Auditor AI was closed. If an AI review was running, it was stopped; "
    "start the import again."
)
_PROCESS_QUERY = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    '$p = Get-CimInstance Win32_Process -Filter "ProcessId={pid}"; '
    '$q = Get-CimInstance Win32_Process -Filter "ProcessId=$($p.ParentProcessId)"; '
    "foreach ($x in @($p, $q)) { if ($x) "
    '{ "$($x.ProcessId)`t$($x.ExecutablePath)`t$($x.CommandLine)" } }'
)


def _start_ollama() -> bool:
    executable = shutil.which("ollama")
    if executable is None:
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
        if not candidate.is_file():
            return False
        executable = str(candidate)
    env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"}
    try:
        # Reason for the nosemgrep below: the program is the installed Ollama, found by
        # shutil.which or in the user's own LOCALAPPDATA; its only argument is the fixed word
        # "serve"; there is no shell; the environment copy sets OLLAMA_HOST to loopback. No
        # trial balance or request data reaches this call.
        # nosemgrep
        subprocess.Popen(  # noqa: S603 (installed executable; fixed serve argument, no shell)
            [executable, "serve"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return False
    return True


class ProcessInfoUnavailable(Exception):  # noqa: N818 (a state, not an error to report)
    """Windows would not say what runs on the port; nothing may be stopped on a guess."""


def _run(args: list[str], *, encoding: str | None = None) -> str | None:
    """Run a Windows tool with no shell and no window; None when it failed or took too long.

    Output that does not decode is replaced, never raised: a non-ASCII profile folder must not
    crash the launcher."""
    try:
        done = subprocess.run(  # noqa: S603 (fixed argument list, no shell)
            args,
            capture_output=True,
            text=True,
            encoding=encoding,
            errors="replace",
            timeout=QUERY_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _port_owner(port: int) -> int | None:
    """The process listening on loopback ``port``, from ``netstat -ano``; None when none (or
    when the list could not be read)."""
    listing = _run(["netstat", "-ano", "-p", "TCP"])
    if listing is None:
        return None
    for line in listing.splitlines():
        parts = line.split()
        if (
            len(parts) == NETSTAT_COLUMNS
            and parts[3] == "LISTENING"
            and parts[1] == f"127.0.0.1:{port}"
            and parts[4].isdigit()
        ):
            return int(parts[4])
    return None


def _ours(pid: int) -> int | None:
    """The process to stop when ``pid`` belongs to this project's launcher, else None.
    Raises ``ProcessInfoUnavailable`` when Windows could not be asked.

    The venv's python.exe is a launcher that starts the real interpreter, so the process that
    listens is usually the child; the launcher is its parent. Either must be this project's
    ``.venv`` python started with ``-m auditor_ai.local_start``; the one that matches is
    returned, and stopping it with its tree takes the pair down.
    """
    reply = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _PROCESS_QUERY.replace("{pid}", str(pid)),
        ],
        encoding="utf-8",
    )
    if reply is None:
        raise ProcessInfoUnavailable
    expected = str(VENV_PYTHON).casefold()
    for line in reply.splitlines():
        fields = line.split("\t", 2)
        if len(fields) == 3 and fields[0].isdigit():  # noqa: PLR2004 (three columns)
            executable, command = fields[1], fields[2]
            if executable.casefold() == expected and MODULE_MARK in command:
                return int(fields[0])
    return None


def _port_from_argv(argv: list[str]) -> int:
    """The ``--port`` the launcher forwards to ``serve``; anything unreadable is left to
    ``serve`` to refuse, so the default is used here."""
    for index, arg in enumerate(argv):
        value = arg.partition("=")[2] if arg.startswith("--port=") else None
        if arg == "--port" and index + 1 < len(argv):
            value = argv[index + 1]
        if value is not None and value.isdigit():
            return int(value)
    return DEFAULT_PORT


def _wait_until_free(port: int, sleep: Callable[[float], None], clock: Callable[[], float]) -> bool:
    """Poll until nothing listens on ``port``; False when it is still held after the wait."""
    deadline = clock() + PORT_WAIT_SECONDS
    while _port_owner(port) is not None:
        if clock() >= deadline:
            return False
        sleep(PORT_POLL_SECONDS)
    return True


def free_port(
    port: int,
    out: TextIO,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Make ``port`` free when an older copy of this program holds it; False to stop the launch.

    Only a process whose executable is this project's ``.venv`` python and whose command line
    is this launcher is stopped. Anything else on the port is left alone and said so; when the
    owner cannot be read, nothing is stopped and ``serve``'s own busy-port message follows.
    """
    owner = _port_owner(port)
    if owner is None:
        return True
    try:
        target = _ours(owner)
    except ProcessInfoUnavailable:
        return True  # fail closed: nothing is stopped, serve reports the busy port
    if target is None:
        print(f"Port {port} is used by another program. Close it, then start again.", file=out)
        return False
    if _port_owner(port) != owner:
        return True  # the port changed hands since the check (another launcher): stop nothing
    if _run(["taskkill", "/PID", str(target), "/T", "/F"]) is None:
        print(
            "The previous Auditor AI could not be closed. Close its window, then start again.",
            file=out,
        )
        return False
    if _wait_until_free(port, sleep, clock):
        print(STOPPED_NOTICE, file=out, flush=True)
    return True  # a port that stays busy is refused by serve, in words


def prepare_local_model(settings: Settings, out: TextIO) -> bool:
    """Probe first; only a refused standard loopback endpoint may start installed Ollama."""
    if settings.llm_backend != "local":
        print("Select the local model in the application settings before AI review.", file=out)
        return False
    try:
        client = LocalClient.from_settings(settings)
    except LLMError:
        print("Configure the installed local model before AI review.", file=out)
        return False
    endpoint = urlsplit(client.base_url)
    standard = (
        endpoint.scheme == "http"
        and host_kind(client.base_url) == "loopback"
        and endpoint.port == OLLAMA_PORT
        and endpoint.path.rstrip("/") in ("", "/v1")
    )
    try:
        models = client.installed_models()
    except LLMError as exc:
        if exc.kind != LLMErrorKind.CONNECTION or not standard or not _start_ollama():
            print(
                "The local model could not be reached. Start its program and try again.", file=out
            )
            return False
        print(
            "Starting the installed local model program on this computer...", file=out, flush=True
        )
        for _attempt in range(20):
            time.sleep(0.5)
            try:
                models = client.installed_models()
                break
            except LLMError:
                continue
        else:
            print("The local model program did not become ready. Try again.", file=out)
            return False
    if client.model not in models:
        print(
            f"The configured model {client.model} is not installed. Nothing was downloaded. "
            "Ask whoever installed the application to check the model name and download size.",
            file=out,
        )
        return False
    print(
        f"Local model ready: {client.model}; {settings.agent_batch_size} accounts per request; "
        f"{settings.local_llm_timeout_seconds:g} seconds allowed per request.",
        file=out,
        flush=True,
    )
    return True


def main() -> int:
    if not prepare_local_model(get_settings(), sys.stdout):
        return 3
    if not free_port(_port_from_argv(sys.argv[1:]), sys.stdout):
        return 3
    from auditor_ai.cli import main as cli_main  # noqa: PLC0415 (after local readiness)

    return cli_main(["serve", "--agent", *sys.argv[1:]])


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
