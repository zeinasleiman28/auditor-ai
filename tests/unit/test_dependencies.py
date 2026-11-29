"""The runtime dependency set is a decision, not a drift: a future ``uv add`` fails here first."""

import re
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"

APPROVED_RUNTIME = frozenset(
    {
        "anthropic",
        "defusedxml",
        "openpyxl",
        "pydantic",
        "pydantic-settings",
        "pyyaml",
        # Increment 5 (approved 29 Oct 2026): the local review server.
        "fastapi",
        "uvicorn",
        # Increment 8 (approved 21 Nov 2026): reading old .xls trial balances.
        "xlrd",
    }
)


def _name(requirement: str) -> str:
    """``"pydantic>=2.13.5"`` -> ``"pydantic"``; extras and markers are dropped."""
    match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
    assert match, requirement
    return match.group(1).lower()


def test_runtime_dependencies_are_exactly_the_approved_set() -> None:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    names = {_name(r) for r in data["project"]["dependencies"]}
    assert names == APPROVED_RUNTIME


def test_httpx_is_a_dev_dependency_only() -> None:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    dev = {_name(r) for r in data["dependency-groups"]["dev"]}
    runtime = {_name(r) for r in data["project"]["dependencies"]}
    assert "httpx" in dev
    assert "httpx" not in runtime


def test_playwright_is_a_dev_dependency_only() -> None:
    """The browser click-through tests need it; the application never does."""
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    dev = {_name(r) for r in data["dependency-groups"]["dev"]}
    runtime = {_name(r) for r in data["project"]["dependencies"]}
    assert "playwright" in dev
    assert "playwright" not in runtime
