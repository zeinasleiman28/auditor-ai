"""Every `auditor-ai` and `auditor-ai-eval` command written in the docs parses with the real
argparse, so a typo in the README, the firm checklist or the demo script cannot survive the
suite. Continuation lines (`\\` or `^`) are joined; a command with `...` is an illustration
and is skipped."""

import re
import shlex
from pathlib import Path, PureWindowsPath

import pytest

from auditor_ai.cli import _check_serve_args, build_parser
from auditor_ai.config import Settings
from auditor_ai.evals.runner import build_parser as build_eval_parser

ROOT = Path(__file__).parents[2]
DOCS = ("README.md", "docs/firm-deployment.md", "docs/demo.md")
PROGRAMS = ("auditor-ai", "auditor-ai-eval")


def test_manual_launcher_uses_existing_environment_without_a_model() -> None:
    text = (ROOT / "scripts/Start Auditor AI Manual.cmd").read_text(encoding="utf-8")
    assert '".venv\\Scripts\\python.exe" -m auditor_ai.cli serve' in text
    assert "set AUDITOR_AI_LLM_BACKEND=none" in text
    assert "set AUDITOR_AI_CLOUD_LLM_ENABLED=false" in text
    assert "--agent" not in text


def commands_in(text: str) -> list[str]:
    """Command lines inside fenced code blocks, continuation lines joined, prompts stripped."""
    found = []
    for block in re.findall(r"```[a-zA-Z]*\r?\n(.*?)```", text, re.S):
        joined = re.sub(r"[\\^]\r?\n\s*", " ", block)
        for raw in joined.splitlines():
            line = " ".join(raw.split()).removeprefix("$ ").removeprefix("PS> ")
            line = line.removeprefix("uv run ")
            if line.split(maxsplit=1)[0] in PROGRAMS if line else False:
                found.append(line)
    return found


@pytest.mark.parametrize("doc", DOCS)
def test_every_documented_command_parses(doc: str) -> None:
    commands = [c for c in commands_in((ROOT / doc).read_text(encoding="utf-8")) if "..." not in c]
    assert commands, f"{doc} documents no command"
    for command in commands:
        program, *argv = shlex.split(command, posix=False)  # Windows paths keep their backslashes
        parser = build_eval_parser() if program == "auditor-ai-eval" else build_parser()
        try:
            parser.parse_args(argv)
        except SystemExit as exc:  # argparse exits: 0 for --help, 2 for a bad command line
            if exc.code != 0:
                pytest.fail(f"{doc}: {command!r} does not parse (exit {exc.code})")


def test_the_scanner_joins_continuations_and_skips_prose() -> None:
    text = (
        "Run this:\n\n```sh\n$ uv run auditor-ai ingest tb.csv \\\n  --entity X\n"
        "ollama pull qwen2.5:7b-instruct\n```\n\nand in PowerShell\n\n```powershell\n"
        "uv run auditor-ai-eval --client local ^\n  --smoke\n```\n"
    )
    assert commands_in(text) == [
        "auditor-ai ingest tb.csv --entity X",
        "auditor-ai-eval --client local --smoke",
    ]


def test_the_demo_creates_every_folder_it_writes_into() -> None:
    """`--export` and `--metrics-out` do not create a missing folder: the workbook becomes a
    warning and the metrics file is not written. So the demo script must create each output
    folder, with a `New-Item -ItemType Directory` line, before the command that writes there."""
    text = (ROOT / "docs/demo.md").read_text(encoding="utf-8")
    checked = 0
    for command in commands_in(text):
        args = build_parser().parse_args(shlex.split(command, posix=False)[1:])
        for given in (getattr(args, "export", None), getattr(args, "metrics_out", None)):
            target = PureWindowsPath(str(given or ""))  # the demo is PowerShell: outile
            if target.parent == PureWindowsPath():
                continue
            before = text[: text.index(target.name)]
            created = re.findall(r"New-Item -ItemType Directory -Force (\S+)", before)
            assert str(target.parent) in created, f"nothing creates {target.parent} for {target}"
            checked += 1
    assert checked, "the demo no longer writes a file; this test checks nothing"


