"""The whole path with no terminal step (increment 6, UI rule 8): the server starts with no
file, the accountant uploads the synthetic sample on the start screen, waits for "Classifying
accounts", approves a group through its button, decides the pinned accounts one by one, signs
off and downloads the Excel file. The model is a fake local server answering with the
fixture's truth lines (one account unsure, so one is pinned). Run with
``uv run pytest -m browser tests/browser -q``."""

import io
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from auditor_ai import cli
from auditor_ai.config import Settings, get_settings
from auditor_ai.mapping import local_client as local_client_module
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth

playwright_api = pytest.importorskip("playwright.sync_api")
from conftest import (  # noqa: E402
    FIXTURE,
    ServerThread,
    check_file,
    confirm_import,
    free_port,
    wait_until_up,
)

pytestmark = pytest.mark.browser

TRUTH = load_truth(FIXTURE.with_name(f"tb_small_usd{TRUTH_SUFFIX}")).mappings
UNSURE = "625"  # Travel and transport: the fake model is unsure about it, so it is pinned
ENV = ("AUDITOR_AI_PRIVATE_DATA_DIR", "AUDITOR_AI_LLM_BACKEND", "AUDITOR_AI_LOCAL_LLM_MODEL")


class FakeBody(io.BytesIO):
    def __enter__(self) -> "FakeBody":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class FakeLocalModel:
    """The OpenAI wire shape, answering every account with its truth line."""

    def open(self, http: object, timeout: float) -> FakeBody:
        if getattr(http, "data", None) is None:  # the first-run check: which models are there
            return FakeBody(json.dumps({"data": [{"id": "fake"}]}).encode("utf-8"))
        sent = json.loads(getattr(http, "data").decode("utf-8"))  # noqa: B009 (http is Any)
        accounts = json.loads(sent["messages"][1]["content"])["accounts"]
        mappings = [
            {
                "code": a["code"],
                "abstain": False,
                "line_id": TRUTH[a["code"]],
                "confidence": 0.4 if a["code"] == UNSURE else 0.8,
                "rationale": "the name says so",
            }
            for a in accounts
        ]
        answer = {"message": {"content": json.dumps({"mappings": mappings})}}
        body = {
            "model": "fake",
            "choices": [answer | {"finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        }
        return FakeBody(json.dumps(body).encode("utf-8"))


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Overrides the suite-wide fixture of the same name, which deletes every ``AUDITOR_AI_*``
    variable for the test's duration: here the server reads them while the test runs (the
    upload's pipeline selects the backend then). The developer's ``.env`` stays unread."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def empty_server() -> Iterator[str]:
    """``auditor-ai serve --agent`` with no file, the local backend on a fake model, a
    temporary private folder. Yields the start URL with its key."""
    folder = Path(tempfile.mkdtemp(prefix="auditor-ai-upload-"))
    saved = {key: os.environ.get(key) for key in ENV}
    os.environ["AUDITOR_AI_PRIVATE_DATA_DIR"] = str(folder)
    os.environ["AUDITOR_AI_LLM_BACKEND"] = "local"
    os.environ["AUDITOR_AI_LOCAL_LLM_MODEL"] = "fake"
    get_settings.cache_clear()
    real_opener = local_client_module._HTTP_ONLY  # the seam the unit tests use
    local_client_module._HTTP_ONLY = FakeLocalModel()  # type: ignore[assignment]
    port = free_port()
    thread = ServerThread()
    out, err = io.StringIO(), io.StringIO()
    argv = ["serve", "--agent", "--no-browser", "--port", str(port)]
    thread.start(lambda: cli.main(argv, out=out, err=err, runner=thread.runner))
    wait_until_up(port)
    line = next(line for line in out.getvalue().splitlines() if line.startswith("Review queue: "))
    yield line.removeprefix("Review queue: ")
    thread.stop()
    local_client_module._HTTP_ONLY = real_opener
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()
    shutil.rmtree(folder, ignore_errors=True)


def wait_toast(page: Any, text: str) -> None:
    page.wait_for_function(
        "t => { const el = document.getElementById('toast');"
        " return !el.classList.contains('hidden') && el.textContent.includes(t); }",
        arg=text,
    )


def upload_the_sample(page: Any, url: str) -> None:  # noqa: PLR0915 (the path, step by step)
    # The program opens on the firm's home: nothing signed yet, so one sentence and one button.
    page.goto(url)
    page.wait_for_selector("#home:not(.hidden)")
    assert page.inner_text("#home h1") == "Home"
    assert "No period has been signed off on this computer yet." in page.inner_text("#home-clients")
    assert page.locator("#home table").count() == 0  # not an empty table
    assert page.locator("#home .btn-accent").count() == 1
    assert page.inner_text("#home .btn-accent") == "New engagement"
    assert page.is_hidden("#start")  # the upload form is not a screen of its own
    # New engagement: the client and its year end, once, and no file yet (ADR 0018,
    # decision 5). The year end is typed: no calendar.
    page.click("#new-engagement")
    page.wait_for_selector("#start:not(.hidden)")
    assert page.locator("#start .btn-accent").count() == 1
    assert page.inner_text("#eng-create") == "Create engagement"
    assert page.locator("#start input[type=file]").count() == 0
    page.fill("#f-entity", "Sample Trading SAL")
    page.fill("#f-client", "Browser-Upload")  # lowercased before it is stored
    assert page.locator("#start input[type=date]").count() == 0  # no calendar anywhere
    assert page.locator("#start input").count() == 4  # name, code, year end, preparer
    page.fill("#f-year-end", "31/12/2025")
    page.fill("#f-reviewer", "Zeina")
    page.click("#eng-create")
    # The engagement opens on the navy workspace, in Data, with the client and the period in
    # the top bar; the trial balance is imported here.
    page.wait_for_selector("#import-view:not(.hidden)")
    assert page.is_hidden("#home")
    assert page.inner_text("#eng-entity") == "Sample Trading SAL"
    assert page.inner_text("#eng-period") == "2025-01-01 to 2025-12-31"
    assert page.inner_text("#eng-ccy") == ""  # the currency is read from the file
    assert page.inner_text("#reviewer") == "Zeina"
    assert page.inner_text(".topbar .nav button.active").startswith("Data")
    assert page.inner_text("#import-view h2") == "Import the trial balance"
    assert page.locator("#import-view .btn-accent").count() == 1
    assert page.inner_text("#guide").startswith("Import this period's trial balance")
    check_file(page, FIXTURE)
    # The period is the engagement's and is stated. Changed to one that ends before it
    # starts, it is refused here, beside what was typed, and the import stays off.
    page.wait_for_selector("#confirm:not(.hidden)")
    assert "The period of this engagement." in page.inner_text("#cf-line-period")
    assert page.inner_text("#cf-currency-note") == (
        "The file does not say its currency. Type it, for example LBP or USD."
    )
    assert page.is_disabled("#cf-import")  # nothing is assumed: a currency is typed
    page.fill("#cf-currency", "USD")
    page.click('[data-change="period"]')
    assert (page.input_value("#cf-from"), page.input_value("#cf-to")) == (
        "01/01/2025",
        "31/12/2025",
    )
    assert page.inner_text("#cf-to-words") == "31 December 2025"
    page.fill("#cf-to", "31/12/2024")
    page.wait_for_selector("#cf-import:disabled")
    assert page.inner_text("#cf-period-problem") == (
        "The period must start before it ends. Check the two dates."
    )
    assert page.input_value("#cf-from") == "01/01/2025"  # nothing typed was lost
    page.fill("#cf-to", "31/12/2025")
    page.wait_for_selector("#cf-import:enabled")
    confirm_import(page)
    page.wait_for_selector("#working:not(.hidden)")
    assert page.inner_text("#working h1") == "Preparing the review"
    page.wait_for_selector("#tabs .tab.active")
    page.wait_for_selector("#rows .row")
    assert page.inner_text("#eng-entity") == "Sample Trading SAL"
    assert page.inner_text("#eng-file") == "tb_small_usd.csv"


def pinned_codes(page: Any) -> list[str]:
    return list(
        page.evaluate(
            "() => { const out = []; let el = document.querySelector('#rows .ghdr.pinned-h');"
            " el = el && el.nextElementSibling;"
            " while (el && el.classList.contains('row')) { out.push(el.dataset.code);"
            " el = el.nextElementSibling; } return out; }"
        )
    )


def approve_every_group(page: Any) -> None:
    while page.query_selector("#rows button[data-group]") is not None:
        group = page.query_selector("#rows button[data-group]")
        title = group.get_attribute("data-title")
        group.click()
        wait_toast(page, f"approved under {title}")
        page.wait_for_selector(f'#rows button[data-title="{title}"]', state="detached")


def decide_the_pinned_account(page: Any) -> None:
    page.click(f'#rows .row[data-code="{UNSURE}"]')
    page.wait_for_selector(f'#panel .p-title .code:text-is("{UNSURE}")')
    panel = page.inner_text("#panel")
    assert "Unsure" in panel
    assert "AI unsure" in panel
    page.keyboard.press("a")
    wait_toast(page, f"{UNSURE} approved")
    page.wait_for_selector("#rows .row", state="detached")
    assert "Nothing left to check here." in page.inner_text("#rows")


def sign_off_and_download(page: Any, tmp_path: Path) -> None:
    page.click("#nav-release")
    page.wait_for_selector("#so-button:not([disabled])")
    chips = [
        c.text_content().strip() for c in page.query_selector_all("#release-view .gates .chip")
    ]
    assert chips
    assert set(chips) == {"OK"}
    # The statements are on screen before anything is signed (increment 7), marked as a draft.
    draft = page.inner_text("#release-view")
    assert "draft, not signed yet" in draft.lower()  # the mark is styled in capitals
    assert "Statement of financial position" in draft
    assert "135000.00" in draft  # total assets of the sample, as the builder gives it
    figures = page.eval_on_selector_all(
        "#release-view .fs-row .a", "els => els.map(e => e.textContent)"
    )
    assert len(figures) > 20
    page.click('#release-view .fs-row summary:has-text("Cash and cash equivalents")')
    opened = page.inner_text("#release-view .fs-row[open] .fs-accounts")
    assert "512" in opened
    assert "14000.00" in opened
    assert page.locator("#release-view .btn-accent").count() == 1  # one primary button: sign off
    page.fill("#so-name", "Zeina")
    page.check("#so-confirm")
    page.click("#so-button")
    page.wait_for_selector("#release-view .locked")
    assert "Signed off" in page.inner_text("#release-view .locked")
    # The results: the same figures, now signed, and one primary button, Download Excel.
    page.wait_for_selector('#release-view .fs-head .chip:text-is("Signed")')
    after = page.eval_on_selector_all(
        "#release-view .fs-row .a", "els => els.map(e => e.textContent)"
    )
    assert after == figures
    assert page.locator("#release-view .btn-accent").count() == 1
    assert page.inner_text("#so-download") == "Download Excel"
    with page.expect_download() as downloading:
        page.click("#so-download")
    download = downloading.value
    assert download.suggested_filename == "statements-browser-upload-2025-12-31.xlsx"
    saved = tmp_path / download.suggested_filename
    download.save_as(str(saved))
    assert saved.read_bytes().startswith(b"PK")
    wait_toast(page, "Excel file downloaded")


def test_upload_review_by_group_decide_the_pinned_sign_off_and_download(
    page: Any, empty_server: str, tmp_path: Path
) -> None:
    page.set_default_timeout(30_000)
    upload_the_sample(page, empty_server)
    # The queue is grouped: a pinned section with the unsure account, then the groups.
    assert page.inner_text("#rows .ghdr.pinned-h").startswith("Check these one by one")
    assert pinned_codes(page) == [UNSURE]
    text = page.inner_text("#rows")
    assert "Approve group (" in text
    assert re.search(r"\b0\.\d\d\b", text) is None  # no score on screen
    approve_every_group(page)
    decide_the_pinned_account(page)
    sign_off_and_download(page, tmp_path)
    # One trial balance per run: a fresh visit goes straight to the (signed) review.
    page.goto(empty_server)
    # The account tabs are hidden while the statements are open, so wait for the top bar to
    # name the client: it does so only once the review (not the start screen) is loaded.
    page.wait_for_selector('#eng-entity:text-is("Sample Trading SAL")')
    assert page.is_hidden("#start")
