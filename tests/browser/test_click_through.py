"""docs/week-plan.md Step B4, the ten items, assertion for assertion, in a real browser,
with the plain words of increment 6 (tab "To check", "Approved", "Changed", the checks).

The seeded server is one session: the tests run in file order and build on each other, as
the click-through does (approve one, correct one, reject one, select two, release, sign off).
Run with ``uv run pytest -m browser tests/browser -q``.
"""

import re
from pathlib import Path
from typing import Any

import pytest

playwright_errors = pytest.importorskip("playwright._impl._errors")

pytestmark = pytest.mark.browser

Served = Any  # tests/browser/conftest.py::Served (url, token, port, state)
REPO = Path(__file__).parents[2]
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


def panel_status(page: Any, code: str) -> str:
    click_row(page, code)
    return str(page.text_content("#panel .p-title .chip")).strip()


# 1. Landing tab is "To check"; counts on the tabs add up to the account total.


@pytest.mark.parametrize("which", ["cli_server", "seeded_server"])
def test_01_landing_tab_is_to_check_and_tab_counts_add_up(
    page: Any, which: str, request: pytest.FixtureRequest
) -> None:
    served: Served = request.getfixturevalue(which)
    open_queue(page, served)
    assert page.get_attribute("#tabs .tab.active", "data-tab") == "check"
    assert page.inner_text("#tabs .tab.active").startswith("To check")
    counts = tab_counts(page)
    total = counts.pop("all")
    assert total == 19
    assert sum(counts.values()) == total
    if which == "cli_server":  # nothing suggested: the empty card says so in plain words
        card = page.inner_text("#rows .empty-state")
        assert "No suggestions were made for this file" in card
        assert "--" not in card  # no option name on screen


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
    panel = page.inner_text("#panel")
    assert "Suggested by AI" in panel
    assert "Why this needs your check" in panel
    assert re.search(r"\b0\.\d\d\b", panel) is None  # the score is a word, never a number


# 3. A on one row → it moves to Approved, count changes by one.


