"""Read a truth file and check it against the taxonomy and the ingested trial balance.

Every check here fails loudly with a ``FixtureError``: a fixture that lies about
its own data would make the tests that use it worthless.
"""

from pathlib import Path

import yaml
from pydantic import ValidationError

from auditor_ai.config import Settings, get_settings
from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
)
from auditor_ai.synthetic.models import FixtureTruth
from auditor_ai.taxonomy import Taxonomy, UniqueKeySafeLoader

TRUTH_SUFFIX = ".truth.yaml"


class FixtureError(ValueError):
    """A truth file is missing, malformed, or disagrees with the taxonomy or the TB."""


def discover_truths(directory: Path | None = None, settings: Settings | None = None) -> list[Path]:
    """Every ``*.truth.yaml`` in ``directory`` (default: ``settings.synthetic_dir``), sorted."""
    root = directory if directory is not None else (settings or get_settings()).synthetic_dir
    return sorted(root.glob(f"*{TRUTH_SUFFIX}"))


def load_truth(path: Path) -> FixtureTruth:
    """Parse and validate one truth file.

    Its ``name`` must match the file name and its data file must exist next to it.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FixtureError(f"cannot read truth file {path}: {exc.strerror}") from exc
    try:
        # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
        # rejects duplicate keys, so only plain data types are constructed.
        data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
    except yaml.YAMLError as exc:
        raise FixtureError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise FixtureError(f"{path}: top level must be a mapping, got {type(data).__name__}")
    try:
        truth = FixtureTruth.model_validate(data)
    except ValidationError as exc:
        raise FixtureError(f"{path}: invalid truth file: {exc}") from exc
    expected_name = path.name.removesuffix(TRUTH_SUFFIX)
    if truth.name != expected_name:
        raise FixtureError(
            f"{path}: name {truth.name!r} does not match the file name ({expected_name!r})"
        )
    if not (path.parent / truth.file).is_file():
        raise FixtureError(f"{path}: data file {truth.file!r} not found next to it")
    return truth


def check_against_taxonomy(truth: FixtureTruth, taxonomy: Taxonomy) -> None:
    """Mappings and acceptable lines are leaves; proposals and prior-year lines exist."""
    lines = taxonomy.lines_by_id()
    leaves = {line_id for line_id, line in lines.items() if line.sign is not None}
    problems = [
        f"{code} -> {line_id!r} is not a leaf line"
        for code, line_id in truth.mappings.items()
        if line_id not in leaves
    ]
    problems += [
        f"acceptable {code} -> {line_id!r} is not a leaf line"
        for code, line_ids in truth.acceptable.items()
        for line_id in line_ids
        if line_id not in leaves
    ]
    problems += [
        f"proposal {code} -> {proposal.line!r} is not a line"
        for code, proposal in truth.proposals.items()
        if proposal.line not in lines
    ]
    problems += [
        f"{line_id!r} is not a line"
        for line_id in (*truth.acknowledged, *truth.unacknowledged_moves)
        if line_id not in lines
    ]
    if problems:
        joined = "; ".join(problems)
        raise FixtureError(f"{truth.name} vs taxonomy {taxonomy.framework!r}: {joined}")


def check_against_trial_balance(truth: FixtureTruth, tb: TrialBalance) -> None:
    """Every TB account is mapped or listed as unmapped; unmapped accounts have no balance."""
    rows = {row.account_code: row for row in tb.rows}
    known = set(truth.mappings) | set(truth.unmapped)
    problems = [f"{code} is not in the trial balance" for code in sorted(known - set(rows))]
    problems += [
        f"{code} is in the trial balance but neither mapped nor unmapped"
        for code in sorted(set(rows) - known)
    ]
    problems += [
        f"unmapped {code} has a balance (debit {row.debit}, credit {row.credit})"
        for code, row in sorted(rows.items())
        if code in truth.unmapped and row.debit != row.credit
    ]
    if problems:
        raise FixtureError(f"{truth.name} vs its trial balance: {'; '.join(problems)}")


def mapping_decisions(truth: FixtureTruth, tb: TrialBalance) -> list[MappingDecision]:
    """Approved human decisions for the truth; ``proposals`` become untriaged agent proposals."""
    names = {row.account_code: row.account_name for row in tb.rows}
    decisions: list[MappingDecision] = []
    for code, line_id in truth.mappings.items():
        account = AccountRef(code=code, name=names[code])
        proposal = truth.proposals.get(code)
        if proposal is None:
            decisions.append(
                MappingDecision(
                    account=account,
                    target_line_id=line_id,
                    confidence=1.0,
                    rationale="ground truth approved by the fixture author",
                    source=MappingSource.HUMAN,
                    status=MappingStatus.APPROVED,
                )
            )
        else:
            decisions.append(
                MappingDecision(
                    account=account,
                    target_line_id=proposal.line,
                    confidence=proposal.confidence,
                    rationale="fixture proposal, deliberately untriaged",
                    source=MappingSource.AGENT,
                )
            )
    return decisions
