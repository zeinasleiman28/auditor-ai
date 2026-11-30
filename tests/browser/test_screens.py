"""The screens the pilot walk does not pass through (increment 7, step 8), in a real browser:
"Before you start", the AI that stops in the middle and "Try again", last period's choices
that cannot be read, the statements while a check is not OK, the line picker with nothing
chosen, a refused file. Each is asserted for what the accountant must be able to read and
saved as a PNG under ``Claude outputs/overnight-1/`` (ignored by git).
Run with ``uv run pytest -m browser tests/browser -q``."""

import os
import shutil
import tempfile
import threading
import urllib.error
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from auditor_ai.config import get_settings
from auditor_ai.mapping import local_client as local_client_module

playwright_api = pytest.importorskip("playwright.sync_api")
from test_interrupt_and_resume import (  # noqa: E402
    CLIENT,
    Program,
    isolated_settings,  # noqa: F401 (autouse here too: the server reads the environment)
    shot,
    upload,
)
from test_upload_to_sign_off import ENV, FakeBody, FakeLocalModel, wait_toast  # noqa: E402

from conftest import FIXTURE, check_file, confirm_import, new_engagement  # noqa: E402

pytestmark = pytest.mark.browser

UNBALANCED = FIXTURE.with_name("tb_unbalanced.csv")


class StagedModel(FakeLocalModel):
    """The fake local model with four switches: ``down`` (its program answers nothing),
    ``installed`` (it lists the configured model), ``answers`` (how many suggestion requests
    it still answers before it stops; None for all of them), ``hold`` (a suggestion request
    waits for this event, so a test can look at the screen while the AI is working)."""

    def __init__(self) -> None:
        self.down = False
        self.installed = True
        self.answers: int | None = None
        self.hold: threading.Event | None = None

    def open(self, http: object, timeout: float) -> FakeBody:
        if self.down:
            raise urllib.error.URLError("connection refused")
        if getattr(http, "data", None) is None and not self.installed:
            return FakeBody(b'{"data": [{"id": "another-model"}]}')
        if getattr(http, "data", None) is not None and self.answers is not None:
            if self.answers <= 0:
                raise urllib.error.URLError("connection refused")
            self.answers -= 1
        if getattr(http, "data", None) is not None and self.hold is not None:
            self.hold.wait(timeout=20)
        return super().open(http, timeout)


@pytest.fixture
def stage() -> Iterator[tuple[Program, StagedModel, Path]]:
    """The program over a fresh private folder and a model whose behaviour the test sets."""
    folder = Path(tempfile.mkdtemp(prefix="auditor-ai-screens-"))
    saved = {key: os.environ.get(key) for key in ENV}
    os.environ["AUDITOR_AI_PRIVATE_DATA_DIR"] = str(folder)
    os.environ["AUDITOR_AI_LLM_BACKEND"] = "local"
    os.environ["AUDITOR_AI_LOCAL_LLM_MODEL"] = "fake"
    get_settings.cache_clear()
    real_opener = local_client_module._HTTP_ONLY
    model = StagedModel()
    local_client_module._HTTP_ONLY = model  # type: ignore[assignment]
    program = Program()
    yield program, model, folder
    program.stop()
    local_client_module._HTTP_ONLY = real_opener
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()
    shutil.rmtree(folder, ignore_errors=True)


def tab_count(page: Any, tab: str) -> int:
    return int(page.inner_text(f'#tabs .tab[data-tab="{tab}"] b'))


def press_start(page: Any, url: str, file: Path | None = FIXTURE) -> None:
    """From Home: a new engagement, the file sent to be looked at and imported as the next
    screen shows it, without waiting for what comes after."""
    new_engagement(page, url, client=CLIENT)
    check_file(page, file)
    if file is not None:
        confirm_import(page)


def test_before_you_start_says_what_is_missing_and_check_again_asks_again(
    page: Any, stage: tuple[Program, StagedModel, Path]
) -> None:
    program, model, _ = stage
    model.down = True
    page.goto(program.start())
    page.wait_for_selector("#setup:not(.hidden)")
    card = page.inner_text("#setup-card")
    assert "Before you start" in card
    assert "The AI program on this computer is not answering." in card
    assert "step 2 of the setup guide" in card
    assert page.locator("#setup .btn-accent").count() == 1
    assert page.inner_text("#check-again") == "Check again"
    assert page.is_hidden("#start")  # no upload form while this computer is not ready
    assert page.is_hidden("#home")
    shot(page, "15-before-you-start-ai-not-answering")
    model.down, model.installed = False, False
    page.click("#check-again")
    page.wait_for_function(
        "() => document.getElementById('setup-card').textContent.includes('not downloaded yet')"
    )
    assert "step 3 of the setup guide" in page.inner_text("#setup-card")
    shot(page, "16-before-you-start-ai-not-downloaded")
    model.installed = True
    page.click("#check-again")
    page.wait_for_selector("#home:not(.hidden)")
    assert page.is_hidden("#setup")


