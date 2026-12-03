"""The page's static files: self-contained, CSP-clean, and shipped in the wheel."""

import json
import re
import shutil
import subprocess
import zipfile
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

STATIC = Path(str(resources.files("auditor_ai.web") / "static"))
FILES = ("index.html", "app.css", "app.js")


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_index_references_only_the_two_assets() -> None:
    html = read("index.html")
    refs = re.findall(r'\b(?:href|src)="([^"]*)"', html)
    assert sorted(refs) == ["/static/app.css", "/static/app.js"]
    scripts = re.findall(r"<script\b[^>]*>", html)
    assert scripts == ['<script src="/static/app.js">']  # no inline script
    assert "<style" not in html


@pytest.mark.parametrize("name", FILES)
def test_no_external_url_in_any_file(name: str) -> None:
    text = read(name)
    assert "http://" not in text
    assert "https://" not in text


def test_index_has_no_inline_handlers_or_styles() -> None:
    html = read("index.html")
    assert re.search(r"\son[a-z]+=", html, re.IGNORECASE) is None
    assert re.search(r"\sstyle=", html, re.IGNORECASE) is None


def test_the_script_sets_widths_through_the_cssom_not_style_attributes() -> None:
    js = read("app.js")
    assert 'style="' not in js  # a style attribute in markup is blocked by the CSP
    assert ".style.width" in js


def js_function(name: str) -> str:
    """The source of one top-level function of app.js (two-space indented, closed by ``  }``)."""
    match = re.search(
        rf"\n  (?:async )?function {name}\([^)]*\) \{{\n(?:.*\n)*?  \}}\n", read("app.js")
    )
    assert match is not None, f"app.js has no function {name}"
    return match.group(0)


def run_node(tmp_path: Path, script: str) -> Any:
    """Run ``script`` under node and parse the JSON it prints; skipped when node is absent."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    path = tmp_path / "probe.js"
    path.write_text('"use strict";\n' + script, encoding="utf-8")
    completed = subprocess.run(  # noqa: S603 (fixed executable, a file this test wrote)
        [node, str(path)], check=False, capture_output=True, encoding="utf-8", timeout=30
    )  # node prints UTF-8; the console code page must not re-read it
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_move_focus_after_the_anchor_is_filtered_out(tmp_path: Path) -> None:
    """Shift+Arrow with an anchor the filter removed must extend from the focused row, not
    throw (Codex audit: ``visible[-1].code`` was a TypeError)."""
    script = f"""
const S = {{ focus: "B", anchor: "A", selected: new Set() }};
const visibleRows = () => [{{ code: "B" }}, {{ code: "C" }}];
{js_function("moveFocus")}
moveFocus(1, true);
console.log(JSON.stringify({{ focus: S.focus, anchor: S.anchor, selected: [...S.selected] }}));
"""
    result = run_node(tmp_path, script)
    assert result == {"focus": "C", "anchor": "B", "selected": ["B", "C"]}


def test_a_stale_lines_reply_is_discarded(tmp_path: Path) -> None:
    """Two line searches in flight: the reply to the older one arrives last and must be
    dropped (null), the newest one wins."""
    script = f"""
const pending = [];
const api = (method, path) => new Promise((resolve) => pending.push({{ path, resolve }}));
let linesSeq = 0;
{js_function("fetchLines")}
(async () => {{
  const first = fetchLines("512", "a");
  const second = fetchLines("512", "ab");
  pending[1].resolve([{{ line_id: "for-ab" }}]);
  pending[0].resolve([{{ line_id: "for-a" }}]);
  console.log(JSON.stringify(await Promise.all([first, second])));
}})();
"""
    assert run_node(tmp_path, script) == [None, [{"line_id": "for-ab"}]]


def test_the_filter_input_resets_the_selection_anchor() -> None:
    js = read("app.js")
    handler = re.search(r'\$\("filter"\)\.addEventListener\("input", [^\n]*', js)
    assert handler is not None
    assert "S.anchor = null" in handler.group(0)


def test_the_three_files_ship_in_the_wheel(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    assert uv is not None, "uv is needed to build the wheel"
    completed = subprocess.run(  # noqa: S603 (fixed executable, fixed arguments)
        [uv, "build", "--wheel", "--out-dir", str(tmp_path)],
        check=False,
        capture_output=True,
        text=True,
        cwd=STATIC.parents[3],
    )
    assert completed.returncode == 0, completed.stderr
    wheels = list(tmp_path.glob("*.whl"))
    assert len(wheels) == 1
    names = set(zipfile.ZipFile(wheels[0]).namelist())
    for name in FILES:
        assert f"auditor_ai/web/static/{name}" in names


def test_the_empty_state_shows_the_plain_message_never_the_raw_reason() -> None:
    render = js_function("render")
    assert "empty-state" in render
    assert "S.engagement.empty_message" in render
    assert "empty_reason" not in read(
        "app.js"
    )  # the raw reason names an option; the page never shows it


# --- The start screen (increment 6) -----------------------------------------------------------


def test_the_engagement_dialog_has_every_detail_and_the_import_panel_has_the_file() -> None:
    """The engagement is entered once in the dialog; the file is chosen inside the engagement,
    in the Data section (ADR 0013). Each has one primary button. The dialog asks for the year
    end, typed, with no calendar (ADR 0018, decision 5); the currency comes from the file."""
    html = read("index.html")
    dialog = html[html.index('id="start"') : html.index('id="confirm"')]
    for field in ("f-known", "f-entity", "f-client", "f-year-end"):
        assert f'id="{field}"' in dialog, field
    for gone in ("f-start", "f-end", "Period from", "Period to", 'type="date"', "f-currency"):
        assert gone not in html, gone
    assert dialog.count("<input") == 4  # the name, the code, the year end and the preparer
    assert (
        "Enter the client and its year end once. The currency is read from the trial balance "
        "when you import it." in dialog
    )
    assert re.search(r"<label>Year end<input id=\"f-year-end\" type=\"text\" required", dialog)
    assert re.search(r"<label>Prepared by<input id=\"f-reviewer\"[^>]*required", dialog)
    assert dialog.count("btn-accent") == 1  # one primary button on the screen
    assert re.search(r'btn-accent" id="eng-create" type="submit">Create engagement<', dialog)
    assert "f-file" not in dialog  # no file is asked for before the engagement exists
    assert 'id="eng-problem" role="alert"' in dialog  # a refusal is said beside what was typed
    panel = html[html.index('id="import-view"') : html.index('id="empty-view"')]
    for field in ("f-file", "f-format", "f-cp1256", "f-parents"):
        assert f'id="{field}"' in panel, field
    assert re.search(r'<input[^>]*id="f-file"[^>]*accept="\.csv,\.xlsx,\.xls"', panel)
    assert panel.count("btn-accent") == 1
    assert 'id="start-button"' in panel
    assert "<details" in panel  # the rarely needed options are folded away
    assert "<summary>More options</summary>" in panel
    for detail in ("f-entity", "f-client", "f-start", "f-end", "f-reviewer"):
        assert detail not in panel, detail  # never asked again with the file
    assert "f-sheet" not in html  # the worksheet is chosen from a list on the next screen
    options = re.findall(r'<option value="([^"]*)"', panel)
    assert options == ["1,234.50", "1 234,50", "1.234,50"]  # the ingest number formats


def test_the_start_screen_has_no_default_currency(tmp_path: Path) -> None:
    """A box that starts with "USD" would label an LBP file USD when Start is pressed without
    looking (increment 7, step 1: nothing is pre-chosen that changes data). The currency is no
    longer asked before the file is read; on the check screen the box holds only what the
    server proposed, and with no proposal it is empty and the import is off."""
    assert "f-currency" not in read("index.html")
    assert '$("f-currency")' not in read("app.js")
    script = import_script(
        """
const choice = sheetChoice(P.sheets[1]);
const none = { value: null, note: "The file does not say its currency.", ask: true, choices: [] };
const typed = Object.assign({}, none, { value: "XYZ" });
console.log(JSON.stringify([currencyHtml(none, choice, P), currencyCheck(none, choice, P),
  currencyCheck(typed, choice, P)]));
"""
    )
    html, empty, unknown = run_node(tmp_path, script)
    assert re.search(r'<input id="cf-currency"[^>]*value=""', html)
    assert empty == {"ok": False, "problem": ""}  # nothing typed yet: no error, import off
    assert unknown["ok"] is False
    assert unknown["problem"].startswith("This currency is not one the program knows.")


def test_the_picker_never_chooses_a_line_for_the_accountant(tmp_path: Path) -> None:
    """Nothing is chosen when the picker opens; a choice survives a search only while its line
    is still listed; Save is off until a line other than the account's own is chosen."""
    script = f"""
{js_function("keptChoice")}
{js_function("saveBlocked")}
const options = [{{ line_id: "a", reason: null }}, {{ line_id: "b", reason: null }}];
console.log(JSON.stringify({{
  opened: keptChoice(options, null),
  kept: keptChoice(options, "b"),
  filtered_out: keptChoice(options, "z"),
  nothing: saveBlocked({{ line_id: "a" }}, null),
  same: saveBlocked({{ line_id: "a" }}, "a"),
  other: saveBlocked({{ line_id: "a" }}, "b"),
  first_line: saveBlocked({{ line_id: null }}, "b"),
}}));
"""
    assert run_node(tmp_path, script) == {
        "opened": None,
        "kept": "b",
        "filtered_out": None,
        "nothing": "Choose a line above to save.",
        "same": "This is the line the account already has.",
        "other": None,
        "first_line": None,
    }
    js = read("app.js")
    assert "S.options.find((o) => o.reason === null)" not in js  # the old default is gone
    assert js.count("keptChoice(S.options, S.chosen)") == 2  # on opening and on every search


