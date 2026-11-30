"""The whole engagement flow in a real browser, with no terminal step (UI rule 8, ADR 0013):
Home, New engagement, the import inside the engagement, the check of the file, the review, the
sign-off, Home listing the signed period, Start next period, the second file, and its rows
marked "Same as last period". On the way: every other section of an engagement with no trial
balance says to import it first, and "Replace the trial balance" throws the review away after
one question and keeps the engagement.

The model is the fake local server of ``test_upload_to_sign_off``; the data is the synthetic
sample. Run with ``uv run pytest -m browser tests/browser -q``."""

import os
from pathlib import Path
from typing import Any

import pytest

from auditor_ai.config import get_settings

playwright_api = pytest.importorskip("playwright.sync_api")
from test_interrupt_and_resume import (  # noqa: E402
    CLIENT,
    ENTITY,
    Program,
    approve_groups,
    counts,
    isolated_settings,  # noqa: F401 (autouse here too: the server reads the environment)
    program,  # noqa: F401 (the fixture: the program over a fresh private folder)
    read_the_statements_and_sign,
    shot,
)
from test_upload_to_sign_off import UNSURE, wait_toast  # noqa: E402

from conftest import (  # noqa: E402
    FIXTURE,
    answer_what_is_asked,
    check_file,
    confirm_import,
    new_engagement,
    sample_for,
)

pytestmark = pytest.mark.browser

SECTIONS = (
    ("nav-overview", "Overview"),
    ("nav-issues", "Issues"),
    ("nav-ask", "Queries"),
    ("nav-release", "Financial statements"),
)


def import_the_sample(page: Any, file: Path = FIXTURE, year: str = "2025") -> None:
    """In the open engagement's Data section: the file, the check of the file with the
    engagement's own period stated (ADR 0018, decision 5), the queue."""
    check_file(page, file)
    page.wait_for_selector("#confirm:not(.hidden)")
    assert page.inner_text("#confirm-card h1") == "Check the file before importing"
    period = " ".join(page.inner_text("#cf-line-period").split())
    assert (
        period
        == f"Period 1 January {year} to 31 December {year} The period of this engagement. Change"
    )
    answer_what_is_asked(page)  # a new client's first file: its currency is typed once
    assert page.is_enabled("#cf-import")  # the period is the engagement's: no extra click
    confirm_import(page)
    page.wait_for_selector("#tabs .tab.active")
    assert page.inner_text("#eng-period") == f"{year}-01-01 to {year}-12-31"


def every_other_section_says_to_import_first(page: Any) -> None:
    for nav, title in SECTIONS:
        page.click(f"#{nav}")
        page.wait_for_selector("#empty-view:not(.hidden)")
        assert page.inner_text("#empty-title") == title
        assert page.inner_text("#empty-text").startswith("Import the trial balance first. ")
        assert page.inner_text(".topbar .nav button.active").startswith(title)
        assert page.locator("main table:visible").count() == 0  # no empty table
        assert page.locator("main .btn-accent:visible").count() == 1  # one button: to Data
        assert page.is_hidden("#toast")  # and no error
        assert page.is_hidden("#offline")
    shot(page, "25-section-needs-the-trial-balance")
    assert page.inner_text("#empty-go") == "Go to Data"
    page.click("#empty-go")
    page.wait_for_selector("#import-view:not(.hidden)")
    assert page.inner_text(".topbar .nav button.active").startswith("Data")


