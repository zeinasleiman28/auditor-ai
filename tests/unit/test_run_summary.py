"""The run summary (increment 7, step 6): counts and durations only, built from an allow-list,
so it is safe to paste anywhere. Every code, name, amount, entity, client code, file name and
reviewer of the review below is a sentinel; none may reach the summary. Synthetic data only."""

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st
from test_web_app import ROUTES, agent, make_state

import auditor_ai
from auditor_ai.domain import TrialBalance, TrialBalanceRow
from auditor_ai.mapping import PROMPT_VERSION, ChartRules
from auditor_ai.review import ReviewSession
from auditor_ai.statements import triage_all
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import summary as summary_module
from auditor_ai.web import wording
from auditor_ai.web.app import TOKEN_HEADER, AppState, create_app
from auditor_ai.web.state import snapshot
from auditor_ai.web.summary import REASON_LABELS, RunSummary, summary_text

SENTINELS = (
    "SENTINEL",  # the entity, every account name, the file name, the reviewer
    "sentinelclient",
    "71717",  # every account code starts with it
    "31337",  # every amount
    "2031",  # the period
)
CODES = [f"71717{i:02d}" for i in range(10)]
UNSUGGESTED = CODES[0]
LINE = re.compile(
    r"^(  )?[A-Z][A-Za-z ,'\"-]*: (\d+|passed|failed|[A-Za-z0-9][A-Za-z0-9._:/-]{0,79})$"
)
"""The whole grammar: a label from our own tables, then a whole number, a check's result, a
version or a model tag."""


def sentinel_state(ifrs: Taxonomy, tmp_path: Path) -> AppState:
    amount = Decimal("31337.31")
    rows = tuple(
        TrialBalanceRow(
            account_code=code,
            account_name=f"SENTINELNAME {i}",
            debit=amount if i % 2 else Decimal(0),
            credit=Decimal(0) if i % 2 else amount,
            currency="USD",
        )
        for i, code in enumerate(CODES)
    )
    tb = TrialBalance(
        entity="SENTINELENTITY SAL",
        period_start=date(2031, 1, 1),
        period_end=date(2031, 12, 31),
        rows=rows,
    )
    rules = ChartRules.load(ifrs)
    proposals = [
        agent(row.account_code, row.account_name, "pl.revenue", 0.8, first_sight=True)
        for row in rows
        if row.account_code != UNSUGGESTED
    ]
    session = ReviewSession(
        tb,
        triage_all(tb, proposals, rules),
        ifrs,
        reviewer="SENTINELREVIEWER",
        client_id="sentinelclient",
        abstained={UNSUGGESTED: "SENTINELREASON"},
        rules=rules,
    )
    state = make_state(session, ifrs, tmp_path)
    state.file_name = "SENTINELFILE.csv"
    return state


@pytest.fixture
def state(ifrs: Taxonomy, tmp_path: Path) -> AppState:
    return sentinel_state(ifrs, tmp_path)


@pytest.fixture
def client(state: AppState) -> TestClient:
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token})


def review_and_sign(client: TestClient) -> None:
    for code in CODES[3:]:
        assert (
            client.post(f"/api/accounts/{code}/decision", json={"action": "approve"}).status_code
            == 200
        )
    hand = {"action": "correct", "line_id": "pl.other_income", "note": "SENTINELNOTE"}
    for code in (UNSUGGESTED, CODES[1]):  # one had no suggestion, one suggestion is changed
        assert client.post(f"/api/accounts/{code}/decision", json=hand).status_code == 200
    # Saved under the accountant's name on the line the AI suggested: not a changed suggestion.
    same = {"action": "correct", "line_id": "pl.revenue", "note": "SENTINELNOTE"}
    assert client.post(f"/api/accounts/{CODES[2]}/decision", json=same).status_code == 200
    signed = client.post("/api/sign-off", json={"reviewer": "SENTINELREVIEWER", "confirm": True})
    assert signed.status_code == 200, signed.text


def test_the_summary_is_refused_before_the_sign_off(client: TestClient) -> None:
    early = client.get("/api/run-summary")
    assert early.status_code == 409
    assert early.json()["detail"] == "not signed off"
    assert "Sign off first" in early.json()["message"]
    assert ("GET", "/api/run-summary", None) in ROUTES  # so: the key and the origin are checked


