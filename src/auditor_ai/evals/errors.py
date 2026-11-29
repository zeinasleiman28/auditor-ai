"""The per-account error file of an evaluation run over a synthetic dataset.

The JSON report of a run holds counts only, so it is safe to keep for any dataset, and it
lives in ``evals/results/``, which is not committed. To improve a rule or the prompt one
needs to see *which* accounts a run got wrong. This module writes that list to a small file
meant to be committed, under two conditions:

* **Only for a dataset that says it is synthetic.** The dataset folder must hold
  ``dataset.yaml`` with exactly ``synthetic: true``. Anything else (no file, another value,
  a file that cannot be read) means no error file. A private dataset therefore never
  produces one, whatever the command.
* **An allow-list of seven fields.** ``ErrorRow`` has a field for the account's code and
  name, the true line, the proposed line (or ``none``), the source that proposed it, its
  confidence and the triage flags. It has no field that could hold a figure of the trial
  balance, and nothing here reads one.

The file carries no time and no commit, so two runs with the same result write the same
bytes and the diff of the file is the change in the errors.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import yaml

from auditor_ai.domain import MappingDecision, MappingSource
from auditor_ai.evals.metrics import is_correct
from auditor_ai.taxonomy import UniqueKeySafeLoader

MARKER = "dataset.yaml"
"""The file in a dataset folder that declares the dataset synthetic."""
NONE = "none"
"""``proposed_line_id`` of an account the run gave no line for."""
MODEL = "model"
SOURCES = {MappingSource.RULE: "rule", MappingSource.AGENT: MODEL}
"""How a proposal's source is named in the file; anything else is the model's."""


@dataclass(frozen=True)
class ErrorRow:
    """One account the run got wrong or gave nothing for. These seven fields and no other."""

    account_code: str
    account_name: str
    true_line_id: str
    proposed_line_id: str
    source: str
    confidence: float | None
    triage_flags: tuple[str, ...]


FIELDS = tuple(f.name for f in fields(ErrorRow))


def is_synthetic(folder: Path) -> bool:
    """True only when ``folder`` holds a marker file that says exactly ``synthetic: true``."""
    try:
        text = (folder / MARKER).read_text(encoding="utf-8")
        # S506 is a false positive: UniqueKeySafeLoader is a SafeLoader that also
        # rejects duplicate keys, so only plain data types are constructed.
        data = yaml.load(text, Loader=UniqueKeySafeLoader)  # noqa: S506
    except (OSError, ValueError, yaml.YAMLError):
        return False
    return isinstance(data, dict) and data == {"synthetic": True}


def error_rows(
    truth: Mapping[str, str],
    acceptable: Mapping[str, Sequence[str]],
    names: Mapping[str, str],
    triaged: Sequence[MappingDecision],
) -> list[ErrorRow]:
    """The accounts of ``truth`` with a wrong proposal or none, in the truth's order."""
    by_code = {d.account.code: d for d in triaged}
    rows = []
    for code, line in truth.items():
        decision = by_code.get(code)
        if decision is None:
            rows.append(ErrorRow(code, names[code], line, NONE, MODEL, None, ()))
        elif not is_correct(decision, line, acceptable.get(code, ())):
            rows.append(
                ErrorRow(
                    account_code=code,
                    account_name=names[code],
                    true_line_id=line,
                    proposed_line_id=decision.target_line_id,
                    source=SOURCES.get(decision.source, MODEL),
                    confidence=decision.confidence,
                    triage_flags=tuple(decision.flags),
                )
            )
    return rows


def write_errors(  # noqa: PLR0913 (the four facts of the run, named)
    path: Path,
    *,
    client: str,
    model: str,
    prompt_version: str,
    dataset_sha256: str,
    rows: Sequence[ErrorRow],
) -> None:
    """Write the file: what produced the run, then one object per row. LF line ends."""
    body = {
        "client": client,
        "model": model,
        "prompt_version": prompt_version,
        "dataset_sha256": dataset_sha256,
        "errors": [asdict(row) for row in rows],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(body, indent=1, ensure_ascii=False) + "\n")
