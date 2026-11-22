"""Accounts with a zero closing balance are set aside before the AI is asked: no model call, no
decision, no row to check, no block on sign-off. Synthetic data only."""

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_cli import (
    COMMON,
    EXIT_BLOCKED,
    SMALL,
    GuessingAdapter,
    fake_backend,
    private_dir,  # noqa: F401 (a fixture of test_cli)
    run,
    save_last_period,
)
from test_prior_year import entry, row, saved, tb
from test_web_app import approve_everything, make_session, make_state
from test_web_static import js_function, read, run_node

from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.mapping import LLMReply, LLMRequest, zero_balance_codes
from auditor_ai.synthetic import TRUTH_SUFFIX, load_truth
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web import wording
from auditor_ai.web.app import TOKEN_HEADER, create_app

D = Decimal

# --- which accounts are set aside --------------------------------------------------------------


def test_an_account_that_is_zero_in_every_currency_is_set_aside() -> None:
    trial = tb(
        row("100", "500"),
        row("200", "0", "0"),
        row("200", "0", "0", currency="LBP"),  # zero in both currencies
        row("300", "0", "0"),
        row("300", "7", "0", currency="LBP"),  # a balance in one currency: not set aside
        row("400", "5", "5"),  # debit equals credit: no balance, the gates' own test
    )
    assert zero_balance_codes(trial) == ["200", "400"]


def test_each_code_is_listed_once_in_trial_balance_order() -> None:
    trial = tb(row("900"), row("100", "500"), row("500"), row("900", currency="LBP"))
    assert zero_balance_codes(trial) == ["900", "500"]


def test_an_account_with_a_balance_last_period_still_goes_through_mapping() -> None:
    trial = tb(row("100", "500"), row("531"), row("700"), row("800"))
    last = saved(
        entry("531", "sofp.cash_and_cash_equivalents", side="debit"),
        entry("700", "pl.revenue", side="credit"),
        entry("800", "pl.other_income", side="zero"),  # it was zero last period as well
    )
    assert zero_balance_codes(trial, last) == ["800"]
    assert zero_balance_codes(trial, None) == ["531", "700", "800"]  # no last period known


def test_a_mixed_balance_last_period_counts_as_a_balance() -> None:
    last = saved(entry("531", "sofp.cash_and_cash_equivalents", side="mixed"))
    assert zero_balance_codes(tb(row("531"), row("100", "500")), last) == []


# --- the model is not asked --------------------------------------------------------------------


