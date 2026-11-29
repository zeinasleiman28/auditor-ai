"""Layout detection for the import screen (``ingest.layout``): two title rows, the closing
pair confirmed by arithmetic, code and name in one cell, a currency column only when it holds
currencies, and the layout remembered per client. Synthetic files only."""

from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook

from auditor_ai.ingest import IngestError, IngestOptions, load_trial_balance
from auditor_ai.ingest.headers import layout_problem
from auditor_ai.ingest.layout import RememberedLayout, detect_layout, layout_key
from auditor_ai.ingest.preview import SheetKind, preview_file
from auditor_ai.ingest.reader import MAX_COLUMNS, RawRow
from auditor_ai.web.layouts import MAX_LAYOUTS, LayoutStore

LAYOUTS = Path(__file__).parents[2] / "data" / "synthetic" / "layouts"
TWO_ROWS = LAYOUTS / "tb_two_row_header.csv"
BAD_ROLL_FORWARD = LAYOUTS / "tb_two_row_header_bad_roll_forward.csv"
CLOSING = {"code": 0, "name": 0, "debit": 5, "credit": 6}

GROUPS = ["Account", "Initial Balance", None, "From 01/01/2025 to 31/12/2025", None]
GROUPS += ["End Balance", None]
SUBS = [None, "Debit", "Credit", "Debit", "Credit", "Debit", "Credit"]


def raw(rows: list[list[object]]) -> list[RawRow]:
    return [RawRow(number=i + 1, cells=tuple(r)) for i, r in enumerate(rows)]


def grouped(body: list[list[object]], groups: list[object] | None = None) -> list[RawRow]:
    return raw([groups or GROUPS, [None] * 7, SUBS, *body])


ROWS: list[list[object]] = [
    ["10110000 Subscribed capital", None, 1000, None, None, None, 1000],
    ["51210000 Bank", 1000, None, 500, 200, 1300, None],
    ["70110000 Sales", None, None, None, 300, None, 300],
]


def load(path: Path, columns: dict[str, int], header_row: int = 3) -> object:
    options = IngestOptions(currency="USD", header_row=header_row, columns=columns)
    return load_trial_balance(
        path,
        entity="X",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=options,
    )


# --- 1 and 2: two title rows; the closing pair, confirmed ---------------------------------


def test_the_lebanese_two_row_export_opens_on_the_closing_pair() -> None:
    sheet = preview_file(TWO_ROWS).sheets[0]
    assert (sheet.kind, sheet.header_row) == (SheetKind.TABLE, 3)
    assert sheet.columns == CLOSING
    assert "currency" not in sheet.columns
    assert sheet.titles[5:] == ("End Balance · Debit", "End Balance · Credit")
    assert sheet.titles[1] == "Initial Balance · Debit"
    assert sheet.messages == ()


def test_when_opening_plus_movement_is_not_closing_nothing_is_preselected() -> None:
    sheet = preview_file(BAD_ROLL_FORWARD).sheets[0]
    assert sheet.kind is SheetKind.PARTIAL
    assert "debit" not in sheet.columns
    assert "credit" not in sheet.columns
    assert sheet.columns == {"code": 0, "name": 0}
    (message,) = sheet.messages
    assert "does not equal the closing balance on row 6" in message
    assert "19000" not in message  # rows and columns only, never an amount


def test_merged_french_and_arabic_group_titles_are_read() -> None:
    for opening, movement, closing in (
        ("Solde initial", "Mouvements", "Solde final"),
        ("الرصيد الافتتاحي", "الحركة", "الرصيد الختامي"),
    ):
        groups: list[object] = ["Compte", opening, None, movement, None, closing, None]
        subs: list[object] = [None, "Débit", "Crédit", "Débit", "Crédit", "Débit", "Crédit"]
        layout = detect_layout(raw([groups, subs, *ROWS]))
        assert (layout.row_index, dict(layout.columns), layout.complete) == (1, CLOSING, True)


def test_a_merged_title_in_a_real_workbook_is_carried_over_its_columns(tmp_path: Path) -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for row in [GROUPS, [None] * 7, SUBS, *ROWS]:
        sheet.append(row)
    for cells in ("B1:C1", "D1:E1", "F1:G1", "A1:A3"):
        sheet.merge_cells(cells)
    book.save(tmp_path / "tb.xlsx")
    described = preview_file(tmp_path / "tb.xlsx").sheets[0]
    assert (described.header_row, described.columns) == (3, CLOSING)


