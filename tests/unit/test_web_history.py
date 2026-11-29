"""The firm's signed periods and one of them read back (read-only). Synthetic data only."""

import secrets
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_statements import prior_period, text

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.review import ReleaseStore
from auditor_ai.review.models import SignOff, statements_digest
from auditor_ai.statements import FinancialStatements, build_statements
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, create_app
from auditor_ai.web.history import NOT_FOUND, OTHER_LAYOUT, UNREADABLE, archived, signed_periods
from auditor_ai.web.state import Workspace

CLIENT = "sample_sal"


def sign(
    store: ReleaseStore, fs: FinancialStatements, client_id: str = CLIENT, who: str = "Zeina"
) -> None:
    """Write a signed period the way a sign-off does: the statements and a sign-off that
    vouches for exactly them."""
    store.save(
        fs,
        SignOff(
            schema_version=1,
            client_id=client_id,
            period_start=fs.period_start.isoformat(),
            period_end=fs.period_end.isoformat(),
            signed_by=who,
            signed_at=datetime(fs.period_end.year + 1, 3, 15, 10, 0, tzinfo=UTC).isoformat(),
            mapping_version="0123456789abcdef",
            statements_sha256=statements_digest(fs),
            taxonomy_framework=fs.framework,
            taxonomy_version=fs.taxonomy_version,
            gates=("tb_balanced",),
        ),
    )


@pytest.fixture
def store(tmp_path: Path) -> ReleaseStore:
    return ReleaseStore(tmp_path / "private" / "releases")


@pytest.fixture
def two_years(
    store: ReleaseStore,
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
) -> tuple[FinancialStatements, FinancialStatements]:
    """The sample client signed for 2024 (twice every balance) and for 2025."""
    earlier = prior_period(sample_tb, sample_mappings, ifrs)
    later = build_statements(sample_tb, sample_mappings, ifrs)
    sign(store, earlier, who="Rami")
    sign(store, later)
    return earlier, later


@pytest.fixture
def client(store: ReleaseStore) -> TestClient:
    """No review is open: the start screen's view of the store."""
    workspace = Workspace(token=secrets.token_urlsafe(32), releases=store)
    return TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})


def statements_file(store: ReleaseStore, period_end: date) -> Path:
    return store.paths(CLIENT, period_end)[0]


def test_a_firm_with_nothing_signed_has_an_empty_list(
    client: TestClient, store: ReleaseStore
) -> None:
    assert client.get("/api/history").json() == []
    assert signed_periods(store) == ()
    keyless = TestClient(create_app(Workspace(token="t")), headers={TOKEN_HEADER: "t"})  # noqa: S106
    assert keyless.get("/api/history").json() == []  # no store at all: still an empty list
    missing = keyless.get(f"/api/history/{CLIENT}/2025-12-31")
    assert (missing.status_code, missing.json()["message"]) == (404, NOT_FOUND)


def test_clients_are_listed_with_their_periods_newest_first(
    client: TestClient,
    store: ReleaseStore,
    two_years: tuple[FinancialStatements, FinancialStatements],
) -> None:
    other = two_years[1].model_copy(update={"entity": "Other Client SARL"})
    sign(store, other, client_id="another-client")
    listed = client.get("/api/history").json()
    assert [c["client_id"] for c in listed] == ["another-client", CLIENT]
    sample = listed[1]
    assert sample["entity"] == "Sample Trading SAL"
    assert sample["periods"] == [
        {
            "period_end": "2025-12-31",
            "period_start": "2025-01-01",
            "signed_by": "Zeina",
            "signed_on": "2026-03-15",
            "readable": True,
        },
        {
            "period_end": "2024-12-31",
            "period_start": "2024-01-01",
            "signed_by": "Rami",
            "signed_on": "2025-03-15",
            "readable": True,
        },
    ]
    assert listed[0]["entity"] == "Other Client SARL"


def test_a_signed_period_is_shown_with_its_stored_amounts_and_the_one_before(
    client: TestClient, two_years: tuple[FinancialStatements, FinancialStatements], ifrs: Taxonomy
) -> None:
    earlier, later = two_years
    sent = client.get(f"/api/history/{CLIENT}/2025-12-31").json()
    assert (sent["entity"], sent["client_id"]) == ("Sample Trading SAL", CLIENT)
    assert (sent["period_start"], sent["period_end"]) == ("2025-01-01", "2025-12-31")
    assert (sent["signed_by"], sent["signed_on"]) == ("Zeina", "2026-03-15")
    assert (sent["ready"], sent["signed"], sent["currency"]) == (True, True, "USD")
    assert (sent["prior_period_end"], sent["comparison_note"], sent["note"]) == (
        "2024-12-31",
        "",
        "",
    )
    titles = {line.id: line.title for line in ifrs.lines_by_id().values()}
    now = {titles[i]: text(line.amount) for i, line in later.lines_by_id().items()}
    before = {titles[i]: text(line.amount) for i, line in earlier.lines_by_id().items()}
    rows = [row for statement in sent["statements"] for row in statement["rows"]]
    assert len(rows) > 20
    for row in rows:
        assert (row["amount"], row["prior"]) == (now[row["title"]], before[row["title"]])
    cash = next(row for row in rows if row["title"] == "Cash and cash equivalents")
    assert cash["accounts"] == [  # the stored file keeps the codes of a line, nothing more
        {"code": "512", "name": "", "amount": ""},
        {"code": "531", "name": "", "amount": ""},
    ]
    figures = {f["title"]: f for s in sent["statements"] for f in s["figures"]}
    assert figures["Profit for the period"]["amount"] == text(later.profit)
    assert figures["Profit for the period"]["prior"] == text(earlier.profit)

    first = client.get(f"/api/history/{CLIENT}/2024-12-31").json()
    assert first["prior_period_end"] is None  # nothing was signed before it
    assert all(row["prior"] is None for s in first["statements"] for row in s["rows"])
    assert first["signed_by"] == "Rami"


