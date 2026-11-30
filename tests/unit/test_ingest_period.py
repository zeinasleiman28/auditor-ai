"""The period a trial balance file says it is for (``ingest/period.py``). Made-up headings,
worksheet names and file names only."""

from datetime import date, datetime
from pathlib import Path

import pytest

from auditor_ai.ingest.period import (
    FoundPeriod,
    PeriodSource,
    default_start,
    read_period,
    resolve,
)
from auditor_ai.ingest.preview import raw_sheets
from workbooks import save, tb_rows, workbook

TODAY = date(2026, 11, 29)
END_2022 = date(2022, 12, 31)


def heading(*texts: object) -> list[list[object]]:
    return [[text] for text in texts]


def read(
    rows: list[list[object]] | None = None, sheet: str = "Sheet1", file: str = "export.xlsx"
) -> FoundPeriod | None:
    return read_period(rows or [], sheet, file, today=TODAY)


@pytest.mark.parametrize(
    "text",
    [
        "As at 31/12/2022",
        "As at 31-12-2022",
        "As at 31.12.2022",
        "As at 2022-12-31",
        "As at 31/12/22",
        "As at 31-12-22",
        "Trial balance as at 31 December 2022",
        "As at 31 Dec 2022",
        "As at 31 Dec. 2022",
        "As at December 31, 2022",
        "For the year ended 31/12/2022",
        "For the year ended 31st December 2022",
        "Au 31 décembre 2022",
        "Au 31 decembre 2022",
        "Balance générale au 31 déc. 2022",
        "Exercice clos le 31 déc 2022",
        "BALANCE GENERALE AU 31 DECEMBRE 2022",
    ],
)
def test_an_end_date_in_the_heading_is_read_in_each_format_and_language(text: str) -> None:
    found = read(heading("Sample Trading SAL", text))
    assert found == FoundPeriod(None, END_2022, 2022, PeriodSource.HEADING)


@pytest.mark.parametrize(
    ("text", "month", "day"),
    [
        ("31 janvier 2022", 1, 31),
        ("28 février 2022", 2, 28),
        ("28 Feb 2022", 2, 28),
        ("31 mars 2022", 3, 31),
        ("30 avril 2022", 4, 30),
        ("30 avr. 2022", 4, 30),
        ("31 mai 2022", 5, 31),
        ("31 May 2022", 5, 31),
        ("30 juin 2022", 6, 30),
        ("30 June 2022", 6, 30),
        ("31 juillet 2022", 7, 31),
        ("31 août 2022", 8, 31),
        ("31 August 2022", 8, 31),
        ("30 septembre 2022", 9, 30),
        ("30 Sept 2022", 9, 30),
        ("31 octobre 2022", 10, 31),
        ("30 novembre 2022", 11, 30),
        ("30 Nov 2022", 11, 30),
    ],
)
def test_every_month_is_known_in_english_and_french(text: str, month: int, day: int) -> None:
    found = read(heading(f"Au {text}"))
    assert found is not None
    assert found.end == date(2022, month, day)


@pytest.mark.parametrize(
    "text",
    [
        "Period from 01/01/2022 to 30/06/2022",
        "From 1 January 2022 to 30 June 2022",
        "Du 01/01/2022 au 30/06/2022",
        "01.01.2022 - 30.06.2022",
        "Période du 1er janvier 2022 au 30 juin 2022",
    ],
)
def test_a_half_year_heading_gives_the_start_and_the_end(text: str) -> None:
    found = read(heading(text))
    assert found == FoundPeriod(date(2022, 1, 1), date(2022, 6, 30), 2022, PeriodSource.HEADING)
    assert resolve(found, []) == (date(2022, 1, 1), date(2022, 6, 30))


def test_a_start_and_an_end_in_their_own_cells_are_read_as_one_row() -> None:
    row: list[object] = ["From", datetime(2022, 1, 1), "To", datetime(2022, 6, 30)]  # noqa: DTZ001
    found = read([row])
    assert found is not None
    assert (found.start, found.end) == (date(2022, 1, 1), date(2022, 6, 30))


def test_a_real_date_cell_is_read(tmp_path: Path) -> None:
    above = [["Sample Trading SAL"], ["As at", datetime(2022, 12, 31)]]  # noqa: DTZ001
    path = save(workbook({"TB": tb_rows(above=above)}), tmp_path / "export.xlsx")
    _, sheets = raw_sheets(path, "utf-8")
    rows = [row.cells for row in sheets[0].rows[:2]]
    assert read_period(rows, "TB", "export.xlsx", today=TODAY) == FoundPeriod(
        None, END_2022, 2022, PeriodSource.HEADING
    )


def test_a_date_valid_only_month_first_is_read_month_first() -> None:
    found = read(heading("As at 12/31/2022"))
    assert found is not None
    assert found.end == END_2022


def test_a_date_valid_both_ways_is_read_day_first() -> None:
    found = read(heading("As at 03/04/2022"))
    assert found is not None
    assert found.end == date(2022, 4, 3)


def test_a_month_and_a_year_mean_the_end_of_that_month() -> None:
    found = read(file="TB Feb 2024.xlsx")
    assert found == FoundPeriod(None, date(2024, 2, 29), 2024, PeriodSource.FILE)


