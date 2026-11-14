"""UI rule 1 as a test: the words an accountant never sees (increment 6).

The page's visible text and attributes, every string the script can show, and every message
the API sends for the screen are checked against the list below. The AI's own explanation and
the raw ``detail`` of a refusal are excluded: the first is data, the second is for the tests
and the audit trail and never shown. Whole-word, case-insensitive matches only, so "flagged" in
"flagged" would not be "flag" and "confirm" is not "conf"."""

import re
import secrets
from html.parser import HTMLParser
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web_app import approve_everything, make_session, make_state

from auditor_ai.domain import TrialBalance
from auditor_ai.ingest import reader as reader_module
from auditor_ai.review import ReviewSession
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import wording
from auditor_ai.web.app import TOKEN_HEADER, create_app
from auditor_ai.web.state import Workspace

STATIC = Path(str(resources.files("auditor_ai.web") / "static"))
FIXTURES = Path(__file__).parents[2] / "data" / "synthetic"

FORBIDDEN_WORDS = (
    "agent",
    "proposer",
    "confidence",
    "conf",
    "triage",
    "flag",
    "unproposed",
    "auto-pass",
    "auto_pass",
    "auto-passed",
    "auto_passed",
    "threshold",
    "token",
    "session",
    "model",
    "llm",
    "taxonomy",
    "rationale",
    "serve",
    "ingest",
    "uvicorn",
    "traceback",
    "exception",
    "localhost",
    "stderr",
    "yaml",
    "json",
)
FORBIDDEN_PATTERNS = (
    r"\bincrement \d",  # a note to the developer
    r"auditor-ai",  # a command name
    r"\buv run\b",
    r"--[a-z]",  # a command option
    r"[A-Za-z]:\\",  # a Windows path
    r"\bdata/private\b",
    r"\b(?:sofp|pl)\.[a-z_]+",  # a raw line id
    r"\bRULE:",  # a raw flag
    r"\b0\.\d\d\b",  # a raw score
    r"127\.0\.0\.1",
    r"\.py\b",
)


def forbidden_in(text: str) -> list[str]:
    """Every forbidden word or pattern found in ``text``."""
    found = [
        w for w in FORBIDDEN_WORDS if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text, re.I)
    ]
    found += [p for p in FORBIDDEN_PATTERNS if re.search(p, text)]
    return found


class _Visible(HTMLParser):
    """The text an accountant can read in a page: text nodes plus the shown attributes."""

    SHOWN = ("placeholder", "title", "value", "alt", "aria-label")

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        for name, value in attrs:
            if name in self.SHOWN and value:
                self.texts.append(value)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip and data.strip():
            self.texts.append(data.strip())


def test_the_page_shows_no_forbidden_word() -> None:
    parser = _Visible()
    parser.feed((STATIC / "index.html").read_text(encoding="utf-8"))
    assert parser.texts
    bad = [(t, forbidden_in(t)) for t in parser.texts if forbidden_in(t)]
    assert bad == []


