"""The firm's home: every client with its latest signed period, newest activity first
(read-only). Synthetic data only."""

import secrets
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_web_statements import prior_period

from auditor_ai.domain import MappingDecision, TrialBalance
from auditor_ai.review import ReleaseStore
from auditor_ai.review.models import SignOff, statements_digest
from auditor_ai.statements import FinancialStatements, build_statements
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.app import TOKEN_HEADER, create_app
from auditor_ai.web.history import home_clients
from auditor_ai.web.state import Workspace


def sign(
    store: ReleaseStore, fs: FinancialStatements, client_id: str, who: str, when: datetime
) -> None:
    """A signed period as a sign-off writes it, signed by ``who`` at ``when``."""
    store.save(
        fs,
        SignOff(
            schema_version=1,
            client_id=client_id,
            period_start=fs.period_start.isoformat(),
            period_end=fs.period_end.isoformat(),
            signed_by=who,
            signed_at=when.isoformat(),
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
def client(store: ReleaseStore) -> TestClient:
    workspace = Workspace(token=secrets.token_urlsafe(32), releases=store)
    return TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})


@pytest.fixture
def years(
    sample_tb: TrialBalance, sample_mappings: list[MappingDecision], ifrs: Taxonomy
) -> tuple[FinancialStatements, FinancialStatements]:
    """The sample statements for 2024 and for 2025."""
    return prior_period(sample_tb, sample_mappings, ifrs), build_statements(
        sample_tb, sample_mappings, ifrs
    )


def test_a_firm_with_nothing_signed_has_no_client(client: TestClient, store: ReleaseStore) -> None:
    assert client.get("/api/home").json() == {"clients": [], "folder": str(store.root.resolve())}
    assert home_clients(store) == ()
    keyless = TestClient(create_app(Workspace(token="t")), headers={TOKEN_HEADER: "t"})  # noqa: S106
    assert keyless.get("/api/home").json() == {"clients": [], "folder": ""}  # no store at all


def test_the_client_signed_most_recently_comes_first(
    client: TestClient, store: ReleaseStore, years: tuple[FinancialStatements, FinancialStatements]
) -> None:
    earlier, later = years
    sign(store, earlier, "sample_sal", "Rami", datetime(2025, 3, 15, 10, 0, tzinfo=UTC))
    sign(store, later, "sample_sal", "Zeina", datetime(2026, 3, 15, 10, 0, tzinfo=UTC))
    zebra = later.model_copy(update={"entity": "Zebra Trading SARL"})
    sign(store, zebra, "zebra", "Maya", datetime(2026, 6, 1, 9, 0, tzinfo=UTC))
    alpha = earlier.model_copy(update={"entity": "Alpha Stores SAL"})
    sign(store, alpha, "alpha", "Rami", datetime(2025, 1, 10, 9, 0, tzinfo=UTC))
    listed = client.get("/api/home").json()["clients"]
    # Not by code: by the newest sign-off of each client.
    assert [c["client_id"] for c in listed] == ["zebra", "sample_sal", "alpha"]
    sample = listed[1]
    assert sample["entity"] == "Sample Trading SAL"
    assert (sample["latest_period_end"], sample["signed_by"]) == ("2025-12-31", "Zeina")
    assert [p["period_end"] for p in sample["periods"]] == ["2025-12-31", "2024-12-31"]
    assert sample["periods"][1] == {
        "period_end": "2024-12-31",
        "period_start": "2024-01-01",
        "signed_by": "Rami",
        "signed_on": "2025-03-15",
        "readable": True,
    }
    assert (listed[0]["entity"], listed[0]["signed_by"]) == ("Zebra Trading SARL", "Maya")


def test_two_clients_signed_at_the_same_moment_are_listed_by_code(
    store: ReleaseStore, years: tuple[FinancialStatements, FinancialStatements]
) -> None:
    when = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    sign(store, years[1], "beta", "Zeina", when)
    sign(store, years[1], "alpha", "Zeina", when)
    assert [c.client_id for c in home_clients(store)] == ["alpha", "beta"]


def test_a_latest_period_that_cannot_be_read_is_listed_and_named_from_the_one_before(
    client: TestClient, store: ReleaseStore, years: tuple[FinancialStatements, FinancialStatements]
) -> None:
    earlier, later = years
    sign(store, earlier, "sample_sal", "Rami", datetime(2025, 3, 15, 10, 0, tzinfo=UTC))
    sign(store, later, "sample_sal", "Zeina", datetime(2026, 3, 15, 10, 0, tzinfo=UTC))
    store.paths("sample_sal", later.period_end)[0].write_text("{", encoding="utf-8")
    sign(store, later, "lost", "Maya", datetime(2026, 9, 1, 9, 0, tzinfo=UTC))
    store.paths("lost", later.period_end)[0].write_text("{", encoding="utf-8")
    listed = client.get("/api/home").json()["clients"]
    assert [c["client_id"] for c in listed] == ["sample_sal", "lost"]  # nothing readable: last
    sample = listed[0]
    assert sample["entity"] == "Sample Trading SAL"  # from the period that still reads
    assert (sample["latest_period_end"], sample["signed_by"]) == ("2025-12-31", "")
    assert [p["readable"] for p in sample["periods"]] == [False, True]
    assert (listed[1]["entity"], listed[1]["signed_by"]) == ("", "")


def test_home_reads_the_open_reviews_store_too(
    store: ReleaseStore, years: tuple[FinancialStatements, FinancialStatements]
) -> None:
    """With an engagement open, Home's list is still the firm's (the Overview shows it)."""
    sign(store, years[1], "sample_sal", "Zeina", datetime(2026, 3, 15, 10, 0, tzinfo=UTC))
    workspace = Workspace(token=secrets.token_urlsafe(32), releases=store)
    opened = TestClient(create_app(workspace), headers={TOKEN_HEADER: workspace.token})
    assert [c["client_id"] for c in opened.get("/api/home").json()["clients"]] == ["sample_sal"]
