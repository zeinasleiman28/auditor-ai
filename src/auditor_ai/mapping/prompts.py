"""The mapping agent's prompt content: confidence anchors and worked examples.

The content lives in ``taxonomies/prompts/mapping.yaml`` (design principle 5:
prompt content is data). It is loaded and checked against the taxonomy when
the agent builds its system prompt, so a bad line id or an inconsistent
abstention fails loudly before any request is sent. Each example's answer has
the same shape as the schema the model must follow.

The version of this content is ``PROMPT_VERSION`` in ``agent.py``; the loader
does not hold a second copy of it.
"""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping.saved import BalanceSide
from auditor_ai.taxonomy import Taxonomy, UniqueKeySafeLoader

PROMPT_FILE = Path("prompts") / "mapping.yaml"
"""Relative to ``Settings.taxonomy_dir``, next to the framework files."""

ANCHOR_LEVELS = (0.9, 0.6, 0.3)
"""The confidence anchors the file must define, one each."""


class PromptError(ValueError):
    """The prompt file cannot be used (see the message)."""


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Anchor(_Strict):
    confidence: float = Field(ge=0.0, le=1.0)
    meaning: str = Field(min_length=1)


class ExampleAccount(_Strict):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    balance_side: BalanceSide
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class ExampleAnswer(_Strict):
    code: str = Field(min_length=1, max_length=32)
    rationale: str = Field(min_length=1, max_length=300)
    abstain: bool
    line_id: str | None
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _abstain_iff_no_line(self) -> "ExampleAnswer":
        if self.abstain != (self.line_id is None):
            raise ValueError("abstain must be true exactly when line_id is null")
        return self


class Example(_Strict):
    account: ExampleAccount
    answer: ExampleAnswer

    @model_validator(mode="after")
    def _answer_is_for_the_account(self) -> "Example":
        if self.answer.code != self.account.code:
            raise ValueError("the answer must carry the account's code")
        return self


class PromptSpec(_Strict):
    anchors: tuple[Anchor, ...]
    examples: tuple[Example, ...] = Field(min_length=1)


def _check_against_taxonomy(spec: PromptSpec, taxonomy: Taxonomy) -> None:
    leaves = {i for i, line in taxonomy.lines_by_id().items() if line.sign is not None}
    levels = tuple(sorted((a.confidence for a in spec.anchors), reverse=True))
    if levels != tuple(sorted(ANCHOR_LEVELS, reverse=True)):
        raise PromptError(f"anchors must be exactly {list(ANCHOR_LEVELS)}, found {list(levels)}")
    for example in spec.examples:
        line_id = example.answer.line_id
        if line_id is not None and line_id not in leaves:
            raise PromptError(f"example line {line_id!r} is not a leaf line of the taxonomy")


def load_prompt(path: Path, taxonomy: Taxonomy) -> PromptSpec:
    """Read and check the prompt file. Errors name the file, never its content."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PromptError(f"cannot read prompt file {path}: {exc.strerror}") from exc
    try:
        # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
        # rejects duplicate keys, so only plain data types are constructed.
        data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
        spec = PromptSpec.model_validate(data)
    except yaml.YAMLError as exc:
        raise PromptError(f"{path}: not valid YAML") from exc
    except ValidationError as exc:
        raise PromptError(f"{path}: {exc.error_count()} field error(s) in the prompt file") from exc
    _check_against_taxonomy(spec, taxonomy)
    return spec


def default_prompt(taxonomy: Taxonomy, settings: Settings | None = None) -> PromptSpec:
    """The prompt file under the configured taxonomy directory."""
    s = settings or get_settings()
    return load_prompt(s.taxonomy_dir / PROMPT_FILE, taxonomy)
