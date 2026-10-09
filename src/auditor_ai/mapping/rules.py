"""Lebanese chart-of-accounts rules: which statement sections an account may map to.

The rule keys on the account's chart class, the first digit of its code, in
the Lebanese General Chart of Accounts:

  1 Capital accounts      -> equity, long-term liabilities, provisions
  2 Fixed assets          -> non-current assets
  3 Inventories           -> inventories
  4 Third-party accounts  -> receivables / payables / tax / other (either side)
  5 Financial accounts    -> cash, current financial assets, short-term borrowings
  6 Expenses              -> expense lines
  7 Revenues              -> income lines

TO CONFIRM WITH THE FIRM: how strictly clients follow the chart, and whether
classes 8 and 9 appear in trial balances. Codes outside classes 1-7 are a
review flag, not a violation.

Sections are subtotal lines of the taxonomy. ``ChartRules.for_taxonomy`` checks
that every id exists, so a renamed line fails at startup instead of silently
allowing everything.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from auditor_ai.taxonomy import Taxonomy

LEBANESE_SECTIONS_BY_CLASS: Mapping[str, frozenset[str]] = {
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
"""Allowed sections per chart class, as ``ifrs_full`` subtotal ids."""

LEBANESE_LINES_BY_CLASS: Mapping[str, frozenset[str]] = {
    "3": frozenset({"sofp.inventories"}),
    "5": frozenset(
        {
            "sofp.cash_and_cash_equivalents",
            "sofp.other_current_financial_assets",
            "sofp.current_borrowings",
        }
    ),
}
"""Narrower allowed lines where the chart is unambiguous."""


class ChartRulesError(ValueError):
    """The rules reference a line the taxonomy does not have."""


@dataclass(frozen=True)
class ChartRules:
    """Chart-class rules bound to one taxonomy."""

    taxonomy: Taxonomy
    sections_by_class: Mapping[str, frozenset[str]]
    lines_by_class: Mapping[str, frozenset[str]]

    @classmethod
    def for_taxonomy(
        cls,
        taxonomy: Taxonomy,
        sections_by_class: Mapping[str, frozenset[str]] = LEBANESE_SECTIONS_BY_CLASS,
        lines_by_class: Mapping[str, frozenset[str]] = LEBANESE_LINES_BY_CLASS,
    ) -> "ChartRules":
        known = taxonomy.lines_by_id()
        referenced = set().union(*sections_by_class.values(), *lines_by_class.values())
        missing = sorted(ref for ref in referenced if ref not in known)
        if missing:
            raise ChartRulesError(
                f"chart rules reference lines missing from taxonomy "
                f"{taxonomy.framework!r}: {', '.join(missing)}"
            )
        return cls(taxonomy, sections_by_class, lines_by_class)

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
