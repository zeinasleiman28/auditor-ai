"""Mapping-quality metrics for one fixture and for a whole run.

Everything here is arithmetic over decisions and ground truth; no model is
called. A proposal is **correct** when its line is the truth line or one of
the fixture's ``acceptable`` alternatives. A line is **rare** when few
accounts across the whole set map to it (``RARE_MAX`` or fewer), which is
where mapping errors concentrate in the literature cited in the project
brief. An **undetected error** is a wrong proposal that nothing but the
first-sight flag would send to review: triage found no rule violation, no
low confidence, no contra balance and no material balance, so without that
flag it would have auto-passed and the gates cannot catch a misclassification
that keeps the balance sheet balanced. The target is zero.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field

from auditor_ai.domain import MappingDecision, MappingStatus
from auditor_ai.mapping import FIRST_SIGHT_FLAG

RARE_MAX = 2
"""A line with this many truth accounts or fewer, across the set, is a rare category."""

CONFIDENCE_BUCKETS = ((0.0, 0.5), (0.5, 0.7), (0.7, 0.9), (0.9, 1.01))
"""Half-open confidence ranges for calibration; the last one includes 1.0."""


def bucket(confidence: float) -> str:
    for low, high in CONFIDENCE_BUCKETS:
        if low <= confidence < high:
            return f"{low:.1f}-{min(high, 1.0):.1f}"
    raise ValueError(f"confidence {confidence} is outside [0, 1]")  # pragma: no cover


def rare_lines(truths: Iterable[Mapping[str, str]]) -> frozenset[str]:
    """Lines that ``RARE_MAX`` or fewer accounts map to across every fixture's truth."""
    counts = Counter(line for truth in truths for line in truth.values())
    return frozenset(line for line, n in counts.items() if n <= RARE_MAX)


def is_correct(decision: MappingDecision, truth: str, acceptable: Sequence[str]) -> bool:
    return decision.target_line_id == truth or decision.target_line_id in acceptable


def _only_first_sight(decision: MappingDecision) -> bool:
    """Triage had nothing against this proposal except that the account was new."""
    return all(flag == FIRST_SIGHT_FLAG for flag in decision.flags)


@dataclass(frozen=True)
class Calibration:
    """Accuracy per confidence bucket."""

    counts: dict[str, int] = field(default_factory=dict)
    correct: dict[str, int] = field(default_factory=dict)

    def accuracy(self) -> dict[str, float | None]:
        return {
            name: (self.correct.get(name, 0) / n if n else None) for name, n in self.counts.items()
        }


@dataclass(frozen=True)
class FixtureScore:
    """Mapping metrics for one fixture, counted over the accounts the truth maps."""

    name: str
    accounts: int
    proposed: int
    correct: int
    rare_accounts: int
    rare_correct: int
    reviewed: int
    """Proposals a human must act on: ``NEEDS_REVIEW``, or still ``PROPOSED`` because
    triage could not match the account (a code in several currencies)."""
    reviewed_for_cause: int
    """Proposals triage flagged for a reason other than first sight."""
    undetected_errors: int
    """Wrong proposals nothing but the first-sight flag would stop."""
    unproposed: int
    """Accounts the proposer gave nothing for (a failed batch). Abstentions are not here."""
    calibration: Calibration
    abstained: int = 0
    """Accounts the model declined to map; they go to the accountant unmapped."""
    split: str = "dev"
    """The fixture's evaluation bucket (``FixtureTruth.split``): ``dev`` or ``held_out``."""

    @property
    def accuracy(self) -> float | None:
        return self.correct / self.accounts if self.accounts else None

    @property
    def needs_review(self) -> int:
        return self.reviewed

    @property
    def auto_passed(self) -> int:
        """Proposals no human must act on. With the three other buckets, adds up to accounts."""
        return self.proposed - self.reviewed

    @property
    def review_rate(self) -> float | None:
        return self.reviewed / self.proposed if self.proposed else None

    @property
    def abstention_rate(self) -> float | None:
        return self.abstained / self.accounts if self.accounts else None

    @property
    def review_load(self) -> float | None:
        """Share of accounts a human must handle: reviewed, abstained or unproposed."""
        load = self.reviewed + self.abstained + self.unproposed
        return load / self.accounts if self.accounts else None