def test_the_unfinished_review_card_offers_continue_or_discard_and_asks_once(
    tmp_path: Path,
) -> None:
    """Increment 7, step 3: one primary button (continue); discard asks once, in the page.
    Since the Caseware flow the offer is the open engagement on Home, above the clients."""
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{js_function("periodWords")}
{js_function("unfinishedHtml")}
const saved = {{ entity: "A <b> SAL", period_start: "2025-01-01", period_end: "2025-12-31" }};
console.log(JSON.stringify({{
  offer: unfinishedHtml(saved, "", false),
  told: unfinishedHtml(saved, "It could not be opened.", false),
  asking: unfinishedHtml(saved, "", true),
}}));
"""
    cards = run_node(tmp_path, script)
    offer = cards["offer"]
    assert "<h2>Open engagement</h2>" in offer
    assert "Every decision made so far is saved." in offer
    assert "A &lt;b> SAL, 2025-01-01 to 2025-12-31" in offer  # the name is data, escaped
    assert offer.count("btn-accent") == 1
    assert re.search(r'btn-accent" id="saved-continue"[^>]*>Continue<', offer)
    assert re.search(r'class="btn" id="saved-discard"[^>]*>Discard<', offer)
    assert 'role="alert"' not in offer
    assert 'role="alert">It could not be opened.<' in cards["told"]
    asking = cards["asking"]
    assert "Discard this engagement?" in asking
    assert "The decisions made in it will be lost." in asking
    assert 'id="saved-discard-yes"' in asking
    assert "Yes, discard it" in asking
    assert 'id="saved-keep"' in asking
    assert "No, keep it" in asking
    assert "btn-accent" not in asking  # no primary button on a destructive question
    js = read("app.js")
    assert 'api("POST", "/api/saved-review/discard", { confirm: true })' in js
    assert "confirm(" not in js.replace(
        "{ confirm: true }", ""
    )  # no browser dialog: it shows the address
    html = read("index.html")
    assert 'id="unfinished"' in html
    assert 'id="start-notice"' in html
    # The offer is drawn on Home; only the question before discarding is a dialog.
    assert 'id="home-open"' in html
    assert '$("home-open").innerHTML = waiting ? unfinishedHtml(S.saved, S.notice, false)' in js
    assert "unfinishedHtml(S.saved, S.notice, true)" in js_function("showUnfinished")


def test_the_statements_are_printed_as_sent_by_one_renderer_with_no_arithmetic(
    tmp_path: Path,
) -> None:
    """Increment 7, step 4: the draft and the signed statements come from one function, which
    prints the amounts the server sent and computes nothing."""
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{js_function("statementsHtml")}
const ready = {{ ready: true, signed: false, currency: "USD", blocked_by: [], statements: [
  {{ title: "Statement of financial position", rows: [
      {{ title: "Cash", amount: "54000.00", total: false, accounts: [
          {{ code: "512", name: "Bank <b>", amount: "14000.00" }},
          {{ code: "531", name: "Cash on hand", amount: "40000.00" }}] }},
      {{ title: "Total assets", amount: "135000.00", total: true, accounts: [] }}],
    figures: [{{ title: "Profit for the period", amount: "44000.00" }}] }}] }};
const blocked = {{ ready: false, signed: false, currency: null, statements: [],
  blocked_by: [{{ title: "Every account has a line", plain: ["531 has no line yet"] }}] }};
console.log(JSON.stringify({{
  draft: statementsHtml(ready),
  signed: statementsHtml(Object.assign({{}}, ready, {{ signed: true }})),
  blocked: statementsHtml(blocked),
}}));
"""
    out = run_node(tmp_path, script)
    draft, signed, blocked = out["draft"], out["signed"], out["blocked"]
    for amount in ("54000.00", "14000.00", "40000.00", "135000.00", "44000.00"):
        assert amount in draft, amount
    assert "Draft, not signed yet" in draft
    assert "Amounts in USD" in draft
    assert "Bank &lt;b>" in draft  # a name is data
    assert 'class="fs-row total"' in draft
    assert "Signed" in signed
    assert "Draft, not signed yet" not in signed
    mark = re.compile(r'<span class="chip [^"]*">[^<]*</span>')
    assert mark.sub("", signed) == mark.sub("", draft)  # the same figures, the same markup
    assert "Every account has a line" in blocked
    assert "fs-row" not in blocked  # no table and no total while a check is not OK
    assert "54000" not in blocked
    source = js_function("statementsHtml")
    for arithmetic in ("parseFloat", "Number(", "toFixed", "Math.", "reduce("):
        assert arithmetic not in source, arithmetic
    release = js_function("renderRelease")
    assert release.count("statementsHtml(") == 1  # one renderer, called once for both views
    assert ">Download Excel<" in release
    assert release.count("btn-accent") == 2  # sign off before, download after: never both
    # After the sign-off, an engagement opened from Home is left for Home; the page then
    # loads again from nothing, so nothing of the signed review stays on screen.
    assert 'S.engagement.saved_as_you_go ? \'<button class="btn" id="so-new"' in release
    assert ">Go to Home<" in release
    assert (
        'if (t.id === "so-new") { await api("POST", "/api/new"); return location.reload(); }'
        in (read("app.js"))
    )
    # The run summary (step 6) is a plain button beside the one primary button, and both
    # downloads go through one function that saves the file under the server's name.
    assert '<button class="btn" id="so-summary" type="button">Download run summary</button>' in (
        release
    )
    assert "no account, amount or client name" in release
    js = read("app.js")
    assert 'download("/api/workbook", "statements.xlsx", "Excel file")' in js
    assert 'download("/api/run-summary", "run-summary.txt", "run summary")' in js


def test_the_known_client_list_chooses_nothing_by_itself(tmp_path: Path) -> None:
    """Increment 7, step 5: a client signed off before can be picked; the first entry is
    "New client" and changes no field, so nothing is pre-chosen that changes data."""
    script = f"""
const esc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;");
{js_function("knownOptionsHtml")}
console.log(JSON.stringify(knownOptionsHtml([
  {{ client_id: "acme_sal", entity: 'Acme "A" SAL', period_end: "2024-12-31" }},
  {{ client_id: "old_co", entity: "", period_end: "2023-12-31" }},
])));
"""
    html = run_node(tmp_path, script)
    options = re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>', html)
    assert options == [
        ("", "New client"),
        (
            "acme_sal",
            "Acme &quot;A&quot; SAL (acme_sal), last signed off for the year ending 2024-12-31",
        ),
        ("old_co", "old_co, last signed off for the year ending 2023-12-31"),
    ]
    assert 'data-entity="Acme &quot;A&quot; SAL"' in html
    assert "selected" not in html
    js = read("app.js")
    assert "if (!chosen || !chosen.value) return;" in js  # "New client" leaves what was typed
    page = read("index.html")
    assert 'id="f-known"' in page
    assert "<option" not in page[page.index('id="f-known"') : page.index('id="f-entity"')]


def test_the_failed_card_offers_stop_first_when_last_periods_choices_cannot_be_read(
    tmp_path: Path,
) -> None:
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{js_function("failedHtml")}
console.log(JSON.stringify(failedHtml({{
  message: "Last period's choices for client acme_sal could not be read.",
  problems: [], can_continue_without_last_period: true }})));
"""
    card = run_node(tmp_path, script)
    assert "Last period's choices could not be read" in card
    assert "acme_sal could not be read." in card
    assert card.count("btn-accent") == 1
    assert re.search(r'btn-accent" id="try-again"[^>]*>Stop<', card)  # stopping is the default
    assert re.search(r'class="btn" id="without-last"[^>]*>Continue without them<', card)
    assert "The file could not be used" not in card
    js = read("app.js")
    assert 'api("POST", "/api/upload/continue-without-last-period")' in js


def test_a_row_says_same_or_changed_since_last_period() -> None:
    row = js_function("rowHtml")
    assert "r.period_mark" in row
    assert 'r.period_mark === "Changed since last period"' in row
    panel = js_function("renderPanel")
    assert "<dt>Last period</dt>" in panel


def test_the_setup_card_lists_what_is_missing_and_offers_check_again(tmp_path: Path) -> None:
    """Increment 7, step 7: before any upload, what is missing on this computer, in the
    server's own sentences, with one primary button."""
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{js_function("setupHtml")}
console.log(JSON.stringify(setupHtml(["The AI program is not answering. <x>", "The folder."])));
"""
    card = run_node(tmp_path, script)
    assert "<h1>Before you start</h1>" in card
    assert "<li>The AI program is not answering. &lt;x></li><li>The folder.</li>" in card
    assert card.count("btn-accent") == 1
    assert re.search(r'btn-accent" id="check-again"[^>]*>Check again<', card)
    js = read("app.js")
    assert 'if (t.id === "check-again") return refreshStatus();' in js
    status = js_function("refreshStatus")
    assert "status.setup" in status  # shown before the start screen, whatever else waits
    assert 'id="setup"' in read("index.html")


def test_the_queue_says_the_ai_did_not_answer_and_never_says_done_too_early(
    tmp_path: Path,
) -> None:
    """Increment 7, step 7: "Nothing left to check here." appears only when no account is
    without a suggestion; when the AI did not answer, the page says so with one action."""
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
const TABS = [{{ id: "check", label: "To check" }}, {{ id: "approved", label: "Approved" }}];
const S = {{ filter: "", tab: "check", counts: {{}} }};
{js_function("emptyText")}
{js_function("aiBannerHtml")}
const texts = [0, 1, 9].map((n) => {{ S.counts = {{ unproposed: n }}; return emptyText(); }});
S.tab = "approved";
console.log(JSON.stringify({{
  texts, other: emptyText(),
  told: aiBannerHtml({{ ai_message: "The AI could not suggest a line for 9 accounts <x>." }}),
  quiet: aiBannerHtml({{ ai_message: null }}),
}}));
"""
    out = run_node(tmp_path, script)
    assert out["texts"] == [
        "Nothing left to check here.",
        "1 account still has no suggestion. Choose its line under No suggestion yet.",
        "9 accounts still have no suggestion. Choose their lines under No suggestion yet.",
    ]
    assert out["other"] == 'No account is under "Approved".'
    assert "The AI could not suggest a line for 9 accounts &lt;x>." in out["told"]
    # Not a primary button: the panel beside it has the screen's one (self-check, UI rule 5).
    assert "btn-accent" not in out["told"]
    assert re.search(r'class="btn" id="ai-retry"[^>]*>Try again<', out["told"])
    assert out["quiet"] == ""
    js = read("app.js")
    assert 'api("POST", "/api/suggestions/retry")' in js
    assert 'id="ai-banner"' in read("index.html")


