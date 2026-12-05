"""The ingest-check agent: one test per check, on fabricated rows, and the model's limits."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from auditor_ai.domain.trial_balance import TrialBalanceRow
from auditor_ai.ingest import IngestNote, IngestOptions, load_trial_balance
from auditor_ai.ingest.checks import (
    MAX_EXPLANATION_CHARS,
    Finding,
    Severity,
    check_balanced,
    check_duplicates,
    check_layout,
    check_period,
    check_totals_row,
    check_zero_balances,
    explain,
    explain_payload,
    run_checks,
)
from auditor_ai.mapping.llm import LLMError, LLMErrorKind, LLMReply, LLMRequest, LLMUsage

SYNTHETIC = Path(__file__).parents[2] / "data" / "synthetic"


def row(code: str, debit: str, credit: str, currency: str = "USD") -> TrialBalanceRow:
    return TrialBalanceRow(
        account_code=code,
        account_name="Synthetic account " + code,
        debit=Decimal(debit),
        credit=Decimal(credit),
        currency=currency,
    )


BALANCED = (row("101", "0", "100"), row("512", "100", "0"))


class FakeClient:
    def __init__(self, text: str = "", error: LLMError | None = None) -> None:
        self.text = text
        self.error = error
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMReply:
        self.requests.append(request)
        if self.error:
            raise self.error
        return LLMReply(text=self.text, model="fake", usage=LLMUsage())


def test_balanced_rows_pass() -> None:
    finding = check_balanced(BALANCED, "TB")
    assert (finding.id, finding.severity, finding.sheet) == ("IC-01", Severity.OK, "TB")


def test_unbalanced_currency_is_an_error_and_names_only_the_currency() -> None:
    rows = (*BALANCED, row("101", "0", "70", "LBP"), row("512", "75", "0", "LBP"))
    finding = check_balanced(rows)
    assert finding.severity is Severity.ERROR
    assert "LBP" in finding.reason
    assert "USD" not in finding.reason
    assert not any(c.isdigit() for c in finding.reason)


def test_totals_row_that_ties_passes_with_its_source_row() -> None:
    notes = (
        IngestNote(row=9, message="totals row skipped; it matches the sum of the account rows"),
    )
    finding = check_totals_row(notes, "TB")
    assert (finding.id, finding.severity, finding.rows) == ("IC-02", Severity.OK, (9,))


def test_missing_totals_row_is_information() -> None:
    assert check_totals_row(()).severity is Severity.INFO


def test_duplicate_code_in_one_currency_is_an_error() -> None:
    finding = check_duplicates((*BALANCED, row("512", "5", "0")))
    assert (finding.id, finding.severity, finding.accounts) == ("IC-03", Severity.ERROR, ("512",))
    assert finding.reference is not None
    assert "IAS 1.29" in finding.reference


def test_same_code_in_two_currencies_is_not_a_duplicate() -> None:
    finding = check_duplicates((*BALANCED, row("512", "5", "0", "LBP")))
    assert finding.severity is Severity.OK


def test_zero_balance_accounts_are_set_aside_not_removed() -> None:
    rows = (*BALANCED, row("411", "0", "0"))
    finding = check_zero_balances(rows)
    assert (finding.id, finding.severity, finding.accounts) == ("IC-04", Severity.INFO, ("411",))
    assert len(rows) == 3


def test_no_zero_balance_accounts_passes() -> None:
    assert check_zero_balances(BALANCED).severity is Severity.OK


def test_detected_layout_passes_and_points_at_the_header_row() -> None:
    notes = (IngestNote(row=3, message="header found on row 3; the rows above it were skipped"),)
    finding = check_layout(notes, "TB")
    assert (finding.id, finding.severity, finding.rows) == ("IC-05", Severity.OK, (3,))
    assert "'TB'" in finding.reason
    assert "skipped" in finding.reason


def test_header_on_the_first_row_has_no_source_row_note() -> None:
    finding = check_layout(())
    assert (finding.severity, finding.rows) == (Severity.OK, ())
    assert "the file" in finding.reason


def test_layout_chosen_by_hand_is_a_warning() -> None:
    assert check_layout((), "TB", manual_layout=True).severity is Severity.WARNING


def test_period_not_in_file_is_a_warning_with_the_ias_reference() -> None:
    finding = check_period(period_in_file=False)
    assert (finding.id, finding.severity) == ("IC-06", Severity.WARNING)
    assert finding.reference is not None
    assert "IAS 1.51" in finding.reference


def test_period_in_file_passes() -> None:
    assert check_period(period_in_file=True).severity is Severity.OK


def test_run_checks_on_a_synthetic_file_returns_every_check_in_order() -> None:
    result = load_trial_balance(
        SYNTHETIC / "tb_small_usd.csv",
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    )
    findings = run_checks(result, sheet="CSV")
    assert [f.id for f in findings] == ["IC-01", "IC-02", "IC-03", "IC-04", "IC-05", "IC-06"]
    assert findings[0].severity is Severity.OK
    assert findings[2].severity is Severity.OK
    assert findings[4].rows == (3,)
    assert result.trial_balance == result.trial_balance.model_copy()


def test_the_model_is_sent_no_amount_account_or_name() -> None:
    rows = (*BALANCED, row("411", "0", "0"), row("512", "5", "0"))
    findings = (check_duplicates(rows), check_zero_balances(rows))
    payload = json.loads(explain_payload(findings))
    assert all(set(item) == {"id", "check", "severity"} for item in payload)
    sent = explain_payload(findings)
    assert "512" not in sent
    assert "411" not in sent
    assert "Synthetic" not in sent


def test_explain_adds_the_model_wording_and_changes_nothing_else() -> None:
    findings = (check_balanced(BALANCED), check_period(period_in_file=False))
    reply = {"explanations": [{"id": "IC-01", "text": " Both sides agree. "}]}
    client = FakeClient(json.dumps(reply))
    explained = explain(findings, client)
    assert explained[0].explanation == "Both sides agree."
    assert explained[1].explanation is None
    assert [f.model_dump(exclude={"explanation"}) for f in explained] == [
        f.model_dump(exclude={"explanation"}) for f in findings
    ]
    assert client.requests[0].user == explain_payload(findings)


def test_explain_drops_text_with_a_digit_an_unknown_id_or_too_many_words() -> None:
    findings = (check_balanced(BALANCED), check_period(period_in_file=False))
    reply = {
        "explanations": [
            {"id": "IC-01", "text": "The difference is 5 dollars."},
            {"id": "IC-06", "text": "x" * (MAX_EXPLANATION_CHARS + 1)},
            {"id": "IC-99", "text": "Not a finding."},
            {"id": "IC-06", "text": 7},
            "not an object",
        ]
    }
    explained = explain(findings, FakeClient(json.dumps(reply)))
    assert [f.explanation for f in explained] == [None, None]


def test_explain_survives_bad_json_a_wrong_shape_and_a_failed_request() -> None:
    findings: tuple[Finding, ...] = (check_balanced(BALANCED),)
    assert explain(findings, FakeClient("not json")) == findings
    assert explain(findings, FakeClient('{"explanations": "none"}')) == findings
    assert explain(findings, FakeClient("[]")) == findings
    failed = FakeClient(error=LLMError(LLMErrorKind.TIMEOUT))
    assert explain(findings, failed) == findings
