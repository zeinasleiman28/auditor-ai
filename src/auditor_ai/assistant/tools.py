"""The lookups the assistant may make. Every one is read-only and deterministic.

A lookup takes the ``Engagement`` snapshot and returns figures computed here, in ``Decimal``,
by the same code that builds the statements. The model chooses which lookup to make and writes
sentences about what came back; it adds, subtracts and rounds nothing.

Nothing in this module writes. Changing a statement line, approving, acknowledging a change
and signing off stay with the accountant: those names are listed in ``ACCOUNTANT_ONLY`` so
that a request for one is refused with the reason, and logged, instead of being unknown.

Amounts leave as text (``format(amount, "f")``). Account names are trial balance content and
therefore untrusted (principle 7): they travel as data inside the result and are never
interpreted here.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from auditor_ai.assistant.engagement import Engagement
from auditor_ai.domain import MappingDecision, MappingStatus
from auditor_ai.statements import FinancialStatements, presented_by_account
from auditor_ai.taxonomy import Sign

ZERO = Decimal(0)
CENT = Decimal("0.01")
HUNDRED = Decimal(100)
MOST_ROWS = 12
"""Rows a lookup returns at most, largest first: enough to answer, small enough to read."""

ACCOUNTANT_ONLY = frozenset(
    {
        "change_mapping",
        "approve_mapping",
        "reject_mapping",
        "acknowledge_change",
        "sign_off",
        "edit_trial_balance",
        "delete_engagement",
    }
)
ACCOUNTANT_ONLY_MESSAGE = (
    "Only the accountant can change, approve or sign anything. Nothing was changed."
)
NOT_READY = "This period's statements are not ready yet: a check before sign-off is not OK."
NO_COMPARATIVE = (
    "There is no signed earlier period that can be compared line for line with this one."
)
TB_LEVEL_ONLY = (
    "These tests read account balances from the trial balance only. "
    "No journal entry or transaction was tested."
)
STATUS_WORDS = {
    MappingStatus.PROPOSED: "to check",
    MappingStatus.NEEDS_REVIEW: "to check",
    MappingStatus.AUTO_PASSED: "accepted automatically",
    MappingStatus.APPROVED: "approved by the accountant",
    MappingStatus.REJECTED: "rejected by the accountant",
}


def money(amount: Decimal) -> str:
    return format(amount, "f")


@dataclass(frozen=True)
class Table:
    """A lookup's figures as the page shows them: a title, column headings and text cells."""

    title: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class ToolResult:
    status: Literal["ok", "unavailable", "refused"]
    data: Mapping[str, Any] = field(default_factory=dict)
    """What the model is given. Every amount is text."""
    message: str = ""
    """Why there are no figures, in accounting words."""
    table: Table | None = None


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    """What was done, as the page says it."""
    description: str
    """What the model is told the lookup returns and when to use it."""
    run: Callable[[Engagement, Mapping[str, str]], ToolResult]
    words: tuple[str, ...] = ()
    """Words of a question this lookup answers on its own, with no argument: what is looked
    up when no AI is there to choose."""


def _unavailable(message: str) -> ToolResult:
    return ToolResult("unavailable", {"unavailable": message}, message)


def _refused(message: str) -> ToolResult:
    return ToolResult("refused", {"refused": message}, message)


# --- compare_periods -----------------------------------------------------------------------------


def _percent(change: Decimal, before: Decimal) -> str:
    if before == ZERO:
        return ""
    return money((change / abs(before) * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP))


def _moves(
    engagement: Engagement, fs: FinancialStatements, before: FinancialStatements
) -> list[dict[str, str]]:
    """Every leaf line and computed figure of either period with both amounts and the change.
    A line one period lacks counts as nil there, and has no percentage."""
    lines, figures = engagement.taxonomy.lines_by_id(), engagement.taxonomy.computed_by_id()
    now = {i: line.amount for i, line in fs.lines_by_id().items() if lines[i].sign is not None}
    was = {
        i: line.amount
        for i, line in before.lines_by_id().items()
        if i in lines and lines[i].sign is not None
    }
    now |= {i: figure.amount for i, figure in fs.figures_by_id().items()}
    was |= {i: f.amount for i, f in before.figures_by_id().items() if i in figures}
    titles = {i: lines[i].title if i in lines else figures[i].title for i in now | was}
    rows = []
    for item_id in now | was:
        current, earlier = now.get(item_id), was.get(item_id)
        change = (current or ZERO) - (earlier or ZERO)
        rows.append(
            {
                "line_id": item_id,
                "line": titles[item_id],
                "this_period": "" if current is None else money(current),
                "last_period": "" if earlier is None else money(earlier),
                "change": money(change),
                "change_percent": _percent(change, earlier or ZERO),
            }
        )
    return sorted(rows, key=lambda r: (-abs(Decimal(r["change"])), r["line_id"]))