def test_what_the_screenshots_of_increment_7_showed_is_fixed() -> None:
    """Found by looking at the screens (step 8), not by a failing behaviour test:
    the results sat out of view after signing; the count beside "Accounts" was only right
    after a reload; a statement line gave no sign that it opens; the guide of the sign-off
    screen did not mention the statements; an empty "To check" did not say what comes next."""
    assert '$("release-view").scrollTop = 0' in js_function("signOff")
    tabs = js_function("renderTabs")
    assert '$("nav-badge")' in tabs  # redrawn with every change, not only on a reload
    assert '$("nav-badge")' not in js_function("renderHeader")
    css = read("app.css")
    assert ".fs-row>summary::before" in css
    assert ".fs-row[open]>summary::before" in css
    assert "Read the statements" in js_function("renderRelease")
    render = js_function("render")
    assert "Next: open Financial statements" in render


def test_what_the_second_look_at_the_screens_showed_is_fixed() -> None:
    """The screens the pilot walk does not pass through (step 8): an earlier message stayed
    on top of the card of a refused file; after signing, the top sentence still said what to
    do before signing; "Not OK yet: Every account is decided" read as if it were decided."""
    assert '$("toast").classList.add("hidden")' in js_function("startUpload")
    release = js_function("renderRelease")
    assert "These statements are signed off." in release
    assert '"guide"' not in js_function("showRelease")  # one place writes that sentence
    waiting = js_function("statementsHtml")
    assert "Still waiting for:" in waiting
    assert "Not OK yet:" not in waiting


def test_messages_show_above_the_start_screens() -> None:
    """A message used to sit behind the start screen (product review, 13 Nov): pressing Start
    with no file showed nothing. The message and the connection banner are above it now."""
    css = read("app.css")

    def layer(selector: str) -> int:
        match = re.search(rf"^{re.escape(selector)}\{{[^}}]*z-index:(\d+)", css, re.M)
        assert match is not None, selector
        return int(match.group(1))

    assert layer(".toast") > layer(".start")
    assert layer(".offline") > layer(".start")
    assert layer(".blocker") > layer(".toast")


def test_a_lost_connection_says_the_work_is_saved_when_it_is() -> None:
    js = read("app.js")
    gone = js_function("serverGone")
    assert "S.engagement.saved_as_you_go" in gone
    assert "showOffline(CONNECTION_SAVED, true)" in gone
    match = re.search(r'const CONNECTION_SAVED = ("[^;]*);', js, re.S)
    assert match is not None
    assert "Your decisions are saved" in match.group(1)
    assert "Retry" in match.group(1)


def test_the_blocker_names_no_command_or_url() -> None:
    html = read("index.html")
    blocker = html[html.index('id="blocker"') :]
    for word in ("auditor-ai", "serve", "token", "URL", "http"):
        assert word not in blocker, word
    assert "desktop" in blocker


def test_upload_request_sends_the_raw_file_and_the_fields_as_query_parameters(
    tmp_path: Path,
) -> None:
    script = f"""
const token = ["t", "ok"].join("");  // a test value (the page reads it from the fragment)
{js_function("uploadRequest")}
const file = {{ name: "a b/c.csv", size: 3 }};
const r = uploadRequest(file, {{ entity: "Sample & Co", client_id: "acme", reviewer: "Z" }});
console.log(JSON.stringify({{
  url: r.url, body: r.init.body === file, method: r.init.method,
  type: r.init.headers["Content-Type"], header: r.init.headers["X-Review-Token"],
}}));
"""
    result = run_node(tmp_path, script)
    assert result["body"] is True
    assert result["method"] == "POST"
    assert result["type"] == "application/octet-stream"
    assert result["header"] == "tok"  # the page sends the fragment token as X-Review-Token
    assert result["url"].startswith("/api/upload?")
    query = dict(p.split("=", 1) for p in result["url"].split("?", 1)[1].split("&"))
    assert query["file_name"] == "a%20b%2Fc.csv"
    assert query["entity"] == "Sample%20%26%20Co"
    assert query["client_id"] == "acme"


def test_working_text_counts_accounts_in_words(tmp_path: Path) -> None:
    script = f"""
{js_function("workingText")}
console.log(JSON.stringify([
  workingText({{ done: 0, total: 0 }}),
  workingText({{ done: 12, total: 19 }}),
  workingText({{ done: 19, total: 19 }}),
]));
"""
    assert run_node(tmp_path, script) == [
        "Reading the file…",
        "Classifying accounts, 12 of 19",
        "Classifying accounts, 19 of 19",
    ]


def test_failed_card_lists_each_problem_and_offers_another_file(tmp_path: Path) -> None:
    script = f"""
const esc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
{js_function("failedHtml")}
console.log(JSON.stringify([
  failedHtml({{
    message: "The file could not be read.", problems: ["row 2: debit: not an amount", "row 9: <b>"],
  }}),
  failedHtml({{ message: "Something went wrong.", problems: [] }}),
]));
"""
    with_rows, without = run_node(tmp_path, script)
    assert "The file could not be read." in with_rows
    assert with_rows.count("<li>") == 2
    assert "row 2: debit: not an amount" in with_rows
    assert "&lt;b&gt;" in with_rows  # escaped, never injected
    assert 'id="try-again"' in with_rows
    assert "Try another file" in with_rows
    assert "<li>" not in without
    assert 'id="try-again"' in without


# --- The queue grouped by statement line (increment 6, UI rule 4) ---------------------------


def test_group_rows_pins_first_then_one_group_per_line_in_taxonomy_order(tmp_path: Path) -> None:
    script = f"""
{js_function("groupRows")}
const rows = [
  {{ code: "641", line_id: "pl.admin", line_title: "Admin", line_order: 9, pinned: false }},
  {{ code: "701", line_id: "sofp.cash", line_title: "Cash", line_order: 2, pinned: true }},
  {{ code: "512", line_id: "sofp.cash", line_title: "Cash", line_order: 2, pinned: false }},
  {{ code: "622", line_id: "pl.admin", line_title: "Admin", line_order: 9, pinned: false }},
  {{ code: "531", line_id: null, line_title: null, line_order: null, pinned: true }},
];
const g = groupRows(rows);
console.log(JSON.stringify({{
  pinned: g.pinned.map((r) => r.code),
  groups: g.groups.map((x) => [x.line_id, x.rows.map((r) => r.code)]),
}}));
"""
    assert run_node(tmp_path, script) == {
        "pinned": ["701", "531"],
        "groups": [["sofp.cash", ["512"]], ["pl.admin", ["622", "641"]]],
    }


def test_the_grid_has_an_approve_group_button_per_group_and_a_pinned_section() -> None:
    grouped = js_function("groupedHtml")
    assert "Check these one by one" in grouped
    assert 'data-group="${esc(g.line_id)}"' in grouped
    assert "Approve group (${n})" in grouped
    assert 'S.signed ? "" :' in grouped  # no approve button once signed off


# --- The connection banner (increment 6, UI rule 3) ------------------------------------------


def test_the_connection_banner_stays_and_names_no_command() -> None:
    """A lost connection shows a banner that stays until Retry, not an eight-second toast, and
    a 401 after a restart says to open the review again from the desktop shortcut."""
    js = read("app.js")
    gone = js_function("serverGone")
    assert "showOffline(CONNECTION_LOST, true)" in gone  # with a Retry button
    api = js_function("api")
    assert "response.status === 401" in api
    assert "showOffline(RESTARTED, false)" in api  # no retry: the key has changed
    for name in ("CONNECTION_LOST", "RESTARTED"):
        match = re.search(rf'const {name} = ("[^;]*);', js, re.S)
        assert match is not None, name
        text = match.group(1)
        assert "auditor-ai" not in text
        assert "serve" not in text
        assert "Retry" in text or "desktop shortcut" in text
    assert "decisions not yet signed off are lost" in js  # honest: nothing is saved before sign-off
    html = read("index.html")
    assert 'id="offline"' in html
    assert 'id="offline-retry"' in html
    assert "setTimeout" not in js_function("showOffline")  # it stays


def test_last_periods_amounts_are_printed_beside_this_periods_as_sent(tmp_path: Path) -> None:
    """The comparative column holds the strings the server sent (the stored, signed amounts of
    the last period): the page neither computes nor reformats them, and shows no second
    column when the server sent none."""
    months = re.search(r"\n  const MONTHS = \[[^\]]*\];\n", read("app.js"))
    assert months is not None
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{months.group(0)}
{js_function("longDate")}
{js_function("statementsHtml")}
const rows = [
  {{ title: "Cash", amount: "93000.00", prior: "24000.00", total: false, accounts: [
      {{ code: "512", name: "Bank", amount: "93000.00" }}] }},
  {{ title: "Borrowings", amount: "20000.00", prior: "", total: false, accounts: [] }},
  {{ title: "Inventories", amount: "", prior: "7000.00", total: false, accounts: [] }}];