class Recording(GuessingAdapter):
    """Guesses like ``GuessingAdapter`` and remembers every account it was asked about."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def complete(self, request: LLMRequest) -> LLMReply:
        self.asked += [a["code"] for a in json.loads(request.user)["accounts"]]
        return super().complete(request)


def csv_with(zero: list[str], tmp_path: Path, name: str = "mostly_zero.csv") -> Path:
    """A balanced trial balance: three accounts with a balance and ``zero`` accounts at 0.00."""
    lines = [
        "Sample Trading SAL - Trial Balance (synthetic),,,",
        ",,,",
        "Account Code,Account Name,Debit,Credit",
        '101,Share capital,,"50,000.00"',
        '531,Cash on hand,"40,000.00",',
        '411,Customers,"10,000.00",',
        *(f"{code},Unused account {code},0.00,0.00" for code in zero),
    ]
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def agent_run(file: Path, *extra: str) -> tuple[int, str, str]:
    return run("run", str(file), *COMMON, "--currency", "USD", "--client", "sample_sal", *extra)


@pytest.mark.usefixtures("private_dir")
def test_a_trial_balance_that_is_mostly_zero_sends_only_the_accounts_with_a_balance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = Recording()
    fake_backend(monkeypatch, adapter)
    zero = [f"9{n:03d}" for n in range(1, 41)]
    code, out, err = agent_run(csv_with(zero, tmp_path), "--agent")
    assert code == EXIT_BLOCKED, err
    assert sorted(adapter.asked) == ["101", "411", "531"]
    assert "Mappings (3 of 43 accounts):" in out  # no decision, no row, for the forty
    assert "agent: 3 accounts, 3 proposed, 0 abstained, 0 unproposed" in err


@pytest.mark.usefixtures("private_dir")
def test_a_zero_account_with_a_balance_last_period_is_not_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """531 had 40,000 last period, so it goes through mapping (its saved line is reused, which
    is why the model is not asked about it); 9001 is new and zero, so it is set aside."""
    save_last_period(load_truth(SMALL.with_name(f"tb_small_usd{TRUTH_SUFFIX}")).mappings)
    adapter = Recording()
    fake_backend(monkeypatch, adapter)
    data = csv_with(["531", "9001"], tmp_path).read_text(encoding="utf-8")
    data = data.replace('531,Cash on hand,"40,000.00",\n', "").replace(
        '411,Customers,"10,000.00",', '411,Customers,"50,000.00",'
    )
    file = tmp_path / "zero_cash.csv"
    file.write_text(data, encoding="utf-8")
    _, out, _ = agent_run(file, "--agent")
    listed = {line.split()[0] for line in out.splitlines() if re.match(r"\s+\d+\s+\w+\s+\w+", line)}
    assert "531" in listed  # still mapped, from last period
    assert "9001" not in listed
    assert "9001" not in adapter.asked
    assert "531" not in adapter.asked  # the saved line covers it: nothing to ask


@pytest.mark.usefixtures("private_dir")
def test_an_accountants_own_hand_written_mapping_of_a_zero_account_is_kept(
    tmp_path: Path,
) -> None:
    mappings = tmp_path / "mine.yaml"
    mappings.write_text(
        '"101": "sofp.share_capital"\n"531": "sofp.cash_and_cash_equivalents"\n'
        '"411": "sofp.trade_and_other_receivables"\n"9001": "sofp.cash_and_cash_equivalents"\n',
        encoding="utf-8",
    )
    file = csv_with(["9001", "9002"], tmp_path)
    _, out, _ = agent_run(file, "--mappings", str(mappings), "--approved-by", "Zeina")
    assert "9001" in out
    assert "9002" not in out.split("unmapped:")[0]


# --- what the page is told ---------------------------------------------------------------------


def with_zero_accounts(sample_tb: TrialBalance) -> tuple[TrialBalance, tuple[str, ...]]:
    zero = tuple(f"99{n}" for n in range(3))
    extra = tuple(
        TrialBalanceRow(
            account_code=code,
            account_name=f"Unused {code}",
            debit=D(0),
            credit=D(0),
            currency="USD",
        )
        for code in zero
    )
    return sample_tb.model_copy(update={"rows": (*sample_tb.rows, *extra)}), zero


@pytest.fixture
def aside_client(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> tuple[TestClient, tuple[str, ...]]:
    trial, zero = with_zero_accounts(sample_tb)
    state = make_state(make_session(trial, sample_truth, ifrs), ifrs, tmp_path)
    state.set_aside = zero
    return TestClient(create_app(state), headers={TOKEN_HEADER: state.token}), zero


def test_the_note_counts_the_accounts_set_aside(
    aside_client: tuple[TestClient, tuple[str, ...]],
) -> None:
    client, _ = aside_client
    engagement = client.get("/api/engagement").json()
    assert engagement["set_aside_count"] == 3
    assert engagement["set_aside_note"] == (
        "3 accounts with a zero balance were set aside: they change no figure."
    )
    assert wording.set_aside_message(1) == (
        "1 account with a zero balance was set aside: it changes no figure."
    )


def test_no_note_when_nothing_was_set_aside(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    state = make_state(make_session(sample_tb, sample_truth, ifrs), ifrs, tmp_path)
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    engagement = client.get("/api/engagement").json()
    assert (engagement["set_aside_count"], engagement["set_aside_note"]) == (0, None)
    assert client.get("/api/set-aside").json() == {"rows": []}


def test_the_list_is_read_only_and_the_queue_never_shows_them(
    aside_client: tuple[TestClient, tuple[str, ...]],
) -> None:
    client, zero = aside_client
    listed = client.get("/api/set-aside").json()["rows"]
    assert [r["code"] for r in listed] == list(zero)
    assert listed[0] == {
        "code": "990",
        "name": "Unused 990",
        "amounts": [{"currency": "USD", "debit": "0", "credit": "0"}],
        "reason": "Set aside: changes no figure",
    }
    assert not set(zero) & {r["code"] for r in client.get("/api/queue").json()["rows"]}
    counted = sum(client.get("/api/engagement").json()["counts"].values())
    assert counted == len(client.get("/api/queue").json()["rows"])  # the counts leave them out
    for code in zero:  # nothing can be decided on them
        decided = client.post(f"/api/accounts/{code}/decision", json={"action": "approve"})
        assert decided.status_code == 404
    assert client.post("/api/set-aside", json={}).status_code == 405


def test_sign_off_passes_with_the_zero_accounts_unmapped(
    aside_client: tuple[TestClient, tuple[str, ...]],
) -> None:
    client, _ = aside_client
    approve_everything(client)
    release = client.get("/api/release").json()
    assert release["ready"] is True, release
    signed = client.post("/api/sign-off", json={"reviewer": "Zeina", "confirm": True})
    assert signed.status_code == 200, signed.text


def test_a_zero_account_that_has_a_decision_is_reviewed_not_set_aside(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, tmp_path: Path
) -> None:
    """A review saved before accounts were set aside may hold a suggestion for one: it stays in
    the review like any other account and is left out of the list and of the note."""
    trial, zero = with_zero_accounts(sample_tb)
    state = make_state(make_session(trial, sample_truth, ifrs), ifrs, tmp_path)
    state.set_aside = zero
    state.session.decisions.append(
        MappingDecision(
            account=AccountRef(code="990", name="Unused 990"),
            target_line_id="sofp.cash_and_cash_equivalents",
            confidence=0.5,
            rationale="an earlier suggestion",
            source=MappingSource.AGENT,
        )
    )
    client = TestClient(create_app(state), headers={TOKEN_HEADER: state.token})
    assert [r["code"] for r in client.get("/api/set-aside").json()["rows"]] == ["991", "992"]
    assert client.get("/api/engagement").json()["set_aside_count"] == 2
    assert "990" in {r["code"] for r in client.get("/api/queue").json()["rows"]}


# --- the page ----------------------------------------------------------------------------------


def test_the_page_has_the_note_and_the_tab_and_hides_the_tab_when_empty() -> None:
    html, js = read("index.html"), read("app.js")
    assert 'id="set-aside-note"' in html
    assert "Zero balance" in js
    assert re.search(r"filter\(\(t\) => !\(t && t\.aside && !S\.setAside\.length\)\)", js)
    assert "set_aside_note" in js
    assert "/api/set-aside" in js
    assert 'S.tab === "zero"' in js_function("render")


def five_thousand_zero_rows() -> str:
    return json.dumps(
        [
            {
                "code": f"7{n:05d}",
                "name": f"Unused account {n}",
                "amounts": [{"currency": "USD", "debit": "0", "credit": "0"}],
                "reason": "Set aside: changes no figure",
            }
            for n in range(5000)
        ]
    )


def test_the_zero_balance_tab_draws_five_thousand_rows_without_freezing(tmp_path: Path) -> None:
    """One string is built for all the rows at once. Budget: two seconds of node time for the
    whole list (it takes a few hundredths); a per-row page update would take minutes."""
    script = f"""
const esc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
{js_function("amountText")}
{js_function("zeroRowsHtml")}
const rows = {five_thousand_zero_rows()};
const started = process.hrtime.bigint();
const html = zeroRowsHtml(rows);
const ms = Number(process.hrtime.bigint() - started) / 1e6;
console.log(JSON.stringify({{
  rows: (html.match(/class="zrow"/g) || []).length,
  interactive: /<(button|input|a)[ >]|class="row |data-act/.test(html),
  ms,
}}));
"""
    result: Any = run_node(tmp_path, script)
    assert result["rows"] == 5000
    assert result["interactive"] is False  # read-only: nothing to click, tick or decide
    assert result["ms"] < 2000, result["ms"]


def test_the_zero_rows_are_styled_to_stay_cheap_for_the_browser() -> None:
    css = read("app.css")
    zrow = next(line for line in css.splitlines() if line.startswith(".zrow{"))
    assert "content-visibility:auto" in zrow  # the browser skips what is off screen