def test_the_ai_stops_in_the_middle_and_try_again_brings_the_rest(
    page: Any, stage: tuple[Program, StagedModel, Path]
) -> None:
    page.set_default_timeout(30_000)
    program, model, _ = stage
    model.answers = 1  # the first ten accounts, then nothing
    upload(page, program.start(), first=False)
    page.wait_for_selector("#ai-banner:not(.hidden)")
    banner = page.inner_text("#ai-banner")
    assert "The AI could not suggest a line for 9 accounts. The rest of the review" in banner
    # One primary button on the screen: Approve, in the panel. Try again is a plain button.
    assert page.locator("#ai-banner .btn-accent").count() == 0
    assert page.locator("#queue-view .btn-accent:visible, #panel .btn-accent:visible").count() == 1
    assert page.inner_text("#ai-retry") == "Try again"
    assert tab_count(page, "none") == 9  # shown as "No suggestion yet", never as done
    assert tab_count(page, "approved") == tab_count(page, "auto") == 0
    assert tab_count(page, "check") == 10
    shot(page, "17-ai-stopped-answering")
    model.answers = None  # the AI program is back
    model.hold = threading.Event()  # and takes its time: the progress screen is looked at
    page.click("#ai-retry")
    page.wait_for_selector("#working:not(.hidden)", state="attached")
    model.hold.set()
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_function(
        "() => document.getElementById('ai-banner').classList.contains('hidden')"
    )
    assert tab_count(page, "none") == 0
    assert tab_count(page, "check") == 19  # suggested now, still to check
    shot(page, "18-after-try-again")


def test_an_ai_that_never_answered_is_not_nothing_left_to_check(
    page: Any, stage: tuple[Program, StagedModel, Path]
) -> None:
    page.set_default_timeout(30_000)
    program, model, _ = stage
    model.answers = 0
    press_start(page, program.start())
    page.wait_for_selector("#ai-banner:not(.hidden)")
    assert "for 19 accounts" in page.inner_text("#ai-banner")
    empty = page.inner_text("#rows .empty-state")
    assert "Nothing left to check" not in empty
    assert "19 accounts still have no suggestion." in empty
    assert "No suggestions were made" not in empty  # the AI failed: say that, not this
    shot(page, "19-ai-never-answered")


def test_last_periods_choices_that_cannot_be_read_stop_first(
    page: Any, stage: tuple[Program, StagedModel, Path]
) -> None:
    page.set_default_timeout(30_000)
    program, _, folder = stage
    damaged = folder / "mappings" / CLIENT / "2024-12-31.yaml"
    damaged.parent.mkdir(parents=True)
    damaged.write_text("entries: [", encoding="utf-8")
    press_start(page, program.start())
    page.wait_for_selector("#failed:not(.hidden)")
    card = page.inner_text("#failed-card")
    assert "Last period's choices could not be read" in card
    assert f"Last period's choices for client {CLIENT} could not be read." in card
    assert page.inner_text("#failed .btn-accent") == "Stop"  # stopping is the default
    assert page.inner_text("#without-last") == "Continue without them"
    shot(page, "20-last-period-unreadable")
    page.click("#without-last")
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row")
    assert tab_count(page, "all") == 19


def test_the_statements_wait_for_the_checks_and_the_picker_chooses_nothing(
    page: Any, stage: tuple[Program, StagedModel, Path]
) -> None:
    page.set_default_timeout(30_000)
    program, _, _ = stage
    upload(page, program.start(), first=False)
    page.click("#nav-release")
    page.wait_for_selector("#release-view .gates li")
    view = page.inner_text("#release-view")
    assert "The statements appear here once every check below is OK." in view
    assert "Still waiting for: Every account is decided." in view
    assert page.query_selector("#release-view .fs-row") is None  # no table, no total
    assert page.is_disabled("#so-button")
    shot(page, "21-statements-wait-for-the-checks")
    page.click("#nav-queue")
    page.wait_for_selector("#rows .row")
    page.click("#rows .row")
    page.keyboard.press("e")
    page.wait_for_selector("#pick-q")
    assert page.query_selector("#panel .popt.chosen") is None
    assert page.is_disabled('button[data-act="save-edit"]')
    assert "No line chosen yet" in page.inner_text("#panel .change")
    shot(page, "22-change-line-nothing-chosen")


def test_a_message_on_the_start_screen_can_be_seen_and_a_refused_file_says_why(
    page: Any, stage: tuple[Program, StagedModel, Path]
) -> None:
    program, _, _ = stage
    press_start(page, program.start(), file=None)
    wait_toast(page, "Choose the trial balance file first.")
    covered = page.evaluate(
        "() => { const t = document.getElementById('toast').getBoundingClientRect();"
        " const el = document.elementFromPoint(t.left + t.width / 2, t.top + t.height / 2);"
        " return el && el.id; }"
    )
    assert covered == "toast"  # on top of the start screen, not behind it
    shot(page, "23-start-screen-message-visible")
    check_file(page, UNBALANCED)
    # The figures do not add up: said on the check screen, before the import, and the import
    # stays off.
    page.wait_for_selector("#confirm:not(.hidden)")
    assert "The debits do not equal the credits in USD." in page.inner_text("#confirm-card")
    assert page.is_disabled("#cf-import")
    assert page.is_hidden("#toast")  # the earlier message does not sit on top of this card
    shot(page, "24-file-refused")