const figures = [{{ title: "Profit for the period", amount: "48000.00", prior: "30000.00" }}];
const statements = [{{ title: "Statement of financial position", rows, figures }}];
const base = {{ ready: true, signed: false, currency: "USD", blocked_by: [], comparison_note: "",
  period_end: "2025-12-31", statements }};
const alone = JSON.parse(JSON.stringify(base));
alone.prior_period_end = null;
alone.statements[0].rows.forEach((r) => {{ r.prior = null; }});
alone.statements[0].figures.forEach((f) => {{ f.prior = null; }});
const told = Object.assign({{}}, alone, {{ comparison_note: "Not shown beside these <b>." }});
console.log(JSON.stringify({{
  both: statementsHtml(Object.assign({{}}, base, {{ prior_period_end: "2024-12-31" }})),
  alone: statementsHtml(alone),
  told: statementsHtml(told),
  odd: longDate("not a date"),
}}));
"""
    out = run_node(tmp_path, script)
    both, alone = out["both"], out["alone"]
    assert (
        '<span class="a">31 December 2025</span><span class="a p">31 December 2024</span>' in both
    )
    assert '<span class="a">93000.00</span><span class="a p">24000.00</span>' in both
    assert '<span class="a">20000.00</span><span class="a p"></span>' in both  # no line last year
    assert '<span class="a"></span><span class="a p">7000.00</span>' in both  # no line this year
    assert '<span class="a">48000.00</span><span class="a p">30000.00</span>' in both
    assert 'class="fs compared"' in both
    assert 'id="doc-statement-0"' in both  # what the Document Map opens
    assert "31 December 2025" in alone
    assert 'class="a p"' not in alone
    assert "2024" not in alone
    assert 'class="fs"' in alone
    assert '<div class="note warn">Not shown beside these &lt;b>.</div>' in out["told"]
    assert out["odd"] == "not a date"
    for arithmetic in ("parseFloat", "Number(", "toFixed", "Math.", "reduce("):
        assert arithmetic not in js_function("statementsHtml"), arithmetic


def test_the_document_map_lists_the_parts_and_says_what_is_left_before_sign_off(
    tmp_path: Path,
) -> None:
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
const S = {{ signed: false }};
{js_function("documentMapHtml")}
const st = {{ ready: true, statements: [{{ title: "Statement of financial position" }},
  {{ title: "Statement of profit <or> loss" }}] }};
const open = {{ signed: false, gates: [{{ passed: true }}, {{ passed: false }}],
  moves: [{{ acknowledged: false }}, {{ acknowledged: true }}] }};
const clear = {{ signed: true, gates: [{{ passed: true }}], moves: [{{ acknowledged: true }}] }};
console.log(JSON.stringify({{
  open: documentMapHtml(open, st),
  clear: documentMapHtml(clear, st),
  waiting: documentMapHtml(open, {{ ready: false, statements: [] }}),
}}));
"""
    out = run_node(tmp_path, script)
    opened = out["open"]
    assert ">Document Map<" in opened
    assert 'data-doc="doc-checks">To settle before sign-off: 2</button>' in opened
    order = re.findall(
        r'<li><button type="button" data-doc="([^"]+)">([^<]*(?:&lt;[^<]*)?)<', opened
    )
    assert order == [
        ("doc-statement-0", "Statement of financial position"),
        ("doc-statement-1", "Statement of profit &lt;or> loss"),  # a title is data
        ("doc-checks", "Checks before sign-off"),
        ("doc-moves", "Large changes since last year"),
        ("doc-signoff", "Sign-off"),
    ]
    assert '<div class="docmap-status ok">Every check is OK</div>' in out["clear"]
    assert ">Signed results<" in out["clear"]
    assert 'data-doc="doc-statements">Statements<' in out["waiting"]  # no table yet: one entry


def test_the_top_bar_has_the_five_sections_and_each_opens_its_part() -> None:
    html = read("index.html")
    nav = re.search(r'<nav class="nav"[^>]*>(.*?)</nav>', html, re.S)
    assert nav is not None
    labels = re.findall(r'<button[^>]*id="(nav-[a-z]+)"[^>]*>([^<]+)<', nav.group(1))
    assert [(i, label.strip()) for i, label in labels] == [
        ("nav-overview", "Overview"),
        ("nav-queue", "Data"),
        ("nav-issues", "Issues"),
        ("nav-ask", "Queries"),
        ("nav-release", "Financial statements"),
    ]
    js = read("app.js")
    for wired in (
        'if (t.id === "nav-queue") return showQueue();',
        'if (t.id === "nav-issues") return showIssues();',
        'if (t.id === "nav-release") return showRelease();',
        'if (t.id === "nav-ask") return showAsk();',
        'if (t.id === "nav-overview") return showOverview();',
        "if (t.dataset.doc) return openDocument(t.dataset.doc);",
    ):
        assert wired in js, wired  # no button without a job
    issues = js_function("showIssues")
    assert 'openDocument("doc-checks")' in issues
    release = js_function("renderRelease")
    for part in ("doc-statements", "doc-checks", "doc-moves", "doc-signoff"):
        assert f'id="{part}"' in release, part
    assert '$("nav-issues-badge")' in release  # the count is redrawn with every change


def test_an_answer_is_printed_as_sent_and_says_whose_wording_it_is(tmp_path: Path) -> None:
    """The page adds nothing to an answer: the wording, the tables and the steps are the
    server's strings, escaped. Wording that is not the AI's is not presented as a suggestion."""
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{js_function("tableHtml")}
{js_function("answerHtml")}
{js_function("recordHtml")}
const table = {{ title: "This period <and> the last", columns: ["Statement line", "Change"],
  rows: [["Trade & other <b>", "6000.00 (60.00%)"]] }};
const answered = {{ question: "Why did <receivables> increase?", status: "answered",
  text: "Receivables rose by 6000.00.", answered_by: "Financial analysis",
  worded_by: "Worded by the AI on this computer", took: "12 seconds", tables: [table],
  steps: ["Compared this period with the last signed period"], problems: [] }};
const withheld = Object.assign({{}}, answered, {{ status: "withheld", text: "Not shown.",
  worded_by: "Figures only", problems: ["7500.00", "fraud"], steps: [] }});
const record = [{{ at: "2026-11-22T12:00:00+00:00", agent: "financial_analysis",
  tool: "compare_periods", engagement: "client/2025-12-31", input: "{{}}", output: "9 <rows>",
  status: "ok", error: "" }}, {{ at: "t", agent: "coordinator", tool: "ai_request",
  engagement: "client/2025-12-31", input: "request 1", output: "", status: "error",
  error: "timeout" }}];
console.log(JSON.stringify({{
  answered: answerHtml(answered), withheld: answerHtml(withheld),
  closed: recordHtml(null), empty: recordHtml([]), record: recordHtml(record),
}}));
"""
    out = run_node(tmp_path, script)
    answered, withheld = out["answered"], out["withheld"]
    assert "<h3>Why did &lt;receivables> increase?</h3>" in answered
    assert '<p class="ask-text">Receivables rose by 6000.00.</p>' in answered
    assert "A suggestion to check against the figures below. You decide." in answered
    assert "Worded by the AI on this computer · 12 seconds" in answered
    assert "<figcaption>This period &lt;and> the last</figcaption>" in answered
    assert "<td>Trade &amp; other &lt;b></td><td>6000.00 (60.00%)</td>" in answered
    assert "<li>Compared this period with the last signed period</li>" in answered
    assert '<p class="ask-text plain">Not shown.</p>' in withheld
    assert "A suggestion to check" not in withheld
    assert "Left out because the figures do not support it: 7500.00, fraud" in withheld
    assert "ask-steps" not in withheld  # no steps, no empty list
    assert 'id="ask-record-button"' in out["closed"]
    assert "No question has been asked in this review yet." in out["empty"]
    assert "(client/2025-12-31)" in out["record"]
    assert "<td>compare_periods</td><td>{}</td><td>9 &lt;rows></td><td>ok</td>" in out["record"]
    assert "<td>error: timeout</td>" in out["record"]
    for source in (js_function("answerHtml"), js_function("tableHtml")):
        for arithmetic in ("parseFloat", "Number(", "toFixed", "Math.", "reduce("):
            assert arithmetic not in source, arithmetic


def test_the_question_box_asks_once_and_always_lets_go(tmp_path: Path) -> None:
    """While one question is being answered a second is not sent, and a failed request frees
    the box again (the message is shown by the caller)."""
    script = f"""
