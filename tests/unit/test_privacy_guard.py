"""Privacy guard: git must never track client data under data/private/ (principle 8).

These tests ask git itself, so they cover the real index and the real ignore
rules, not a copy of them. A missing git is a failure, not a skip: the guard
must not pass silently.
"""

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]
PRIVATE = "data/private"
PLACEHOLDERS = {"data/private/.gitkeep", "data/private/README.md"}
"""The only files under data/private/ that may be committed (see data/private/README.md)."""


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git is needed to check that no client data is tracked")
    return subprocess.run(  # noqa: S603 (fixed executable, fixed arguments)
        [git, *args], cwd=ROOT, capture_output=True, text=True, check=False
    )


def test_no_file_under_data_private_is_tracked_by_git() -> None:
    listed = _git("ls-files", "--", PRIVATE)
    assert listed.returncode == 0, listed.stderr
    tracked = {line for line in listed.stdout.splitlines() if line}
    unexpected = tracked - PLACEHOLDERS
    # Report a count only: the file names of client data are themselves confidential.
    assert not unexpected, f"{len(unexpected)} client file(s) tracked under {PRIVATE}/"


def test_git_ignores_any_new_file_under_data_private() -> None:
    for path in (f"{PRIVATE}/new-client-tb.csv", f"{PRIVATE}/mappings/acme/2025-12-31.yaml"):
        assert _git("check-ignore", "-q", "--no-index", path).returncode == 0, path


def test_the_placeholders_are_not_ignored() -> None:
    for path in sorted(PLACEHOLDERS):
        assert _git("check-ignore", "-q", "--no-index", path).returncode == 1, path


def test_git_ignores_everything_a_sign_off_writes_under_data_private() -> None:
    """The three files of a release, for any client and period, are ignored by git before they
    exist: the browser click-through used to sign off under ``data/private`` and check
    ``git status``; it now signs off in a temporary folder, and this asks git the same question."""
    paths = [
        "data/private/mappings/browser-demo/2025-12-31.yaml",
        "data/private/releases/browser-demo/2025-12-31.statements.json",
        "data/private/releases/browser-demo/2025-12-31.signoff.yaml",
        "data/private/some-client.xlsx",
    ]
    completed = _git("check-ignore", *paths)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.split() == paths
