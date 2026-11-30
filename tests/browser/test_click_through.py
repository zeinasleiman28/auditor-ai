"""docs/week-plan.md Step B4, the ten items, assertion for assertion, in a real browser.

The seeded server is one session: the tests run in file order and build on each other, as
the click-through does (approve one, correct one, reject one, select two, release, sign off).
Run with ``uv run pytest -m browser tests/browser -q``.
"""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

playwright_errors = pytest.importorskip("playwright._impl._errors")

pytestmark = pytest.mark.browser

Served = Any  # tests/browser/conftest.py::Served (url, token, port, state)
REPO = Path(__file__).parents[2]
PRIVATE = REPO / "data" / "private"
CLIENT = "browser-demo"


def open_queue(page: Any, served: Served) -> None:
    page.goto(served.url)
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row, #rows .empty-state")


def tab_counts(page: Any) -> dict[str, int]:
    counts = {}
    for tab in page.query_selector_all("#tabs .tab"):
        counts[tab.get_attribute("data-tab")] = int(tab.query_selector("b").inner_text())
    return counts


def focused_code(page: Any) -> str:
    return str(page.inner_text("#rows .row.focused .cell.code")).strip()


def wait_toast(page: Any, text: str) -> None:
    """Wait for a visible toast that carries ``text`` (an earlier toast may still be showing)."""
    try:
        page.wait_for_function(
            "t => { const el = document.getElementById('toast');"
            " return !el.classList.contains('hidden') && el.textContent.includes(t); }",
            arg=text,
        )
    except playwright_errors.TimeoutError as exc:
        shown = page.text_content("#toast")
        raise AssertionError(f"no toast with {text!r}; the toast shows {shown!r}") from exc


def select_tab(page: Any, name: str) -> None:
    page.click(f'#tabs .tab[data-tab="{name}"]')
    page.wait_for_selector(f'#tabs .tab.active[data-tab="{name}"]')


def click_row(page: Any, code: str) -> None:
    page.click(f'#rows .row[data-code="{code}"]')
    page.wait_for_selector(f'#rows .row.focused[data-code="{code}"]')
    page.wait_for_selector(f'#panel .p-title .code:text-is("{code}")')


# 1. Landing tab is needs_review; counts on the tabs add up to the account total.


@pytest.mark.parametrize("which", ["cli_server", "seeded_server"])
def test_01_landing_tab_shows_actionable_accounts_and_counts_add_up(
    page: Any, which: str, request: pytest.FixtureRequest
) -> None:
    served: Served = request.getfixturevalue(which)
    open_queue(page, served)
    expected = "unproposed" if which == "cli_server" else "needs_review"
    assert page.get_attribute("#tabs .tab.active", "data-tab") == expected
    counts = tab_counts(page)
    total = counts.pop("all")
    assert total == 19
    assert sum(counts.values()) == total
    assert page.locator("#rows .row").count() == counts[expected]


# 2. ↓ moves focus; the panel follows; the amounts show the currency code after the number.