const S = {{ asking: null, answers: [], record: null }};
const calls = [];
let fail = false;
const api = async (method, path, body) => {{
  calls.push([method, path, body ? body.question : null]);
  if (fail) throw new Error("lost");
  return {{ question: body ? body.question : "" }};
}};
const drawn = [];
const renderAsk = () => drawn.push(S.asking);
const toasts = [];
const toast = (m) => toasts.push(m);
const input = {{ value: "typed" }};
const $ = () => input;
{js_function("askQuestion")}
(async () => {{
  await askQuestion("   ");
  const first = askQuestion("  Why? ");
  await askQuestion("A second one");
  await first;
  S.record = [];
  await askQuestion("With the record open");
  fail = true;
  let lost = "";
  try {{ await askQuestion("This one fails"); }} catch (err) {{ lost = err.message; }}
  console.log(JSON.stringify({{ calls, drawn, toasts, lost, asking: S.asking,
    answers: S.answers.map((a) => a.question), value: input.value }}));
}})();
"""
    out = run_node(tmp_path, script)
    assert out["toasts"] == ["Type a question first."]
    assert out["calls"] == [
        ["POST", "/api/ask", "Why?"],
        ["POST", "/api/ask", "With the record open"],
        ["GET", "/api/ask/record", None],
        ["POST", "/api/ask", "This one fails"],
    ]
    assert out["answers"] == ["With the record open", "Why?"]  # newest first
    assert (out["lost"], out["asking"]) == ("lost", None)
    assert out["drawn"] == ["Why?", None, "With the record open", None, "This one fails", None]
    assert out["value"] == ""


def test_the_question_screen_is_wired_and_says_what_the_ai_cannot_do() -> None:
    html = read("index.html")
    for part in ("ask-view", "ask-form", "ask-input", "ask-button", "ask-starters", "ask-answers"):
        assert f'id="{part}"' in html, part
    assert 'maxlength="500"' in html
    js = read("app.js")
    assert "if (t.dataset.ask) return askQuestion(t.dataset.ask);" in js
    assert 'if (t.id === "ask-record-button") return showRecord();' in js
    assert '$("ask-form").addEventListener("submit"' in js
    guide = js_function("showAsk")
    assert "Every figure shown is looked up" in guide
    assert "it cannot change anything" in guide
    view = js_function("openView")
    for part in ("queue-view", "panel", "release-view", "ask-view", "import-view"):
        assert f'$("{part}")' in view, part


def test_signed_periods_are_listed_and_one_is_drawn_like_the_open_statements(
    tmp_path: Path,
) -> None:
    """The list of the firm's signed periods, the overview of the open engagement and a signed
    period read back: all printed as sent, and the signed period by the same function that
    draws the open statements."""
    months = re.search(r"\n  const MONTHS = \[[^\]]*\];\n", read("app.js"))
    assert months is not None
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{months.group(0)}
{js_function("longDate")}
{js_function("statementsHtml")}
{js_function("periodLineHtml")}
{js_function("historyHtml")}
{js_function("overviewHtml")}
{js_function("archiveHtml")}
const clients = [{{ client_id: "cedar", entity: "Cedar <Trading> SAL", periods: [
  {{ period_end: "2025-12-31", period_start: "2025-01-01", signed_by: "Zeina",
     signed_on: "2026-03-15", readable: true }},
  {{ period_end: "2024-12-31", period_start: "", signed_by: "", signed_on: "",
     readable: false }}] }},
  {{ client_id: "no-name", entity: "", periods: [] }}];
const engagement = {{ entity: "Cedar SAL", client_id: "cedar", period_start: "2026-01-01",
  period_end: "2026-12-31", file_name: "tb.csv", reviewer: "Zeina", signed: false,
  counts: {{ needs_review: 3, proposed: 1, approved: 7 }} }};
const signed = {{ entity: "Cedar SAL", period_end: "2025-12-31", signed_by: "Zeina",
  signed_on: "2026-03-15", note: "", ready: true, signed: true, currency: "USD", blocked_by: [],
  prior_period_end: null, comparison_note: "",
  statements: [{{ title: "Statement of financial position",
    rows: [{{ title: "Cash", amount: "93000.00", prior: null, total: false,
      accounts: [{{ code: "512", name: "", amount: "" }}] }}], figures: [] }}] }};
console.log(JSON.stringify({{
  list: historyHtml(clients), none: historyHtml([]),
  overview: overviewHtml(engagement, clients),
  done: overviewHtml(Object.assign({{}}, engagement, {{ signed: true }}), []),
  signed: archiveHtml(signed),
  other: archiveHtml(Object.assign({{}}, signed, {{ note: "Another <layout>.", statements: [] }})),
}}));
"""
    out = run_node(tmp_path, script)
    listed = out["list"]
    assert "<h3>Cedar &lt;Trading> SAL " in listed
    assert "Period ending 31 December 2025" in listed
    assert "Signed by Zeina on 15 March 2026" in listed
    assert 'data-client="cedar" data-period="2025-12-31">Open</button>' in listed
    assert listed.count(">Open</button>") == 1  # a period that cannot be read has no button
    assert "Its saved files cannot be read. They were not changed." in listed
    assert "<h3>no-name " in listed  # a client with no readable name is listed by its code
    assert "No period has been signed off on this computer yet." in out["none"]
    overview = out["overview"]
    assert "<th>Client</th><td>Cedar SAL (cedar)</td>" in overview
    assert "<th>Period</th><td>1 January 2026 to 31 December 2026</td>" in overview
    assert "<th>Accounts to check</th><td>4</td>" in overview
    assert "<th>Accounts with no suggestion yet</th><td>0</td>" in overview
    assert "<th>State</th><td>Not signed yet</td>" in overview
    assert "<th>State</th><td>Signed off</td>" in out["done"]
    signed = out["signed"]
    assert "Cedar SAL · period ending 31 December 2025" in signed
    assert "Read-only: a signed period is never changed." in signed
    assert 'id="archive-close"' in signed
    assert '<span class="chip st-approved">Signed</span>' in signed
    assert '<span class="a">93000.00</span>' in signed
    assert '<span class="code">512</span>' in signed
    assert signed.count("<button") == 1  # Close, and nothing that changes anything
    assert '<div class="note warn">Another &lt;layout>.</div>' in out["other"]
    assert "fs-row" not in out["other"]
    assert js_function("archiveHtml").count("statementsHtml(") == 1  # one renderer for both


def test_the_overview_and_the_signed_periods_are_wired() -> None:
    html = read("index.html")
    for part in ("overview-view", "overview-body", "archive", "archive-card", "home-clients"):
        assert f'id="{part}"' in html, part
    js = read("app.js")
    for wired in (
        'if (t.id === "archive-close") return $("archive").classList.add("hidden");',
        "if (t.dataset.client && t.dataset.period) return openArchive(",
        'api("GET", "/api/history")',
    ):
        assert wired in js, wired
    assert "encodeURIComponent(client)" in js_function("openArchive")
    assert 'api("GET", "/api/home")' in js_function("refreshStatus")  # listed on Home too
    css = read("app.css")
    layers = {
        name: int(re.search(rf"^\.{name}\{{[^}}]*z-index:(\d+)", css, re.M).group(1))  # type: ignore[union-attr]
        for name in ("start", "archive", "toast", "offline")
    }
    assert layers["start"] <= layers["archive"] < layers["toast"] <= layers["offline"]


# --- The import screen: worksheet, column titles and columns, confirmed before importing ------

IMPORT_FUNCTIONS = (
    "columnLetter",
    "sheetChoice",
    "amountFields",
    "importProblem",
    "importFields",
    "sheetsHtml",
    "columnsHtml",
    "notesHtml",
    "previewHtml",
    "longDate",
    "isoDate",
    "typedDate",
    "shortDate",
    "defaultStart",
    "sheetPeriod",
    "badDate",
    "periodCheck",
    "periodHtml",
    "lineHtml",
    "currencyCheck",
    "currencyHtml",
    "columnsWords",
    "grouped",
    "readAs",
    "totalsHtml",
    "proofHtml",
    "summaryHtml",
    "questionsHtml",
    "sheetPart",
    "periodPart",
    "currencyPart",
    "columnsPart",
    "readingOf",
    "importBlocked",
    "confirmHtml",
)
NO_PERIOD = {"start": None, "end": None, "note": "Not found in the file. Type the year."}
ESC = """
const esc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
"""
PREVIEW = {
    "workbook": True,
    "suggested": "TB 2025",
    "periods": [
        {**NO_PERIOD, "choices": []},
        {
            "start": "2025-01-01",
            "end": "2025-12-31",
            "note": "Taken from the worksheet name",
            "choices": [],
        },
        {**NO_PERIOD, "choices": []},
        {**NO_PERIOD, "choices": []},
    ],
    "period_rules": {"signed_ends": ["2024-12-31"], "first_year": 1990, "last_year": 2027},
    "known_currencies": ["EUR", "LBP", "USD"],
    "sheets": [
        {
            "name": "Cover",
            "label": "Cover",
            "hidden": False,
            "kind": "other",
            "header_row": None,
            "columns": {},
            "width": 1,
            "rows": [{"number": 1, "cells": ["<b>Prepared by</b>"]}],
        },
        {
            "name": "TB 2025",
            "label": "TB 2025",
            "hidden": False,
            "kind": "table",
            "header_row": 2,
            "columns": {"code": 0, "name": 1, "debit": 2, "credit": 3},
            "width": 4,
            "rows": [
                {"number": 1, "cells": ["Sample SAL", "", "", ""]},
                {"number": 2, "cells": ["Code", "Name", "Debit", "Credit"]},
                {"number": 3, "cells": ["512", "Bank <script>", "100", ""]},
            ],
        },
        {
            "name": "Empty",
            "label": "Empty",
            "hidden": False,
            "kind": "empty",
            "header_row": None,
            "columns": {},
            "width": 0,
            "rows": [],
        },
        {
            "name": "Old",
            "label": "Old",
            "hidden": True,
            "kind": "table",
            "header_row": 1,
            "columns": {"code": 0, "name": 1, "balance": 2},
            "width": 3,
            "rows": [{"number": 1, "cells": ["Code", "Name", "Balance"]}],
        },
    ],
}


def import_script(body: str) -> str:
    js = read("app.js")
    words = re.findall(r"\n  const (?:FIELD_WORDS|KIND_WORDS) = \{[^\n]*\};", js)
    assert len(words) == 2
    words += re.findall(r"\n  const MONTHS = \[[^\]]*\];", js)
    words += re.findall(r"\n  const (?:ALL_OPEN|BAD_CURRENCY) = [^\n]*;", js)
    assert len(words) == 5
    functions = "".join(js_function(name) for name in IMPORT_FUNCTIONS)
    return f"{ESC}{''.join(words)}{functions}\nconst P = {json.dumps(PREVIEW)};\n{body}"


