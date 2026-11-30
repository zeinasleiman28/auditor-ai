"""The period on the "check the file before importing" screen (ADR 0015).

The server reads it from the file for each worksheet, compares it with the period the
engagement already has, and checks again what the import is sent. The page reads a typed
date the same way: ``tests/typed_dates.json`` drives both. Made-up files only."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_continue import SMALL, wait_for
from test_web_engagement import create, engagement_file, program, sign_a_period
from test_web_static import js_function, read, run_node
from test_web_ui_words import forbidden_in

from auditor_ai.config import get_settings
from auditor_ai.ingest.period import default_start
from auditor_ai.web import period as period_module
from auditor_ai.web.engagements import (
    BAD_PERIOD,
    EngagementRefusedError,
    EngagementStore,
    OpenEngagement,
)
from auditor_ai.web.period import (
    ENGAGEMENT_PERIOD,
    FOUND,
    NO_PERIOD,
    NOT_FOUND,
    bad_date,
    period_for_import,
    typed_date,
)
from auditor_ai.web.state import Workspace
from workbooks import save, tb_rows, workbook

TABLE = json.loads((Path(__file__).parents[1] / "typed_dates.json").read_text(encoding="utf-8"))
NOW = date(TABLE["last_year"] - 1, 11, 29)
OCTETS = {"Content-Type": "application/octet-stream"}
NO_DATES = {"period_start": None, "period_end": None}
ALREADY_SIGNED_2022 = (
    "The period ending 31 December 2022 is already signed off for this client. Open it "
    "from Home to read it, or choose another period."
)
PERIOD_FUNCTIONS = ("longDate", "isoDate", "typedDate", "shortDate", "defaultStart", "badDate")


def period_script(body: str, *more: str) -> str:
    """The page's own period functions, as they are in app.js, with ``body`` after them."""
    months = "".join(re.findall(r"\n  const MONTHS = \[[^\]]*\];", read("app.js")))
    rules = {"signed_ends": [], "first_year": 1990, "last_year": TABLE["last_year"]}
    functions = "".join(js_function(name) for name in (*PERIOD_FUNCTIONS, *more))
    esc = (
        'const esc = (s) => String(s == null ? "" : s)'
        '.replace(/&/g, "&amp;").replace(/</g, "&lt;");'
    )
    return f"{esc}{months}{functions}\nconst R = {json.dumps(rules)};\n{body}"


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server's clock, so "next year" is the table's whatever day the tests run."""
    monkeypatch.setattr(period_module, "today", lambda: NOW)
    monkeypatch.setattr("auditor_ai.web.state.today", lambda: NOW)
    monkeypatch.setattr("auditor_ai.web.app.today", lambda: NOW)


def no_period(client: TestClient, **changed: Any) -> None:
    """Create the sample engagement the way the dialog does: with no dates."""
    reply = create(client, **NO_DATES, **changed)
    assert reply.status_code == 200, reply.text


def look(client: TestClient, path: Path) -> dict[str, Any]:
    reply = client.post(
        "/api/upload/preview",
        params={"file_name": path.name},
        content=path.read_bytes(),
        headers=OCTETS,
    )
    assert reply.status_code == 200, reply.text
    return dict(reply.json())


def send(client: TestClient, path: Path = SMALL, **fields: str) -> Any:
    params = {"file_name": path.name, **fields}
    return client.post("/api/upload", params=params, content=path.read_bytes(), headers=OCTETS)


def book(tmp_path: Path, name: str, sheets: dict[str, Any]) -> Path:
    return save(workbook(sheets), tmp_path / name)


# --- one typed date, read the same way by the server and by the page ------------------------------


@pytest.mark.parametrize("case", TABLE["dates"], ids=lambda c: f"{c['field']}:{c['typed']!r}")
def test_the_server_reads_a_typed_date(case: dict[str, Any]) -> None:
    year_is: Any = "start" if case["field"] == "from" else "end"
    read_as = typed_date(case["typed"], NOW, year_is=year_is)
    assert (read_as.isoformat() if read_as else None) == case["date"]


def test_the_page_reads_every_typed_date_as_the_server_does(tmp_path: Path) -> None:
    script = period_script(
        f"const T = {json.dumps(TABLE['dates'])};\n"
        "console.log(JSON.stringify(T.map((c) => typedDate(c.typed, c.field, R))));"
    )
    assert run_node(tmp_path, script) == [case["date"] for case in TABLE["dates"]]


def test_the_page_gives_an_end_typed_alone_the_start_the_server_would(tmp_path: Path) -> None:
    cases = [
        ("2022-12-31", []),
        ("2022-12-31", ["2021-12-31"]),
        ("2023-06-30", ["2021-06-30", "2022-06-30"]),
        ("2022-06-30", ["2021-12-31"]),
        ("2022-12-31", ["2020-12-31"]),
        ("2022-12-31", ["2023-12-31"]),
        ("2025-02-28", ["2024-02-29"]),
        ("2025-03-01", ["2024-02-29"]),
    ]
    script = period_script(
        f"const C = {json.dumps(cases)};\n"
        "console.log(JSON.stringify(C.map(([end, signed]) => defaultStart(end, signed))));"
    )
    expected = [
        default_start(date.fromisoformat(end), [date.fromisoformat(s) for s in signed]).isoformat()
        for end, signed in cases
    ]
    assert run_node(tmp_path, script) == expected


def test_the_page_says_a_bad_date_in_the_servers_words(tmp_path: Path) -> None:
    script = period_script(
        'console.log(JSON.stringify([badDate("start", "01/01/2022", R), '
        'badDate("end", "31/12/2022", R)]));'
    )
    assert run_node(tmp_path, script) == [bad_date("start", NOW), bad_date("end", NOW)]


# --- the row on the screen ------------------------------------------------------------------------


def row(tmp_path: Path, period: dict[str, Any], signed: tuple[str, ...] = ()) -> dict[str, Any]:
    full = {"from": "", "to": "", "note": "", "choices": [], "typed": False, **period}
    script = period_script(
        f"R.signed_ends = {json.dumps(list(signed))};\nconst P = {json.dumps(full)};\n"
        "console.log(JSON.stringify({ check: periodCheck(P, R), html: periodHtml(P, R) }));",
        "periodCheck",
        "periodHtml",
    )
    return dict(run_node(tmp_path, script))


def test_a_period_found_is_shown_filled_in_with_its_dates_in_words(tmp_path: Path) -> None:
    found = row(tmp_path, {"from": "01/01/2022", "to": "31/12/2022", "note": FOUND["heading"]})  # type: ignore[index]
    assert found["check"]["ok"] is True
    html = found["html"]
    assert "<h2>Period</h2>" in html
    assert ">Found in the file's heading</p>" in html
    assert 'id="cf-from" type="text"' in html
    assert 'id="cf-to" type="text"' in html
    assert 'value="31/12/2022"' in html
    assert 'id="cf-from-words">1 January 2022<' in html
    assert 'id="cf-to-words">31 December 2022<' in html
    assert html.count("<label>") == 2  # each field has its visible label
    assert ">From<input" in html
    assert ">To<input" in html


def test_no_field_on_the_page_is_a_date_control() -> None:
    for name in ("index.html", "app.js"):
        assert 'type="date"' not in read(name), name


def test_a_period_not_found_waits_for_the_year_without_an_error(tmp_path: Path) -> None:
    empty = row(tmp_path, {"note": NOT_FOUND})
    assert empty["check"]["ok"] is False
    assert empty["check"]["problem"] == ""  # the line above already says what to type
    assert ">Not found in the file. Type the year.</p>" in empty["html"]


def test_a_year_alone_in_to_is_the_whole_year(tmp_path: Path) -> None:
    check = row(tmp_path, {"from": "01/07/2021", "to": "2022", "typed": True})["check"]
    assert (check["from"], check["to"], check["ok"]) == ("2022-01-01", "2022-12-31", True)


def test_an_end_typed_alone_gets_its_start(tmp_path: Path) -> None:
    check = row(tmp_path, {"to": "30/06/2023", "typed": True}, signed=("2022-06-30",))["check"]
    assert (check["from"], check["to"], check["ok"]) == ("2022-07-01", "2023-06-30", True)


@pytest.mark.parametrize(
    ("period", "signed", "field", "sentence"),
    [
        ({"from": "01/01/2022", "to": "31/02/2022"}, (), "toProblem", bad_date("end", NOW)),
        ({"from": "x", "to": "31/12/2022"}, (), "fromProblem", bad_date("start", NOW)),
        ({"from": "31/12/2022", "to": "01/01/2022"}, (), "problem", BAD_PERIOD),
        ({"from": "31/12/2022", "to": "31/12/2022"}, (), "problem", BAD_PERIOD),
        (
            {"from": "01/01/2022", "to": "31/12/2022"},
            ("2022-12-31",),
            "problem",
            ALREADY_SIGNED_2022,
        ),
        (
            {"from": "01/01/2022", "to": ""},
            (),
            "problem",
            "Type the end of the period, or only its year.",
        ),
    ],
)
def test_what_is_wrong_with_the_period_is_one_plain_sentence(
    tmp_path: Path, period: dict[str, str], signed: tuple[str, ...], field: str, sentence: str
) -> None:
    shown = row(tmp_path, {**period, "typed": True}, signed)
    assert shown["check"]["ok"] is False
    assert shown["check"][field] == sentence
    assert sentence in shown["html"]
    assert forbidden_in(sentence) == []


def test_two_periods_that_disagree_are_offered_as_two_buttons(tmp_path: Path) -> None:
    choices = [
        {"start": "2023-01-01", "end": "2023-12-31"},
        {"start": "2022-01-01", "end": "2022-12-31"},
    ]
    shown = row(
        tmp_path, {"note": "This engagement is for A, but the file says B.", "choices": choices}
    )
    assert shown["check"]["ok"] is False
    html = shown["html"]
    assert 'data-period-end="2023-12-31">Use 1 January 2023 to 31 December 2023</button>' in html
    assert 'data-period-end="2022-12-31">Use 1 January 2022 to 31 December 2022</button>' in html
    assert 'value=""' in html  # nothing is chosen for the accountant


def test_the_page_wires_the_period_to_the_import() -> None:
    js = read("app.js")
    now = js_function("importNow")
    assert "commitPeriod()" in now
    assert "period_from: I.period.from, period_to: I.period.to" in now
    assert 'if (first && !S.importing.period.to) $("cf-to").focus();' in js_function("startUpload")
    assert '$("confirm-card").addEventListener("input", typePeriod);' in js
    assert 'ev.key !== "Enter"' in js
    assert "digits.length > 4" in js_function("separated")  # four digits may be a year
    assert "periodCheck(I.period, I.preview.period_rules)" in js_function("importBlocked")
    assert "importBlocked(" in js_function("confirmHtml")
    assert "importBlocked(I)" in js_function("patchPeriod")


# --- what the server proposes for each worksheet --------------------------------------------------


def test_the_heading_the_worksheet_name_and_the_file_name_are_read_in_that_order(
    tmp_path: Path,
) -> None:
    _, client = program(tmp_path)
    no_period(client)
    heading = tb_rows(above=[["Sample Trading SAL"], ["Trial balance as at 30 June 2022"]])
    path = book(
        tmp_path, "export 2022.xlsx", {"June": heading, "TB 2022": tb_rows(), "Data": tb_rows()}
    )
    sent = look(client, path)
    assert sent["periods"] == [
        {"start": "2022-01-01", "end": "2022-06-30", "note": FOUND["heading"], "choices": []},  # type: ignore[index]
        {"start": "2022-01-01", "end": "2022-12-31", "note": FOUND["sheet"], "choices": []},  # type: ignore[index]
        {"start": "2022-01-01", "end": "2022-12-31", "note": FOUND["file"], "choices": []},  # type: ignore[index]
    ]
    assert sent["period_rules"] == {"signed_ends": [], "first_year": 1990, "last_year": 2027}
    assert [s["name"] for s in sent["sheets"]] == ["June", "TB 2022", "Data"]  # the preview stands


def test_a_long_heading_is_read_whole_not_as_the_preview_shortens_it(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client)
    title = (
        "Trial balance of Sample Trading and Contracting SAL for the year ended 31 December 2022"
    )
    path = book(tmp_path, "export.xlsx", {"TB": tb_rows(above=[[title]])})
    sent = look(client, path)
    assert sent["sheets"][0]["rows"][0]["cells"][0].endswith("…")
    assert (sent["periods"][0]["start"], sent["periods"][0]["end"]) == ("2022-01-01", "2022-12-31")


def test_a_file_that_does_not_say_asks_for_the_year(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client)
    sent = look(client, book(tmp_path, "export.xlsx", {"TB": tb_rows()}))
    assert sent["periods"] == [{"start": None, "end": None, "note": NOT_FOUND, "choices": []}]


def test_places_that_disagree_propose_nothing(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client)
    path = book(tmp_path, "tb 2021.xlsx", {"TB 2022": tb_rows()})
    assert look(client, path)["periods"][0] == {
        "start": None,
        "end": None,
        "note": NOT_FOUND,
        "choices": [],
    }


def test_the_rows_below_the_titles_are_never_read_for_the_period(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    no_period(client)
    accounts = (("101", "Capital paid on 31/12/2019", 0, 500), ("512", "Bank", 500, 0))
    path = book(tmp_path, "export.xlsx", {"TB": tb_rows(accounts=accounts)})
    assert look(client, path)["periods"][0]["note"] == NOT_FOUND


def test_an_end_alone_starts_after_the_clients_last_signed_period(tmp_path: Path) -> None:
    sign_a_period(tmp_path)  # the sample client, 2025
    _, client = program(tmp_path)
    no_period(client, known_client="sample_sal", client_code="")
    path = book(tmp_path, "export.xlsx", {"TB": tb_rows(above=[["As at 30/06/2026"]])})
    sent = look(client, path)
    assert (sent["periods"][0]["start"], sent["periods"][0]["end"]) == ("2026-01-01", "2026-06-30")
    assert sent["period_rules"]["signed_ends"] == ["2025-12-31"]


# --- an engagement that already has a period ("Start next period") --------------------------------


def next_period_engagement(tmp_path: Path) -> TestClient:
    sign_a_period(tmp_path)
    _, client = program(tmp_path)
    reply = create(client, **NO_DATES, known_client="sample_sal", client_code="", next_period=True)
    assert reply.status_code == 200, reply.text
    opened = reply.json()["engagement"]
    assert (opened["period_start"], opened["period_end"]) == ("2026-01-01", "2026-12-31")
    return client


@pytest.mark.parametrize(
    "heading",
    [
        None,  # the file says nothing
        "As at 31/12/2026",  # the file agrees
        "As at 31/12/2025",  # last year's file again
        "Year 2027",
        "From 01/07/2026 to 31/12/2026",
    ],
)
def test_an_engagement_that_has_a_period_is_not_compared_with_the_file(
    tmp_path: Path, heading: str | None
) -> None:
    # ADR 0018: the period is the engagement's, typed once; the file is not read for it.
    client = next_period_engagement(tmp_path)
    above = [[heading]] if heading else []
    path = book(tmp_path, "export.xlsx", {"TB": tb_rows(above=above)})
    assert look(client, path)["periods"] == [
        {"start": "2026-01-01", "end": "2026-12-31", "note": ENGAGEMENT_PERIOD, "choices": []}
    ]


@pytest.mark.parametrize(
    ("year_end", "start"),
    [
        ("2022-12-31", "2022-01-01"),
        ("2023-06-30", "2022-07-01"),  # a year that does not end in December
        ("2024-02-29", "2023-03-01"),  # 29 February has no same date the year before
    ],
)
def test_a_year_end_typed_alone_gets_the_start_one_year_before(
    tmp_path: Path, year_end: str, start: str
) -> None:
    _, client = program(tmp_path)
    reply = create(client, period_start=None, period_end=year_end)
    assert reply.status_code == 200, reply.text
    opened = reply.json()["engagement"]
    assert (opened["period_start"], opened["period_end"]) == (start, year_end)


def test_a_year_end_typed_alone_starts_after_the_clients_last_signed_period(
    tmp_path: Path,
) -> None:
    sign_a_period(tmp_path)  # the sample client, 2025
    _, client = program(tmp_path)
    reply = create(
        client,
        period_start=None,
        period_end="2026-06-30",
        known_client="sample_sal",
        client_code="",
    )
    assert reply.status_code == 200, reply.text
    opened = reply.json()["engagement"]
    assert (opened["period_start"], opened["period_end"]) == ("2026-01-01", "2026-06-30")


def test_a_year_end_more_than_a_year_after_the_last_signed_period_starts_a_year_before(
    tmp_path: Path,
) -> None:
    sign_a_period(tmp_path)  # the sample client, 2025
    _, client = program(tmp_path)
    reply = create(
        client,
        period_start=None,
        period_end="2027-12-31",
        known_client="sample_sal",
        client_code="",
    )
    assert reply.json()["engagement"]["period_start"] == "2027-01-01"


def test_start_next_period_needs_a_client_signed_before(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    reply = create(client, **NO_DATES, next_period=True)  # a new client: nothing to follow
    assert reply.status_code == 200, reply.text
    assert reply.json()["engagement"]["period_end"] is None


# --- the import is given the period of the screen, checked again ----------------------------------


def test_an_engagement_with_no_period_takes_it_from_the_screen(tmp_path: Path) -> None:
    workspace, client = program(tmp_path)
    no_period(client)
    before = client.get("/api/status").json()["engagement"]
    assert (before["period_start"], before["period_end"]) == (None, None)
    kept = json.loads(engagement_file(tmp_path).read_text(encoding="utf-8"))
    assert (kept["period_start"], kept["period_end"]) == (None, None)
    reply = send(client, period_from="01/01/2025", period_to="311225")
    assert reply.status_code == 200, reply.text
    wait_for(client, "ready")
    tb = workspace.state.session.tb  # type: ignore[union-attr]
    assert (tb.period_start, tb.period_end) == (date(2025, 1, 1), date(2025, 12, 31))
    after = client.get("/api/status").json()["engagement"]
    assert (after["period_start"], after["period_end"]) == ("2025-01-01", "2025-12-31")
    kept = json.loads(engagement_file(tmp_path).read_text(encoding="utf-8"))
    assert (kept["period_start"], kept["period_end"]) == ("2025-01-01", "2025-12-31")


def test_an_engagement_with_no_period_survives_a_restart(tmp_path: Path) -> None:
    _, first = program(tmp_path)
    no_period(first)
    _, second = program(tmp_path)
    saved = second.get("/api/status").json()["saved"]
    assert saved == {
        "entity": "Sample Trading SAL",
        "period_start": None,
        "period_end": None,
        "has_trial_balance": False,
    }
    assert second.post("/api/saved-review/continue").status_code == 200
    assert second.get("/api/status").json()["engagement"]["period_end"] is None


def test_a_review_left_open_still_belongs_to_its_engagement_after_a_restart(tmp_path: Path) -> None:
    _, first = program(tmp_path)
    no_period(first, currency="LBP")
    assert send(first, period_from="2025", period_to="2025").status_code == 200
    wait_for(first, "ready")
    _, second = program(tmp_path)
    saved = second.get("/api/status").json()["saved"]
    assert (saved["period_start"], saved["period_end"]) == ("2025-01-01", "2025-12-31")
    assert second.post("/api/saved-review/continue").status_code == 200
    assert second.get("/api/status").json()["engagement"]["currency"] == "LBP"


def test_the_period_is_kept_in_memory_when_the_engagement_file_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
    get_settings.cache_clear()
    _, client = program(tmp_path)
    no_period(client)

    def full(self: EngagementStore, engagement: Any) -> None:
        raise OSError("disk full: Sample Trading SAL")

    monkeypatch.setattr(EngagementStore, "save", full)
    assert send(client, period_from="2025", period_to="2025").status_code == 200
    wait_for(client, "ready")
    assert client.get("/api/status").json()["engagement"]["period_end"] == "2025-12-31"
    logged = capsys.readouterr().err
    assert "open_engagement_not_saved" in logged
    assert "Sample Trading" not in logged
    get_settings.cache_clear()


@pytest.mark.parametrize(
    ("fields", "detail", "message"),
    [
        ({}, "the period is not set", NO_PERIOD),
        (
            {"period_from": "01/01/2025"},
            "the period end is not a date",
            bad_date("end", NOW),
        ),
        (
            {"period_from": "31/02/2025", "period_to": "31/12/2025"},
            "the period start is not a date",
            bad_date("start", NOW),
        ),
        (
            {"period_from": "01/01/2025", "period_to": "31/12/2028"},
            "the period end is not a date",
            bad_date("end", NOW),
        ),
        (
            {"period_from": "31/12/2025", "period_to": "01/01/2025"},
            "the period does not start before it ends",
            BAD_PERIOD,
        ),
    ],
)
def test_a_period_the_server_cannot_use_is_refused_before_the_file_is_read(
    tmp_path: Path, fields: dict[str, str], detail: str, message: str
) -> None:
    workspace, client = program(tmp_path)
    no_period(client)
    reply = send(client, **fields)
    assert reply.status_code == 422, reply.text
    assert (reply.json()["detail"], reply.json()["message"]) == (detail, message)
    assert forbidden_in(message) == []
    status = client.get("/api/status").json()
    assert (status["phase"], status["engagement"]["period_end"]) == ("empty", None)
    assert workspace.state is None


def test_a_period_end_already_signed_is_refused_at_the_import_not_at_the_sign_off(
    tmp_path: Path,
) -> None:
    sign_a_period(tmp_path)
    _, client = program(tmp_path)
    no_period(client, known_client="sample_sal", client_code="")
    reply = send(client, period_from="01/07/2025", period_to="31/12/2025")
    assert reply.status_code == 422, reply.text
    assert reply.json()["detail"] == "the period is already signed off"
    assert reply.json()["message"].startswith("The period ending 31 December 2025 is already")
    assert client.get("/api/status").json()["phase"] == "empty"


def test_an_engagement_that_has_a_period_imports_with_it_when_the_request_names_none(
    tmp_path: Path,
) -> None:
    workspace, client = program(tmp_path)
    assert create(client).status_code == 200  # as the earlier version's dialog: with its dates
    assert send(client).status_code == 200
    wait_for(client, "ready")
    tb = workspace.state.session.tb  # type: ignore[union-attr]
    assert (tb.period_start, tb.period_end) == (date(2025, 1, 1), date(2025, 12, 31))


def test_the_period_chosen_on_the_screen_replaces_the_one_expected(tmp_path: Path) -> None:
    client = next_period_engagement(tmp_path)  # expects 2026
    assert send(client, period_from="01/01/2027", period_to="31/12/2027").status_code == 200
    wait_for(client, "ready")
    opened = client.get("/api/status").json()["engagement"]
    assert (opened["period_start"], opened["period_end"]) == ("2027-01-01", "2027-12-31")


def test_a_start_alone_is_not_a_period_for_an_engagement(tmp_path: Path) -> None:
    _, client = program(tmp_path)
    reply = create(client, period_end=None)
    assert reply.status_code == 422
    assert reply.json()["detail"] == "invalid form: period_start, period_end"


def test_the_import_without_a_request_period_and_without_an_engagement_period() -> None:
    with pytest.raises(EngagementRefusedError) as refused:
        period_for_import(None, None, expected=None, signed_ends=[], now=NOW)
    assert refused.value.message == NO_PERIOD


def test_nothing_the_period_screen_can_say_uses_a_forbidden_word() -> None:
    for sentence in (*FOUND.values(), NOT_FOUND, ENGAGEMENT_PERIOD, NO_PERIOD):
        assert forbidden_in(sentence) == [], sentence


def test_today_is_this_computers_date() -> None:
    assert isinstance(period_module.today(), date)


def test_engagements_of_two_clients_are_never_the_same_engagement() -> None:
    one = OpenEngagement(client_id="cedar", entity="Cedar SAL", currency="USD", prepared_by="Zeina")
    assert one.same_engagement(one)  # no period yet: its client's
    assert not one.same_engagement(one.model_copy(update={"client_id": "olive"}))


def test_a_workspace_that_keeps_nothing_on_the_disk_still_takes_the_period() -> None:
    engagement = OpenEngagement(
        client_id="cedar", entity="Cedar SAL", currency="USD", prepared_by="Zeina"
    )
    workspace = Workspace(token="t" * 32, engagement=engagement)
    workspace.keep_period(date(2025, 1, 1), date(2025, 12, 31))
    kept = workspace.engagement
    assert kept is not None
    assert (kept.period_start, kept.period_end) == (date(2025, 1, 1), date(2025, 12, 31))
    workspace.keep_period(date(2025, 1, 1), date(2025, 12, 31))  # the same again: nothing to do
    assert workspace.engagement is kept