def test_a_year_only_in_the_worksheet_name() -> None:
    found = read(sheet="TB 2022")
    assert found == FoundPeriod(None, None, 2022, PeriodSource.SHEET)
    assert resolve(found, []) == (date(2022, 1, 1), END_2022)


def test_a_year_only_in_the_file_name() -> None:
    found = read(file="C:\\exports\\trial_balance_2022.xlsx")
    assert found == FoundPeriod(None, None, 2022, PeriodSource.FILE)
    assert resolve(found, [END_2022]) == (date(2022, 1, 1), END_2022)


@pytest.mark.parametrize(
    "name", ["TB 31DEC18", "TB 31-Dec-18", "TB 31DEC2018", "tb_31dec18", "31Dec.18"]
)
def test_a_day_a_month_name_and_a_year_written_together(name: str) -> None:
    found = read(file=f"{name}.xlsx")
    assert found == FoundPeriod(None, date(2018, 12, 31), 2018, PeriodSource.FILE)


def test_a_date_in_the_file_name_with_its_extension() -> None:
    found = read(file="TB_31.12.2022.xlsx")
    assert found == FoundPeriod(None, END_2022, 2022, PeriodSource.FILE)


def test_the_heading_comes_before_the_names_when_they_agree() -> None:
    found = read(heading("As at 31/12/2022"), sheet="TB 2022", file="tb-2022.xlsx")
    assert found is not None
    assert found.source is PeriodSource.HEADING


def test_a_full_date_is_preferred_to_a_year_from_an_earlier_place() -> None:
    found = read(heading("Year 2022"), file="TB 30-06-2022.xlsx")
    assert found == FoundPeriod(None, date(2022, 6, 30), 2022, PeriodSource.FILE)


@pytest.mark.parametrize(
    ("rows", "sheet", "file"),
    [
        (heading("As at 31/12/2022"), "TB 2023", "export.xlsx"),  # two places, two years
        (heading("As at 31/12/2022"), "Sheet1", "tb_2021.xlsx"),
        ([], "TB 2022", "tb 2023.xlsx"),
        (heading("As at 31/12/2022"), "Sheet1", "tb 30-06-2022.xlsx"),  # two end dates
        (heading("As at 31/12/2022", "Compared with 31/12/2021"), "Sheet1", "export.xlsx"),
        (heading("Balances at 31/12/2021 and 31/12/2022"), "Sheet1", "export.xlsx"),
        (heading("Years 2021 2022"), "Sheet1", "export.xlsx"),
        (heading("As at 31/12/1985"), "Sheet1", "export.xlsx"),  # before 1990
        (heading("As at 31/12/2028"), "Sheet1", "export.xlsx"),  # after next year
        (heading("From 01/01/2022"), "Sheet1", "export.xlsx"),  # a start and no end
        (heading("From 31/12/2022 to 01/01/2022"), "Sheet1", "export.xlsx"),
    ],
)
def test_nothing_is_proposed_when_the_file_does_not_say_one_thing(
    rows: list[list[object]], sheet: str, file: str
) -> None:
    assert read(rows, sheet, file) is None


def test_no_date_anywhere() -> None:
    assert (
        read(heading("Sample Trading SAL", "Trial balance"), "Sheet1", "tb_small_usd.csv") is None
    )
    assert read() is None


def test_next_year_is_still_proposed() -> None:
    found = read(heading("As at 31/12/2027"))
    assert found is not None
    assert found.end == date(2027, 12, 31)


def test_the_date_a_report_was_printed_is_not_the_period() -> None:
    found = read(heading("Printed on 15/01/2023", "Imprimé le 15/01/2023", "As at 31/12/2022"))
    assert found is not None
    assert found.end == END_2022


def test_a_year_beside_a_date_of_another_year_in_the_same_place_proposes_nothing() -> None:
    """Which of the two is the period cannot be told (ADR 0018, decision 5)."""
    assert read(heading("Societe 2000 SARL", "Au 31/12/2022")) is None
    found = read(heading("Societe SARL 2022", "Au 31/12/2022"))
    assert found is not None
    assert found.end == END_2022


def test_only_the_rows_above_the_titles_that_a_heading_can_hold_are_read() -> None:
    rows = heading(*[""] * 30, "As at 31/12/2022")
    assert read(rows) is None


@pytest.mark.parametrize(
    ("end", "signed", "start"),
    [
        (END_2022, [], date(2022, 1, 1)),
        (END_2022, [date(2021, 12, 31)], date(2022, 1, 1)),
        (date(2023, 6, 30), [date(2022, 6, 30)], date(2022, 7, 1)),  # a year ending in June
        (date(2022, 6, 30), [date(2021, 12, 31)], date(2022, 1, 1)),  # a half year
        (END_2022, [date(2020, 12, 31)], date(2022, 1, 1)),  # more than a year: 1 January
        (END_2022, [date(2023, 12, 31)], date(2022, 1, 1)),  # signed later: not "last"
        (date(2025, 2, 28), [date(2024, 2, 29)], date(2024, 3, 1)),
    ],
)
def test_an_end_alone_starts_the_day_after_the_last_signed_period(
    end: date, signed: list[date], start: date
) -> None:
    assert default_start(end, signed) == start
    assert resolve(FoundPeriod(None, end, end.year, PeriodSource.HEADING), signed) == (start, end)