def test_opening_and_closing_without_movement_prefers_the_closing_pair() -> None:
    groups: list[object] = ["Account", "Opening balance", None, "Closing balance", None]
    subs: list[object] = [None, "Debit", "Credit", "Debit", "Credit"]
    body: list[list[object]] = [["101 Capital", None, 5, None, 9], ["512 Bank", 5, None, 9, None]]
    layout = detect_layout(raw([groups, subs, *body]))
    assert dict(layout.columns) == {"code": 0, "name": 0, "debit": 3, "credit": 4}


def test_no_closing_title_leaves_the_pairs_to_the_accountant() -> None:
    groups: list[object] = ["Account", "Year 1", None, "Year 2", None, "Year 3", None]
    layout = detect_layout(grouped(ROWS, groups))
    assert "debit" not in layout.columns
    assert "closing balance" in layout.messages[0]


def test_an_amount_that_cannot_be_read_stops_the_confirmation() -> None:
    body = [list(r) for r in ROWS]
    body[1][3] = "five hundred"
    layout = detect_layout(grouped(body))
    assert "debit" not in layout.columns
    assert "An amount on row 5 cannot be read" in layout.messages[0]


def test_a_french_number_format_is_tried_for_the_roll_forward() -> None:
    body: list[list[object]] = [
        ["101 Capital", None, "1 000,00", None, None, None, "1 000,00"],
        ["512 Banque", "1 000,00", None, "500,00", "200,00", "1 300,00", None],
        [None] * 7,  # a blank row is not a row that fails to roll forward
        ["701 Ventes", None, None, None, "300,00", None, "300,00"],
    ]
    assert dict(detect_layout(grouped(body)).columns) == CLOSING


# --- 3: code and name in one cell -----------------------------------------------------------


def test_a_column_with_one_cell_that_is_not_code_and_name_is_not_split() -> None:
    body = [list(r) for r in ROWS]
    body[1][0] = "Bank without a code"
    layout = detect_layout(grouped(body))
    assert "name" not in layout.columns
    assert layout.columns["code"] == 0


def test_a_title_row_with_code_and_name_columns_is_never_split() -> None:
    rows = raw([["Code", "Name", "Debit", "Credit"], ["101", "1 Capital", None, 5]])
    assert dict(detect_layout(rows).columns) == {"code": 0, "name": 1, "debit": 2, "credit": 3}


def test_the_import_splits_the_cell_and_says_so() -> None:
    result = load(TWO_ROWS, CLOSING)
    rows = {r.account_code: r for r in result.trial_balance.rows}  # type: ignore[attr-defined]
    assert rows["10110000"].account_name == "Subscribed capital"
    assert rows["41110000"].account_name == "Clients - زبائن"
    assert str(rows["21300000"].debit) == "70000.00"  # closing, not the opening 60000
    assert {r.currency for r in rows.values()} == {"USD"}  # no currency column: the engagement's
    notes = [n.message for n in result.notes]  # type: ignore[attr-defined]
    assert any("code and name read from one column (A)" in n for n in notes)


def test_a_cell_without_a_code_is_a_row_error_when_code_and_name_share_a_column(
    tmp_path: Path,
) -> None:
    text = TWO_ROWS.read_text(encoding="utf-8").replace("21300000 Buildings", "Buildings")
    path = tmp_path / "tb.csv"
    path.write_bytes(text.encode("utf-8"))
    with pytest.raises(IngestError) as caught:
        load(path, CLOSING)
    assert any("row 5" in e and "followed by a name" in e for e in caught.value.errors)


def test_the_code_and_the_name_may_share_a_column_but_no_other_two_fields() -> None:
    assert layout_problem({"code": 0, "name": 0, "debit": 1, "credit": 2}) is None
    assert layout_problem({"code": 0, "name": 1, "debit": 1, "credit": 2}) is not None


def test_without_the_screen_the_two_row_export_is_still_refused_as_ambiguous() -> None:
    with pytest.raises(IngestError, match="ambiguous"):
        load_trial_balance(
            TWO_ROWS,
            entity="X",
            period_start=date(2025, 1, 1),
            period_end=date(2025, 12, 31),
            options=IngestOptions(currency="USD"),
        )


# --- 4: currency ------------------------------------------------------------------------------


def test_a_currency_title_over_numbers_is_not_chosen() -> None:
    rows = raw([["Code", "Name", "Debit", "Credit", "Currency"], ["101", "Cap", None, 5, 5]])
    layout = detect_layout(rows)
    assert "currency" not in layout.columns
    assert layout.complete
    assert "Column E" in layout.messages[0]