def compare_periods(engagement: Engagement, arguments: Mapping[str, str]) -> ToolResult:
    fs, before = engagement.statements, engagement.comparative
    if fs is None:
        return _unavailable(NOT_READY)
    if before is None:
        return _unavailable(NO_COMPARATIVE)
    rows = _moves(engagement, fs, before)
    wanted = arguments.get("line_id", "")
    if wanted:
        rows = [row for row in rows if row["line_id"] == wanted]
        if not rows:
            return _refused("Neither period has that statement line.")
    shown = rows[:MOST_ROWS]
    periods = {"this_period_ends": fs.period_end.isoformat()}
    periods["last_period_ends"] = before.period_end.isoformat()
    return ToolResult(
        "ok",
        {**periods, "currency": fs.currency, "lines_largest_change_first": shown},
        table=Table(
            f"This period and the last signed period, largest change first ({fs.currency})",
            ("Statement line", periods["this_period_ends"], periods["last_period_ends"], "Change"),
            tuple(
                (
                    row["line"],
                    row["this_period"],
                    row["last_period"],
                    row["change"]
                    + (f" ({row['change_percent']}%)" if row["change_percent"] else ""),
                )
                for row in shown
            ),
        ),
    )


# --- line_accounts -------------------------------------------------------------------------------


def line_accounts(engagement: Engagement, arguments: Mapping[str, str]) -> ToolResult:
    """The accounts behind one statement line this period, as the line presents them. Works
    before the statements are ready too: it reads the decisions as they stand."""
    line_id = arguments.get("line_id", "")
    lines = engagement.taxonomy.lines_by_id()
    if line_id not in lines:
        return _refused("That is not a statement line. Use a line_id from another lookup.")
    leaves = set(engagement.taxonomy.expand(line_id))
    chosen = [d for d in engagement.decisions if d.target_line_id in leaves]
    presented = presented_by_account(engagement.tb, chosen, engagement.taxonomy)
    accounts = sorted(
        (
            {
                "code": d.account.code,
                "account": d.account.name,
                "amount": money(presented[d.account.code]),
            }
            for d in chosen
        ),
        key=lambda a: (-abs(Decimal(a["amount"])), a["code"]),
    )
    title = lines[line_id].title
    return ToolResult(
        "ok",
        {"line_id": line_id, "line": title, "accounts_largest_first": accounts[:MOST_ROWS]},
        table=Table(
            f"Accounts in {title}, this period",
            ("Code", "Account", "Amount"),
            tuple((a["code"], a["account"], a["amount"]) for a in accounts[:MOST_ROWS]),
        ),
    )


# --- checks --------------------------------------------------------------------------------------


def checks(engagement: Engagement, arguments: Mapping[str, str]) -> ToolResult:
    """The checks every release must pass, each OK or not, with the reasons when not."""
    found: list[tuple[str, str, tuple[str, ...]]] = []
    for result in engagement.release.report.results:
        title, details = engagement.gate_words(result)
        found.append((title, "OK" if result.passed else "not OK yet", details))
    return ToolResult(
        "ok",
        {
            "ready_for_sign_off": engagement.release.ready_for_sign_off,
            "checks": [
                {"check": title, "result": result, "details": list(details)}
                for title, result, details in found
            ],
        },
        table=Table(
            "Checks before sign-off",
            ("Check", "Result", "Details"),
            tuple((title, result, "; ".join(details)) for title, result, details in found),
        ),
    )


# --- unusual_balances ----------------------------------------------------------------------------


def _net_by_account(engagement: Engagement) -> dict[str, tuple[str, Decimal]]:
    nets: dict[str, tuple[str, Decimal]] = {}
    for row in engagement.tb.rows:
        name, net = nets.get(row.account_code, (row.account_name, ZERO))
        nets[row.account_code] = (name, net + row.debit - row.credit)
    return nets


def _findings(
    engagement: Engagement, code: str, net: Decimal, decision: MappingDecision | None, base: Decimal
) -> list[str]:
    """What a deterministic test found for one account. Each is a reason to look, not a
    conclusion."""
    found = []
    if decision is None:
        return ["has no statement line yet"]
    line = engagement.taxonomy.lines_by_id().get(decision.target_line_id)
    if line is not None and line.sign is not None:
        opposite = (line.sign is Sign.DEBIT and net < 0) or (line.sign is Sign.CREDIT and net > 0)
        if opposite:
            found.append("balance is on the opposite side to its statement line")
        found += [
            f"breaks a chart rule: {engagement.rule_words(violation)}"
            for violation in engagement.rules.violations(code, decision.target_line_id)
        ]
    if base > 0 and abs(net) / base >= engagement.material_share:
        share = (abs(net) / base * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)
        found.append(f"large balance: {money(share)}% of total debits")
    if decision.status is MappingStatus.REJECTED:
        found.append("its statement line was rejected and not replaced")
    return found