def test_columns_are_named_by_the_letters_excel_shows(tmp_path: Path) -> None:
    script = import_script(
        "console.log(JSON.stringify([0, 1, 25, 26, 27, 51, 52, 701, 702].map(columnLetter)));"
    )
    assert run_node(tmp_path, script) == ["A", "B", "Z", "AA", "AB", "AZ", "BA", "ZZ", "AAA"]


def test_the_import_screen_starts_from_what_was_recognised_and_decides_nothing_more(
    tmp_path: Path,
) -> None:
    script = import_script(
        """
const none = sheetChoice(null);
const tb = sheetChoice(P.sheets[1]);
const old = sheetChoice(P.sheets[3]);
const cover = sheetChoice(P.sheets[0]);
tb.cols.code = 9;  // changing the choice must not change what the server sent
console.log(JSON.stringify({
  none, old, cover, kept: P.sheets[1].columns.code,
  problems: [none, sheetChoice(P.sheets[1]), old, cover].map(importProblem),
}));
"""
    )
    result = run_node(tmp_path, script)
    assert result["none"] == {
        "sheet": None,
        "headerRow": None,
        "amounts": "dc",
        "cols": {},
        "sign": None,
        "remembered": False,
        "edited": False,
    }
    assert result["old"]["amounts"] == "balance"
    assert result["old"]["sign"] is None  # which side is positive is never chosen for them
    assert result["kept"] == 0
    assert result["problems"] == [
        "Choose the worksheet that holds the trial balance.",
        "",
        "Choose whether a positive amount is a debit or a credit.",
        "Choose the row that holds the column titles.",
    ]


def test_the_import_cannot_start_while_something_is_still_to_choose(tmp_path: Path) -> None:
    script = import_script(
        """
const make = (change) => {
  const c = sheetChoice(P.sheets[1]); change(c); return importProblem(c);
};
console.log(JSON.stringify([
  make((c) => { delete c.cols.debit; delete c.cols.code; }),
  make((c) => { c.cols.credit = 2; }),
  make((c) => { c.cols.currency = 1; }),
  make((c) => { c.amounts = "balance"; }),
  make((c) => { c.amounts = "balance"; c.cols.balance = 2; }),
  make((c) => { c.amounts = "balance"; c.cols.balance = 2; c.sign = "credit_positive"; }),
  make((c) => { c.headerRow = null; }),
]));
"""
    )
    assert run_node(tmp_path, script) == [
        "Choose the column for: Account code, Debit.",
        "The same column is chosen twice. Each column can be used once.",
        "The same column is chosen twice. Each column can be used once.",
        "Choose the column for: Balance.",
        "Choose whether a positive amount is a debit or a credit.",
        "",  # debit and credit stay chosen in memory but are not sent: see the next test
        "Choose the row that holds the column titles.",
    ]


def test_the_import_is_told_only_what_was_confirmed(tmp_path: Path) -> None:
    script = import_script(
        """
const dc = sheetChoice(P.sheets[1]);
const signed = sheetChoice(P.sheets[1]);
signed.amounts = "balance"; signed.cols.balance = 2; signed.cols.currency = 3;
signed.sign = "debit_positive";
const csv = { workbook: false, sheets: [Object.assign({}, P.sheets[1], { name: "" })] };
console.log(JSON.stringify([
  importFields(P, dc), importFields(P, signed), importFields(csv, sheetChoice(csv.sheets[0])),
]));
"""
    )
    dc, signed, csv = run_node(tmp_path, script)
    assert dc == {
        "header_row": "2",
        "sheet": "TB 2025",
        "col_code": "0",
        "col_name": "1",
        "col_debit": "2",
        "col_credit": "3",
    }
    assert signed == {
        "header_row": "2",
        "sheet": "TB 2025",
        "col_code": "0",
        "col_name": "1",
        "col_currency": "3",
        "col_balance": "2",
        "balance_sign": "debit_positive",
    }
    assert "sheet" not in csv  # a CSV has no worksheet to name
    assert csv["col_credit"] == "3"


def test_the_import_screen_lists_the_worksheets_the_columns_and_the_first_rows(
    tmp_path: Path,
) -> None:
    script = import_script(
        """
console.log(JSON.stringify([
  confirmHtml(P, sheetChoice(P.sheets[1]), "client <1>.xlsx", "USD", sheetPeriod(P, P.sheets[1])),
  confirmHtml(P, sheetChoice(null), "client.xlsx", "USD", sheetPeriod(P, null)),
  confirmHtml(P, sheetChoice(P.sheets[3]), "client.xlsx", "LBP", sheetPeriod(P, P.sheets[3])),
]));
"""
    )
    chosen, nothing, signed = run_node(tmp_path, script)
    # One line per worksheet, with what it holds; the empty one cannot be chosen.
    assert chosen.count('name="cf-sheet"') == 4
    assert re.search(r'value="1" checked>', chosen)
    assert re.search(r'name="cf-sheet" value="2" disabled>', chosen)
    for words in (
        "Looks like a trial balance",
        "No trial balance table found",
        "Empty",
        "Looks like a trial balance · Hidden in the workbook",
    ):
        assert f">{words}</span>" in chosen, words
    # What this screen is for, and that the statement lines come next.
    assert "This only says where the figures are in your file." in chosen
    assert "Which statement line each account goes to is checked on the next screen." in chosen
    # The columns, each offered by letter and title, with what was recognised selected.
    for field in ("code", "name", "debit", "credit", "currency"):
        assert f'data-col="{field}"' in chosen, field
    assert 'data-col="balance"' not in chosen
    assert '<option value="2" selected>C · Debit</option>' in chosen
    assert "Not in the file (USD is used)" in chosen
    assert '<option value="2" selected>Row 2</option>' in chosen
    # The first rows as they are: the title row marked, the row above greyed, text escaped.
    assert '<tr class="hd"><th>2</th>' in chosen
    assert '<tr class="sk"><th>1</th>' in chosen
    assert "Bank &lt;script&gt;" in chosen
    assert "<script>" not in chosen
    assert "client &lt;1&gt;.xlsx" in chosen
    assert "<th>A<span>Account code</span></th>" in chosen
    assert "Rows above the column titles are not read." in chosen
    # One primary button, usable only when nothing is left to choose.
    for html in (chosen, nothing, signed):
        assert html.count("btn-accent") == 1
        assert 'id="cf-back"' in html
    assert 'id="cf-import" type="button">Import trial balance' in chosen
    assert 'id="cf-import" type="button" disabled>' in nothing
    assert "Choose the worksheet that holds the trial balance." in nothing
    assert "cf-preview" not in nothing  # no worksheet chosen: no columns, no rows
    assert " checked>" not in nothing  # and nothing chosen for the accountant
    # One balance column: the sign is asked and neither answer is preselected.
    assert 'data-col="balance"' in signed
    assert 'data-col="debit"' not in signed
    assert signed.count('name="cf-sign"') == 2
    assert not re.search(r'name="cf-sign" value="\w+" checked', signed)
    assert 'id="cf-import" type="button" disabled>' in signed
    assert "Not in the file (LBP is used)" in signed


def test_the_file_is_looked_at_before_it_is_imported(tmp_path: Path) -> None:
    script = f"""
const token = "tok";
{js_function("uploadRequest")}
{js_function("previewRequest")}
const file = {{ name: "tb.xlsx" }};
const r = previewRequest(file, {{ encoding: "utf-8", number_format: "1 234,50" }});
console.log(JSON.stringify({{ url: r.url, body: r.init.body === file, method: r.init.method }}));
"""
    result = run_node(tmp_path, script)
    assert result == {
        "url": "/api/upload/preview?file_name=tb.xlsx&encoding=utf-8&number_format=1%20234%2C50",
        "body": True,
        "method": "POST",
    }
    start = js_function("startUpload")
    assert "previewRequest(file, fields)" in start  # the More options go with the look
    assert "uploadRequest(" not in start  # Start only looks; Import imports
    assert "uploadRequest(" in js_function("importNow")
    assert 'id="confirm"' in read("index.html")
    assert '"confirm"' in js_function("showScreen")


# --- The firm's home (the Caseware flow, step 1) ----------------------------------------------


def test_home_is_the_first_screen_with_one_primary_button_and_no_upload_form() -> None:
    html = read("index.html")
    home = html[html.index('id="home"') : html.index('id="start"')]
    assert "<h1>Home</h1>" in home
    assert home.count("btn-accent") == 1  # one primary button on the screen
    assert re.search(r'btn-accent" id="new-engagement"[^>]*>New engagement<', home)
    # The trial balance is not chosen on Home; the one file input is for an engagement file.
    assert "f-file" not in home
    assert re.findall(r'<input[^>]*id="([^"]+)"', home) == ["open-file-input"]
    assert "<form" not in home
    for part in ("start-notice", "home-open", "home-clients"):
        assert f'id="{part}"' in home, part
    status = js_function("refreshStatus")
    assert "showHome();" in status  # with no engagement open, Home is what is shown
    # The upload form is no longer a screen of its own: it opens over Home, from the button.
    assert 'class="start dialog hidden" id="start"' in html
    js = read("app.js")
    assert 'if (t.id === "new-engagement") return openDialog(null);' in js
    assert 'if (t.id === "start-cancel") return showHome();' in js
    assert '["home", "start", "unfinished"].includes(which)' in js_function("showScreen")
    css = read("app.css")
    layer = re.search(r"^\.home\{[^}]*z-index:(\d+)", css, re.M)
    start = re.search(r"^\.start\{[^}]*z-index:(\d+)", css, re.M)
    assert layer is not None
    assert start is not None
    assert int(layer.group(1)) < int(start.group(1))  # a dialog opens over Home


