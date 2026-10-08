"""Smoke test: the installed package imports and exposes its modules.

Real integration tests (file -> TrialBalance -> mappings -> statements) arrive
with the pipeline. Only synthetic data may be used here.
"""

import importlib

import pytest

import auditor_ai


@pytest.mark.integration
@pytest.mark.parametrize(
    "module",
    [
        "auditor_ai.config",
        "auditor_ai.domain",
        "auditor_ai.ingest",
        "auditor_ai.mapping",
        "auditor_ai.statements",
        "auditor_ai.taxonomy",
        "auditor_ai.observability",
    ],
)
def test_module_imports(module: str) -> None:
    assert importlib.import_module(module).__doc__


@pytest.mark.integration
def test_version_comes_from_package_metadata() -> None:
    assert auditor_ai.__version__ == "0.1.0"