def env_assignments(text: str) -> dict[str, str]:
    """`$env:AUDITOR_AI_X = "value"` lines of a PowerShell text, as setting name to value."""
    found = re.findall(r'^\$env:AUDITOR_AI_(\w+) = "([^"]*)"\s*$', text, re.M)
    return {name.lower(): value for name, value in found}


def test_the_demo_agent_run_sets_the_batch_size_and_timeout_the_eval_rows_used() -> None:
    """On a CPU the 7B model needs about two minutes per batch of 10 accounts
    (`docs/eval-results.md`). With the defaults (40 accounts per request, 300 s) the
    19-account fixture goes out as one request that times out, and the review queue opens
    with nothing proposed (rehearsal of 12 Nov 2026, failure-matrix row 48). So the block
    that starts `serve --agent` sets both run settings itself, before the command, with
    names and values the real `Settings` accepts: a mistyped variable would be ignored."""
    text = (ROOT / "docs/demo.md").read_text(encoding="utf-8")
    for name in env_assignments(text):
        assert name in Settings.model_fields, f"docs/demo.md sets an unknown setting: {name}"
    blocks = re.findall(r"```powershell\r?\n(.*?)```", text, re.S)
    agent_blocks = [b for b in blocks if re.search(r"auditor-ai serve .*--agent", b)]
    assert agent_blocks, "the demo no longer serves with the agent; this test checks nothing"
    for block in agent_blocks:
        before = block[: block.index("auditor-ai serve")]
        settings = Settings(_env_file=None, **env_assignments(before))
        assert settings.llm_batch_size <= 10, "one request would carry more than 10 accounts"
        assert settings.local_llm_timeout_seconds >= 900, "a slow batch would time out"


# --- The desktop launcher (increment 6) ---------------------------------------------------------

LAUNCHER = ROOT / "scripts" / "Start Auditor AI.cmd"


def test_the_launcher_starts_serve_without_a_file_on_the_local_backend() -> None:
    """The firm double-clicks the launcher and never types a command, so the command inside it
    is checked against the real argparse: `serve` with no file (the start screen), `--agent`,
    no per-file option, and every `set AUDITOR_AI_*` line a real setting with the local
    backend selected."""
    text = LAUNCHER.read_text(encoding="utf-8")
    commands = [line for line in text.splitlines() if "-m auditor_ai.local_start" in line]
    assert commands == ['".venv\\Scripts\\python.exe" -m auditor_ai.local_start']
    # test_local_start checks that this readiness entry calls exactly serve --agent.
    parser = build_parser()
    args = parser.parse_args(["serve", "--agent"])
    assert args.command == "serve"
    assert args.file is None  # the start screen: the file is uploaded in the browser
    assert args.agent is True
    _check_serve_args(parser, args)  # raises SystemExit if a per-file option slipped in
    assignments = dict(re.findall(r"^set AUDITOR_AI_(\w+)=(\S*)\s*$", text, re.M))
    assert assignments, "the launcher selects the backend"
    for name in assignments:
        assert name.lower() in Settings.model_fields, f"unknown setting {name}"
    settings = Settings(_env_file=None, **{k.lower(): v for k, v in assignments.items()})
    assert settings.llm_backend == "local"
    assert settings.cloud_llm_enabled is False
    assert settings.agent_batch_size == 10
    assert settings.local_llm_timeout_seconds == 900
    assert "goto" not in text.lower()  # labels need CRLF; the script must not depend on them


def test_the_launcher_checks_the_environment_and_names_the_deployment_step() -> None:
    """Before starting, the launcher checks the installed project environment and that
    `.env` is in the project folder; a missing one prints what is missing and which step of
    docs/firm-deployment.md fixes it, and waits for a key before the window closes."""
    text = LAUNCHER.read_text(encoding="utf-8")
    deployment = (ROOT / "docs/firm-deployment.md").read_text(encoding="utf-8")
    checks = {
        'if not exist ".venv\\Scripts\\python.exe"': 4,
        'if not exist ".env"': 5,  # step 5 creates .env
    }
    for check, step in checks.items():
        assert check in text, check
        after = text[text.index(check) :]
        block = after[: after.index("exit /b 1")]
        assert f"step {step} of docs\\firm-deployment.md" in block, (check, block)
        assert "pause" in block  # the window stays open until a key is pressed
        assert re.search(rf"^{step}\. \*\*", deployment, re.M), f"deployment step {step} exists"
    assert text.index('if not exist ".venv') < text.index("-m auditor_ai.local_start")
    assert text.index('if not exist ".env"') < text.index("-m auditor_ai.local_start")