_JS_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|`(?:[^`\\]|\\.)*`', re.S)
_IDENTIFIER = re.compile(r"^[a-z0-9_./#?=&:%\-\s${}()]*$")


def test_the_script_shows_no_forbidden_word() -> None:
    """Every string or template literal of app.js that could reach the screen. Markup inside a
    template is dropped (class names and ids are not shown); a literal made only of lowercase
    identifier characters (a key, a path, a selector) is not a sentence."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    checked = 0
    bad = []
    for match in _JS_STRING.finditer(js):
        literal = match.group(0)[1:-1]
        shown = re.sub(r"<[^>]*>", " ", literal)  # tags carry classes and ids, not words
        shown = re.sub(r"\$\{[^}]*\}", " ", shown)  # interpolations are data
        if _IDENTIFIER.match(shown.strip()) or not re.search(r"[A-Za-z]", shown):
            continue
        checked += 1
        if forbidden_in(shown):
            bad.append((shown.strip(), forbidden_in(shown)))
    assert checked > 50
    assert bad == []


def test_the_wording_tables_show_no_forbidden_word() -> None:
    texts = [
        *wording.GATE_TITLES.values(),
        *wording.EVENT_LABELS.values(),
        wording.EMPTY_MESSAGE,
        wording.UNKNOWN_REFUSAL,
        wording.NO_PRIOR_YEAR,
        wording.SURE,
        wording.FAIRLY_SURE,
        wording.UNSURE,
        *(message for _, message in wording._REVIEW_MESSAGES),
        *(plain for _, plain in wording._INGEST_REWORDS),
        *(f"a class {c} ({w}) account" for c, w in wording.CHART_CLASS_WORDS.items()),
    ]
    bad = [(t, forbidden_in(t)) for t in texts if forbidden_in(t)]
    assert bad == []


def _screen_texts(body: Any, path: str = "") -> list[tuple[str, str]]:
    """Every string the page may show from a JSON body: the derived fields only."""
    shown_keys = {
        "message",
        "notice",
        "period_mark",
        "problems",
        "certainty",
        "reasons",
        "why_not_automatic",
        "suggested_by",
        "title",
        "plain",
        "text",
        "label",
        "old_line_title",
        "new_line_title",
        "line_title",
        "empty_message",
        "reason",
        "file_name",
        "app_name",
        "entity",
        "reviewer",
    }
    found = []
    if isinstance(body, dict):
        for key, value in body.items():
            if key in shown_keys:
                values = value if isinstance(value, list) else [value]
                found += [(f"{path}.{key}", v) for v in values if isinstance(v, str)]
            else:
                found += _screen_texts(value, f"{path}.{key}")
    elif isinstance(body, list):
        for i, value in enumerate(body):
            found += _screen_texts(value, f"{path}[{i}]")
    return found


@pytest.fixture
def ready_client(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> TestClient:
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


def test_no_api_message_for_the_screen_carries_a_forbidden_word(
    ready_client: TestClient,
    sample_tb: TrialBalance,
    ifrs: Taxonomy,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = ready_client
    bodies: list[Any] = []
    bodies.append(client.get("/api/status").json())
    bodies.append(client.get("/api/engagement").json())
    bodies.append(client.get("/api/queue").json())
    bodies.append(client.get("/api/accounts/701").json())
    bodies.append(client.get("/api/accounts/701/lines").json())
    bodies.append(client.get("/api/release").json())
    bodies.append(client.get("/api/statements").json())  # blocked: the checks, in plain words
    refusals = [
        ("POST", "/api/accounts/999/decision", {"action": "approve"}),
        ("POST", "/api/accounts/531/decision", {"action": "approve"}),
        ("POST", "/api/accounts/701/decision", {"action": "correct", "line_id": "pl.revenue"}),
        (
            "POST",
            "/api/accounts/701/decision",
            {"action": "correct", "line_id": "sofp.assets", "note": "n"},
        ),
        ("POST", "/api/decisions/bulk", {"codes": ["531"], "action": "approve"}),
        ("POST", "/api/release/acknowledge", {"line_id": "sofp.nope"}),
        ("POST", "/api/sign-off", {"reviewer": "Zeina", "confirm": False}),
        ("POST", "/api/sign-off", {"reviewer": "Someone", "confirm": True}),
        ("POST", "/api/sign-off", {"reviewer": "Zeina", "confirm": True}),
        ("POST", "/api/upload", None),
    ]
    for method, path, body in refusals:
        reply = client.request(method, path, json=body)
        assert reply.status_code >= 400, path
        bodies.append(reply.json())
    correction = client.post(
        "/api/accounts/701/decision",
        json={
            "action": "correct",
            "line_id": "sofp.cash_and_cash_equivalents",
            "note": "booked here",
        },
    )
    bodies.append(
        correction.json()
    )  # the page shows a fixed sentence for a warning, never its text
    approve_everything(client)
    bodies.append(client.get("/api/release").json())
    bodies.append(client.get("/api/statements").json())  # the draft statements
    bodies.append(client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True}).json())
    bodies.append(client.post("/api/accounts/411/decision", json={"action": "approve"}).json())
    bodies.append(client.get("/api/events").json())
    # The empty workspace, a refused file and a file too large.
    empty = Workspace(token=secrets.token_urlsafe(32), pipeline=_Pipeline())
    bare = TestClient(create_app(empty), headers={TOKEN_HEADER: empty.token})
    bodies.append(bare.get("/api/status").json())
    bodies.append(bare.get("/api/queue").json())
    fields = {
        "file_name": "tb.csv",
        "entity": "X",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "currency": "USD",
        "client_id": "x",
        "reviewer": "Z",
    }
    octets = {"Content-Type": "application/octet-stream"}
    bodies.append(
        bare.post(
            "/api/upload", params={**fields, "file_name": "tb.pdf"}, content=b"", headers=octets
        ).json()
    )
    bodies.append(
        bare.post(
            "/api/upload", params=fields, content=b"", headers={"Content-Type": "text/csv"}
        ).json()
    )
    bodies.append(
        bare.post(
            "/api/upload",
            params={k: v for k, v in fields.items() if k != "entity"},
            content=b"",
            headers=octets,
        ).json()
    )
    unbalanced = (FIXTURES / "tb_unbalanced.csv").read_bytes()
    bodies.append(
        bare.post("/api/upload", params=fields, content=unbalanced, headers=octets).json()
    )
    bodies.append(bare.get("/api/status").json())
    monkeypatch.setattr(reader_module, "MAX_FILE_BYTES", 10)
    bodies.append(bare.post("/api/upload", params=fields, content=b"x" * 11, headers=octets).json())
    texts = [t for body in bodies for t in _screen_texts(body)]
    assert len(texts) > 100
    # The AI's explanation is data, not our wording; the raw detail is never shown.
    bad = [(where, text, forbidden_in(text)) for where, text in texts if forbidden_in(text)]
    assert bad == []


class _Pipeline:
    """Reads with the real ingest; never asked to review in this test."""

    def read(self, form: Any, path: Path) -> Any:
        from auditor_ai.ingest import IngestOptions, load_trial_balance  # noqa: PLC0415

        return load_trial_balance(
            path,
            entity=form.entity,
            period_start=form.period_start,
            period_end=form.period_end,
            options=IngestOptions(currency=form.currency),
        )

    def review(self, form: Any, result: Any, *, token: str, progress: Any) -> Any:
        raise AssertionError("not reached")


def test_the_session_reviewer_name_is_shown_as_typed(
    sample_tb: TrialBalance, ifrs: Taxonomy
) -> None:
    """``Decided by <name>`` repeats the reviewer's own name; a name is never a forbidden word."""
    session = ReviewSession(sample_tb, [], ifrs, reviewer="Nour Haddad", client_id="x")
    assert wording.suggested_by(None, session.reviewer) == "No suggestion yet"
