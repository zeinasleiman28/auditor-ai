"""The run key lives in the tab's session storage: a reload, or a page opened again without the
address fragment, keeps working; a tab with no key shows the blocker (marker ``browser``)."""

from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")
from conftest import Served

KEY_NAME = "auditor-ai-run-key"


def _loaded(page: Any) -> None:
    page.wait_for_selector("#tabs .tab.active")


@pytest.mark.browser
def test_reload_and_bare_address_keep_working_and_the_fragment_leaves_the_address(
    page: Any, seeded_server: Served
) -> None:
    page.goto(seeded_server.url)
    _loaded(page)
    assert "token" not in page.url
    page.reload()
    _loaded(page)
    page.goto(seeded_server.base)
    _loaded(page)
    assert page.is_hidden("#blocker")


@pytest.mark.browser
def test_a_new_tab_without_the_key_shows_the_blocker(page: Any, seeded_server: Served) -> None:
    other_tab = page.context.new_page()
    other_tab.goto(seeded_server.base)
    other_tab.wait_for_selector("#blocker:not(.hidden)")
    assert other_tab.evaluate(f"sessionStorage.getItem('{KEY_NAME}')") is None


@pytest.mark.browser
def test_a_kept_key_of_an_earlier_run_says_the_window_is_out_of_date(
    page: Any, seeded_server: Served
) -> None:
    page.goto(seeded_server.base)
    page.wait_for_selector("#blocker:not(.hidden)")
    page.evaluate(f"sessionStorage.setItem('{KEY_NAME}', 'key-of-an-earlier-run')")
    page.reload()
    page.wait_for_selector("#offline:not(.hidden)")
    assert "no longer connected" in page.inner_text("#offline-text")


@pytest.mark.browser
def test_the_key_in_the_address_wins_over_a_kept_one(page: Any, seeded_server: Served) -> None:
    page.goto(seeded_server.base)
    page.evaluate(f"sessionStorage.setItem('{KEY_NAME}', 'key-of-an-earlier-run')")
    page.goto(seeded_server.url)  # only the fragment changed: the page is not loaded again
    page.reload()
    _loaded(page)
    assert page.evaluate(f"sessionStorage.getItem('{KEY_NAME}')") == seeded_server.token


@pytest.mark.browser
def test_when_the_key_cannot_be_kept_the_fragment_stays_so_a_reload_still_works(
    page: Any, seeded_server: Served
) -> None:
    page.add_init_script("Storage.prototype.setItem = function () { throw new Error('blocked'); };")
    page.goto(seeded_server.url)
    _loaded(page)
    assert "token=" in page.url
    page.reload()
    _loaded(page)