def test_the_launcher_window_stays_open_when_the_program_did_not_start() -> None:
    """Increment 7: a second double-click finds the port taken, and the program answers that
    it is already open. The black window must stay until a key is pressed, or nobody reads
    that sentence. The same holds for a program that stopped by itself: an unexpected stop
    ends with code 1, like a review closed without signing, so the window waits on anything
    but 0 and says what to do without assuming which of the two it was (self-check, step 8)."""
    text = LAUNCHER.read_text(encoding="utf-8")
    after = text[text.index("-m auditor_ai.local_start") :]
    assert "if errorlevel 1 (" in after
    block = after[after.index("if errorlevel 1 (") :]
    assert "pause" in block
    assert "press a key" in block.lower()
    assert "If you did not close it yourself" in block
    assert "whoever installed" in block


def test_the_launcher_reaches_windows_with_crlf_line_endings() -> None:
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert re.search(r"^\*\.cmd\s+text\s+eol=crlf\s*$", attributes, re.M)


def test_the_demonstration_launcher_differs_only_in_where_it_saves() -> None:
    """A rehearsal with made-up data must never land beside client files: the demonstration
    launcher is the firm's launcher plus one setting, the private folder, pointed at
    ``out\\demo`` in the project (ignored by git), and a line that says so."""
    demo = (ROOT / "scripts" / "Start Auditor AI Demo.cmd").read_text(encoding="utf-8")
    firm = LAUNCHER.read_text(encoding="utf-8")

    def commands(text: str) -> list[str]:
        return [
            line
            for line in text.splitlines()
            if line and not line.startswith("rem ") and "DEMONSTRATION" not in line
        ]

    added = [line for line in commands(demo) if line not in commands(firm)]
    assert added == ['set "AUDITOR_AI_PRIVATE_DATA_DIR=%CD%\\out\\demo"']
    assert [line for line in commands(firm) if line not in commands(demo)] == []
    assert demo.index("cd /d") < demo.index("AUDITOR_AI_PRIVATE_DATA_DIR")  # %CD% is the project
    assert "private_data_dir" in Settings.model_fields
    assert "echo DEMONSTRATION with made-up data." in demo
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "out/" in ignored  # nothing a rehearsal saves can be committed
    assert "goto" not in demo.lower()


def test_the_hosted_demonstration_launcher_is_for_made_up_data_and_says_so_first() -> None:
    """The online AI is for rehearsals only: the launcher saves under ``out\\demo``, selects the
    hosted backend with real settings, and its first printed lines warn before anything else."""
    text = (ROOT / "scripts" / "Start Auditor AI Demo (hosted AI).cmd").read_text(encoding="utf-8")
    echoes = [line for line in text.splitlines() if line.startswith("echo ")]
    assert echoes[0].startswith("echo MADE-UP DATA ONLY.")
    assert "sent to Anthropic" in echoes[0]
    assignments = dict(re.findall(r"^set \"?AUDITOR_AI_(\w+)=(\S*?)\"?\s*$", text, re.M))
    for name in assignments:
        assert name.lower() in Settings.model_fields, f"unknown setting {name}"
    assert assignments["PRIVATE_DATA_DIR"] == "%CD%\\out\\demo"
    settings = Settings(
        _env_file=None,
        **{k.lower(): v for k, v in assignments.items() if k != "PRIVATE_DATA_DIR"},
    )
    assert settings.llm_backend == "anthropic"
    assert settings.cloud_llm_enabled is True
    assert settings.llm_model == "claude-sonnet-5-5"
    assert text.index("echo MADE-UP") < text.index("if not exist")
    assert "-m auditor_ai.cli serve --agent" in text  # the local-model readiness step is not used
    assert "goto" not in text.lower()
