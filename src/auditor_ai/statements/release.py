"""Glue: triage proposals, build statements, run the gates.

Statements come back only when every gate passes, and even then they are only
*ready for sign-off*: an accountant must still sign off before anything is
issued (principle 3; the recorded sign-off is roadmap step 9).
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.mapping import ChartRules, TriagePolicy, triage
from auditor_ai.statements.builder import BuildError, build_statements
from auditor_ai.statements.gates import GateReport, PriorYear, run_gates
from auditor_ai.statements.models import FinancialStatements
from auditor_ai.taxonomy import Taxonomy


def triage_all(
    tb: TrialBalance,
    proposals: Sequence[MappingDecision],
    rules: ChartRules,
    policy: TriagePolicy | None = None,
) -> list[MappingDecision]:
    """Triage every proposal against its TB row.

    A proposal for an unknown account, or for a code that appears in more than
    one currency, is returned unchanged: it is still untriaged (``PROPOSED``)
    and therefore blocks release, and the gates report why.
    """
    policy = policy or TriagePolicy.from_settings()
    code_counts = Counter(row.account_code for row in tb.rows)
    rows = {row.account_code: row for row in tb.rows if code_counts[row.account_code] == 1}
    total_debit: dict[str, Decimal] = {}
    for row in tb.rows:
        total_debit[row.currency] = total_debit.get(row.currency, Decimal(0)) + row.debit
    result = []
    for proposal in proposals:
        match = rows.get(proposal.account.code)
        if match is None:
            result.append(proposal)
        else:
            result.append(triage(match, proposal, total_debit[match.currency], rules, policy))
    return result


@dataclass(frozen=True)
class ReleaseResult:
    """The gate report, plus the statements when (and only when) every gate passed."""

    report: GateReport
    statements: FinancialStatements | None

    @property
    def ready_for_sign_off(self) -> bool:
        return self.statements is not None


def try_release(
    tb: TrialBalance,
    mappings: Sequence[MappingDecision],
    taxonomy: Taxonomy,
    prior: PriorYear | None = None,
) -> ReleaseResult:
    """Build and gate. A build failure is a failed gate carrying its reason, never raised."""
    build_error: str | None = None
    try:
        fs: FinancialStatements | None = build_statements(tb, mappings, taxonomy)
    except BuildError as exc:
        fs = None
        build_error = str(exc)
    report = run_gates(tb, mappings, fs, taxonomy, prior, build_error=build_error)
    return ReleaseResult(report=report, statements=fs if report.passed else None)