def test_no_sentinel_reaches_the_summary_and_every_line_fits_the_grammar(
    client: TestClient, state: AppState
) -> None:
    review_and_sign(client)
    reply = client.get("/api/run-summary")
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "text/plain; charset=utf-8"
    assert reply.headers["content-disposition"] == 'attachment; filename="run-summary.txt"'
    text = reply.text
    for sentinel in SENTINELS:
        assert sentinel not in text, sentinel
    first, *lines = text.splitlines()
    assert first == "Auditor AI run summary"
    for line in lines:
        assert LINE.match(line), line
    assert lines == [
        f"Program version: {auditor_ai.__version__}",
        f"Version of the AI's instructions: {PROMPT_VERSION}",
        "AI used: qwen2.5:7b-instruct",
        "Accounts: 10",
        "Accepted automatically: 0",
        "Needed a check: 9",
        "  New account: 9",
        "  AI not sure enough: 9",
        "  Balance on the unusual side: 5",
        "  Large balance: 9",
        "No suggestion: 1",
        "Suggestions changed by the accountant: 1",
        'Check "Debits equal credits": passed',
        'Check "Every account has a line": passed',
        'Check "Every account is decided": passed',
        'Check "Each line adds up to its accounts": passed',
        'Check "Assets equal liabilities plus equity": passed',
        'Check "Large changes since last year are acknowledged": passed',
        "Seconds the AI took: 0",
        "Minutes from upload to sign-off: 0",
    ]


def test_the_durations_come_from_the_run_and_the_clock(client: TestClient, state: AppState) -> None:
    state.uploaded_at = datetime.now(UTC) - timedelta(minutes=14, seconds=30)
    state.classify_seconds = 1353
    review_and_sign(client)
    lines = client.get("/api/run-summary").text.splitlines()
    assert "Seconds the AI took: 1353" in lines
    assert "Minutes from upload to sign-off: 14" in lines


def test_the_run_facts_are_kept_with_the_saved_review(state: AppState) -> None:
    """A resumed review still knows when it was uploaded, how long the AI took and which
    model answered: the three things of the summary that are not in the decisions."""
    assert state.model == "qwen2.5:7b-instruct"  # from the run's metrics
    assert state.classify_seconds == 0  # one batch of a quarter of a second
    state.classify_seconds = 77
    saved = snapshot(state)
    assert (saved.uploaded_at, saved.classify_seconds, saved.model) == (
        state.uploaded_at,
        77,
        "qwen2.5:7b-instruct",
    )


MODELS = st.one_of(
    st.just(""),
    st.sampled_from(["qwen2.5:7b-instruct", "fake", "library/model:1.0"]),
    st.text(max_size=40),
)
COUNT = st.integers(min_value=0, max_value=10**6)


@given(
    model=MODELS,
    counts=st.lists(COUNT, min_size=7, max_size=7),
    reasons=st.lists(st.tuples(st.sampled_from(sorted(REASON_LABELS)), COUNT), max_size=11),
    checks=st.lists(st.tuples(st.sampled_from([*wording.GATE_TITLES, "made_up"]), st.booleans())),
)
def test_whatever_the_run_the_text_is_labels_and_whole_numbers(
    model: str, counts: list[int], reasons: list[tuple[str, int]], checks: list[tuple[str, bool]]
) -> None:
    made = RunSummary(
        app_version="0.1.0",
        prompt_version="3",
        model=summary_module.safe_model(model),
        accounts=counts[0],
        accepted_automatically=counts[1],
        needed_a_check=counts[2],
        reasons=tuple((REASON_LABELS[kind], n) for kind, n in reasons),
        no_suggestion=counts[3],
        changed_by_the_accountant=counts[4],
        checks=tuple((summary_module.check_label(gate), passed) for gate, passed in checks),
        seconds_classifying=counts[5],
        minutes_to_sign_off=counts[6],
    )
    first, *lines = summary_text(made, "Auditor AI").splitlines()
    assert first == "Auditor AI run summary"
    for line in lines:
        assert LINE.match(line), line


@pytest.mark.parametrize(
    ("served", "written"),
    [
        ("qwen2.5:7b-instruct", "qwen2.5:7b-instruct"),
        ("", "none"),
        ("a name with spaces", "unknown"),
        ("x\nAccounts: 99", "unknown"),  # a made-up line cannot be smuggled in
        ("SENTINEL " * 20, "unknown"),
    ],
)
def test_a_model_name_is_written_only_when_it_is_a_plain_tag(served: str, written: str) -> None:
    assert summary_module.safe_model(served) == written


def test_every_kind_of_reason_has_a_label_and_an_unknown_check_has_a_neutral_one() -> None:
    source = Path(wording.__file__).read_text(encoding="utf-8")
    kinds = set(re.findall(r'Reason\(\s*"([a-z_]+)"', source))
    assert kinds == set(REASON_LABELS)  # a reason added later cannot reach the file unlabelled
    assert summary_module.check_label("tb_balanced") == "Debits equal credits"
    assert summary_module.check_label("a_gate_added_later") == "Other check"
