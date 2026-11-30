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
from auditor_ai.mapping.rules import ChartRules
from auditor_ai.taxonomy import Sign


def _words(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    unaccented = "".join(char for char in normalized if not unicodedata.combining(char))
    return " " + " ".join(re.findall(r"[^\W_]+", unaccented)) + " "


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
    prefixes = sorted(rules.reference, key=len, reverse=True)
    terms = {
        prefix: (tuple(map(_words, rule.names)), tuple(map(_words, rule.conflicts)))
        for prefix, rule in rules.reference.items()
    }
    for code, rows in by_code.items():
        prefix = next((p for p in prefixes if code.startswith(p)), None)
        if prefix is None:
            unresolved[code] = "No standard account rule covers this code."
            continue
        rule = rules.reference[prefix]
        names = {_words(row.account_name) for row in rows}
        expected, conflicts = terms[prefix]
        match = len(names) == 1 and any(term in next(iter(names)) for term in expected)
        conflict = len(names) != 1 or any(term in name for name in names for term in conflicts)
        sign = rules.taxonomy.sign_of(rule.line)
        matches_side = all((row.debit > row.credit) == (sign is Sign.DEBIT) for row in rows)
        provisional = rule.suggest_by_code_for_review and matches_side
        if conflict or not (match or provisional):
            unresolved[code] = (
                f"Standard code {prefix} means {rule.meaning}. The account name or balance "
                "needs confirmation before assigning a line."
            )
            continue
        evidence = "account name agrees" if match else "account name does not confirm the code"
        flags = [] if match else ["Code-only suggestion; confirm account classification."]
        if rule.review_reason:
            flags.append(rule.review_reason)
        decisions.append(
            MappingDecision(
                account=AccountRef(code=code, name=rows[0].account_name),
                target_line_id=rule.line,
                confidence=1.0 if match else 0.8,
                rationale=f"Lebanese chart {prefix} ({rule.meaning}); {evidence}.",
                source=MappingSource.RULE,
                flags=tuple(flags),
            )
        )
    return decisions, unresolved
