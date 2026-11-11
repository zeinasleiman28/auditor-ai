"""Every `auditor-ai` and `auditor-ai-eval` command written in the docs parses with the real
argparse, so a typo in the README, the firm checklist or the demo script cannot survive the
suite. Continuation lines (`\\` or `^`) are joined; a command with `...` is an illustration
and is skipped."""

import re
import shlex
from pathlib import Path, PureWindowsPath

import pytest

from auditor_ai.cli import build_parser
from auditor_ai.evals.runner import build_parser as build_eval_parser

ROOT = Path(__file__).parents[2]
DOCS = ("README.md", "docs/firm-deployment.md", "docs/demo.md")
PROGRAMS = ("auditor-ai", "auditor-ai-eval")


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
