"""Unit tests for loading taxonomy YAML files.

Every structural rule has a failing fixture written to ``tmp_path``; no
invalid files are committed.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from auditor_ai.config import Settings
from auditor_ai.taxonomy import TaxonomyError, TaxonomyStatus, load_framework, load_taxonomy


def _write(tmp_path: Path, data: dict[str, Any] | str, name: str = "tax.yaml") -> Path:
    path = tmp_path / name
    text = data if isinstance(data, str) else yaml.safe_dump(data, allow_unicode=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_committed_ifrs_full_taxonomy_loads() -> None:
    taxonomy = load_framework("ifrs_full")
    assert taxonomy.framework == "ifrs_full"
    assert taxonomy.status is TaxonomyStatus.DRAFT  # until an accountant reviews it
    leaves = [line for line in taxonomy.lines_by_id().values() if line.sign is not None]
    assert len(leaves) == 35  # the IAS 1 minimum line items
    assert list(taxonomy.computed_by_id()) == [
        "pl.gross_profit",
        "pl.profit_loss_from_operating_activities",
        "pl.profit_loss_before_tax",
        "pl.profit_loss",
    ]
    assert taxonomy.profit_to_equity is not None
    assert taxonomy.profit_to_equity.equity == "sofp.equity_before_profit"


def test_load_framework_reads_from_configured_dir(
    tmp_path: Path, taxonomy_data: dict[str, Any]
) -> None:
    _write(tmp_path, taxonomy_data, name="test_framework.yaml")
    settings = Settings(taxonomy_dir=tmp_path)
    assert load_framework("test_framework", settings).framework == "test_framework"


def test_valid_file_loads(tmp_path: Path, taxonomy_data: dict[str, Any]) -> None:
    taxonomy = load_taxonomy(_write(tmp_path, taxonomy_data))
    assert taxonomy.status is TaxonomyStatus.DRAFT


# --- One failing fixture per structural rule --------------------------------


def _set(path: list[Any], value: Any) -> Any:
    def edit(data: dict[str, Any]) -> None:
        target: Any = data
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return edit


def _delete(path: list[Any]) -> Any:
    def edit(data: dict[str, Any]) -> None:
        target: Any = data
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]

    return edit


def _append_line(statement: int, line: dict[str, Any]) -> Any:
    def edit(data: dict[str, Any]) -> None:
        data["statements"][statement]["lines"].append(line)

    return edit


SOFP = ["statements", 0, "lines"]

RULE_CASES = [
    pytest.param(_delete(["framework"]), r"framework\s+Field required", id="missing-framework"),
    pytest.param(_delete(["version"]), r"version\s+Field required", id="missing-version"),
    pytest.param(_delete(["status"]), r"status\s+Field required", id="missing-status"),
    pytest.param(
        _append_line(1, {"id": "sofp.cash", "title": "Again", "sign": "debit"}),
        re.escape("duplicate line id: sofp.cash"),
        id="duplicate-line-id",
    ),
    pytest.param(
        _set([*SOFP, 2, "sign"], "debit"),
        re.escape("has both 'sign' and 'subtotal_of'"),
        id="both-sign-and-subtotal",
    ),
    pytest.param(
        _delete([*SOFP, 0, "sign"]),
        re.escape("has neither 'sign' nor 'subtotal_of'"),
        id="neither-sign-nor-subtotal",
    ),
    pytest.param(
        _set([*SOFP, 2, "subtotal_of"], ["sofp.cash", "sofp.inventory"]),
        re.escape("references unknown line 'sofp.inventory'"),
        id="unknown-reference",
    ),
    pytest.param(
        _set([*SOFP, 2, "subtotal_of"], ["sofp.cash", "pl.revenue"]),
        re.escape("subtotals must stay within one statement"),
        id="cross-statement-reference",
    ),
    pytest.param(
        _set([*SOFP, 2, "subtotal_of"], ["sofp.cash", "sofp.current_assets"]),
        re.escape("subtotal cycle: sofp.current_assets -> sofp.current_assets"),
        id="cycle",
    ),
    pytest.param(
        _set([*SOFP, 2, "subtotal_of"], ["sofp.cash", "sofp.payables"]),
        re.escape("mixes debit and credit"),
        id="mixed-sign-subtotal",
    ),
]


@pytest.mark.parametrize(("edit", "message"), RULE_CASES)
def test_rule_violation_is_reported(
    tmp_path: Path, taxonomy_data: dict[str, Any], edit: Any, message: str
) -> None:
    edit(taxonomy_data)
    path = _write(tmp_path, taxonomy_data)
    with pytest.raises(TaxonomyError, match=message) as exc_info:
        load_taxonomy(path)
    assert str(path) in str(exc_info.value)


# --- File-level failures ----------------------------------------------------


def test_duplicate_yaml_key_is_rejected(tmp_path: Path) -> None:
    text = (
        "framework: f\nversion: '1'\nstatus: DRAFT\nstatements:\n"
        "  - id: sofp\n    title: S\n    lines:\n"
        "      - id: sofp.cash\n        title: Cash\n        sign: debit\n        sign: credit\n"
    )
    with pytest.raises(TaxonomyError, match="duplicate key 'sign'"):
        load_taxonomy(_write(tmp_path, text))


def test_duplicate_top_level_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(TaxonomyError, match="duplicate key 'status'"):
        load_taxonomy(_write(tmp_path, "status: DRAFT\nstatus: REVIEWED\n"))


def test_unhashable_key_is_rejected_as_invalid_yaml(tmp_path: Path) -> None:
    with pytest.raises(TaxonomyError, match="invalid YAML"):
        load_taxonomy(_write(tmp_path, "? [a, b]\n: value\n"))


def test_python_object_tags_are_not_constructed(tmp_path: Path) -> None:
    with pytest.raises(TaxonomyError, match="invalid YAML"):
        load_taxonomy(_write(tmp_path, "framework: !!python/object/apply:os.getcwd []\n"))


def test_malformed_yaml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(TaxonomyError, match="invalid YAML"):
        load_taxonomy(_write(tmp_path, "framework: [unclosed\n"))


@pytest.mark.parametrize("text", ["- a\n- b\n", "just text\n", ""])
def test_non_mapping_top_level_is_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(TaxonomyError, match="top level must be a mapping"):
        load_taxonomy(_write(tmp_path, text))


def test_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(TaxonomyError, match="cannot read taxonomy file"):
        load_taxonomy(tmp_path / "absent.yaml")


@pytest.mark.parametrize("name", ["../secrets", "IFRS", "ifrs-full", "", "a/b"])
def test_invalid_framework_name_is_rejected(name: str) -> None:
    with pytest.raises(TaxonomyError, match="invalid framework name"):
        load_framework(name)


def test_framework_field_must_match_file_name(
    tmp_path: Path, taxonomy_data: dict[str, Any]
) -> None:
    _write(tmp_path, taxonomy_data, name="other.yaml")
    with pytest.raises(TaxonomyError, match="file name and the framework field must match"):
        load_framework("other", Settings(taxonomy_dir=tmp_path))