def replace_the_trial_balance(page: Any) -> None:
    """One group is approved, then the file is replaced: the question says what is lost, "No"
    changes nothing, "Yes" goes back to the import panel with the engagement kept."""
    page.wait_for_selector("#rows .row")
    approve_groups(page, at_most=1)
    decided = counts(page)["approved"]
    assert decided > 0
    assert page.inner_text("#tb-replace") == "Replace the trial balance"
    page.click("#tb-replace")
    page.wait_for_selector("#replace:not(.hidden)")
    question = page.inner_text("#replace")
    assert "Replace the trial balance?" in question
    assert "Every decision made on the current file is lost" in question
    assert "The engagement keeps its client and its period" in question
    assert page.locator("#replace .btn-accent").count() == 0  # no primary on a destructive ask
    shot(page, "26-replace-the-trial-balance")
    page.click("#replace-keep")
    page.wait_for_selector("#replace", state="hidden")
    assert counts(page)["approved"] == decided  # nothing was changed
    page.click("#tb-replace")
    page.click("#replace-yes")
    page.wait_for_selector("#import-view:not(.hidden)")
    assert page.inner_text("#eng-entity") == ENTITY  # the engagement's details are kept
    assert page.inner_text("#eng-period") == "2025-01-01 to 2025-12-31"
    assert page.inner_text("#eng-file") == ""
    assert page.is_hidden("#tb-replace")  # nothing to replace until a file is imported


def review_everything(page: Any) -> None:
    page.wait_for_selector("#rows .row")
    assert counts(page)["approved"] == 0  # the new file starts with no decision
    approve_groups(page)
    page.click(f'#rows .row[data-code="{UNSURE}"]')
    page.wait_for_selector(f'#panel .p-title .code:text-is("{UNSURE}")')
    page.keyboard.press("a")
    wait_toast(page, f"{UNSURE} approved")
    page.wait_for_selector("#rows .row", state="detached")


def home_shows_the_signed_period(page: Any) -> None:
    assert page.is_hidden("#tb-replace")  # signed: nothing can be replaced
    page.click("#so-new")
    page.wait_for_selector("#home table")
    assert page.is_hidden("#home-open")  # nothing is left open
    row = " ".join(page.inner_text("#home tbody tr").split())
    assert row.startswith(f"{ENTITY} {CLIENT} 31 December 2025 Zeina")
    shot(page, "27-home-lists-the-signed-period")


def start_the_next_period(page: Any) -> None:
    page.click(f'#home button[data-next-client="{CLIENT}"]')
    page.wait_for_selector("#start:not(.hidden)")
    assert page.input_value("#f-known") == CLIENT
    assert page.input_value("#f-entity") == ENTITY
    assert page.evaluate("document.getElementById('f-client').readOnly")
    assert page.locator("#start input[type=date]").count() == 0  # no calendar
    assert page.input_value("#f-year-end") == "31/12/2026"  # filled in, and can be changed
    assert page.inner_text("#eng-lead").startswith(
        "The next period for this client: 1 January 2026 to 31 December 2026."
    )
    assert page.locator("#f-currency").count() == 0  # the currency is read from the file
    assert page.input_value("#f-reviewer") == "Zeina"
    page.click("#eng-create")
    page.wait_for_selector("#import-view:not(.hidden)")
    assert page.inner_text("#eng-entity") == ENTITY
    assert page.inner_text("#eng-period") == "2026-01-01 to 2026-12-31"


def rows_are_marked_same_as_last_period(page: Any) -> None:
    page.click('#tabs .tab[data-tab="all"]')
    page.wait_for_selector("#rows .row")
    assert counts(page)["all"] == 19
    for code in ("411", "512", "701", UNSURE):
        page.click(f'#rows .row[data-code="{code}"]')
        page.wait_for_selector(f'#panel .p-title .code:text-is("{code}")')
        panel = " ".join(page.inner_text("#panel").split())
        assert "Last period Same as last period" in panel, code
    assert page.locator("#rows .why.changed").count() == 0  # no line changed since last period
    shot(page, "28-next-period-same-as-last-period")