def unusual_balances(engagement: Engagement, arguments: Mapping[str, str]) -> ToolResult:
    """Deterministic tests on the trial balance: accounts on the unusual side, large balances,
    broken chart rules, accounts without a line, and lines that moved more than the firm's
    threshold since the last signed period."""
    nets = _net_by_account(engagement)
    decisions = {d.account.code: d for d in engagement.decisions}
    base = sum((row.debit for row in engagement.tb.rows), ZERO)
    picked: list[tuple[str, str, str, list[str]]] = []
    for code, (name, net) in nets.items():
        found = _findings(engagement, code, net, decisions.get(code), base)
        if found:
            picked.append((code, name, f"{'Dr' if net >= 0 else 'Cr'} {money(abs(net))}", found))
    picked.sort(key=lambda account: (-len(account[3]), account[0]))
    moved = []
    fs, before = engagement.statements, engagement.comparative
    if fs is not None and before is not None:
        for row in _moves(engagement, fs, before):
            share = row["change_percent"]
            appeared = not row["this_period"] or not row["last_period"]
            large = bool(share) and abs(Decimal(share)) > engagement.yoy_threshold * HUNDRED
            if (appeared or large) and row["line_id"] in engagement.taxonomy.lines_by_id():
                moved.append(row)
    table_rows = [(code, name, balance, "; ".join(found)) for code, name, balance, found in picked]
    table_rows += [
        (
            "",
            row["line"],
            row["this_period"],
            f"changed by {row['change']}"
            + (f" ({row['change_percent']}%)" if row["change_percent"] else "")
            + " since the last signed period",
        )
        for row in moved[:MOST_ROWS]
    ]
    return ToolResult(
        "ok",
        {
            "scope": TB_LEVEL_ONLY,
            "accounts_to_look_at": [
                {"code": code, "account": name, "balance": balance, "findings": found}
                for code, name, balance, found in picked[:MOST_ROWS]
            ],
            "lines_with_a_large_change": moved[:MOST_ROWS],
        },
        table=Table(
            "Balances a deterministic test picked out",
            ("Code", "Account or line", "Balance", "Why it was picked out"),
            tuple(table_rows[: 2 * MOST_ROWS]),
        ),
    )


# --- account_mapping -----------------------------------------------------------------------------


def account_mapping(engagement: Engagement, arguments: Mapping[str, str]) -> ToolResult:
    """Where one account goes, who or what suggested it, and why it needs a check."""
    code = arguments.get("code", "")
    nets = _net_by_account(engagement)
    if code not in nets:
        return _refused("The trial balance has no account with that code.")
    name, net = nets[code]
    decision = next((d for d in engagement.decisions if d.account.code == code), None)
    side = "Dr" if net >= 0 else "Cr"
    data: dict[str, Any] = {"code": code, "account": name, "balance": f"{side} {money(abs(net))}"}
    if decision is None:
        data |= {"statement_line": "", "state": "no statement line yet"}
    else:
        line = engagement.taxonomy.lines_by_id().get(decision.target_line_id)
        data |= {
            "line_id": decision.target_line_id,
            "statement_line": line.title if line is not None else "",
            "state": STATUS_WORDS[decision.status],
            **engagement.account_words(decision),
        }
    return ToolResult(
        "ok",
        data,
        table=Table(
            f"Account {code}",
            ("Code", "Account", "Balance", "Goes to", "State"),
            ((code, name, data["balance"], data["statement_line"], data["state"]),),
        ),
    )


TOOLS: Mapping[str, Tool] = {
    tool.name: tool
    for tool in (
        Tool(
            "compare_periods",
            "Compared this period with the last signed period",
            "Every statement line and computed figure with this period's amount, the last "
            "signed period's amount, the change and the change in percent, largest change "
            "first. Optional argument line_id narrows it to one line.",
            compare_periods,
        ),
        Tool(
            "line_accounts",
            "Looked at the accounts in a statement line",
            "The trial balance accounts that make up one statement line this period, largest "
            "first. Argument line_id is required.",
            line_accounts,
        ),
        Tool(
            "checks",
            "Read the checks before sign-off",
            "The checks that must be OK before sign-off, each OK or not, with reasons.",
            checks,
            ("check", "sign-off", "sign off"),
        ),
        Tool(
            "unusual_balances",
            "Ran the balance tests on the trial balance",
            "Deterministic tests at trial balance level: accounts on the opposite side to "
            "their line, large balances, broken chart rules, accounts without a line, and "
            "lines with a large change since the last signed period. No argument.",
            unusual_balances,
            ("unusual", "balance"),
        ),
        Tool(
            "account_mapping",
            "Looked up where an account goes",
            "The statement line one account goes to, what suggested it, its state and the "
            "reasons it needs a check. Argument code is required.",
            account_mapping,
        ),
    )
}
