"""The overview in a real browser: where the open engagement stands, the firm's signed
periods, and one of them opened read-only.
Run with ``uv run pytest -m browser tests/browser -q``."""

from datetime import UTC, date, datetime
from typing import Any

import pytest

from auditor_ai.domain import TrialBalance, TrialBalanceRow
from auditor_ai.review.models import SignOff, statements_digest
from auditor_ai.statements import build_statements
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth, mapping_decisions

pytest.importorskip("playwright.sync_api")
from conftest import CLIENT, ENTITY, FIXTURE, Served

pytestmark = pytest.mark.browser


def sign_an_earlier_year(served: Served) -> None:
    """The same client signed for 2024 at twice every balance, written the way a sign-off
    writes it."""
    state = served.state
    assert state is not None
    now = state.session.tb
    rows = tuple(
        TrialBalanceRow.model_validate(
            {**row.model_dump(), "debit": row.debit * 2, "credit": row.credit * 2}
        )
        for row in now.rows
    )
    earlier = TrialBalance(
        entity=ENTITY, period_start=date(2024, 1, 1), period_end=date(2024, 12, 31), rows=rows
    )
    truth = load_truth(FIXTURE.with_name(f"tb_small_usd{TRUTH_SUFFIX}"))
    fs = build_statements(earlier, mapping_decisions(truth, earlier), state.taxonomy)
    state.releases.save(
        fs,
        SignOff(
            schema_version=1,
            client_id=CLIENT,
            period_start="2024-01-01",
            period_end="2024-12-31",
            signed_by="Rami",
            signed_at=datetime(2025, 3, 15, 10, 0, tzinfo=UTC).isoformat(),
            mapping_version="0123456789abcdef",
            statements_sha256=statements_digest(fs),
            taxonomy_framework=fs.framework,
            taxonomy_version=fs.taxonomy_version,
            gates=("tb_balanced",),
        ),
    )


def test_the_overview_lists_signed_periods_and_opens_one_read_only(
    page: Any, seeded_server: Served
) -> None:
    sign_an_earlier_year(seeded_server)
    page.goto(seeded_server.url)
    page.wait_for_selector("#rows .row")
    page.click("#nav-overview")
    page.wait_for_selector(".hist-periods li")
    assert "active" in (page.get_attribute("#nav-overview", "class") or "")
    overview = page.inner_text("#overview-body")
    assert f"{ENTITY} ({CLIENT})" in overview
    assert "1 January 2025 to 31 December 2025" in overview
    assert "Not signed yet" in overview
    assert "Period ending 31 December 2024" in overview
    assert "Signed by Rami on 15 March 2025" in overview
    page.click(".hist-periods button")
    page.wait_for_selector("#archive:not(.hidden) .fs-row")
    signed = page.inner_text("#archive-card")
    assert f"{ENTITY} · period ending 31 December 2024" in signed
    assert "Read-only: a signed period is never changed." in signed
    assert "Statement of financial position" in signed
    assert "270000.00" in signed  # total assets of the sample, twice: the stored amount
    assert page.locator("#archive-card button").count() == 1  # Close: nothing else to press
    page.click("#archive-close")
    assert page.is_hidden("#archive")
    assert page.is_visible("#overview-body")