@pytest.mark.parametrize(
    "path",
    [
        f"/api/history/{CLIENT}/2023-12-31",
        f"/api/history/{CLIENT}/not-a-date",
        "/api/history/nobody/2025-12-31",
        "/api/history/Not%20A%20Client%20Code/2025-12-31",
    ],
)
def test_a_period_that_does_not_exist_is_said_plainly(
    path: str, client: TestClient, two_years: tuple[FinancialStatements, FinancialStatements]
) -> None:
    reply = client.get(path)
    assert (reply.status_code, reply.json()["message"]) == (404, NOT_FOUND)


def test_a_damaged_period_is_listed_as_unreadable_and_never_shown(
    client: TestClient,
    store: ReleaseStore,
    two_years: tuple[FinancialStatements, FinancialStatements],
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = statements_file(store, date(2025, 12, 31))
    path.write_text(path.read_text(encoding="utf-8").replace("54000", "99000"), encoding="utf-8")
    listed = client.get("/api/history").json()[0]
    assert listed["entity"] == "Sample Trading SAL"  # the name of the period that still reads
    assert listed["periods"][0] == {
        "period_end": "2025-12-31",
        "period_start": "",
        "signed_by": "",
        "signed_on": "",
        "readable": False,
    }
    assert listed["periods"][1]["readable"] is True
    reply = client.get(f"/api/history/{CLIENT}/2025-12-31")
    assert (reply.status_code, reply.json()["message"]) == (409, UNREADABLE)
    logged = capsys.readouterr().err
    assert "signed_period_unreadable: ReleaseStoreError" in logged
    assert "99000" not in logged
    assert str(path.parent) not in logged  # the class of the failure, never its text


def test_a_period_is_still_shown_when_the_one_before_it_cannot_be_read(
    client: TestClient,
    store: ReleaseStore,
    two_years: tuple[FinancialStatements, FinancialStatements],
) -> None:
    statements_file(store, date(2024, 12, 31)).write_text("{}", encoding="utf-8")
    sent = client.get(f"/api/history/{CLIENT}/2025-12-31").json()
    assert sent["prior_period_end"] is None
    assert sent["statements"]
    assert all(row["prior"] is None for s in sent["statements"] for row in s["rows"])


def test_statements_of_another_layout_are_kept_but_not_drawn_line_by_line(
    store: ReleaseStore,
    sample_tb: TrialBalance,
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
) -> None:
    """A stored line may have no place in today's layout. Dropping it silently would show
    statements that do not add up, so the lines are not shown at all and the page says why."""
    fs = build_statements(sample_tb, sample_mappings, ifrs)
    sign(store, fs.model_copy(update={"taxonomy_version": "0.0.0-older"}))
    older = archived(store, CLIENT, "2025-12-31")
    assert older is not None
    assert (older.statements, older.note, older.prior_period_end) == ((), OTHER_LAYOUT, None)
    assert older.signed_by == "Zeina"
    unknown = fs.model_copy(
        update={"framework": "another_framework", "period_end": date(2026, 12, 31)}
    )
    sign(store, unknown)
    assert archived(store, CLIENT, "2026-12-31").note == OTHER_LAYOUT  # type: ignore[union-attr]


def test_the_list_and_a_period_are_served_while_a_review_is_open(
    sample_tb: TrialBalance,
    sample_truth: dict[str, str],
    sample_mappings: list[MappingDecision],
    ifrs: Taxonomy,
    tmp_path: Path,
) -> None:
    from test_web_app import make_session, make_state  # noqa: PLC0415

    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    sign(state.releases, prior_period(sample_tb, sample_mappings, ifrs))
    open_review = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    listed: Any = open_review.get("/api/history").json()
    assert [p["period_end"] for p in listed[0]["periods"]] == ["2024-12-31"]
    assert open_review.get(f"/api/history/{CLIENT}/2024-12-31").json()["signed"] is True
    anonymous = TestClient(create_app(state))
    assert anonymous.get("/api/history").status_code == 401
