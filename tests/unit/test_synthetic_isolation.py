"""Import isolation rules, checked statically.

* ``auditor_ai.synthetic`` and ``auditor_ai.evals`` are for tests and
  evaluations only. Production code must never import them: fixtures describe
  fabricated data, and a dependency on them would be a dependency on test data.
* The LLM SDK (``anthropic``) is imported only by the adapter module. Loading it
  costs about three seconds, so the rest of the package, and every test that
  does not exercise the adapter, must stay free of it.
"""

import ast
from pathlib import Path

SRC = Path(__file__).parents[2] / "src" / "auditor_ai"
FORBIDDEN = ("auditor_ai.synthetic", "auditor_ai.evals")
NON_PRODUCTION = {"synthetic", "evals"}
SDK = "anthropic"
ADAPTER = Path("mapping") / "anthropic_client.py"


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def production_modules() -> list[Path]:
    return sorted(
        path for path in SRC.rglob("*.py") if not NON_PRODUCTION & set(path.relative_to(SRC).parts)
    )


def test_production_modules_exist() -> None:
    assert len(production_modules()) > 10


def test_no_production_module_imports_the_synthetic_package() -> None:
    offenders = {
        str(path.relative_to(SRC)): sorted(
            n for n in imported_modules(path) if n.startswith(FORBIDDEN)
        )
        for path in production_modules()
    }
    assert {k: v for k, v in offenders.items() if v} == {}


def test_the_detector_sees_imports() -> None:
    # The synthetic package imports itself; if this failed, the test above would be vacuous.
    assert "auditor_ai.synthetic.models" in imported_modules(SRC / "synthetic" / "loader.py")


def test_only_the_adapter_imports_the_llm_sdk() -> None:
    importers = sorted(
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.py")
        if any(n == SDK or n.startswith(f"{SDK}.") for n in imported_modules(path))
    )
    assert importers == [str(ADAPTER)]


def test_the_mapping_package_does_not_import_the_adapter() -> None:
    package = imported_modules(SRC / "mapping" / "__init__.py")
    assert not any("anthropic_client" in n for n in package)


def test_the_evals_package_is_detected_as_non_production() -> None:
    assert all("evals" not in path.parts for path in production_modules())
    assert "auditor_ai.synthetic" in imported_modules(SRC / "evals" / "runner.py")
