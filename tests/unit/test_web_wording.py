"""The plain words the page shows (increment 6): every raw flag the real triage and the
prior-year proposer produce has a sentence, the certainty word follows the policy, every
gate has a title and plain details, and every refusal the session raises has a message."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from test_web_ui_words import forbidden_in

from auditor_ai.config import Settings
from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.ingest import IngestOptions, load_trial_balance
from auditor_ai.mapping import FIRST_SIGHT_FLAG, ChartRules, PriorYearProposer, TriagePolicy, triage
from auditor_ai.mapping.saved import Approval, save_final_mappings
from auditor_ai.review import ReviewAction, ReviewError, ReviewSession
from auditor_ai.statements import GateResult, build_statements, run_gates, triage_all
from auditor_ai.taxonomy import Taxonomy
from auditor_ai.web.queue import build_queue
from auditor_ai.web.wording import (
    FAIRLY_SURE,
    SURE,
    UNSURE,
    Certainty,
    Reason,
    explanation,
    plain_gate,
    plain_ingest_problem,
    plain_move,
    plain_problems,
    plain_reason,
    plain_violation,
    review_message,
    suggested_by,
    why_not_automatic,
)

D = Decimal
POLICY = TriagePolicy(auto_pass_confidence=0.90, material_share=D("0.05"))
CERTAINTY = Certainty(sure=0.90, fairly_sure=0.70)


def row(code: str, debit: str = "0", credit: str = "0", name: str = "") -> TrialBalanceRow:
    return TrialBalanceRow(
        account_code=code,
        account_name=name or f"account {code}",
        debit=D(debit),
        credit=D(credit),
        currency="USD",
    )


def agent(
    code: str, line: str, confidence: float = 0.8, flags: tuple[str, ...] = (FIRST_SIGHT_FLAG,)
) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=f"account {code}"),
        target_line_id=line,
        confidence=confidence,
        rationale="looks like it",
        source=MappingSource.AGENT,
        flags=flags,
    )


# --- certainty ----------------------------------------------------------------------------------


def test_certainty_words_follow_the_two_thresholds() -> None:
    assert CERTAINTY.word(0.90) == SURE
    assert CERTAINTY.word(1.0) == SURE
    assert CERTAINTY.word(0.8999) == FAIRLY_SURE
    assert CERTAINTY.word(0.70) == FAIRLY_SURE
    assert CERTAINTY.word(0.69) == UNSURE
    assert CERTAINTY.word(0.0) == UNSURE
    assert CERTAINTY.word(None) is None


def test_certainty_reads_the_auto_pass_threshold_from_the_policy_not_a_constant() -> None:
    strict = Certainty.from_settings(
        Settings(_env_file=None, auto_pass_confidence=0.95, fairly_sure_confidence=0.6)
    )
    assert strict.word(0.92) == FAIRLY_SURE  # sure only at or above the policy's 0.95
    assert strict.word(0.61) == FAIRLY_SURE
    assert strict.word(0.59) == UNSURE
    default = Certainty.from_settings(Settings(_env_file=None))
    assert (default.sure, default.fairly_sure) == (0.90, 0.70)


# --- reasons: one sentence per flag the real code produces --------------------------------------


@pytest.fixture
def rules(ifrs: Taxonomy) -> ChartRules:
    return ChartRules.load(ifrs)


def triaged(
    decision: MappingDecision, tb_row: TrialBalanceRow, rules: ChartRules
) -> MappingDecision:
    return triage(tb_row, decision, D("100000"), rules, POLICY)


def test_every_triage_flag_has_a_known_plain_reason(ifrs: Taxonomy, rules: ChartRules) -> None:
    cases = {
        "first sight": triaged(
            agent("512", "sofp.cash_and_cash_equivalents", 0.95), row("512", "100"), rules
        ),
        "low": triaged(
            agent("512", "sofp.cash_and_cash_equivalents", 0.75, ()), row("512", "100"), rules
        ),
        "unsure": triaged(
            agent("512", "sofp.cash_and_cash_equivalents", 0.4, ()), row("512", "100"), rules
        ),
        "contra": triaged(
            agent("512", "sofp.cash_and_cash_equivalents", 0.95, ()),
            row("512", credit="100"),
            rules,
        ),
        "material": triaged(
            agent("512", "sofp.cash_and_cash_equivalents", 0.95, ()), row("512", "9000"), rules
        ),
        "chart": triaged(
            agent("9", "sofp.cash_and_cash_equivalents", 0.95, ()), row("9", "100"), rules
        ),
        "rule": triaged(
            agent("701", "sofp.cash_and_cash_equivalents", 0.95, ()), row("701", "100"), rules
        ),
        "subtotal": triaged(agent("512", "sofp.assets", 0.95, ()), row("512", "100"), rules),
        "unknown": triaged(agent("512", "sofp.nope", 0.95, ()), row("512", "100"), rules),
    }
    seen: dict[str, list[Reason]] = {}
    for name, decision in cases.items():
        reasons = [plain_reason(flag, decision, ifrs, CERTAINTY) for flag in decision.flags]
        assert reasons, name
        for reason in reasons:
            assert reason.kind != "other", (name, reason)
        seen[name] = reasons
    assert [r.text for r in seen["first sight"]] == ["New account"]
    assert [r.text for r in seen["low"]] == ["AI fairly sure"]
    assert [r.text for r in seen["unsure"]] == ["AI unsure"]
    assert seen["unsure"][0].pins
    assert not seen["low"][0].pins
    assert [r.text for r in seen["contra"]] == ["Balance on the unusual side for this line"]
    assert [r.text for r in seen["material"]] == ["Large balance"]
    assert [r.text for r in seen["chart"]] == ["Code outside the chart of accounts"]
    assert [r.text for r in seen["rule"]] == [
        "Breaks a rule: a class 7 (revenue) account cannot go to Cash and cash equivalents"
    ]
    assert seen["rule"][0].hard
    assert seen["rule"][0].pins
    assert [r.text for r in seen["subtotal"]] == [
        "Breaks a rule: the suggested line is a total, not a line"
    ]
    assert [r.text for r in seen["unknown"]] == ["Breaks a rule: the suggested line does not exist"]
    for name in ("first sight", "low", "contra", "material", "chart"):
        assert not seen[name][0].hard


def test_every_prior_year_flag_has_a_known_plain_reason(ifrs: Taxonomy) -> None:
    last_year = TrialBalance(
        entity="X",
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        rows=(row("512", "100", name="Bank"), row("401", credit="100", name="Suppliers")),
    )
    final = [
        MappingDecision(
            account=AccountRef(code="512", name="Bank"),
            target_line_id="sofp.cash_and_cash_equivalents",
            confidence=1.0,
            rationale="ok",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        ),
        MappingDecision(
            account=AccountRef(code="401", name="Suppliers"),
            target_line_id="sofp.trade_and_other_current_payables",
            confidence=1.0,
            rationale="ok",
            source=MappingSource.HUMAN,
            status=MappingStatus.APPROVED,
        ),
    ]
    approval = Approval.model_validate({"by": "Zeina", "at": "2025-03-01T10:00:00+02:00"})
    saved = save_final_mappings(final, last_year, "acme", ifrs, approval)
    this_year = TrialBalance(
        entity="X",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=(row("512", credit="100", name="Bank overdraft"), row("401", "100", name="Suppliers")),
    )
    decisions = {d.account.code: d for d in PriorYearProposer(saved, ifrs).propose(this_year)}
    renamed_and_flipped = decisions["512"]
    reasons = [
        plain_reason(f, renamed_and_flipped, ifrs, CERTAINTY) for f in renamed_and_flipped.flags
    ]
    assert [r.text for r in reasons] == [
        "Renamed since last year (was Bank)",
        "Balance moved to the credit side since last year",
    ]
    assert not reasons[0].pins  # renamed: a reason, reviewed with its group
    assert reasons[1].pins  # side flipped: an individual decision (a bank overdraft?)
    assert all(r.kind != "other" for r in reasons)
    flipped_only = decisions["401"]
    (reason,) = [plain_reason(f, flipped_only, ifrs, CERTAINTY) for f in flipped_only.flags]
    assert reason.text == "Balance moved to the debit side since last year"
    assert (
        explanation(flipped_only)
        == "Approved by Zeina on 2025-03-01 for the year ending 2024-12-31"
    )
    assert suggested_by(flipped_only, "Zeina") == "Used last year"


def test_an_unknown_flag_is_shown_as_it_is_and_marked_other(ifrs: Taxonomy) -> None:
    decision = agent("512", "sofp.cash_and_cash_equivalents", 0.95, ("something new",))
    reason = plain_reason("something new", decision, ifrs, CERTAINTY)
    assert (reason.text, reason.kind, reason.hard, reason.pins) == (
        "something new",
        "other",
        False,
        False,
    )
    hard = plain_reason("RULE: a new rule", decision, ifrs, CERTAINTY)
    assert (hard.text, hard.hard, hard.pins) == ("Breaks a rule: a new rule", True, True)


def test_why_not_automatic_explains_a_sure_suggestion_that_still_waits(
    ifrs: Taxonomy, rules: ChartRules
) -> None:
    new = triaged(agent("512", "sofp.cash_and_cash_equivalents", 0.95), row("512", "100"), rules)
    assert new.status is MappingStatus.NEEDS_REVIEW
    reasons = [plain_reason(f, new, ifrs, CERTAINTY) for f in new.flags]
    assert why_not_automatic(new, SURE, reasons) == (
        "Sure, but every new account is checked once before its line is reused next year"
    )
    big = triaged(agent("512", "sofp.cash_and_cash_equivalents", 0.95), row("512", "9000"), rules)
    reasons = [plain_reason(f, big, ifrs, CERTAINTY) for f in big.flags]
    text = why_not_automatic(big, SURE, reasons)
    assert text is not None
    assert text.startswith("Sure, but ")
    assert "a balance this large is always checked" in text
    assert " and " in text
    auto = triaged(
        agent("512", "sofp.cash_and_cash_equivalents", 0.95, ()), row("512", "100"), rules
    )
    assert auto.status is MappingStatus.AUTO_PASSED
    assert why_not_automatic(auto, SURE, []) is None
    assert why_not_automatic(new, FAIRLY_SURE, reasons) is None  # only a sure one needs the line


def test_suggested_by_and_explanation_per_source() -> None:
    ai = agent("512", "sofp.cash_and_cash_equivalents")
    assert suggested_by(ai, "Zeina") == "Suggested by AI"
    assert explanation(ai) == "looks like it"
    approved = MappingDecision.model_validate(
        {**ai.model_dump(), "status": "approved", "rationale": "looks like it [approved by Zeina]"}
    )
    assert explanation(approved) == "looks like it"  # the audit suffix is not the AI's words
    human = MappingDecision(
        account=AccountRef(code="701", name="Sales"),
        target_line_id="pl.revenue",
        confidence=1.0,
        rationale="mapped by Zeina (was sofp.cash_and_cash_equivalents) — note: sales, not cash",
        source=MappingSource.HUMAN,
        status=MappingStatus.APPROVED,
    )
    assert suggested_by(human, "Zeina") == "Decided by Zeina"
    assert explanation(human) == "Note: sales, not cash"
    silent = MappingDecision.model_validate({**human.model_dump(), "rationale": "mapped by Zeina"})
    assert explanation(silent) is None
    assert suggested_by(None, "Zeina") == "No suggestion yet"


# --- gates, moves, violations, refusals ---------------------------------------------------------


def test_every_gate_has_a_title_and_plain_details(ifrs: Taxonomy, rules: ChartRules) -> None:
    tb = TrialBalance(
        entity="X",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=(row("512", "100", name="Bank"), row("101", credit="100", name="Capital")),
    )
    waiting = [triaged(agent("512", "sofp.cash_and_cash_equivalents", 0.5, ()), tb.rows[0], rules)]
    report = run_gates(tb, waiting, build_statements(tb, waiting, ifrs), ifrs)
    by_name = {r.gate: plain_gate(r, ifrs) for r in report.results}
    assert by_name["tb_balanced"] == ("Debits equal credits", ())
    assert by_name["mapping_coverage"] == ("Every account has a line", ("101 has no line yet",))
    assert by_name["mappings_final"] == ("Every account is decided", ("512 is not decided yet",))
    assert by_name["ties_to_tb"][0] == "Each line adds up to its accounts"
    assert by_name["assets_eq_liabilities_plus_equity"][0] == "Assets equal liabilities plus equity"
    assert by_name["yoy_changes"] == (
        "Large changes since last year are acknowledged",
        ("No signed prior year to compare with.",),
    )
    two = TrialBalance(
        entity="X",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        rows=(
            *tb.rows,
            TrialBalanceRow(
                account_code="513", account_name="x", debit=D(1), credit=D(0), currency="LBP"
            ),
            TrialBalanceRow(
                account_code="102", account_name="y", debit=D(0), credit=D(1), currency="LBP"
            ),
        ),
    )
    built = run_gates(
        two,
        [],
        None,
        ifrs,
        build_error=(
            "trial balance has more than one currency (LBP, USD); translation is not "
            "implemented yet (docs/adr/0004-hyperinflation-and-fx-rates.md)"
        ),
    )
    title, plain = plain_gate(next(r for r in built.results if r.gate == "statements_built"), ifrs)
    assert title == "Statements could be prepared"
    assert plain == (
        "The file holds more than one currency (LBP, USD); statements need one currency.",
    )
    assert "docs/" not in plain[0]


def test_gate_details_written_by_the_gates_are_reworded(ifrs: Taxonomy) -> None:
    """The exact detail formats of ``statements/gates.py``, as data."""
    cases = {
        ("tb_balanced", "USD: debits - credits = 5.00"): "USD: debits and credits differ by 5.00",
        ("mapping_coverage", "mapped 2 times: 411"): "411 is on two lines",
        ("mapping_coverage", "mapping for unknown account: 999"): "999 is not in the trial balance",
        ("mappings_final", "411: status rejected"): "411 was rejected and has no line",
        ("mappings_final", "411: status proposed"): "411 is not decided yet",
        ("assets_eq_liabilities_plus_equity", "A - (L + E) = 0.50"): (
            "Assets differ from liabilities plus equity by 0.50"
        ),
        (
            "yoy_changes",
            "sofp.trade_and_other_current_receivables: 100.00 -> 250.00 (not acknowledged)",
        ): ("Trade and other receivables: 100.00 → 250.00 since last year, not yet acknowledged"),
        (
            "ties_to_tb",
            "sofp.inventories: shows 10, TB gives 12",
        ): "Inventories: shows 10, the accounts give 12",
        ("statements_built", "taxonomy 'ifrs_full' declares no profit_to_equity"): (
            "The statements could not be prepared."
        ),
    }
    for (gate, detail), expected in cases.items():
        result = GateResult(gate=gate, passed=False, details=(detail,))
        assert plain_gate(result, ifrs)[1] == (expected,), (gate, detail)
    assert plain_move("sofp.inventories: 100.00 -> 250.00 (not acknowledged)", ifrs) == (
        "Inventories: 100.00 → 250.00"
    )


def test_a_line_option_violation_is_one_short_reason(ifrs: Taxonomy, rules: ChartRules) -> None:
    (raw,) = rules.violations("701", "sofp.cash_and_cash_equivalents")
    assert plain_violation(raw) == "Not allowed for a class 7 (revenue) account"
    assert plain_violation("something else") == "Not allowed by the chart of accounts"


def test_every_review_error_the_session_raises_has_a_message(
    sample_tb: TrialBalance, ifrs: Taxonomy, rules: ChartRules
) -> None:
    session = ReviewSession(sample_tb, [], ifrs, reviewer="Zeina", client_id="acme", rules=rules)
    attempts = [
        lambda: session.apply("531", ReviewAction.APPROVE),
        lambda: session.correct("531", "sofp.assets", "n"),
        lambda: session.correct("531", "sofp.cash_and_cash_equivalents", "  "),
        lambda: session.correct("999", "sofp.cash_and_cash_equivalents", "n"),
        lambda: session.correct("531", "sofp.cash_and_cash_equivalents", f"bad {chr(0x202E)} note"),
        lambda: session.acknowledge("sofp.nope"),
    ]
    messages = []
    for attempt in attempts:
        with pytest.raises(ReviewError) as exc:
            attempt()
        messages.append(review_message(exc.value))
    assert messages == [
        "This account has no suggested line yet. Choose one with Change line.",
        "That is a total, not a line accounts can go to. Choose another line.",
        "Write a short note saying why, then save.",
        "This account is not in the trial balance. Reload the page.",
        "The note contains characters that cannot be saved. Remove them and try again.",
        "That line does not exist. Choose another line.",
    ]
    assert (
        review_message(ReviewError("never seen before"))
        == "That cannot be done. Nothing was changed. Reload the page and try again."
    )


def test_ingest_problems_name_the_screen_not_the_setting() -> None:
    cases = {
        "row 4: a parent account with 2 sub-account(s) whose net balance differs from their sum; "
        "is it a summary row that does not add up, or a posting account? If the chart has posting "
        "accounts with sub-accounts, set detect_parent_accounts=False": (
            "row 4: a parent account with 2 sub-account(s) whose net balance differs from their "
            "sum; is it a summary row that does not add up, or a posting account? If the chart has "
            "posting accounts with sub-accounts, untick 'Skip summary accounts' under More options"
        ),
        (
            "file is not valid utf-8 at byte 12 (an Arabic Windows export may need "
            "encoding='cp1256')"
        ): (
            "file is not valid utf-8 at byte 12 (tick 'The CSV comes from an Arabic Windows "
            "program' under More options)"
        ),
        "workbook has 2 sheets with data (TB, Notes); name the sheet to read": (
            "workbook has 2 sheets with data (TB, Notes); choose the worksheet to read"
        ),
        "amounts are in one balance column: say whether a positive amount is a debit or a credit": (
            "amounts are in one balance column: choose whether a positive amount is a debit or "
            "a credit"
        ),
        "row 2: debit: not an amount in format 1,234.50": (
            "row 2: debit: not an amount in format 1,234.50"
        ),
    }
    for raw, plain in cases.items():
        assert plain_ingest_problem(raw) == plain


def test_a_problem_inside_a_workbook_names_its_worksheet() -> None:
    """A row number alone does not say where to look in a workbook with several worksheets."""
    row = plain_ingest_problem("row 7: debit: not an amount in format 1,234.50", "TB 2025")
    assert row == 'Worksheet "TB 2025", row 7: debit: not an amount in format 1,234.50'
    whole = plain_ingest_problem("trial balance does not balance: USD", "TB 2025")
    assert whole == 'Worksheet "TB 2025": trial balance does not balance: USD'
    assert plain_ingest_problem("row 7: account code is missing", None) == (
        "row 7: account code is missing"
    )


def test_the_sample_file_reaches_the_queue_with_plain_words(
    ifrs: Taxonomy, rules: ChartRules
) -> None:
    """End to end on the synthetic sample: no raw flag, score or id in the derived fields."""
    fixtures = Path(__file__).parents[2] / "data" / "synthetic"
    tb = load_trial_balance(
        fixtures / "tb_small_usd.csv",
        entity="Sample Trading SAL",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 12, 31),
        options=IngestOptions(currency="USD"),
    ).trial_balance
    proposals = [agent(r.account_code, "sofp.cash_and_cash_equivalents", 0.8) for r in tb.rows]
    session = ReviewSession(tb, triage_all(tb, proposals, rules), ifrs, reviewer="Z", client_id="s")
    for queue_row in build_queue(session, rules, CERTAINTY):
        assert queue_row.certainty == FAIRLY_SURE
        assert queue_row.suggested_by == "Suggested by AI"
        assert "New account" in queue_row.reasons
        for text in queue_row.reasons:
            assert "RULE:" not in text
            assert "sofp." not in text
            assert "0.8" not in text


def test_a_passed_gate_keeps_its_title_and_no_details(ifrs: Taxonomy) -> None:
    passed = GateResult(gate="yoy_changes", passed=True, details=())
    assert plain_gate(passed, ifrs) == ("Large changes since last year are acknowledged", ())
    unknown = GateResult(gate="brand_new_gate", passed=False, details=("something",))
    assert plain_gate(unknown, ifrs) == ("brand_new_gate", ("something",))


def test_the_remaining_flags_and_fallbacks(ifrs: Taxonomy) -> None:
    """Flags produced elsewhere (a stale saved line, the explanation check of step 7) and the
    pass-through for a detail or a rationale this module does not recognise."""
    decision = agent("512", "sofp.cash_and_cash_equivalents", 0.95)
    stale = plain_reason(
        "saved target line 'sofp.gone' is no longer a leaf line of taxonomy 'ifrs_full' version 1",
        decision,
        ifrs,
        CERTAINTY,
    )
    assert (stale.kind, stale.text, stale.pins, stale.hard) == (
        "stale",
        "Last year's line no longer exists",
        True,
        False,
    )
    mismatch = plain_reason(
        "RULE: the explanation does not match this account (class 4 named, the account is class 1)",
        decision,
        ifrs,
        CERTAINTY,
    )
    assert (mismatch.kind, mismatch.hard, mismatch.pins) == ("explanation", True, True)
    assert mismatch.text == "The AI's explanation did not match this account and was hidden"
    for gate, detail in (
        ("mapping_coverage", "something new"),
        ("mappings_final", "something new"),
        ("assets_eq_liabilities_plus_equity", "something new"),
    ):
        (plain,) = plain_gate(GateResult(gate=gate, passed=False, details=(detail,)), ifrs)[1]
        assert plain in ("something new", "The statements do not balance.")
    odd_prior = MappingDecision(
        account=AccountRef(code="512", name="Bank"),
        target_line_id="sofp.cash_and_cash_equivalents",
        confidence=1.0,
        rationale="carried forward",
        source=MappingSource.PRIOR_YEAR,
    )
    assert explanation(odd_prior) is None
    by_rule = MappingDecision.model_validate({**odd_prior.model_dump(), "source": "rule"})
    assert explanation(by_rule) is None
    assert suggested_by(by_rule, "Zeina") == "By the chart of accounts"


# --- the import's problems, grouped (plan of 29 Nov, step 1) -----------------------------------

GROUPED = [
    ("row 7: a parent account with 2 sub-account(s) whose net", "a summary account does not"),
    ("row 4: totals row does not equal the sum of the account rows (x)", "the totals row does"),
    ("row 7: account code is missing", "the account code is missing."),
    ("row 7: account name is missing", "the account name is missing."),
    ("row 7: account code is a number with a fraction, not a whole number", "with decimals"),
    ("row 7: account code is a boolean, not text or a whole number", "not text or a whole"),
    ("row 7: account name contains format character(s) U+202E", "invisible character"),
    ("row 7: currency is missing (no currency column value and no option)", "is missing. Type"),
    ("row 7: currency EUR differs from the file's currency option USD", "does not hold USD"),
    ("row 7: debit: not an amount in format 1,234.50", "the debit is not an amount written"),
    ("row 7: totals credit: not an amount in format 1 234,50", "the total of the credits"),
    ("row 7: credit: more than 2 decimal place(s), the currency's minor unit", "decimal places"),
    ("row 7: balance: a boolean is not an amount", "the balance cannot be read as an amount."),
    ("row 7: duplicate account code in LBP (first on row 3)", "an earlier row (LBP)."),
    ("row 7: looks like a subtotal row; subtotal rows are not supported yet", "a subtotal row."),
    ("row 7: column C: formula has no cached value (the file was saved", "column C holds a"),
    ("row 7: the account code and name are read from one column, but this", "does not start"),
    ("row 7: currency 'XAF' is not supported: its ISO 4217 minor unit", "XAF is not one the"),
    ("trial balance does not balance: LBP (debits and credits differ)", "in LBP."),
    ("more than one totals row (rows 4, 30); which one to check is unclear", "rows 4, 30 each"),
    ("row 4: a totals row cannot be checked in a file with 2 currencies", "several currencies"),
    ("no account rows found below the header", "no accounts were found"),
    ("column E is chosen as the currency, but it holds amounts, not currency codes", "column E"),
]


ROW_8_NOT_AN_AMOUNT = (
    "Row 8: the debit is not an amount written as 1,234.50. If the file writes its amounts "
    "another way, choose how where you choose the file."
)


@pytest.mark.parametrize(("raw", "part"), GROUPED)
def test_every_problem_of_the_import_has_plain_words(raw: str, part: str) -> None:
    (sentence,) = plain_problems((raw,), "TB")
    assert sentence.startswith('Worksheet "TB"'), sentence
    assert part in sentence, sentence
    for word in ("option", "debit:", "credit:", "parent", "header", "ISO", "format "):
        assert word not in sentence.replace("formula", ""), (word, sentence)
    assert forbidden_in(sentence) == [], sentence


def test_problems_of_one_kind_are_one_sentence_naming_their_rows() -> None:
    errors = [f"row {n}: account name is missing" for n in range(5, 20)]  # 15 rows
    errors.insert(3, "row 8: debit: not an amount in format 1,234.50")
    assert plain_problems(errors) == (
        "Rows 5, 6, 7, 8, 9, 10, 11, 12, 13, 14 and 5 more: the account name is missing.",
        ROW_8_NOT_AN_AMOUNT,
    )
    two = ["row 5: account name is missing", "row 6: account name is missing"]
    assert plain_problems(two) == ("Rows 5 and 6: the account name is missing.",)


def test_a_problem_that_is_not_the_imports_own_keeps_its_words() -> None:
    raw = "workbook has 2 sheets that look like a trial balance (A, B); name the sheet to read"
    assert plain_problems([raw]) == (
        "workbook has 2 sheets that look like a trial balance (A, B); choose the worksheet to read",
    )
