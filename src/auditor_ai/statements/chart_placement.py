"""Statement sections for Lebanese account families with distinct accounting roles."""

from decimal import Decimal

from auditor_ai.mapping.reference import normalized_words
from auditor_ai.taxonomy import Sign

# One route per account family. The catalog supplies the subcategory independently.
_ASSET_FAMILIES = {
    "receivables": (
        "409",
        "411",
        "413",
        "415",
        "418",
        "428",
        "438",
        "449",
        "459",
        "468",
        "469",
        "49",
    ),
    "other_assets": ("471", "472", "476", "481", "50", "59"),
    "banks_cash": ("511", "53"),
}
_LIABILITY_FAMILIES = {
    "long_term_liabilities": ("16",),
    "payables": (
        "401",
        "403",
        "419",
        "421",
        "431",
        "441",
        "443",
        "445",
        "453",
        "455",
        "461",
        "463",
        "465",
    ),
    "other_liabilities": ("15", "473", "475", "482", "505"),
}
# These chart families explicitly represent contra or deduction accounts.
_CONTRA_PREFIXES = (
    "1011",
    "1012",
    "125",
    "139",
    "4591",
    "4592",
    "28",
    "29",
    "39",
    "4019",
    "4039",
    "4119",
    "49",
    "501",
    "59",
    "6019",
    "6119",
    "6219",
    "709",
    "719",
)


def _named_tax_placement(account_name: str) -> str | None:
    """Route explicit tax/VAT receivable and payable labels without guessing generic taxes."""
    name = normalized_words(account_name)
    words = set(name.split())
    if ("vat" in words or "tax" in words or "taxes" in words) and words.intersection(
        {"receivable", "receivables", "recoverable", "input"}
    ):
        return "receivables"
    if ("vat" in words or "tax" in words or "taxes" in words) and words.intersection(
        {"payable", "payables", "due"}
    ):
        return "payables"
    if "vat" in words and "to be paid" in name:
        return "payables"
    return None


def chart_placement(reference: str, net: Decimal, account_name: str = "") -> str | None:
    """Find the statement section. An unresolved family needs a finer rule or review."""
    if (
        reference.startswith(("10", "11", "12", "14", "138", "139", "197", "4591", "4592", "501"))
        or reference == "13"
    ):
        return "equity"
    if reference.startswith(("181", "451")):
        return "receivables" if net >= 0 else "payables"
    if reference.startswith(("512", "519")):
        return "banks_cash" if net >= 0 else "other_liabilities"
    if reference[0] in "2367":
        return {"2": "fixed_assets", "3": "inventory", "6": "expenses", "7": "revenues"}[
            reference[0]
        ]
    for group, prefixes in (*_LIABILITY_FAMILIES.items(), *_ASSET_FAMILIES.items()):
        if reference.startswith(prefixes):
            return group
    return _named_tax_placement(account_name) if reference.startswith("4") else None


def expected_chart_balance(reference: str, normal: Sign) -> Sign:
    if reference.startswith(("512", "519")):
        return Sign.DEBIT  # A credit is displayed separately as a potential overdraft.
    if reference.startswith(_CONTRA_PREFIXES):
        return Sign.CREDIT if normal is Sign.DEBIT else Sign.DEBIT
    return normal
