"""The prompt file: its shape, its checks against the taxonomy, and its isolation from the evals."""

import re
from pathlib import Path

import openpyxl
import pytest
import yaml

from auditor_ai.mapping.prompts import Example, PromptError, default_prompt, load_prompt
from auditor_ai.taxonomy import Taxonomy, load_framework

ROOT = Path(__file__).parents[2]
SYNTHETIC = ROOT / "data" / "synthetic"
PROMPT = ROOT / "taxonomies" / "prompts" / "mapping.yaml"
IFRS: Taxonomy = load_framework("ifrs_full")


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", text).casefold().strip()


def _synthetic_corpus() -> str:
    """Every cell of every fixture file, and every sidecar, as one normalised string."""
    parts: list[str] = []
    for path in SYNTHETIC.iterdir():
        if path.suffix in {".csv", ".yaml"}:
            parts.append(path.read_text(encoding="utf-8"))
        elif path.suffix == ".xlsx":
            book = openpyxl.load_workbook(path, read_only=True, data_only=True)
            for sheet in book.worksheets:
                for row in sheet.iter_rows(values_only=True):
                    parts += [str(cell) for cell in row if cell is not None]
            book.close()
    return _normal("\n".join(parts))


def test_the_shipped_prompt_loads_against_the_taxonomy() -> None:
    spec = load_prompt(PROMPT, IFRS)
    assert sorted(a.confidence for a in spec.anchors) == [0.3, 0.6, 0.9]
    assert len(spec.examples) >= 3
    assert any(e.answer.abstain for e in spec.examples)
    assert any(not e.answer.abstain for e in spec.examples)


def test_default_prompt_reads_the_taxonomy_directory() -> None:
    assert default_prompt(IFRS) == load_prompt(PROMPT, IFRS)


def test_example_names_do_not_appear_in_the_synthetic_set() -> None:
    """Test 4: invented names only. An example copied from the eval set would be memorised."""
    corpus = _synthetic_corpus()
    assert len(corpus) > 1000  # the scan really read the fixtures
    spec = load_prompt(PROMPT, IFRS)
    leaked = [e.account.name for e in spec.examples if _normal(e.account.name) in corpus]
    assert leaked == []


def test_an_abstention_must_have_no_line() -> None:
    bad = {
        "account": {"code": "4907", "name": "X", "balance_side": "debit", "currency": "USD"},
        "answer": {
            "code": "4907",
            "rationale": "no line",
            "abstain": True,
            "line_id": "pl.revenue",
            "confidence": 0.3,
        },
    }
    with pytest.raises(ValueError, match="abstain must be true exactly when line_id is null"):
        Example.model_validate(bad)


def test_an_example_answer_must_be_for_its_own_account() -> None:
    bad = {
        "account": {"code": "4907", "name": "X", "balance_side": "debit", "currency": "USD"},
        "answer": {
            "code": "5121",
            "rationale": "wrong account",
            "abstain": False,
            "line_id": "sofp.cash_and_cash_equivalents",
            "confidence": 0.9,
        },
    }
    with pytest.raises(ValueError, match="the answer must carry the account's code"):
        Example.model_validate(bad)


def _write(tmp_path: Path, data: dict[str, object]) -> Path:
    path = tmp_path / "mapping.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _spec_data() -> dict[str, object]:
    return yaml.safe_load(PROMPT.read_text(encoding="utf-8"))


def test_an_unknown_line_in_an_example_is_refused(tmp_path: Path) -> None:
    data = _spec_data()
    data["examples"][0]["answer"]["line_id"] = "sofp.made_up"  # type: ignore[index]
    with pytest.raises(PromptError, match="not a leaf line of the taxonomy"):
        load_prompt(_write(tmp_path, data), IFRS)


def test_a_subtotal_in_an_example_is_refused(tmp_path: Path) -> None:
    data = _spec_data()
    data["examples"][0]["answer"]["line_id"] = "sofp.current_assets"  # type: ignore[index]
    with pytest.raises(PromptError, match="not a leaf line of the taxonomy"):
        load_prompt(_write(tmp_path, data), IFRS)


def test_missing_anchor_level_is_refused(tmp_path: Path) -> None:
    data = _spec_data()
    data["anchors"] = data["anchors"][:2]  # type: ignore[index]
    with pytest.raises(PromptError, match="anchors must be exactly"):
        load_prompt(_write(tmp_path, data), IFRS)


def test_unknown_key_is_refused(tmp_path: Path) -> None:
    data = _spec_data()
    data["version"] = "2"  # the version lives in agent.py, not here
    with pytest.raises(PromptError, match="field error"):
        load_prompt(_write(tmp_path, data), IFRS)


def test_duplicate_key_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "mapping.yaml"
    path.write_text("anchors: []\nanchors: []\n", encoding="utf-8")
    with pytest.raises(PromptError, match="not valid YAML"):
        load_prompt(path, IFRS)


def test_missing_file_names_the_file(tmp_path: Path) -> None:
    with pytest.raises(PromptError, match="cannot read prompt file"):
        load_prompt(tmp_path / "absent.yaml", IFRS)
