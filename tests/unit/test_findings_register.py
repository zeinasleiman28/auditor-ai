"""The findings register cannot claim more than the tests show.

``docs/engineering/REVIEW_FINDINGS.md`` holds one table row per finding. A finding marked
``IMPLEMENTED`` or ``VERIFIED`` must name its commit and at least one test, and every test
it names must exist and must not be marked as an expected failure or skipped: it then runs
in this same suite, so a failing one fails the suite. A test named by any finding, whatever
its status, must exist.
"""

import ast
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parents[2]
REGISTER = ROOT / "docs" / "engineering" / "REVIEW_FINDINGS.md"
STATUSES = frozenset(
    {"OPEN", "IN_PROGRESS", "IMPLEMENTED", "VERIFIED", "ACCEPTED_RISK", "REJECTED"}
)
DONE = frozenset({"IMPLEMENTED", "VERIFIED"})
_ID = re.compile(r"F-\d{2}")
_TEST = re.compile(r"`((?:tests/[\w/]+\.py)?::\w+)`")
_NOT_RUN = ("xfail", "skip")


@dataclass(frozen=True)
class Finding:
    id: str
    status: str
    commit: str
    tests: tuple[tuple[str, str], ...]
    """Each test as (file, function). ``::name`` alone uses the file named before it."""


def findings(text: str) -> list[Finding]:
    """The table rows whose first cell is a finding's id; the last two cells are the commit
    and the status."""
    found = []
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not _ID.fullmatch(cells[0]):
            continue
        tests, file = [], ""
        for token in _TEST.findall(line):
            named, _, function = token.partition("::")
            file = named or file
            tests.append((file, function))
        found.append(Finding(cells[0], cells[-1], cells[-2], tuple(tests)))
    return found


def _decorators(root: Path, file: str, function: str) -> list[str] | None:
    """The decorators of ``function`` in ``file``, as written; None when there is no such
    test."""
    path = root / file
    if not file or not path.is_file():
        return None
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef) and node.name == function:
            return [ast.unparse(decorator) for decorator in node.decorator_list]
    return None


def problems(text: str, root: Path = ROOT) -> list[str]:
    """Everything the register claims that the repository does not show."""
    found = findings(text)
    said = [f"{id_}: listed {n} times" for id_, n in Counter(f.id for f in found).items() if n > 1]
    for finding in found:
        if finding.status not in STATUSES:
            said.append(f"{finding.id}: unknown status {finding.status!r}")
        done = finding.status in DONE
        if done and finding.commit in ("", "none", "—"):
            said.append(f"{finding.id}: {finding.status} without a commit")
        if done and not finding.tests:
            said.append(f"{finding.id}: {finding.status} without a named test")
        for file, function in finding.tests:
            decorators = _decorators(root, file, function)
            if decorators is None:
                said.append(f"{finding.id}: no test {file}::{function}")
            elif done and any(word in d for d in decorators for word in _NOT_RUN):
                said.append(f"{finding.id}: {finding.status}, but {function} is not run as a test")
    return said


def test_the_register_claims_nothing_the_tests_do_not_show() -> None:
    assert problems(REGISTER.read_text(encoding="utf-8")) == []


def test_the_register_lists_findings() -> None:
    found = findings(REGISTER.read_text(encoding="utf-8"))
    assert len(found) > 20
    assert {f.id for f in found} >= {"F-01", "F-04", "F-07"}


def row(status: str, test: str, commit: str = "abc1234") -> str:
    return f"| F-99 | Made up | cause | fix | {test} | Reproduced | {commit} | {status} |"


THIS = "tests/unit/test_findings_register.py"
P0 = "tests/unit/test_review_findings_p0.py"


def test_an_implemented_finding_needs_a_commit_and_a_test() -> None:
    assert problems(row("IMPLEMENTED", "to write")) == ["F-99: IMPLEMENTED without a named test"]
    real = f"`{THIS}::test_the_register_lists_findings`"
    assert problems(row("VERIFIED", real, commit="none")) == ["F-99: VERIFIED without a commit"]
    assert problems(row("IMPLEMENTED", real)) == []


def test_a_test_that_does_not_exist_is_caught_whatever_the_status() -> None:
    missing = f"`{THIS}::test_no_such_test`"
    assert problems(row("OPEN", missing)) == [f"F-99: no test {THIS}::test_no_such_test"]
    assert problems(row("OPEN", "`tests/unit/no_such_file.py::test_x`")) != []


def test_an_expected_failure_is_not_a_passing_test() -> None:
    """A finding cannot be IMPLEMENTED while its test is still marked as an expected
    failure; the same test is accepted for a finding that is still OPEN."""
    waiting = f"`{P0}::test_a_row_number_column_is_not_the_account_code`"
    if problems(row("IMPLEMENTED", waiting)) == []:
        return  # F-06 has been fixed since: the mark is gone, as it must be
    name = "test_a_row_number_column_is_not_the_account_code"
    assert problems(row("IMPLEMENTED", waiting)) == [
        f"F-99: IMPLEMENTED, but {name} is not run as a test"
    ]
    assert problems(row("OPEN", waiting)) == []


def test_an_unknown_status_and_a_repeated_id_are_caught() -> None:
    assert problems(row("DONE", "to write")) == ["F-99: unknown status 'DONE'"]
    twice = "\n".join([row("OPEN", "to write"), row("OPEN", "to write")])
    assert problems(twice) == ["F-99: listed 2 times"]
