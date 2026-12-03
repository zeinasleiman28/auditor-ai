"""Guard against adding an operating result that is already booked."""

from collections.abc import Collection, Iterable

from auditor_ai.domain import TrialBalanceRow

# Year-end result codes from the Lebanese chart. The remaining 13 subaccounts
# are intermediate results, so the parent code is matched exactly.
_RESULT_PREFIXES = ("138", "139", "197")


def period_result_issue(
    rows: Iterable[TrialBalanceRow], income_codes: Collection[str], equity_codes: Collection[str]
) -> str | None:
    active_codes = {row.account_code for row in rows if row.debit != row.credit}
    result_codes = {
        code for code in active_codes if code == "13" or code.startswith(_RESULT_PREFIXES)
    }
    if not result_codes.issubset(equity_codes):
        return (
            "A booked current-year result belongs in equity. Review the mapping for "
            + ", ".join(sorted(result_codes.difference(equity_codes)))
            + "."
        )
    if result_codes and active_codes.intersection(income_codes):
        return (
            "The trial balance contains both a booked current-year result and income or expense "
            "balances. Use a pre-closing or a fully closed trial balance to avoid counting profit "
            "twice."
        )
    return None