def test_03_a_approves_the_focused_row_and_the_counts_move_by_one(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    before = tab_counts(page)
    code = focused_code(page)
    page.keyboard.press("a")
    wait_toast(page, f"{code} approved")
    page.wait_for_function(
        "n => +document.querySelector('#tabs .tab[data-tab=\"approved\"] b').textContent === n",
        arg=before["approved"] + 1,
    )
    after = tab_counts(page)
    assert after["approved"] == before["approved"] + 1
    assert after["check"] == before["check"] - 1
    assert page.query_selector(f'#rows .row[data-code="{code}"]') is None  # left this tab
    select_tab(page, "approved")
    assert page.query_selector(f'#rows .row[data-code="{code}"]') is not None


# 4. E → line picker; a wrong-class line is greyed with a plain reason; save without a note is
#    refused; save with a note → Approved, "Decided by Zeina", History shows "Changed from … to …".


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
    assert greyed[0].get_attribute("title").startswith("Not allowed for a class")
    assert "cannot map to" not in page.inner_text("#panel")  # the raw rule text stays in the API
    allowed = page.query_selector("#panel .popt:not(.violates)")
    assert allowed is not None
    new_line = allowed.get_attribute("data-line")
    new_title = allowed.inner_text().strip()
    allowed.click()  # Save is off until a line is chosen (increment 7): nothing is pre-chosen
    page.wait_for_selector(f'#panel .popt.chosen[data-line="{new_line}"]')
    page.click('button[data-act="save-edit"]')
    wait_toast(page, "Write a short note")
    assert page.query_selector("#edit-note") is not None  # still editing
    page.fill("#edit-note", "checked against the ledger")  # the note first, then the line
    page.click(f'#panel .popt[data-line="{new_line}"]')
    page.wait_for_selector(f'#panel .popt.chosen[data-line="{new_line}"]')
    assert page.input_value("#edit-note") == "checked against the ledger"  # not blanked
    page.click('button[data-act="save-edit"]')
    wait_toast(page, f"{code} changed")
    select_tab(page, "approved")
    assert panel_status(page, code) == "Approved"
    panel = page.inner_text("#panel")
    assert "Decided by Zeina" in panel
    assert "Note: checked against the ledger" in panel
    history = page.inner_text("#panel .hist")
    assert "Changed from" in history
    assert new_title.split("\n")[0] in history
    assert "checked against the ledger" in history
    assert old_line != page.inner_text(f'#rows .row[data-code="{code}"] .cell.line').strip()


# 5. R on one row → Rejected.


def test_05_r_rejects_the_focused_row(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    before = tab_counts(page)
    code = focused_code(page)
    page.keyboard.press("r")
    wait_toast(page, f"{code} rejected")
    page.wait_for_function(
        "n => +document.querySelector('#tabs .tab[data-tab=\"rejected\"] b').textContent === n",
        arg=before["rejected"] + 1,
    )
    select_tab(page, "rejected")
    assert panel_status(page, code) == "Rejected"


# 6. Shift+↓ selects two rows → the selection bar appears; Copy rows → three columns.


def test_06_shift_down_selects_two_rows_and_copies_three_columns(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    page.keyboard.press("Shift+ArrowDown")
    page.wait_for_selector("#selbar:not(.hidden)")
    assert page.inner_text("#sel-count").strip() == "2"
    assert len(page.query_selector_all("#rows .row.selected")) == 2
    page.click("#sel-copy")
    wait_toast(page, "2 rows copied")
    text = page.evaluate("navigator.clipboard.readText()")
    lines = text.replace("\r", "").split("\n")  # Windows clipboards add CR
    assert len(lines) == 2
    for line in lines:
        assert len(line.split("\t")) == 3, line
    page.keyboard.press("Escape")
    page.wait_for_selector("#selbar.hidden", state="attached")  # hidden again


# 7. Statements and sign-off: the checks show OK / Not yet with plain details; "Every account
#    has a line" is Not yet; fix everything; all OK.


def gate_chips(page: Any) -> dict[str, str]:
    page.wait_for_selector("#release-view .gates li")
    chips = {}
    for item in page.query_selector_all("#release-view .gates li"):
        name = item.query_selector("div > div").inner_text().strip()
        chips[name] = item.query_selector(".chip").text_content().strip()
    return chips


def test_07_checks_fail_then_pass_after_the_fixes(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    page.click("#nav-release")
    chips = gate_chips(page)
    assert set(chips.values()) <= {"OK", "Not yet"}
    assert chips["Every account has a line"] == "Not yet"
    details = page.inner_text("#release-view .gates")
    assert "has no line yet" in details
    assert "sofp." not in details
    page.click("#nav-queue")
    page.wait_for_selector("#rows .row, #rows .empty-state")
    # Approve everything still open, then choose a line for the rejected and the unsuggested.
    for tab in ("check", "rejected", "none"):
        select_tab(page, tab)
        while page.query_selector("#rows .row") is not None:
            code = focused_code(page)
            if tab == "check":
                page.keyboard.press("a")
                wait_toast(page, f"{code} approved")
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
                wait_toast(page, f"{code} changed")
            page.wait_for_selector(f'#rows .row[data-code="{code}"]', state="detached")
    page.click("#nav-release")
    # The view of the first visit stays on screen until the fresh checks arrive; only the
    # fresh render sets the dot, so wait for it before reading the chips.
    page.wait_for_selector("#nav-dot.ready")
    chips = gate_chips(page)
    decisions = seeded_server.state.session.decisions if seeded_server.state else []
    left = [(d.account.code, d.status.value) for d in decisions if d.status.value != "approved"]
    assert set(chips.values()) == {"OK"}, (chips, left, page.inner_text("#release-view .gates"))


# 8. Sign-off: wrong name → refused; right name + checkbox → signed; the UI locks; pressing A
#    now does nothing but a plain toast.


def test_08_sign_off_refuses_a_wrong_name_then_locks_the_session(
    page: Any, seeded_server: Served
) -> None:
    open_queue(page, seeded_server)
    page.click("#nav-release")
    page.wait_for_selector("#so-button:not([disabled])")
    page.fill("#so-name", "Someone Else")
    page.check("#so-confirm")
    page.click("#so-button")
    wait_toast(page, "Type your name exactly")
    assert page.query_selector("#release-view .locked") is None
    page.fill("#so-name", "Zeina")
    page.click("#so-button")
    page.wait_for_selector("#release-view .locked")
    locked = page.inner_text("#release-view .locked")
    assert "Signed off" in locked
    assert "\\" not in page.inner_text("#release-view")  # no file path on screen
    assert page.inner_text("#sb-right").strip() == "Signed off"
    page.click("#nav-queue")
    select_tab(page, "all")
    page.wait_for_selector("#rows .row.focused")
    assert page.query_selector('#panel button[data-act="approve"][disabled]') is not None
    before = tab_counts(page)
    page.keyboard.press("a")
    wait_toast(page, "already signed off")
    assert tab_counts(page) == before


# 9. The three files appeared under the temporary private folder (git ignores the real one:
#    tests/unit/test_privacy_guard.py).


def test_09_three_files_under_the_private_folder(seeded_server: Served, private_dir: Path) -> None:
    period = seeded_server.state.session.tb.period_end.isoformat() if seeded_server.state else ""
    files = [
        private_dir / "releases" / CLIENT / period / "mappings.yaml",
        private_dir / "releases" / CLIENT / period / f"{period}.statements.json",
        private_dir / "releases" / CLIENT / period / f"{period}.signoff.yaml",
    ]
    for path in files:
        assert path.is_file(), path
    assert not (REPO / "data" / "private" / "mappings" / CLIENT).exists()


# 10. The URL without the fragment → the page says to open the review from its desktop shortcut
#     (no command name on screen, UI rule 3).


def test_10_url_without_the_fragment_shows_the_blocker(page: Any, cli_server: Served) -> None:
    page.goto(cli_server.base)
    page.wait_for_selector("#blocker:not(.hidden)")
    text = page.inner_text("#blocker")
    assert "open the review again from its desktop shortcut" in text
    assert "auditor-ai" not in text
    assert page.query_selector("#rows .row") is None


# 11. The "?" button shows the keyboard shortcuts; the footer no longer lists them.


def test_11_the_help_button_shows_the_shortcuts(page: Any, seeded_server: Served) -> None:
    open_queue(page, seeded_server)
    assert "approve" not in page.inner_text("footer").lower()
    page.click("#help-button")
    page.wait_for_selector("#help:not(.hidden)")
    assert "Keyboard shortcuts" in page.inner_text("#help")
    page.keyboard.press("Escape")
    page.wait_for_selector("#help.hidden", state="attached")
