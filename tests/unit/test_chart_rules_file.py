"""Unit tests for chart rules loaded from ``taxonomies/charts/<name>.yaml``."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from auditor_ai.config import Settings
from auditor_ai.mapping import ChartRules, ChartRulesError, ChartSpec
from auditor_ai.mapping.rules import load_chart_spec
from auditor_ai.taxonomy import Taxonomy

CHARTS = Path(__file__).parents[2] / "taxonomies" / "charts"

# The table as it was in code before the move to data (roadmap step 2). The file must
# reproduce it exactly: this is a port, not a change of rules.
FORMER_SECTIONS: dict[str, frozenset[str]] = {
    "1": frozenset(
        {"sofp.equity_before_profit", "sofp.noncurrent_liabilities", "sofp.current_liabilities"}
    ),
    "2": frozenset({"sofp.noncurrent_assets"}),
    "3": frozenset({"sofp.current_assets"}),
    "4": frozenset(
        {
            "sofp.noncurrent_assets",
            "sofp.current_assets",
            "sofp.noncurrent_liabilities",
            "sofp.current_liabilities",
        }
    ),
    "5": frozenset({"sofp.current_assets", "sofp.current_liabilities"}),
    "6": frozenset({"pl.expenses"}),
    "7": frozenset({"pl.income"}),
}
FORMER_LINES: dict[str, frozenset[str]] = {
    "3": frozenset({"sofp.inventories"}),
    "5": frozenset(
        {
            "sofp.cash_and_cash_equivalents",
            "sofp.other_current_financial_assets",
            "sofp.current_borrowings",
        }
    ),
}


def spec_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "chart": "demo",
        "version": "0.1",
        "status": "DRAFT",
        "framework": "ifrs_full",
        "classes": {
            "5": {"sections": ["sofp.current_assets"], "lines": ["sofp.cash_and_cash_equivalents"]},
            "7": {"sections": ["pl.income"]},
        },
    }
    data.update(overrides)
    return data


# --- The committed Lebanese file ----------------------------------------------------


def test_lebanese_file_reproduces_the_former_code_table(ifrs: Taxonomy) -> None:
    rules = ChartRules.load(ifrs, "lebanese")
    assert dict(rules.sections_by_class) == FORMER_SECTIONS
    assert dict(rules.lines_by_class) == FORMER_LINES


def test_default_chart_comes_from_settings(ifrs: Taxonomy) -> None:
    assert ChartRules.load(ifrs) == ChartRules.load(ifrs, "lebanese")
    assert Settings(_env_file=None).chart_rules == "lebanese"


def test_lebanese_file_is_draft_and_names_its_framework() -> None:
    spec = load_chart_spec(CHARTS / "lebanese.yaml")
    assert spec.chart == "lebanese"
    assert spec.framework == "ifrs_full"
    assert spec.status.value == "DRAFT"


# --- Loading --------------------------------------------------------------------------


def test_missing_file_names_the_path(ifrs: Taxonomy) -> None:
    with pytest.raises(ChartRulesError, match=r"cannot read chart rules file .*no_such\.yaml"):
        ChartRules.load(ifrs, "no_such")


@pytest.mark.parametrize("name", ["Lebanese", "../lebanese", "lebanese.yaml", ""])
def test_invalid_names_are_rejected(ifrs: Taxonomy, name: str) -> None:
    with pytest.raises(ChartRulesError, match="invalid chart rules name"):
        ChartRules.load(ifrs, name)


def test_file_name_and_chart_field_must_match(ifrs: Taxonomy, tmp_path: Path) -> None:
    (tmp_path / "charts").mkdir()
    (tmp_path / "charts" / "other.yaml").write_text(yaml.safe_dump(spec_data()), encoding="utf-8")
    settings = Settings(_env_file=None, taxonomy_dir=tmp_path)
    with pytest.raises(ChartRulesError, match="declares chart 'demo'"):
        ChartRules.load(ifrs, "other", settings)


def test_settings_choose_the_file(ifrs: Taxonomy, tmp_path: Path) -> None:
    (tmp_path / "charts").mkdir()
    (tmp_path / "charts" / "demo.yaml").write_text(yaml.safe_dump(spec_data()), encoding="utf-8")
    settings = Settings(_env_file=None, taxonomy_dir=tmp_path, chart_rules="demo")
    rules = ChartRules.load(ifrs, settings=settings)
    assert set(rules.sections_by_class) == {"5", "7"}
    assert rules.violations("701", "sofp.cash_and_cash_equivalents")
    assert rules.violations("512", "sofp.cash_and_cash_equivalents") == []


def test_invalid_yaml_and_duplicate_keys_are_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("classes: [", encoding="utf-8")
    with pytest.raises(ChartRulesError, match="invalid YAML"):
        load_chart_spec(bad)
    bad.write_text("chart: a\nchart: b\n", encoding="utf-8")
    with pytest.raises(ChartRulesError, match="duplicate key"):
        load_chart_spec(bad)
    bad.write_text("- 1\n", encoding="utf-8")
    with pytest.raises(ChartRulesError, match="top level must be a mapping, got list"):
        load_chart_spec(bad)


# --- The spec model -----------------------------------------------------------------


def test_unquoted_class_key_is_rejected() -> None:
    data = spec_data(classes={1: {"sections": ["sofp.current_assets"]}})
    with pytest.raises(ValueError, match="must be a quoted string in the YAML file, got int"):
        ChartSpec.model_validate(data)


@pytest.mark.parametrize("key", ["10", "a", "", "1a"])
def test_class_key_is_one_digit(key: str) -> None:
    with pytest.raises(ValueError, match="String should match pattern"):
        ChartSpec.model_validate(spec_data(classes={key: {"sections": ["pl.income"]}}))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"status": "FINAL"}, "Input should be"),
        ({"classes": {}}, "at least 1"),
        ({"classes": {"7": {"sections": []}}}, "at least 1"),
        ({"classes": {"7": {"sections": ["pl.income"], "extra": 1}}}, "Extra inputs"),
        ({"extra": True}, "Extra inputs"),
        ({"chart": 5}, "must be a quoted string"),
    ],
)
def test_malformed_specs_are_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ChartSpec.model_validate(spec_data(**overrides))


# --- Binding to the taxonomy ------------------------------------------------------------


def test_other_framework_is_refused(ifrs: Taxonomy) -> None:
    spec = ChartSpec.model_validate(spec_data(framework="other"))
    with pytest.raises(ChartRulesError, match=re.escape("for framework 'other'; the loaded")):
        ChartRules.from_spec(spec, ifrs)


@pytest.mark.parametrize(
    ("classes", "problem"),
    [
        ({"7": {"sections": ["pl.revenue"]}}, "class 7: section 'pl.revenue' is not a subtotal"),
        ({"7": {"sections": ["pl.nope"]}}, "class 7: section 'pl.nope' is not a line"),
        (
            {"7": {"sections": ["pl.income"], "lines": ["pl.income"]}},
            "class 7: line 'pl.income' is not a leaf",
        ),
        (
            {"7": {"sections": ["pl.income"], "lines": ["pl.nope"]}},
            "class 7: line 'pl.nope' is not a line",
        ),
        (
            {"7": {"sections": ["pl.income"], "lines": ["sofp.inventories"]}},
            "class 7: line 'sofp.inventories' is not under its sections",
        ),
    ],
)
def test_each_binding_rule_has_its_own_message(
    ifrs: Taxonomy, classes: dict[str, Any], problem: str
) -> None:
    spec = ChartSpec.model_validate(spec_data(classes=classes))
    with pytest.raises(ChartRulesError) as exc_info:
        ChartRules.from_spec(spec, ifrs)
    assert str(exc_info.value) == f"chart rules do not fit taxonomy 'ifrs_full': {problem}"


def test_lines_without_sections_are_refused(ifrs: Taxonomy) -> None:
    with pytest.raises(ChartRulesError, match="class 5: lines given without sections"):
        ChartRules.for_taxonomy(ifrs, {}, {"5": frozenset({"sofp.cash_and_cash_equivalents"})})


def test_all_problems_are_listed_in_order(ifrs: Taxonomy) -> None:
    sections = {"7": frozenset({"pl.revenue"}), "1": frozenset({"sofp.nope"})}
    with pytest.raises(ChartRulesError) as exc_info:
        ChartRules.for_taxonomy(ifrs, sections, {})
    assert str(exc_info.value) == (
        "chart rules do not fit taxonomy 'ifrs_full': "
        "class 1: section 'sofp.nope' is not a line; "
        "class 7: section 'pl.revenue' is not a subtotal"
    )


def test_unknown_section_with_lines_reports_both_problems(ifrs: Taxonomy) -> None:
    spec = ChartSpec.model_validate(
        spec_data(classes={"7": {"sections": ["pl.nope"], "lines": ["pl.revenue"]}})
    )
    with pytest.raises(ChartRulesError) as exc_info:
        ChartRules.from_spec(spec, ifrs)
    assert str(exc_info.value) == (
        "chart rules do not fit taxonomy 'ifrs_full': "
        "class 7: section 'pl.nope' is not a line; "
        "class 7: line 'pl.revenue' is not under its sections"
    )


def test_structurally_invalid_file_names_the_path(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(spec_data(status="FINAL")), encoding="utf-8")
    with pytest.raises(ChartRulesError, match=r"bad\.yaml: invalid chart rules"):
        load_chart_spec(bad)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("62615", ("62615", ("Postage and telecommunications",))),
        ("62615001", ("62615", ("Postage and telecommunications",))),
        ("15510001", ("1551", ("Provisions for deferred charges",))),
        ("1111002", ("111", ("Legal reserves",))),
        ("371", ("37", ("GOODS FOR RESALE",))),
        ("000000", None),
    ],
)
def test_english_catalog_finds_the_longest_named_prefix(
    ifrs: Taxonomy, code: str, expected: tuple[str, tuple[str, ...]] | None
) -> None:
    assert ChartRules.load(ifrs, "lebanese").lookup_account(code) == expected


def test_chart_catalog_rejects_duplicate_account_codes(tmp_path: Path) -> None:
    chart_file = tmp_path / "demo.yaml"
    chart_file.write_text(
        yaml.safe_dump(spec_data(account_catalog="demo.accounts.yaml")), encoding="utf-8"
    )
    (tmp_path / "demo.accounts.yaml").write_text(
        '"111": "Legal reserves"\n"111": "Other reserves"\n', encoding="utf-8"
    )
    with pytest.raises(ChartRulesError, match=r"demo\.accounts\.yaml: invalid YAML"):
        load_chart_spec(chart_file)