def test_02_arrow_down_moves_focus_and_the_panel_follows(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    first = focused_code(page)
    page.keyboard.press("ArrowDown")
    page.wait_for_function(
        "code => document.querySelector('#rows .row.focused .cell.code').textContent !== code",
        arg=first,
    )
    second = focused_code(page)
    assert second != first
    page.wait_for_selector(f'#panel .p-title .code:text-is("{second}")')
    amounts = page.query_selector_all("#panel .p-sub .amt")
    assert amounts
    for amount in amounts:
        text = amount.inner_text().strip()
        assert re.search(r"\d\s*USD$", text), text  # number, then the currency code
        assert amount.query_selector(".n + .ccy") is not None


# 3. A on one row → it moves to approved, count changes by one.


def test_03_a_approves_the_focused_row_and_the_counts_move_by_one(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    before = tab_counts(page)
    code = focused_code(page)
    page.keyboard.press("a")
    wait_toast(page, f"{code}: approve")
    page.wait_for_function(
        "n => +document.querySelector('#tabs .tab[data-tab=\"approved\"] b').textContent === n",
        arg=before["approved"] + 1,
    )
    after = tab_counts(page)
    assert after["approved"] == before["approved"] + 1
    assert after["needs_review"] == before["needs_review"] - 1
    assert page.query_selector(f'#rows .row[data-code="{code}"]') is None  # left this tab
    select_tab(page, "approved")
    assert page.query_selector(f'#rows .row[data-code="{code}"]') is not None


# 4. E → line picker; a wrong-class line is greyed with a reason; save without a note is
#    refused; save with a note → status approved, source human, History shows old → new.


def test_04_e_opens_the_picker_and_a_correction_needs_a_note(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    code = focused_code(page)
    old_line = page.inner_text(f'#rows .row[data-code="{code}"] .cell.line').strip()
    page.keyboard.press("e")
    page.wait_for_selector("#pick-q")
    greyed = page.query_selector_all("#panel .popt.violates")
    assert greyed, "no line is greyed for this account"
    assert greyed[0].get_attribute("title")  # the rule it violates, as the reason
    page.click('button[data-act="save-edit"]')
    wait_toast(page, "needs a note")
    assert page.query_selector("#edit-note") is not None  # still editing
    page.fill("#edit-note", "checked against the ledger")  # the note first, then the line
    allowed = page.query_selector("#panel .popt:not(.violates)")
    assert allowed is not None
    new_line = allowed.get_attribute("data-line")
    allowed.click()
    page.wait_for_selector(f'#panel .popt.chosen[data-line="{new_line}"]')
    assert page.input_value("#edit-note") == "checked against the ledger"  # not blanked
    page.click('button[data-act="save-edit"]')
    wait_toast(page, f"{code}: correct")
    select_tab(page, "approved")
    click_row(page, code)
    assert page.text_content(f'#rows .row[data-code="{code}"] .chip').strip() == "approved"
    why = page.inner_text("#panel .kv")
    assert "human" in why
    history = page.inner_text("#panel .hist")
    assert "CORRECT" in history
    assert "→" in history
    assert new_line in history
    assert "checked against the ledger" in history
    assert old_line != page.inner_text(f'#rows .row[data-code="{code}"] .cell.line').strip()


# 5. R on one row → rejected.


def test_05_r_rejects_the_focused_row(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    before = tab_counts(page)
    code = focused_code(page)
    page.keyboard.press("r")
    wait_toast(page, f"{code}: reject")
    page.wait_for_function(
        "n => +document.querySelector('#tabs .tab[data-tab=\"rejected\"] b').textContent === n",
        arg=before["rejected"] + 1,
    )
    select_tab(page, "rejected")
    assert page.text_content(f'#rows .row[data-code="{code}"] .chip').strip() == "rejected"


# 6. Shift+↓ selects two rows → the selection bar appears; Copy as TSV → three columns.


def test_06_shift_down_selects_two_rows_and_copies_three_tsv_columns(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    page.keyboard.press("Shift+ArrowDown")
    page.wait_for_selector("#selbar:not(.hidden)")
    assert page.inner_text("#sel-count").strip() == "2"
    assert len(page.query_selector_all("#rows .row.selected")) == 2
    page.click("#sel-copy")
    wait_toast(page, "copied 2 rows as TSV")
    text = page.evaluate("navigator.clipboard.readText()")
    lines = text.replace("\r", "").split("\n")  # Windows clipboards add CR
    assert len(lines) == 2
    for line in lines:
        assert len(line.split("\t")) == 3, line
    page.keyboard.press("Escape")
    page.wait_for_selector("#selbar.hidden", state="attached")  # hidden again


# 7. Release: gates show PASS/FAIL with details; mapping_coverage FAILS; fix; all PASS.


def gate_chips(page: Any) -> dict[str, str]:
    page.wait_for_selector("#release-view .gates li")
    chips = {}
    for item in page.query_selector_all("#release-view .gates li"):
        name = item.query_selector("div > div").inner_text().strip()
        chips[name] = item.query_selector(".chip").text_content().strip()
    return chips


def test_07_release_gates_fail_then_pass_after_the_fixes(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    page.click("#nav-release")
    chips = gate_chips(page)
    assert set(chips.values()) <= {"PASS", "FAIL"}
    assert chips["mapping_coverage"] == "FAIL"
    details = page.inner_text("#release-view .gates")
    assert "unmapped account" in details
    page.click("#nav-queue")
    page.wait_for_selector("#rows .row, #rows .empty-state")
    # Approve everything still open, then map the rejected and the unproposed accounts by hand.
    for tab in ("needs_review", "rejected", "unproposed"):
        select_tab(page, tab)
        while page.query_selector("#rows .row") is not None:
            code = focused_code(page)
            if tab == "needs_review":
                page.keyboard.press("a")
                wait_toast(page, f"{code}: approve")
            else:
                page.keyboard.press("e")
                page.wait_for_selector("#pick-q")
                page.fill("#edit-note", "mapped by hand during the click-through")
                allowed = page.query_selector("#panel .popt:not(.violates)")
                assert allowed is not None
                chosen = allowed.get_attribute("data-line")
                allowed.click()
                page.wait_for_selector(f'#panel .popt.chosen[data-line="{chosen}"]')
                assert page.input_value("#edit-note") == "mapped by hand during the click-through"
                page.click('button[data-act="save-edit"]')
                wait_toast(page, f"{code}: correct")
            page.wait_for_selector(f'#rows .row[data-code="{code}"]', state="detached")
    page.click("#nav-release")
    chips = gate_chips(page)
    assert set(chips.values()) == {"PASS"}, chips
    page.wait_for_selector("#nav-dot.ready")


# 8. Sign-off: wrong name → refused; right name + checkbox → three paths; the UI locks;
#    pressing A now does nothing but a toast "already signed off".


def test_08_sign_off_refuses_a_wrong_name_then_locks_the_session(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    page.click("#nav-release")
    page.wait_for_selector("#so-button:not([disabled])")
    page.fill("#so-name", "Someone Else")
    page.check("#so-confirm")
    page.click("#so-button")
    wait_toast(page, "does not match")
    assert page.query_selector("#release-view .locked") is None
    page.fill("#so-name", "Zeina")
    page.click("#so-button")
    page.wait_for_selector("#release-view .locked")
    paths = page.inner_text("#release-view .paths")
    assert "mappings:" in paths
    assert "statements:" in paths
    assert "sign-off:" in paths
    assert page.inner_text("#sb-right").strip() == "Signed off · locked"
    page.click("#nav-queue")
    select_tab(page, "all")
    page.wait_for_selector("#rows .row.focused")
    assert page.query_selector('#panel button[data-act="approve"][disabled]') is not None
    before = tab_counts(page)
    page.keyboard.press("a")
    wait_toast(page, "already signed off")
    assert tab_counts(page) == before


# 9. The three files appeared under data/private/ and git status does not show them.


def test_09_three_files_under_data_private_and_not_in_git_status(seeded_server: Served) -> None:
    period = seeded_server.state.session.tb.period_end.isoformat() if seeded_server.state else ""
    files = [
        PRIVATE / "mappings" / CLIENT / f"{period}.yaml",
        PRIVATE / "releases" / CLIENT / f"{period}.statements.json",
        PRIVATE / "releases" / CLIENT / f"{period}.signoff.yaml",
    ]
    for path in files:
        assert path.is_file(), path
    git = shutil.which("git")
    assert git is not None
    status = subprocess.run(  # noqa: S603 (fixed executable and arguments, the repo root)
        [git, "status", "--porcelain", "--untracked-files=all"],
        check=True,
        capture_output=True,
        text=True,
        cwd=REPO,
    ).stdout
    assert "data/private" not in status


# 10. The URL without the fragment → the page says "open the URL printed by auditor-ai serve".


def test_10_url_without_the_fragment_shows_the_blocker(page: Any, cli_server: Served) -> None:
    page.goto(cli_server.base)
    page.wait_for_selector("#blocker:not(.hidden)")
    text = page.inner_text("#blocker")
    assert "Open the URL printed by auditor-ai serve" in text
    assert page.query_selector("#rows .row") is None


def test_phone_layout_keeps_accounts_and_actions_in_view(page: Any, cli_server: Served) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    open_queue(page, cli_server)
    assign = page.locator('button[data-act="edit"]')
    assign.wait_for()
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    assert page.locator("#rows .row").first.bounding_box()["height"] > 0
    assign.click()
    page.locator("#pick-q").wait_for()
    page.click("#nav-release")
    page.locator("#release-view .gates").wait_for()
