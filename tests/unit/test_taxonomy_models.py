"""Unit tests for the taxonomy contracts. Each structural rule has its own test."""

import re
from typing import Any

import pytest
from pydantic import ValidationError

from auditor_ai.taxonomy.models import Sign, Taxonomy, TaxonomyStatus


def _lines(data: dict[str, Any], statement: int = 0) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = data["statements"][statement]["lines"]
    return lines


def test_valid_taxonomy_is_accepted(taxonomy_data: dict[str, Any]) -> None:
    taxonomy = Taxonomy.model_validate(taxonomy_data)
    assert taxonomy.status is TaxonomyStatus.DRAFT
    assert list(taxonomy.lines_by_id()) == [
        "sofp.cash",
        "sofp.receivables",
        "sofp.current_assets",
        "sofp.payables",
        "pl.revenue",
    ]


def test_models_are_frozen(taxonomy_data: dict[str, Any]) -> None:
    taxonomy = Taxonomy.model_validate(taxonomy_data)
    with pytest.raises(ValidationError):
        taxonomy.status = TaxonomyStatus.REVIEWED  # type: ignore[misc]


def test_unknown_fields_are_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[0]["formula"] = "sofp.cash * 2"
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Taxonomy.model_validate(taxonomy_data)


def test_sign_of_leaf_and_subtotal(taxonomy_data: dict[str, Any]) -> None:
    taxonomy = Taxonomy.model_validate(taxonomy_data)
    assert taxonomy.sign_of("sofp.payables") is Sign.CREDIT
    assert taxonomy.sign_of("sofp.current_assets") is Sign.DEBIT


def test_nested_subtotal_takes_sign_of_its_leaves(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data).append(
        {"id": "sofp.total_assets", "title": "Total", "subtotal_of": ["sofp.current_assets"]}
    )
    taxonomy = Taxonomy.model_validate(taxonomy_data)
    assert taxonomy.sign_of("sofp.total_assets") is Sign.DEBIT


# --- Required metadata ------------------------------------------------------


@pytest.mark.parametrize("field", ["framework", "version", "status"])
def test_missing_metadata_is_rejected(taxonomy_data: dict[str, Any], field: str) -> None:
    del taxonomy_data[field]
    with pytest.raises(ValidationError, match=rf"{field}\s+Field required"):
        Taxonomy.model_validate(taxonomy_data)


@pytest.mark.parametrize("field", ["framework", "version"])
def test_empty_metadata_is_rejected(taxonomy_data: dict[str, Any], field: str) -> None:
    taxonomy_data[field] = ""
    with pytest.raises(ValidationError, match=field):
        Taxonomy.model_validate(taxonomy_data)


def test_unknown_status_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    taxonomy_data["status"] = "APPROVED"
    with pytest.raises(ValidationError, match="PLACEHOLDER', 'DRAFT' or 'REVIEWED'"):
        Taxonomy.model_validate(taxonomy_data)


def test_empty_statement_list_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    taxonomy_data["statements"] = []
    with pytest.raises(ValidationError, match="at least 1 item"):
        Taxonomy.model_validate(taxonomy_data)


# --- Unique ids -------------------------------------------------------------


def test_duplicate_line_id_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data, 1).append({"id": "sofp.cash", "title": "Cash again", "sign": "debit"})
    with pytest.raises(ValidationError, match=re.escape("duplicate line id: sofp.cash")):
        Taxonomy.model_validate(taxonomy_data)


def test_duplicate_statement_id_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    taxonomy_data["statements"][1]["id"] = "sofp"
    with pytest.raises(ValidationError, match="duplicate statement id: sofp"):
        Taxonomy.model_validate(taxonomy_data)


# --- Sign xor subtotal_of ---------------------------------------------------


def test_line_with_both_sign_and_subtotal_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[2]["sign"] = "debit"
    with pytest.raises(ValidationError, match="has both 'sign' and 'subtotal_of'"):
        Taxonomy.model_validate(taxonomy_data)


def test_line_with_neither_sign_nor_subtotal_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    del _lines(taxonomy_data)[0]["sign"]
    with pytest.raises(ValidationError, match="has neither 'sign' nor 'subtotal_of'"):
        Taxonomy.model_validate(taxonomy_data)


def test_empty_subtotal_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[2]["subtotal_of"] = []
    with pytest.raises(ValidationError, match="has an empty 'subtotal_of'"):
        Taxonomy.model_validate(taxonomy_data)


def test_subtotal_listing_a_line_twice_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[2]["subtotal_of"] = ["sofp.cash", "sofp.cash"]
    with pytest.raises(ValidationError, match=re.escape("lists sofp.cash more than once")):
        Taxonomy.model_validate(taxonomy_data)


# --- References -------------------------------------------------------------


def test_subtotal_referencing_unknown_line_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[2]["subtotal_of"] = ["sofp.cash", "sofp.inventory"]
    expected = re.escape("references unknown line 'sofp.inventory'")
    with pytest.raises(ValidationError, match=expected):
        Taxonomy.model_validate(taxonomy_data)


def test_subtotal_across_statements_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[2]["subtotal_of"] = ["sofp.cash", "pl.revenue"]
    with pytest.raises(ValidationError, match="subtotals must stay within one statement"):
        Taxonomy.model_validate(taxonomy_data)


# --- Cycles -----------------------------------------------------------------


def test_self_referencing_subtotal_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[2]["subtotal_of"] = ["sofp.cash", "sofp.current_assets"]
    expected = re.escape("subtotal cycle: sofp.current_assets -> sofp.current_assets")
    with pytest.raises(ValidationError, match=expected):
        Taxonomy.model_validate(taxonomy_data)


def test_indirect_cycle_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    lines = _lines(taxonomy_data)
    lines.append({"id": "sofp.a", "title": "A", "subtotal_of": ["sofp.b"]})
    lines.append({"id": "sofp.b", "title": "B", "subtotal_of": ["sofp.a"]})
    with pytest.raises(ValidationError, match=r"subtotal cycle: sofp.a -> sofp.b -> sofp.a"):
        Taxonomy.model_validate(taxonomy_data)


def test_shared_child_is_not_a_cycle(taxonomy_data: dict[str, Any]) -> None:
    # Two subtotals may include the same line (a diamond), which is not a cycle.
    lines = _lines(taxonomy_data)
    lines.append({"id": "sofp.cash_only", "title": "Cash only", "subtotal_of": ["sofp.cash"]})
    lines.append(
        {
            "id": "sofp.total",
            "title": "Total",
            "subtotal_of": ["sofp.current_assets", "sofp.cash_only"],
        }
    )
    Taxonomy.model_validate(taxonomy_data)


# --- Uniform signs ----------------------------------------------------------


def test_mixed_sign_subtotal_is_rejected(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data)[2]["subtotal_of"] = ["sofp.cash", "sofp.payables"]
    expected = re.escape("'sofp.current_assets' mixes debit and credit")
    with pytest.raises(ValidationError, match=expected):
        Taxonomy.model_validate(taxonomy_data)


def test_mixed_signs_are_detected_through_nesting(taxonomy_data: dict[str, Any]) -> None:
    _lines(taxonomy_data).append(
        {
            "id": "sofp.net",
            "title": "Net",
            "subtotal_of": ["sofp.current_assets", "sofp.payables"],
        }
    )
    with pytest.raises(ValidationError, match=re.escape("'sofp.net' mixes debit and credit")):
        Taxonomy.model_validate(taxonomy_data)