def score_fixture(  # noqa: PLR0913 (one optional extra, keyword-only)
    name: str,
    truth: Mapping[str, str],
    acceptable: Mapping[str, Sequence[str]],
    triaged: Sequence[MappingDecision],
    rare: frozenset[str],
    *,
    abstained: AbstractSet[str] = frozenset(),
    split: str = "dev",
) -> FixtureScore:
    """Score triaged proposals against the fixture's truth.

    ``abstained`` holds the codes the model declined to map. An abstained code
    outside the truth is ignored; one that also has a decision is a bug in the
    caller, since every account belongs to exactly one bucket. ``split`` is the
    fixture's evaluation bucket, carried into the totals.
    """
    by_code = {d.account.code: d for d in triaged if d.account.code in truth}
    abstained_here = {code for code in abstained if code in truth}
    both = abstained_here & by_code.keys()
    if both:
        raise ValueError(f"{len(both)} account(s) are in two buckets: decided and abstained")
    counts: dict[str, int] = {}
    correct_by_bucket: dict[str, int] = {}
    correct = rare_correct = reviewed = reviewed_for_cause = undetected = 0
    rare_accounts = sum(line in rare for line in truth.values())
    for code, line in truth.items():
        decision = by_code.get(code)
        if decision is None:
            continue
        ok = is_correct(decision, line, acceptable.get(code, ()))
        name_ = bucket(decision.confidence)
        counts[name_] = counts.get(name_, 0) + 1
        if ok:
            correct += 1
            correct_by_bucket[name_] = correct_by_bucket.get(name_, 0) + 1
            rare_correct += line in rare
        if decision.status in (MappingStatus.NEEDS_REVIEW, MappingStatus.PROPOSED):
            reviewed += 1
            if not _only_first_sight(decision):
                reviewed_for_cause += 1
        if not ok and _only_first_sight(decision):
            undetected += 1
    return FixtureScore(
        name=name,
        accounts=len(truth),
        proposed=len(by_code),
        correct=correct,
        rare_accounts=rare_accounts,
        rare_correct=rare_correct,
        reviewed=reviewed,
        reviewed_for_cause=reviewed_for_cause,
        undetected_errors=undetected,
        unproposed=len(truth) - len(by_code) - len(abstained_here),
        calibration=Calibration(counts, correct_by_bucket),
        abstained=len(abstained_here),
        split=split,
    )


@dataclass(frozen=True)
class Totals:
    """Metrics over every fixture of a run."""

    fixtures: int
    accounts: int
    proposed: int
    correct: int
    rare_accounts: int
    rare_correct: int
    reviewed: int
    reviewed_for_cause: int
    undetected_errors: int
    unproposed: int
    calibration: Calibration
    abstained: int = 0
    split_accounts: dict[str, int] = field(default_factory=dict)
    split_correct: dict[str, int] = field(default_factory=dict)
    """Truth accounts and correct proposals per evaluation bucket (``dev``, ``held_out``)."""

    @property
    def accuracy(self) -> float | None:
        return self.correct / self.accounts if self.accounts else None

    def accuracy_by_split(self) -> dict[str, float | None]:
        """Accuracy per evaluation bucket; a held-out score is the one to quote."""
        return {
            name: (self.split_correct.get(name, 0) / n if n else None)
            for name, n in self.split_accounts.items()
        }

    @property
    def needs_review(self) -> int:
        return self.reviewed

    @property
    def auto_passed(self) -> int:
        return self.proposed - self.reviewed

    @property
    def abstention_rate(self) -> float | None:
        return self.abstained / self.accounts if self.accounts else None

    @property
    def review_load(self) -> float | None:
        load = self.reviewed + self.abstained + self.unproposed
        return load / self.accounts if self.accounts else None

    @property
    def rare_accuracy(self) -> float | None:
        return self.rare_correct / self.rare_accounts if self.rare_accounts else None

    @property
    def review_rate(self) -> float | None:
        return self.reviewed / self.proposed if self.proposed else None

    @property
    def review_rate_for_cause(self) -> float | None:
        return self.reviewed_for_cause / self.proposed if self.proposed else None


def totals(scores: Sequence[FixtureScore]) -> Totals:
    counts: dict[str, int] = {}
    correct: dict[str, int] = {}
    split_accounts: dict[str, int] = {}
    split_correct: dict[str, int] = {}
    for score in scores:
        for name, n in score.calibration.counts.items():
            counts[name] = counts.get(name, 0) + n
        for name, n in score.calibration.correct.items():
            correct[name] = correct.get(name, 0) + n
        split_accounts[score.split] = split_accounts.get(score.split, 0) + score.accounts
        split_correct[score.split] = split_correct.get(score.split, 0) + score.correct
    return Totals(
        fixtures=len(scores),
        accounts=sum(s.accounts for s in scores),
        proposed=sum(s.proposed for s in scores),
        correct=sum(s.correct for s in scores),
        rare_accounts=sum(s.rare_accounts for s in scores),
        rare_correct=sum(s.rare_correct for s in scores),
        reviewed=sum(s.reviewed for s in scores),
        reviewed_for_cause=sum(s.reviewed_for_cause for s in scores),
        undetected_errors=sum(s.undetected_errors for s in scores),
        unproposed=sum(s.unproposed for s in scores),
        calibration=Calibration(counts, correct),
        abstained=sum(s.abstained for s in scores),
        split_accounts=split_accounts,
        split_correct=split_correct,
    )
