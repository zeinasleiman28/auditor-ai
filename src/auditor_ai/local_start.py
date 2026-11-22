"""Windows AI launch: start an installed, loopback-only Ollama when it is stopped.

No installation, model pull, provider fallback or account data belongs here. Custom local
network servers remain their administrator's responsibility. The normal CLI still owns the
review, validation, persistence and sign-off workflow.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping.llm import LLMError, LLMErrorKind
from auditor_ai.mapping.local_client import LocalClient
from auditor_ai.netguard import host_kind

OLLAMA_PORT = 11434


def _start_ollama() -> bool:
    executable = shutil.which("ollama")
    if executable is None:
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
        if not candidate.is_file():
            return False
        executable = str(candidate)
    env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"}
    try:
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
    from auditor_ai.cli import main as cli_main  # noqa: PLC0415 (after local readiness)

    return cli_main(["serve", "--agent", *sys.argv[1:]])


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
