"""``auditor_ai.synthetic`` is for tests and evaluations only.

Production code must never import it: fixtures describe fabricated data, and a
dependency on them would be a dependency on test data.
"""

import ast
from pathlib import Path

SRC = Path(__file__).parents[2] / "src" / "auditor_ai"
FORBIDDEN = "auditor_ai.synthetic"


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
        path for path in SRC.rglob("*.py") if "synthetic" not in path.relative_to(SRC).parts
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