def test_a_currency_column_holding_codes_is_chosen() -> None:
    rows = raw([["Code", "Name", "Debit", "Credit", "Currency"], ["101", "Cap", None, 5, "usd"]])
    assert detect_layout(rows).columns["currency"] == 4


# --- 5: the layout remembered per client --------------------------------------------------


def test_the_key_ignores_digits_and_changes_with_the_titles() -> None:
    first = grouped(ROWS)
    next_year = grouped(ROWS, [*GROUPS[:3], "From 01/01/2026 to 31/12/2026", *GROUPS[4:]])
    other = grouped(ROWS, ["Account", "Debut", None, "Movement", None, "End Balance", None])
    cells = [[r.cells for r in rows] for rows in (first, next_year, other)]
    keys = [layout_key(c, 2) for c in cells]
    assert keys[0] == keys[1] != keys[2]
    assert layout_key(cells[0], 2) != layout_key(cells[0], 1)


def test_a_confirmed_layout_is_offered_at_the_next_import(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path / "import-layouts")
    key = load(TWO_ROWS, CLOSING).layout_key  # type: ignore[attr-defined]
    chosen = RememberedLayout(header_row=3, columns=CLOSING)
    store.remember("acme", key, chosen)
    sheet = preview_file(BAD_ROLL_FORWARD, remembered=store.load("acme")).sheets[0]
    assert sheet.remembered == chosen  # same titles: offered, still to be confirmed
    assert (
        preview_file(BAD_ROLL_FORWARD, remembered=store.load("other")).sheets[0].remembered is None
    )
    stored = (tmp_path / "import-layouts" / "acme.json").read_text(encoding="utf-8")
    assert "Balance" not in stored  # the hash, never the titles
    assert "Subscribed" not in stored


def test_a_remembered_layout_for_another_title_row_is_not_offered(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path)
    key = layout_key([r.cells for r in grouped(ROWS)], 2)
    store.remember("acme", key, RememberedLayout(header_row=2, columns=CLOSING))
    assert preview_file(TWO_ROWS, remembered=store.load("acme")).sheets[0].remembered is None


def test_an_unreadable_or_invalid_layouts_file_fills_nothing_in(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path)
    (tmp_path / "acme.json").write_text("not json", encoding="utf-8")
    assert store.load("acme") == {}
    (tmp_path / "acme.json").write_text(
        '{"' + "a" * 64 + '": {"header_row": 1, "columns": {"code": 0}},'
        ' "not-a-key": {"header_row": 1, "columns": {}}}',
        encoding="utf-8",
    )
    assert store.load("acme") == {}  # a part layout and a bad key are both left out
    (tmp_path / "acme.json").write_text("[1]", encoding="utf-8")
    assert store.load("acme") == {}


def test_the_store_keeps_the_newest_layouts_and_refuses_bad_names(tmp_path: Path) -> None:
    store = LayoutStore(tmp_path)
    layout = RememberedLayout(
        header_row=1, columns={"code": 0, "name": 1, "balance": 2}, balance_sign="credit_positive"
    )
    for i in range(MAX_LAYOUTS + 2):
        store.remember("acme", f"{i:064x}", layout)
    kept = store.load("acme")
    assert len(kept) == MAX_LAYOUTS
    assert f"{0:064x}" not in kept
    assert store.load("../acme") == {}  # reading fills nothing in; writing is refused
    with pytest.raises(ValueError, match="client"):
        store.remember("../acme", f"{0:064x}", layout)
    with pytest.raises(ValueError, match="key"):
        store.remember("acme", "short", layout)
    with pytest.raises(ValueError, match="unknown column field"):
        RememberedLayout(header_row=1, columns={"code": 0, "name": 1, "amount": 2})
    with pytest.raises(ValueError, match="unknown balance sign"):
        RememberedLayout(header_row=1, columns=CLOSING, balance_sign="sideways")


def test_a_delimiter_that_cannot_be_read_leaves_the_one_that_can(tmp_path: Path) -> None:
    """A semicolon file whose name holds more commas than a row may have columns: read with
    commas it is refused, read with semicolons it is the trial balance."""
    path = tmp_path / "tb.csv"
    commas = "," * (MAX_COLUMNS + 1)
    lines = ["Code;Name;Debit;Credit", f"101;Capital{commas};;5", "512;Bank;5;", ""]
    path.write_bytes("\n".join(lines).encode())
    result = load_trial_balance(
        path,
        entity="X",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    )
    assert len(result.trial_balance.rows) == 2