def test_home_engagement_import_review_sign_off_then_the_next_period(
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    page.set_default_timeout(30_000)
    url = program.start()
    page.goto(url)
    page.wait_for_selector("#home:not(.hidden)")
    assert page.inner_text("#home h1") == "Home"  # the first screen, with no engagement open
    assert page.is_hidden("#import-view")
    new_engagement(page, url, client=CLIENT, entity=ENTITY)
    assert page.inner_text("#eng-period") == "2025-01-01 to 2025-12-31"  # the year end typed
    every_other_section_says_to_import_first(page)
    import_the_sample(page)
    replace_the_trial_balance(page)
    import_the_sample(page)
    review_everything(page)
    read_the_statements_and_sign(page)
    home_shows_the_signed_period(page)
    start_the_next_period(page)
    import_the_sample(page, sample_for(2026, tmp_path), "2026")  # the following year's file
    rows_are_marked_same_as_last_period(page)


def sign_the_sample(page: Any, url: str) -> None:
    new_engagement(page, url, client=CLIENT, entity=ENTITY)
    import_the_sample(page)
    review_everything(page)
    read_the_statements_and_sign(page)
    home_shows_the_signed_period(page)


def test_a_signed_period_is_saved_as_one_file_and_opened_on_another_computer(
    page: Any,
    program: Program,  # noqa: F811 (the imported fixture)
    tmp_path: Path,
) -> None:
    """The engagement file (ADR 0014): Save a copy on one computer, Open an engagement file
    on another (a second, empty private folder), where the period is listed and opens
    read-only. Opening it twice changes nothing; a file that is not one is refused in words."""
    page.set_default_timeout(30_000)
    sign_the_sample(page, program.start())
    # Home says where the firm's files are kept, and the path can be copied.
    folder = page.inner_text("#home-folder")
    assert Path(folder).name == "releases"
    assert Path(folder).is_dir()
    page.click("#copy-folder")
    wait_toast(page, "Folder path copied.")
    assert page.evaluate("navigator.clipboard.readText()") == folder
    page.click(f'#home button[data-home-client="{CLIENT}"]')
    assert page.inner_text(f'#home button[data-save-client="{CLIENT}"]') == "Save a copy"
    with page.expect_download() as saving:
        page.click(f'#home button[data-save-client="{CLIENT}"]')
    assert saving.value.suggested_filename == f"{CLIENT}-2025-12-31.auditorai"
    saved = tmp_path / saving.value.suggested_filename
    saving.value.save_as(str(saved))
    assert saved.read_bytes().startswith(b"PK")
    wait_toast(page, "Engagement file downloaded.")
    shot(page, "29-home-files-and-save-a-copy")

    # Another computer: the program over a new, empty private folder.
    program.stop()
    os.environ["AUDITOR_AI_PRIVATE_DATA_DIR"] = str(tmp_path / "second-computer")
    get_settings.cache_clear()
    page.goto(program.start())
    page.wait_for_selector("#home:not(.hidden)")
    assert "No period has been signed off on this computer yet." in page.inner_text("#home-clients")
    assert page.inner_text("#open-file") == "Open an engagement file"
    assert page.locator("#home .btn-accent").count() == 1  # still one primary: New engagement
    page.set_input_files("#open-file-input", str(saved))
    page.wait_for_selector("#home table")
    wait_toast(page, "Opened Sample Trading SAL, period ending 31 December 2025.")
    row = " ".join(page.inner_text("#home tbody tr").split())
    assert row.startswith(f"{ENTITY} {CLIENT} 31 December 2025 Zeina")
    shot(page, "30-engagement-file-opened-on-another-computer")
    # Its client is opened under the row, and the period opens read-only like any other.
    page.click(f'#home button[data-client="{CLIENT}"][data-period="2025-12-31"]')
    page.wait_for_selector("#archive:not(.hidden)")
    archive = page.inner_text("#archive")
    assert "Read-only: a signed period is never changed." in archive
    assert "Statement of financial position" in archive
    assert "135000.00" in archive  # the signed total assets, as stored
    page.click("#archive-close")
    # The same file again: already here, nothing changed. A file that is not one: refused.
    page.set_input_files("#open-file-input", str(saved))
    wait_toast(page, "This period is already on this computer. Nothing was changed.")
    assert page.locator("#home tbody tr").count() == 2  # the client and its one period
    other = tmp_path / "not-one.auditorai"
    other.write_bytes(b"a trial balance, or anything else")
    page.set_input_files("#open-file-input", str(other))
    wait_toast(page, "This is not an engagement file saved by this program")
    assert page.locator("#home tbody tr").count() == 2
