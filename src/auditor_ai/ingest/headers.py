"""Find the header row of a trial balance export and map columns to fields.

Exports often have a title, a date or blank rows above the header, so the
first 20 rows are searched. Header text is compared exactly after
normalisation (NFKC, case-folding, collapsed whitespace, bidi marks removed),
so "account" never matches "account name". A field matched by more than one
column is an error rather than a guess: for example, opening and closing
balances both labelled "Debit".

Two layouts are read: code, name, debit and credit; or code, name and one
signed balance column (only when the row names no debit or credit column; the
sign convention is then the reviewer's explicit choice, never guessed). A
currency column is optional in both.

``find_header`` is strict: it is what an import without a reviewer in front of
it uses. ``guess_header`` never fails: it is for the preview, where the
reviewer sees the guess and confirms or corrects every column.

Exports with two title rows (opening, movement and closing pairs) and code and name in one
cell are recognised for the import screen by ``layout.detect_layout``; ``find_header`` still
refuses them as ambiguous.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

HEADER_SCAN_ROWS = 20

REQUIRED_FIELDS = ("code", "name", "debit", "credit")
OPTIONAL_FIELDS = ("currency",)
BALANCE_FIELD = "balance"
FIELDS = (*REQUIRED_FIELDS, BALANCE_FIELD, *OPTIONAL_FIELDS)
"""Every field a column can be mapped to."""
FIELD_LABELS: Mapping[str, str] = {
    "code": "account code",
    "name": "account name",
    "debit": "debit",
    "credit": "credit",
    "balance": "balance",
    "currency": "currency",
}

HEADER_ALIASES: Mapping[str, frozenset[str]] = {
    "code": frozenset(
        {
            "code",
            "account code",
            "account no",
            "account no.",
            "account number",
            "account #",
            "account id",
            "account",
            "acct",
            "acct no",
            "acct no.",
            "a/c no",
            "a/c no.",
            "gl code",
            "gl account",
            "compte",
            "code compte",
            "n° compte",
            "n° de compte",
            "no compte",
            "no de compte",
            "numéro de compte",
            "numero de compte",
            "numéro compte",
            "numero compte",
            "رقم الحساب",
            "رمز الحساب",
        }
    ),
    "name": frozenset(
        {
            "name",
            "account name",
            "account title",
            "account description",
            "description",
            "libellé",
            "libelle",
            "libellé du compte",
            "libelle du compte",
            "intitulé",
            "intitule",
            "intitulé du compte",
            "intitule du compte",
            "nom du compte",
            "désignation",
            "designation",
            "اسم الحساب",
            "وصف الحساب",
            "البيان",
        }
    ),
    "debit": frozenset(
        {
            "debit",
            "debits",
            "dr",
            "debit amount",
            "debit balance",
            "débit",
            "débits",
            "solde débiteur",
            "solde debiteur",
            "مدين",
            "المدين",
            "رصيد مدين",
        }
    ),
    "credit": frozenset(
        {
            "credit",
            "credits",
            "cr",
            "credit amount",
            "credit balance",
            "crédit",
            "crédits",
            "solde créditeur",
            "solde crediteur",
            "دائن",
            "الدائن",
            "رصيد دائن",
        }
    ),
    "balance": frozenset(
        {
            "balance",
            "net balance",
            "closing balance",
            "ending balance",
            "amount",
            "solde",
            "solde net",
            "montant",
            "الرصيد",
            "رصيد",
            "المبلغ",
        }
    ),
    "currency": frozenset({"currency", "ccy", "cur", "curr", "devise", "monnaie", "العملة"}),
}
"""Accepted header texts per field, already normalised."""

CODE_AND_NAME = re.compile(r"^\s*(\d+)\s+(\S.*?)\s*$", re.DOTALL)
"""One cell holding the code, then the name: "10110000 Subscribed capital". When the code
and the name are chosen in the same column, the import splits each cell with this."""


class HeaderError(ValueError):
    """No usable header row was found, or it is ambiguous."""


@dataclass(frozen=True)
class HeaderMap:
    """Where the header is (index into the rows) and which column holds each field."""

    row_index: int
    columns: Mapping[str, int]


@dataclass(frozen=True)
class HeaderGuess:
    """What the preview could recognise: the row of column titles, if any row looks like
    one, the fields found on it without doubt, and whether they make a whole layout."""

    row_index: int | None
    columns: Mapping[str, int]
    complete: bool


def layout_problem(columns: Mapping[str, int]) -> str | None:
    """Why these columns do not make a trial balance, or None when they do: a code, a name,
    and either a debit and a credit column or one balance column, each column used once,
    except that the code and the name may share one column (``CODE_AND_NAME``)."""
    missing = [FIELD_LABELS[field] for field in ("code", "name") if field not in columns]
    if missing:
        return f"no column is chosen for: {', '.join(missing)}"
    has_balance = BALANCE_FIELD in columns
    sides = [field for field in ("debit", "credit") if field in columns]
    if has_balance and sides:
        return "choose debit and credit columns, or one balance column, not both"
    if not has_balance and len(sides) < 2:  # noqa: PLR2004 (debit and credit)
        return "choose a debit and a credit column, or one balance column"
    used = [c for f, c in columns.items() if not (f == "name" and columns.get("code") == c)]
    if len(set(used)) != len(used):  # one column for the code and the name is the one exception
        return "the same column is chosen for two fields"
    return None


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
        return HeaderMap(row_index=row_index, columns=columns)
    return _match_balance_row(cells, row_index, columns)


def _match_balance_row(
    cells: Sequence[str], row_index: int, columns: dict[str, int]
) -> HeaderMap | None:
    """The one-balance-column layout: a code, a name, a balance, and no debit or credit column
    on the row (with either, which amounts to read is not clear and nothing is matched)."""
    found = _columns_for(BALANCE_FIELD, cells)
    if not found or "debit" in columns or "credit" in columns:
        return None
    if "code" not in columns or "name" not in columns:
        return None
    if len(found) > 1:
        raise HeaderError(
            f"header row {row_index + 1} has {len(found)} columns for {BALANCE_FIELD!r}; "
            "which one to use is ambiguous"
        )
    return HeaderMap(row_index=row_index, columns={**columns, BALANCE_FIELD: found[0]})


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


def guess_header(rows: Sequence[Sequence[object]]) -> HeaderGuess:
    """For the preview: the first row, among the first 20, whose titles make a whole layout;
    failing that, the row with the most fields recognised (at least two); failing that, no
    row. A field named by two columns is left out, for the reviewer to choose. Never raises."""
    best = HeaderGuess(row_index=None, columns={}, complete=False)
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        cells = [normalize_header(cell) for cell in row]
        columns: dict[str, int] = {}
        for field in FIELDS:
            found = _columns_for(field, cells)
            if len(found) == 1:
                columns[field] = found[0]
        if "debit" in columns and "credit" in columns:
            columns.pop(BALANCE_FIELD, None)  # as find_header: debit and credit are read
        if layout_problem(columns) is None:
            return HeaderGuess(row_index=index, columns=columns, complete=True)
        if len(columns) > max(1, len(best.columns)):
            best = HeaderGuess(row_index=index, columns=columns, complete=False)
    return best
