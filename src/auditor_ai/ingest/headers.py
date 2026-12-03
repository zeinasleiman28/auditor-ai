"""Find the header row of a trial balance export and map columns to fields.

Exports often have a title, a date or blank rows above the header, so the
first 20 rows are searched. Header text is compared exactly after
normalisation (NFKC, case-folding, collapsed whitespace, bidi marks removed),
so "account" never matches "account name". A field matched by more than one
column is an error rather than a guess: for example, opening and closing
balances both labelled "Debit".

TO CONFIRM WITH THE FIRM: real export layouts (a single balance column?
opening/movement/closing columns?). Only code, name, debit and credit, plus an
optional currency column, are supported.
"""

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

HEADER_SCAN_ROWS = 20

REQUIRED_FIELDS = ("code", "name", "debit", "credit")
OPTIONAL_FIELDS = ("currency",)

HEADER_ALIASES: Mapping[str, frozenset[str]] = {
    "code": frozenset(
        {
            "code",
            "account code",
            "account no",
            "account no.",
            "account number",
            "account",
            "accounts tree",
            "acct",
            "compte",
            "n° compte",
            "no compte",
            "numéro de compte",
            "numero de compte",
            "رقم الحساب",
        }
    ),
    "name": frozenset(
        {
            "name",
            "account name",
            "description",
            "libellé",
            "libelle",
            "intitulé",
            "intitule",
            "désignation",
            "designation",
            "اسم الحساب",
            "البيان",
        }
    ),
    "debit": frozenset({"debit", "dr", "débit", "مدين", "db bal ll"}),
    "credit": frozenset({"credit", "cr", "crédit", "دائن", "cr bal ll"}),
    "currency": frozenset({"currency", "ccy", "cur", "devise", "monnaie", "العملة"}),
}
"""Accepted header texts per field, already normalised."""


class HeaderError(ValueError):
    """No usable header row was found, or it is ambiguous."""


@dataclass(frozen=True)
class HeaderMap:
    """Where the header is (index into the rows) and which column holds each field."""

    row_index: int
    columns: Mapping[str, int]
    ll_account_tree: bool = False


def normalize_header(cell: object) -> str:
    """Canonical form of a header cell for comparison."""
    if cell is None:
        return ""
    text = unicodedata.normalize("NFKC", str(cell))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")  # bidi marks
    return " ".join(text.casefold().split())


def _columns_for(field: str, cells: Sequence[str]) -> list[int]:
    aliases = HEADER_ALIASES[field]
    return [i for i, cell in enumerate(cells) if cell in aliases]


def _match_row(cells: Sequence[str], row_index: int) -> HeaderMap | None:
    columns: dict[str, int] = {}
    for field in (*REQUIRED_FIELDS, *OPTIONAL_FIELDS):
        found = _columns_for(field, cells)
        if len(found) > 1:
            raise HeaderError(
                f"header row {row_index + 1} has {len(found)} columns for {field!r}; "
                "which one to use is ambiguous"
            )
        if found:
            columns[field] = found[0]
    if all(field in columns for field in REQUIRED_FIELDS):
        return HeaderMap(
            row_index=row_index,
            columns=columns,
            ll_account_tree=tuple(cells[:8])
            == (
                "accounts tree",
                "account name",
                "cur",
                "db ll",
                "cr ll",
                "db bal ll",
                "cr bal ll",
                "bal ll",
            ),
        )
    return None


def find_header(rows: Sequence[Sequence[object]]) -> HeaderMap:
    """Return the first row, among the first 20, that names every required field."""
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        match = _match_row([normalize_header(cell) for cell in row], index)
        if match is not None:
            return match
    raise HeaderError(
        f"no header row found in the first {HEADER_SCAN_ROWS} rows: need columns for "
        "account code, account name, debit and credit (English, French or Arabic headers)"
    )