def test_home_lists_the_clients_as_sent_and_a_firm_with_nothing_signed_sees_one_sentence(
    tmp_path: Path,
) -> None:
    months = re.search(r"\n  const MONTHS = \[[^\]]*\];\n", read("app.js"))
    assert months is not None
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{months.group(0)}
{js_function("longDate")}
{js_function("periodLineHtml")}
{js_function("homeClientsHtml")}
const periods = [
  {{ period_end: "2025-12-31", period_start: "2025-01-01", signed_by: "Zeina",
     signed_on: "2026-03-15", readable: true }},
  {{ period_end: "2024-12-31", period_start: "2024-01-01", signed_by: "Rami",
     signed_on: "2025-03-15", readable: true }}];
const clients = [
  {{ client_id: "zebra", entity: "Zebra <Trading> SAL", latest_period_end: "2025-12-31",
     signed_by: "Zeina", periods }},
  {{ client_id: "alpha", entity: "", latest_period_end: "2023-12-31", signed_by: "",
     periods: [{{ period_end: "2023-12-31", period_start: "", signed_by: "", signed_on: "",
                 readable: false }}] }}];
console.log(JSON.stringify({{
  none: homeClientsHtml([], null, true),
  closed: homeClientsHtml(clients, null, false),
  opened: homeClientsHtml(clients, "zebra", true),
}}));
"""
    out = run_node(tmp_path, script)
    none = out["none"]
    assert "No period has been signed off on this computer yet." in none
    assert "New engagement" in none
    assert "<table" not in none  # one sentence, not an empty table
    closed = out["closed"]
    heads = re.findall(r"<th>([^<]*)</th>", closed)
    assert heads == ["Client", "Client code", "Latest signed period", "Signed by", ""]
    assert closed.index("Zebra &lt;Trading> SAL") < closed.index(">alpha<")  # the order sent
    assert '<td class="code">zebra</td><td>31 December 2025</td><td>Zeina</td>' in closed
    assert "Its saved files cannot be read" in closed  # a latest period that cannot be read
    assert closed.count('data-home-client="') == 2
    assert closed.count(">Open</button>") == 2  # one per client, and no period is listed yet
    assert "home-periods" not in closed
    opened = out["opened"]
    assert opened.count('class="home-periods"') == 1
    assert opened.index("Period ending 31 December 2025") < opened.index(
        "Period ending 31 December 2024"
    )
    assert 'data-client="zebra" data-period="2025-12-31">Open</button>' in opened
    assert 'data-client="zebra" data-period="2024-12-31">Open</button>' in opened
    assert 'data-home-client="zebra" aria-expanded="true">Close</button>' in opened
    # "Start next period" is offered per client, and not while an engagement is open.
    assert "Start next period" not in closed
    assert opened.count(">Start next period</button>") == 2
    assert 'data-next-client="zebra">Start next period</button>' in opened


def test_home_keeps_one_primary_button_while_an_engagement_is_open() -> None:
    """Continue is then the primary button; New engagement is switched off and says why."""
    render = js_function("renderHome")
    assert '$("new-engagement").disabled = waiting;' in render
    assert '$("new-engagement").classList.toggle("btn-accent", !waiting);' in render
    assert '$("new-engagement-note").classList.toggle("hidden", !waiting);' in render
    html = read("index.html")
    assert "Continue or discard the open engagement first." in html
    assert "if (S.saved) return showHome();" in js_function("openDialog")


# --- An engagement is created once, then opened (the Caseware flow, step 2) ---------------------


def test_the_dialog_opens_with_the_clients_details_for_start_next_period(tmp_path: Path) -> None:
    """A client signed off before: its name, its code and its currency, and one sentence
    naming the period the server worked out, with its year end filled in. A new engagement:
    nothing but the remembered name, and the year end to type (ADR 0018, decision 5)."""
    js = read("app.js")
    lead = re.search(r"\n  const DIALOG_LEAD = [^\n]*;", js)
    months = re.search(r"\n  const MONTHS = \[[^\]]*\];", js)
    assert lead is not None
    assert months is not None
    script = f"""
{months.group(0)}{lead.group(0)}
{js_function("longDate")}
{js_function("shortDate")}
{js_function("dialogValues")}
const client = {{ client_id: "cedar", entity: "Cedar SAL", currency: "LBP",
  latest_period_end: "2025-12-31", next_period_start: "2026-01-01",
  next_period_end: "2026-12-31" }};
console.log(JSON.stringify({{
  fresh: dialogValues(null, "Zeina"), next: dialogValues(client, "Zeina"),
}}));
"""
    out = run_node(tmp_path, script)
    assert out["fresh"] == {
        "known": "",
        "entity": "",
        "code": "",
        "yearEnd": "",
        "preparedBy": "Zeina",
        "lead": "Enter the client and its year end once. The currency is read from the trial "
        "balance when you import it.",
    }
    assert out["next"] == {
        "known": "cedar",
        "entity": "Cedar SAL",
        "code": "cedar",
        "yearEnd": "31/12/2026",
        "preparedBy": "Zeina",
        "lead": "The next period for this client: 1 January 2026 to 31 December 2026.",
    }
    assert "new Date" not in js_function("dialogValues")  # the dates are the server's, as sent
    sending = js_function("createEngagement")
    # "Start next period" with the year end left as filled in: the server works the period out.
    assert "const next = Boolean(known) && known === S.nextFor && typed === S.nextEnd;" in sending
    assert "if (!next) body.period_end = end;" in sending  # otherwise the year end, as read
    assert "period_start" not in sending  # the start is the server's (ADR 0018, decision 5)
    assert "if (t.dataset.nextClient) return openDialog(t.dataset.nextClient);" in js
    opening = js_function("openDialog")
    assert "lockCode(Boolean(v.known));" in opening
    assert '$("f-reviewer").value = v.preparedBy;' in opening
    # The code of a client signed off before cannot be edited, in the dialog or from the list.
    assert '$("f-client").readOnly = known;' in js_function("lockCode")
    assert "lockCode(Boolean(chosen && chosen.value));" in js
    assert "The code of a client signed off before cannot be changed." in read("index.html")
    # Choosing a client fills its name, never a currency: the currency is read from the file.
    assert "currency" not in js_function("knownOptionsHtml")


def test_the_engagement_is_created_on_the_server_and_a_refusal_stays_in_the_dialog() -> None:
    create = js_function("createEngagement")
    assert 'await api("POST", "/api/engagement/open", body);' in create
    assert "known_client: known || null," in create
    assert 'client_code: known ? "" : $("f-client").value.trim(),' in create
    assert '$("eng-problem").textContent = err.message' in create
    assert '$("eng-problem").classList.remove("hidden");' in create
    assert "await refreshStatus();" in create  # the server says what is open next
    assert "f-file" not in create  # no file travels with the engagement
    js = read("app.js")
    assert '$("engagement-form").addEventListener("submit", guarded(createEngagement));' in js


def test_an_engagement_with_no_trial_balance_opens_on_data_with_the_import_panel() -> None:
    status = js_function("refreshStatus")
    assert "} else if (S.open) {\n      showEngagement();" in status
    assert status.index("showEngagement();") < status.index("showHome();")
    shown = js_function("showEngagement")
    assert 'openView("import");' in shown
    assert 'markNav("nav-queue");' in shown  # the Data section
    for part in ('$("eng-entity").textContent = e.entity;', "periodWords(e)", "e.currency"):
        assert part in shown, part  # the client and the period in the top bar
    assert "e.period_start" in js_function("periodWords")
    assert "IMPORT_GUIDE" in shown
    js = read("app.js")
    assert 'if (!S.ready && t.id === "nav-queue") return showEngagement();' in js
    # Home, from an open engagement; hidden when the file came with the command.
    html = read("index.html")
    assert '<button class="home-link hidden" id="go-home" type="button">Home</button>' in html
    assert '$("go-home").classList.toggle("hidden", !status.has_home);' in status
    assert (
        'if (t.id === "go-home") { await api("POST", "/api/engagement/close"); '
        "return location.reload(); }"
    ) in js
    assert "if (S.open) return showEngagement();" in js_function("showFileBox")
    assert 'if (t.id === "try-again") return showFileBox();' in js
    assert 'if (t.id === "cf-back") return showFileBox();' in js


def test_an_engagement_left_before_any_import_says_so_on_home(tmp_path: Path) -> None:
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{js_function("periodWords")}
{js_function("unfinishedHtml")}
const saved = {{ entity: "Cedar SAL", period_start: "2026-01-01", period_end: "2026-12-31",
  has_trial_balance: false }};
console.log(JSON.stringify({{
  offer: unfinishedHtml(saved, "", false), asking: unfinishedHtml(saved, "", true),
}}));
"""
    out = run_node(tmp_path, script)
    assert "No trial balance has been imported in it yet." in out["offer"]
    assert "Every decision made so far is saved." not in out["offer"]
    assert out["offer"].count("btn-accent") == 1
    assert "No trial balance was imported in it, so no decision is lost." in out["asking"]
    assert "will be lost" not in out["asking"]


# --- The trial balance is imported inside the engagement (the Caseware flow, step 3) -----------


