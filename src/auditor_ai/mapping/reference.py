"""Suggest statement lines from a versioned chart-of-accounts reference."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.mapping.rules import ChartRules, longest_prefix
from auditor_ai.taxonomy import Sign


def normalized_words(text: str) -> str:
    """Compare labels without casing, punctuation or accent differences."""
    normalized = unicodedata.normalize("NFKD", text.casefold())
    unaccented = "".join(char for char in normalized if not unicodedata.combining(char))
    return " " + " ".join(re.findall(r"[^\W_]+", unaccented)) + " "


def _single_class_destination(row: TrialBalanceRow, rules: ChartRules) -> MappingDecision | None:
    chart_class = rules.chart_class(row.account_code)
    if chart_class is None:
        return None
    allowed = rules.lines_by_class.get(chart_class, frozenset())
    if len(allowed) != 1:
        return None
    return MappingDecision(
        account=AccountRef(code=row.account_code, name=row.account_name),
        target_line_id=next(iter(allowed)),
        confidence=1.0,
        rationale=f"The Lebanese chart specifies one statement line for class {chart_class}.",
        source=MappingSource.RULE,
    )


def propose_reference(
    tb: TrialBalance, rules: ChartRules, codes: Collection[str]
) -> tuple[list[MappingDecision], dict[str, str]]:
    """Preserve prior decisions and leave contradictions for a reviewer to assign."""
    requested = set(codes)
    by_code: dict[str, list[TrialBalanceRow]] = defaultdict(list)
    for row in tb.rows:
        if row.account_code in requested and row.debit != row.credit:
            by_code[row.account_code].append(row)

    decisions = []
    unresolved = {}
    terms = {
        prefix: (
            tuple(map(normalized_words, rule.names)),
            tuple(map(normalized_words, rule.conflicts)),
            tuple(map(normalized_words, rule.review_names)),
        )
        for prefix, rule in rules.reference.items()
    }
    for code, rows in by_code.items():
        prefix = longest_prefix(code, rules.reference)
        catalog_prefix, catalog_names = rules.lookup_account(code) or (None, ())
        if prefix is None:
            class_decision = _single_class_destination(rows[0], rules)
            if class_decision is not None:
                decisions.append(class_decision)
                continue
            unresolved[code] = (
                f"Chart code {catalog_prefix}: {catalog_names[0]}. Choose a statement line."
                if catalog_names
                else "No standard account rule covers this code."
            )
            continue
        rule = rules.reference[prefix]
        names = {normalized_words(row.account_name) for row in rows}
        expected, conflicts, review_names = terms[prefix]
        catalog_aliases = set(map(normalized_words, catalog_names))
        single_name = next(iter(names))
        exact_catalog_match = catalog_prefix == prefix and single_name in catalog_aliases
        match = len(names) == 1 and (
            exact_catalog_match or any(term in single_name for term in expected)
        )
        review_match = len(names) == 1 and single_name in review_names
        conflict = len(names) != 1 or any(term in name for name in names for term in conflicts)
        catalog_conflict = any(term in name for name in catalog_aliases for term in conflicts)
        sign = rule.expected_balance or rules.taxonomy.sign_of(rule.line)
        matches_side = all((row.debit > row.credit) == (sign is Sign.DEBIT) for row in rows)
        provisional = rule.suggest_by_code_for_review and matches_side
        if (
            conflict
            or (catalog_conflict and not rule.review_reason)
            or not (match or review_match or provisional)
        ):
            unresolved[code] = (
                f"Standard code {prefix} means {rule.meaning}. The account name or balance "
                "needs confirmation before assigning a line."
            )
            continue
        evidence = "account name agrees" if match else "account name does not confirm the code"
        flags = [] if match else ["Code-only suggestion; confirm account classification."]
        if review_match:
            evidence = "different account description, same proposed statement line"
            flags = ["Confirm the account description differs from the chart entry."]
        if rule.review_reason:
            flags.append(rule.review_reason)
        if catalog_conflict:
            flags.append(f"Check the scope of chart code {catalog_prefix}: {catalog_names[0]}.")
        decisions.append(
            MappingDecision(
                account=AccountRef(code=code, name=rows[0].account_name),
                target_line_id=rule.line,
                confidence=1.0 if match and not review_match else 0.8,
                rationale=f"Lebanese chart {prefix} ({rule.meaning}); {evidence}.",
                source=MappingSource.RULE,
                flags=tuple(flags),
            )
        )
    return decisions, unresolved
