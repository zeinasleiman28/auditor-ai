"""Does the model's explanation describe the account it explains? (increment 6, UI rule 7)

Observed on the review screen: account 101, a class 1 share-capital account with a credit
balance, carried the explanation "Share capital is a class 4 credit balance". The class number
is the model's own text, copied through as data (nothing of ours writes a class into a
rationale), so the mismatch is caught here, deterministically, after the existing validators:
any chart class, balance side or account code the explanation names is compared with the
account's own. A difference is reported as a plain clause; triage turns it into a hard flag,
the page hides the text and the account needs an individual decision. The prompt is not
changed: the published evaluation numbers belong to its current version.

The check is strict on purpose: a false alarm costs one individual check, never a wrong
figure. Only explicit mentions count ("class 4", "classe 4", "debit balance", "solde
débiteur", "account 401", "code 401", "compte 401"); an explanation that names none of them
passes.
"""

import re

EXPLANATION_FLAG = "the explanation does not match this account"
"""The hard flag's text after ``RULE: ``; the mismatches follow in parentheses."""

_CLASS = re.compile(r"\bclasse?\s+(\d)\b", re.I)
_SIDE_EN = re.compile(r"\b(debit|credit)\s+(?:balance|side)\b", re.I)
_SIDE_FR = re.compile(r"\bsolde\s+(débiteur|créditeur)\b", re.I)
_CODE = re.compile(r"\b(?:account|code|compte)\s+(\d[\w.-]*)", re.I)
_FRENCH_SIDES = {"débiteur": "debit", "créditeur": "credit"}


def mismatches(text: str, *, code: str, chart_class: str | None, side: str) -> list[str]:
    """Every class, side or code the text names that differs from the account's own.

    ``side`` is ``debit``, ``credit`` or ``zero``; a zero balance names no side, and a code
    outside the chart (``chart_class`` None) names no class, so those parts are skipped.
    """
    found: list[str] = []
    if chart_class is not None:
        for named in dict.fromkeys(_CLASS.findall(text)):
            if named != chart_class:
                found.append(f"names class {named}; the account is class {chart_class}")
    if side in ("debit", "credit"):
        named_sides = [m.lower() for m in _SIDE_EN.findall(text)]
        named_sides += [_FRENCH_SIDES[m.lower()] for m in _SIDE_FR.findall(text)]
        for named in dict.fromkeys(named_sides):
            if named != side:
                found.append(f"names a {named} balance; the account's balance is {side}")
    for named in dict.fromkeys(_CODE.findall(text)):
        if named != code:
            found.append(f"names account {named}; this account is {code}")
    return found