def test_the_file_travels_with_how_to_read_it_and_never_with_the_engagements_details() -> None:
    fields = js_function("formFields")
    for option in ("number_format", "encoding", "detect_parent_accounts"):
        assert option in fields, option
    for detail in ("entity", "client_id", "period_start", "period_end", "currency", "reviewer"):
        assert f"{detail}:" not in fields, detail  # the server takes them from the engagement
    assert "S.open" not in fields
    sent = js_function("importFields")
    for detail in ("entity", "client_id", "period_", "reviewer"):
        assert detail not in sent, detail


def test_each_section_of_an_engagement_with_no_trial_balance_says_to_import_it_first(
    tmp_path: Path,
) -> None:
    js = read("app.js")
    table = re.search(r"\n  const NEEDS_IMPORT = \{\n(?:.*\n)*?  \};\n", js)
    assert table is not None
    script = f"""
{table.group(0)}
console.log(JSON.stringify(NEEDS_IMPORT));
"""
    said = run_node(tmp_path, script)
    assert sorted(said) == ["nav-ask", "nav-issues", "nav-overview", "nav-release"]
    assert [said[nav][0] for nav in ("nav-overview", "nav-issues", "nav-ask", "nav-release")] == [
        "Overview",
        "Issues",
        "Queries",
        "Financial statements",
    ]
    for _, sentence in said.values():
        assert sentence.startswith("Import the trial balance first. ")
        assert sentence.count(".") == 2  # that, and why: one short line
    assert "if (!S.ready && NEEDS_IMPORT[t.id]) return showNeedsImport(t.id);" in js
    assert js.index("return showNeedsImport(t.id);") < js.index(
        'if (t.id === "nav-release") return showRelease();'
    )  # asked before any section would fetch a review that does not exist
    shown = js_function("showNeedsImport")
    assert 'openView("empty");' in shown
    assert "api(" not in shown  # no request, so no error and no empty table
    html = read("index.html")
    part = html[html.index('id="empty-view"') : html.index('id="ask-view"')]
    assert part.count("<button") == 1
    assert re.search(r'btn-accent" id="empty-go" type="button">Go to Data<', part)
    assert "<table" not in part
    assert 'if (t.id === "empty-go") return showEngagement();' in js
    assert "no-tb" not in read("app.css")  # no section is hidden: each one says what to do


def test_replace_the_trial_balance_is_in_data_and_asks_once_saying_what_is_lost() -> None:
    html = read("index.html")
    toolbar = html[html.index('<div class="toolbar">') : html.index('<main class="main"')]
    assert re.search(
        r'<button class="btn hidden" id="tb-replace" type="button">Replace the trial balance<',
        toolbar,
    )
    header = js_function("renderHeader")  # only before the sign-off, only with a Home
    assert '$("tb-replace").classList.toggle("hidden", e.signed || !e.saved_as_you_go);' in header
    asked = html[html.index('id="replace"') : html.index('id="setup"')]
    assert "<h1>Replace the trial balance?</h1>" in asked
    assert "Every decision made on the current file is lost" in asked
    assert "The engagement keeps its client and its period" in asked
    assert "btn-accent" not in asked  # no primary button on a destructive question
    assert re.search(r'id="replace-keep" type="button">No, keep this file<', asked)
    assert re.search(r'btn-danger-outline" id="replace-yes" type="button">Yes, replace it<', asked)
    js = read("app.js")
    assert 'if (t.id === "tb-replace") return showScreen("replace");' in js
    assert 'if (t.id === "replace-keep") return showScreen(null);' in js
    assert 'api("POST", "/api/trial-balance/replace", { confirm: true })' in js
    assert '"replace"]) $(id).classList.toggle("hidden", id !== which);' in js_function(
        "showScreen"
    )


# --- The engagement file the firm owns (the Caseware flow, step 4) -----------------------------


def test_every_readable_signed_period_offers_save_a_copy(tmp_path: Path) -> None:
    months = re.search(r"\n  const MONTHS = \[[^\]]*\];\n", read("app.js"))
    assert months is not None
    script = f"""
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
{months.group(0)}
{js_function("longDate")}
{js_function("periodLineHtml")}
console.log(JSON.stringify({{
  signed: periodLineHtml("cedar", {{ period_end: "2025-12-31", period_start: "2025-01-01",
    signed_by: "Zeina", signed_on: "2026-03-15", readable: true }}),
  damaged: periodLineHtml("cedar", {{ period_end: "2024-12-31", period_start: "",
    signed_by: "", signed_on: "", readable: false }}),
}}));
"""
    out = run_node(tmp_path, script)
    signed = out["signed"]
    assert 'data-save-client="cedar" data-save-period="2025-12-31">Save a copy</button>' in signed
    assert signed.count("<button") == 2  # Open, and Save a copy
    assert "<button" not in out["damaged"]  # a period that cannot be read is not handed out
    js = read("app.js")
    assert (
        "if (t.dataset.saveClient && t.dataset.savePeriod) "
        "return saveCopy(t.dataset.saveClient, t.dataset.savePeriod);"
    ) in js
    save = js_function("saveCopy")
    assert "encodeURIComponent(client)" in save
    assert "encodeURIComponent(period)" in save
    assert "/file`" in save
    assert "await download(path, " in save  # sent with the key, saved under the server's name


def test_home_shows_where_the_firms_files_are_kept_with_a_copy_button() -> None:
    html = read("index.html")
    files = html[html.index('id="home-files"') : html.index('id="start"')]
    assert "Your firm's files" in files
    assert "Back up that folder." in files
    assert 'id="home-folder"' in files
    assert re.search(r'<button class="btn" id="copy-folder" type="button">Copy<', files)
    assert "btn-accent" not in files  # New engagement stays the one primary button
    render = js_function("renderHome")
    assert '$("home-folder").textContent = S.home.folder || "";' in render  # text, never markup
    assert '$("home-files").classList.toggle("hidden", !S.home.folder);' in render
    copy = js_function("copyFolder")
    assert 'navigator.clipboard.writeText($("home-folder").textContent)' in copy
    assert "Select the folder path and press Ctrl+C." in copy  # when the browser refuses
    assert 'if (t.id === "copy-folder") return copyFolder();' in read("app.js")


def test_open_an_engagement_file_is_on_home_and_sends_the_file_as_it_is() -> None:
    html = read("index.html")
    files = html[html.index('id="home-files"') : html.index('id="start"')]
    assert re.search(
        r'<button class="btn" id="open-file" type="button">Open an engagement file<', files
    )
    assert re.search(
        r'<input[^>]*id="open-file-input"[^>]*type="file"[^>]*accept="\.auditorai"', files
    )
    assert "btn-accent" not in files  # New engagement stays the one primary button
    js = read("app.js")
    assert 'if (t.id === "open-file") return $("open-file-input").click();' in js
    opening = js_function("openEngagementFile")
    assert 'fetch("/api/engagement-file", {' in opening
    assert '"Content-Type": "application/octet-stream"' in opening
    assert "body: file," in opening
    assert "?" not in opening.split("fetch(")[1].split(",")[0]  # nothing travels in the address
    assert "file.name" not in opening  # the client and the period come from the file's content
    assert 'S.home = await api("GET", "/api/home");' in opening  # then listed like any period
    assert "toast(data.message, true);" in opening
    assert "throw new Error((data && data.message)" in opening  # a refusal is said in words


TWO_ROWS_SHEET = {
    "name": "",
    "label": "",
    "hidden": False,
    "kind": "partial",
    "header_row": 3,
    "columns": {"code": 0, "name": 0},
    "width": 3,
    "rows": [
        {"number": 1, "cells": ["Account", "End Balance", ""]},
        {"number": 3, "cells": ["", "Debit", "Credit"]},
        {"number": 4, "cells": ["101 Capital", "", "5"]},
    ],
    "titles": ["Account", "End Balance · Debit", "End Balance · Credit"],
    "messages": ["Opening balance plus the movement does not equal <b>row 6</b>."],
    "remembered": None,
}


def test_the_screen_shows_why_and_offers_the_combined_titles(tmp_path: Path) -> None:
    script = import_script(
        f"""
const S2 = {json.dumps(TWO_ROWS_SHEET)};
const csv = {{ workbook: false, sheets: [S2], period_rules: P.period_rules }};
const choice = sheetChoice(S2);
const split = Object.assign(sheetChoice(S2), {{}});
split.cols.debit = 1; split.cols.credit = 2;
console.log(JSON.stringify([confirmHtml(csv, choice, "tb.csv", "USD", sheetPeriod(csv, null)),
  importProblem(split), importFields(csv, split)]));
"""
    )
    html, problem, fields = run_node(tmp_path, script)
    assert "row 6" in html
    assert "<b>row 6</b>" not in html  # the message is text, never markup
    assert "B · End Balance · Debit" in html
    assert "Account code and name" in html
    assert problem == ""  # the code and the name may share a column
    assert (fields["col_code"], fields["col_name"]) == ("0", "0")


def test_a_remembered_layout_is_where_the_screen_starts_and_says_so(tmp_path: Path) -> None:
    kept = {"header_row": 3, "columns": {"code": 0, "name": 0, "debit": 1, "credit": 2}}
    sheet = {**TWO_ROWS_SHEET, "remembered": {**kept, "balance_sign": None}}
    script = import_script(
        f"""
const S2 = {json.dumps(sheet)};
const choice = sheetChoice(S2);
const csv = {{ workbook: false, sheets: [S2], period_rules: P.period_rules }};
console.log(JSON.stringify([choice, confirmHtml(csv, choice, "tb.csv", "USD",
  sheetPeriod(csv, null))]));
"""
    )
    choice, html = run_node(tmp_path, script)
    assert choice["cols"] == kept["columns"]
    assert choice["remembered"] is True
    assert "Read the same way as this client's last import." in html
    assert "does not equal" not in html  # the remembered layout replaces the guess's notes
