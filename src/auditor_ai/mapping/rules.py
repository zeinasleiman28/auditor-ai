"""Chart-of-accounts rules: which statement sections an account may map to.

The rules are **data**, not code (design principle 5): a YAML file under
``<taxonomy_dir>/charts/<name>.yaml`` lists, per chart class (the first digit of
an account code), the taxonomy subtotals an account may map into and, where the
chart is unambiguous, the exact leaf lines. ``ChartRules.load`` reads the file
named by ``Settings.chart_rules`` (``lebanese`` by default) and binds it to a
taxonomy, checking that every id exists, that sections are subtotals, and that
narrow lines are leaves under the class's sections. A renamed taxonomy line
therefore fails at startup instead of silently allowing everything.

The Lebanese General Chart of Accounts (``charts/lebanese.yaml``):

  1 Capital accounts      -> equity, long-term liabilities, provisions
  2 Fixed assets          -> non-current assets
  3 Inventories           -> inventories
  4 Third-party accounts  -> receivables / payables / tax / other (either side)
  5 Financial accounts    -> cash, current financial assets, short-term borrowings
  6 Expenses              -> expense lines
  7 Revenues              -> income lines

TO CONFIRM WITH THE FIRM: how strictly clients follow the chart, and whether
classes 8 and 9 appear in trial balances. Codes outside the listed classes are
a review flag, not a violation.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain.mapping import QuotedLineId
from auditor_ai.domain.text import QuotedLabel, QuotedStr
from auditor_ai.taxonomy import Sign, Taxonomy, TaxonomyStatus, UniqueKeySafeLoader

CHARTS_SUBDIR = "charts"
"""Folder under ``Settings.taxonomy_dir`` that holds the chart rule files."""

_CHART_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

ChartClass = Annotated[QuotedStr, StringConstraints(pattern=r"^[0-9]$")]
"""A chart class: one digit, quoted in the YAML so ``1`` is not read as a number."""


class ChartRulesError(ValueError):
    """The rules file is missing or malformed, or references lines the taxonomy does not have."""


class ClassRule(BaseModel):
    """What one chart class may map to."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sections: tuple[QuotedLineId, ...] = Field(min_length=1)
    """Taxonomy subtotals; any leaf under one of them is allowed."""
    lines: tuple[QuotedLineId, ...] = ()
    """Exact leaf lines, when the chart is unambiguous. Empty means any leaf of the sections."""


AccountPrefix = Annotated[QuotedStr, StringConstraints(pattern=r"^[0-9]{2,12}$")]
AccountNames = Annotated[tuple[QuotedLabel, ...], Field(min_length=1)]
CatalogFile = Annotated[QuotedStr, StringConstraints(pattern=r"^[a-z][a-z0-9_]*\.accounts\.yaml$")]
_ACCOUNT_CATALOG = TypeAdapter(dict[AccountPrefix, QuotedLabel])


def longest_prefix(account_code: str, table: Mapping[str, object]) -> str | None:
    """Find the longest leading code present in the given reference table."""
    return next(
        (
            account_code[:size]
            for size in range(len(account_code), 1, -1)
            if account_code[:size] in table
        ),
        None,
    )


class ReferenceRule(BaseModel):
    """A standard account meaning and a candidate statement destination."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    meaning: QuotedLabel
    line: QuotedLineId
    names: tuple[QuotedLabel, ...] = Field(min_length=1)
    conflicts: tuple[QuotedLabel, ...] = ()
    review_names: tuple[QuotedLabel, ...] = ()
    """Exact alternative labels that share the destination and require review."""
    suggest_by_code_for_review: bool = False
    review_reason: QuotedLabel | None = None
    expected_balance: Sign | None = None
    """Normal account balance when it differs from the destination line (a contra account)."""


class ChartSpec(BaseModel):
    """A chart rules file as data, before it is bound to a taxonomy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chart: QuotedStr
    version: QuotedLabel
    status: TaxonomyStatus
    framework: QuotedStr
    """The taxonomy whose line ids the rules use."""
    classes: dict[ChartClass, ClassRule] = Field(min_length=1)
    reference: dict[AccountPrefix, ReferenceRule] = Field(default_factory=dict)
    account_catalog: CatalogFile | None = None
    account_names: dict[AccountPrefix, AccountNames] = Field(default_factory=dict)


@dataclass(frozen=True)
class ChartRules:
    """Chart-class rules bound to one taxonomy."""

    taxonomy: Taxonomy
    sections_by_class: Mapping[str, frozenset[str]]
    lines_by_class: Mapping[str, frozenset[str]]
    reference: Mapping[str, ReferenceRule] = field(default_factory=dict)
    account_names: Mapping[str, AccountNames] = field(default_factory=dict)

    @classmethod
    def load(
        cls, taxonomy: Taxonomy, name: str | None = None, settings: Settings | None = None
    ) -> "ChartRules":
        """Load ``<taxonomy_dir>/charts/<name>.yaml`` (default: ``Settings.chart_rules``)."""
        s = settings or get_settings()
        chart = name if name is not None else s.chart_rules
        if not _CHART_NAME.match(chart):
            raise ChartRulesError(f"invalid chart rules name {chart!r}")
        spec = load_chart_spec(s.taxonomy_dir / CHARTS_SUBDIR / f"{chart}.yaml")
        if spec.chart != chart:
            raise ChartRulesError(
                f"{chart}.yaml declares chart {spec.chart!r}; the file name and the chart "
                "field must match"
            )
        return cls.from_spec(spec, taxonomy)

    @classmethod
    def from_spec(cls, spec: ChartSpec, taxonomy: Taxonomy) -> "ChartRules":
        """Bind a parsed rules file to a taxonomy, checking every reference."""
        if spec.framework != taxonomy.framework:
            raise ChartRulesError(
                f"chart rules {spec.chart!r} are for framework {spec.framework!r}; "
                f"the loaded taxonomy is {taxonomy.framework!r}"
            )
        sections = {cls_: frozenset(rule.sections) for cls_, rule in spec.classes.items()}
        lines = {cls_: frozenset(rule.lines) for cls_, rule in spec.classes.items() if rule.lines}
        rules = cls.for_taxonomy(taxonomy, sections, lines)
        known = taxonomy.lines_by_id()
        for code, entry in spec.reference.items():
            if (
                entry.line not in known
                or known[entry.line].sign is None
                or rules.chart_class(code) is None
                or rules.violations(code, entry.line)
            ):
                raise ChartRulesError(
                    f"reference code {code!r} has invalid destination {entry.line!r}"
                )
        return replace(rules, reference=spec.reference, account_names=spec.account_names)

    @classmethod
    def for_taxonomy(
        cls,
        taxonomy: Taxonomy,
        sections_by_class: Mapping[str, frozenset[str]],
        lines_by_class: Mapping[str, frozenset[str]],
    ) -> "ChartRules":
        """Bind rule tables to a taxonomy, checking that every id exists and has the right kind."""
        problems = _section_problems(taxonomy, sections_by_class)
        problems += _line_problems(taxonomy, sections_by_class, lines_by_class)
        if problems:
            raise ChartRulesError(
                f"chart rules do not fit taxonomy {taxonomy.framework!r}: {'; '.join(problems)}"
            )
        return cls(taxonomy, sections_by_class, lines_by_class)

    def lookup_account(self, account_code: str) -> tuple[str, AccountNames] | None:
        """Return the longest named chart code and its labels, independently of mapping."""
        prefix = longest_prefix(account_code, self.account_names)
        return (prefix, self.account_names[prefix]) if prefix is not None else None

    def chart_class(self, account_code: str) -> str | None:
        """The account's chart class, or None if the code is outside the chart."""
        first = account_code[0]
        return first if first in self.sections_by_class else None

    def violations(self, account_code: str, line_id: str) -> list[str]:
        """Hard violations: the mapping contradicts the chart of accounts."""
        chart_class = self.chart_class(account_code)
        if chart_class is None:
            return []  # not a chart code; triage flags it for review instead
        allowed = self.sections_by_class[chart_class]
        if not any(line_id in self.taxonomy.expand(section) for section in allowed):
            sections = ", ".join(sorted(allowed))
            return [f"class {chart_class} account cannot map to {line_id!r} (allowed: {sections})"]
        narrow = self.lines_by_class.get(chart_class)
        if narrow is not None and line_id not in narrow:
            return [f"class {chart_class} account cannot map to {line_id!r}"]
        return []


def _section_problems(
    taxonomy: Taxonomy, sections_by_class: Mapping[str, frozenset[str]]
) -> list[str]:
    known = taxonomy.lines_by_id()
    problems = []
    for chart_class, section_ids in sorted(sections_by_class.items()):
        for section in sorted(section_ids):
            line = known.get(section)
            if line is None:
                problems.append(f"class {chart_class}: section {section!r} is not a line")
            elif line.sign is not None:
                problems.append(f"class {chart_class}: section {section!r} is not a subtotal")
    return problems


def _line_problems(
    taxonomy: Taxonomy,
    sections_by_class: Mapping[str, frozenset[str]],
    lines_by_class: Mapping[str, frozenset[str]],
) -> list[str]:
    known = taxonomy.lines_by_id()
    problems = []
    for chart_class, line_ids in sorted(lines_by_class.items()):
        sections = sections_by_class.get(chart_class, frozenset())
        if not sections:
            problems.append(f"class {chart_class}: lines given without sections")
            continue
        under: set[str] = set()
        for section in sections:
            if section in known:
                under.update(taxonomy.expand(section))
        for line_id in sorted(line_ids):
            line = known.get(line_id)
            if line is None:
                problems.append(f"class {chart_class}: line {line_id!r} is not a line")
            elif line.sign is None:
                problems.append(f"class {chart_class}: line {line_id!r} is not a leaf")
            elif line_id not in under:
                problems.append(f"class {chart_class}: line {line_id!r} is not under its sections")
    return problems


def _read_yaml_mapping(path: Path, description: str) -> dict[str, object]:
    """Read chart data with duplicate keys rejected."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ChartRulesError(f"cannot read {description} file {path}: {exc.strerror}") from exc
    try:
        # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
        # rejects duplicate keys, so only plain data types are constructed.
        data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
    except yaml.YAMLError as exc:
        raise ChartRulesError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ChartRulesError(f"{path}: top level must be a mapping, got {type(data).__name__}")
    return data


def load_chart_spec(path: Path) -> ChartSpec:
    """Read chart rules and their local account catalog before binding to a taxonomy."""
    data = _read_yaml_mapping(path, "chart rules")
    try:
        spec = ChartSpec.model_validate(data)
    except ValidationError as exc:
        raise ChartRulesError(f"{path}: invalid chart rules: {exc}") from exc
    if spec.account_catalog is None:
        return spec
    catalog_path = path.with_name(spec.account_catalog)
    entries = _read_yaml_mapping(catalog_path, "account catalog")
    try:
        catalog = _ACCOUNT_CATALOG.validate_python(entries)
    except ValidationError as exc:
        raise ChartRulesError(f"{catalog_path}: invalid account catalog: {exc}") from exc
    names = spec.account_names | {code: (label,) for code, label in catalog.items()}
    return spec.model_copy(update={"account_names": names})
