"""Unit tests for saved per-client mappings: the models, the file store and the save step."""

import os
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from auditor_ai.config import get_settings
from auditor_ai.domain import (
    AccountRef,
    MappingDecision,
    MappingSource,
    MappingStatus,
    TrialBalance,
    TrialBalanceRow,
)
from auditor_ai.mapping import (
    Approval,
    BalanceSide,
    ClientMappings,
    MappingStore,
    SavedMapping,
    SavedMappingsError,
    save_final_mappings,
)
from auditor_ai.mapping.saved import balance_side, entries_digest, from_yaml, to_yaml
from auditor_ai.taxonomy import Taxonomy

D = Decimal
APPROVED_AT = "2026-03-01T10:00:00+02:00"
APPROVAL = Approval.model_validate({"by": "Fixture Author", "at": APPROVED_AT})


def entry(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "account_code": "512",
        "account_name": "Bank",
        "target_line_id": "sofp.cash_and_cash_equivalents",
        "balance_side": "debit",
        "status_at_release": "approved",
        "source_at_release": "human",
        "approved_by": "Fixture Author",
        "approved_at": APPROVED_AT,
    }
    data.update(overrides)
    return data


def saved(*entries: dict[str, Any]) -> list[SavedMapping]:
    return [SavedMapping.model_validate(e) for e in entries]


def client_set(
    ifrs: Taxonomy, *entries: dict[str, Any], client_id: str = "demo_sal"
) -> ClientMappings:
    return ClientMappings.create(client_id, ifrs, date(2024, 12, 31), saved(*entries))


# --- SavedMapping -------------------------------------------------------------------


def test_saved_mapping_validates() -> None:
    model = SavedMapping.model_validate(entry())
    assert model.balance_side is BalanceSide.DEBIT
    assert model.status_at_release is MappingStatus.APPROVED
    assert model.source_at_release is MappingSource.HUMAN
    assert model.approved_at == datetime(2026, 3, 1, 10, tzinfo=timezone(timedelta(hours=2)))


@pytest.mark.parametrize(
    ("overrides", "yaml_type"),
    [
        ({"account_code": 512}, "int"),
        ({"approved_at": datetime(2026, 3, 1, 10, tzinfo=UTC)}, "datetime"),
        ({"account_name": 5.0}, "float"),
    ],
)
def test_unquoted_scalars_are_rejected_not_coerced(
    overrides: dict[str, Any], yaml_type: str
) -> None:
    with pytest.raises(
        ValidationError, match=f"must be a quoted string in the YAML file, got {yaml_type}"
    ):
        SavedMapping.model_validate(entry(**overrides))


def test_naive_approved_at_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must carry a timezone"):
        SavedMapping.model_validate(entry(approved_at="2026-03-01T10:00:00"))


@pytest.mark.parametrize("status", ["proposed", "needs_review", "rejected"])
def test_non_final_status_is_rejected(status: str) -> None:
    with pytest.raises(ValidationError, match="status_at_release must be final"):
        SavedMapping.model_validate(entry(status_at_release=status))


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(ValidationError, match=r"Extra inputs"):
        SavedMapping.model_validate(entry(amount="100.00"))


# --- ClientMappings -----------------------------------------------------------------


def test_create_sorts_entries_and_computes_the_version(ifrs: Taxonomy) -> None:
    model = client_set(ifrs, entry(account_code="701"), entry(account_code="101"))
    assert [e.account_code for e in model.entries] == ["101", "701"]
    assert model.version == entries_digest(model.entries)
    assert model.taxonomy_framework == ifrs.framework
    assert model.taxonomy_version == ifrs.version
    assert model.period_end == date(2024, 12, 31)
    assert set(model.by_code()) == {"101", "701"}


def test_version_does_not_depend_on_entry_order() -> None:
    a, b = saved(entry(account_code="101"), entry(account_code="701"))
    assert entries_digest([a, b]) == entries_digest([b, a])


def test_version_changes_when_any_field_changes() -> None:
    (base,) = saved(entry())
    for field, value in [
        ("account_name", "Bank USD"),
        ("target_line_id", "sofp.inventories"),
        ("balance_side", "credit"),
        ("approved_by", "Someone Else"),
    ]:
        (changed,) = saved(entry(**{field: value}))
        assert entries_digest([changed]) != entries_digest([base]), field


def test_version_mismatch_is_rejected(ifrs: Taxonomy) -> None:
    model = client_set(ifrs, entry())
    data = model.model_dump(mode="json")
    data["entries"][0]["account_name"] = "Edited by hand"
    with pytest.raises(ValidationError, match="does not match the entries"):
        ClientMappings.model_validate(data)


def test_duplicate_codes_are_rejected_by_position(ifrs: Taxonomy) -> None:
    with pytest.raises(ValidationError, match="positions 0, 1 share an account code"):
        client_set(ifrs, entry(), entry(account_name="Bank again"))


def test_empty_set_is_rejected(ifrs: Taxonomy) -> None:
    with pytest.raises(ValidationError, match="at least 1"):
        client_set(ifrs)


@pytest.mark.parametrize("client_id", ["", "Demo", "a/b", "..", "a.b", "a b", "x" * 65, "-x"])
def test_bad_client_ids_are_rejected(ifrs: Taxonomy, client_id: str) -> None:
    with pytest.raises(ValidationError, match="client_id"):
        client_set(ifrs, entry(), client_id=client_id)


def test_unsupported_schema_version_is_rejected(ifrs: Taxonomy) -> None:
    data = client_set(ifrs, entry()).model_dump(mode="json")
    data["schema_version"] = 2
    with pytest.raises(ValidationError, match="schema_version"):
        ClientMappings.model_validate(data)


# --- YAML round trip ----------------------------------------------------------------


def test_yaml_round_trip_is_exact(ifrs: Taxonomy) -> None:
    model = client_set(ifrs, entry(account_name="بنك - Banque"), entry(account_code="0401"))
    text = to_yaml(model)
    assert from_yaml(text, "test") == model
    assert text.startswith("# Final mappings of client 'demo_sal'")
    assert "CONFIDENTIAL" in text


def test_yaml_quotes_every_string(ifrs: Taxonomy) -> None:
    text = to_yaml(client_set(ifrs, entry(account_code="0401")))
    for raw in ("0401", "2024-12-31", "debit", APPROVED_AT, "demo_sal"):
        assert f'"{raw}"' in text, raw
    # A plain safe_load gets the same text back: no scalar is re-typed on read.
    data = yaml.safe_load(text)
    assert data["entries"][0]["account_code"] == "0401"
    assert data["period_end"] == "2024-12-31"
    assert data["schema_version"] == 1


def test_invalid_yaml_names_the_source() -> None:
    with pytest.raises(SavedMappingsError, match=r"^broken\.yaml: invalid YAML"):
        from_yaml("entries: [", "broken.yaml")


def test_duplicate_yaml_key_is_rejected() -> None:
    with pytest.raises(SavedMappingsError, match="duplicate key"):
        from_yaml('client_id: "a"\nclient_id: "b"\n', "dup.yaml")


def test_non_mapping_top_level_is_rejected() -> None:
    with pytest.raises(SavedMappingsError, match="top level must be a mapping, got list"):
        from_yaml("- 1\n", "list.yaml")


def test_validation_errors_name_fields_not_values(ifrs: Taxonomy) -> None:
    data = client_set(ifrs, entry()).model_dump(mode="json")
    data["entries"][0]["account_name"] = 123  # a secret-looking value
    text = yaml.safe_dump(data)
    with pytest.raises(SavedMappingsError) as exc_info:
        from_yaml(text, "f.yaml")
    message = str(exc_info.value)
    assert "entries.0.account_name" in message
    assert "123" not in message


# --- MappingStore -------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> MappingStore:
    return MappingStore(root=tmp_path / "mappings")


def test_store_from_settings_uses_the_private_data_dir() -> None:
    assert MappingStore.from_settings().root == get_settings().private_data_dir / "mappings"


def test_save_and_load_round_trip(store: MappingStore, ifrs: Taxonomy) -> None:
    model = client_set(ifrs, entry())
    path = store.save(model)
    assert path == store.root / "demo_sal" / "2024-12-31.yaml"
    assert path.is_file()
    assert store.load("demo_sal", date(2024, 12, 31)) == model
    assert store.periods("demo_sal") == [date(2024, 12, 31)]
    assert [p.name for p in path.parent.iterdir()] == ["2024-12-31.yaml"], "no temp file left"


def test_save_refuses_to_overwrite(store: MappingStore, ifrs: Taxonomy) -> None:
    store.save(client_set(ifrs, entry()))
    with pytest.raises(
        SavedMappingsError, match="already exists; saved mappings are never overwritten"
    ):
        store.save(client_set(ifrs, entry(account_name="Changed")))
    assert store.load("demo_sal", date(2024, 12, 31)).entries[0].account_name == "Bank"


def test_failed_write_leaves_no_temp_file(
    store: MappingStore, ifrs: Taxonomy, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        store.save(client_set(ifrs, entry()))
    assert list((store.root / "demo_sal").iterdir()) == []


def test_load_latest_picks_the_highest_period_end(store: MappingStore, ifrs: Taxonomy) -> None:
    assert store.load_latest("demo_sal") is None
    for year in (2023, 2025, 2024):
        store.save(ClientMappings.create("demo_sal", ifrs, date(year, 12, 31), saved(entry())))
    latest = store.load_latest("demo_sal")
    assert latest is not None
    assert latest.period_end == date(2025, 12, 31)
    assert store.periods("demo_sal") == [date(2023, 12, 31), date(2024, 12, 31), date(2025, 12, 31)]


@pytest.mark.parametrize("name", ["notes.txt", "2024-13-45.yaml"])
def test_stray_file_in_a_client_folder_is_an_error(
    store: MappingStore, ifrs: Taxonomy, name: str
) -> None:
    store.save(client_set(ifrs, entry()))
    (store.root / "demo_sal" / name).write_text("x", encoding="utf-8")
    with pytest.raises(SavedMappingsError, match=rf"{name}: unexpected file"):
        store.periods("demo_sal")


def test_missing_file_is_an_error_naming_the_path(store: MappingStore) -> None:
    with pytest.raises(SavedMappingsError, match=r"cannot read .*2024-12-31\.yaml"):
        store.load("demo_sal", date(2024, 12, 31))


def test_file_at_the_wrong_path_is_refused(store: MappingStore, ifrs: Taxonomy) -> None:
    model = client_set(ifrs, entry())
    target = store.path_for("other_sal", date(2024, 12, 31))
    target.parent.mkdir(parents=True)
    target.write_text(to_yaml(model), encoding="utf-8")
    with pytest.raises(SavedMappingsError, match="does not belong at this path"):
        store.load("other_sal", date(2024, 12, 31))


def test_edited_file_fails_to_load(store: MappingStore, ifrs: Taxonomy) -> None:
    path = store.save(client_set(ifrs, entry()))
    path.write_text(
        path.read_text(encoding="utf-8").replace('"Bank"', '"Edited"'), encoding="utf-8"
    )
    with pytest.raises(SavedMappingsError, match="does not match the entries"):
        store.load("demo_sal", date(2024, 12, 31))


@pytest.mark.parametrize("client_id", ["../escape", "a/b", "..", "Demo", ""])
def test_client_id_cannot_escape_the_root(store: MappingStore, client_id: str) -> None:
    with pytest.raises(SavedMappingsError, match="invalid client id"):
        store.path_for(client_id, date(2024, 12, 31))
    with pytest.raises(SavedMappingsError, match="invalid client id"):
        store.periods(client_id)


# --- save_final_mappings ------------------------------------------------------------


def decision(code: str, line: str, status: MappingStatus, source: MappingSource) -> MappingDecision:
    return MappingDecision(
        account=AccountRef(code=code, name=f"account {code}"),
        target_line_id=line,
        confidence=1.0,
        rationale="test",
        source=source,
        status=status,
    )


def test_save_final_mappings_records_each_account(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy
) -> None:
    decisions = [
        decision(code, line, MappingStatus.AUTO_PASSED, MappingSource.AGENT)
        if code == "512"
        else decision(code, line, MappingStatus.APPROVED, MappingSource.HUMAN)
        for code, line in sample_truth.items()
    ]
    model = save_final_mappings(decisions, sample_tb, "sample_sal", ifrs, APPROVAL)
    by_code = model.by_code()
    assert set(by_code) == set(sample_truth)
    assert model.period_end == sample_tb.period_end
    bank = by_code["512"]
    assert bank.status_at_release is MappingStatus.AUTO_PASSED
    assert bank.source_at_release is MappingSource.AGENT
    assert bank.balance_side is BalanceSide.DEBIT
    assert bank.account_name == "account 512"
    assert bank.approved_by == "Fixture Author"
    assert bank.approved_at == APPROVAL.at
    assert by_code["101"].balance_side is BalanceSide.CREDIT  # share capital
    assert by_code["101"].status_at_release is MappingStatus.APPROVED
    assert model.version == entries_digest(model.entries)


@pytest.mark.parametrize(
    "status", [MappingStatus.PROPOSED, MappingStatus.NEEDS_REVIEW, MappingStatus.REJECTED]
)
def test_a_non_final_decision_refuses_the_whole_save(
    sample_tb: TrialBalance, sample_truth: dict[str, str], ifrs: Taxonomy, status: MappingStatus
) -> None:
    decisions = [
        decision(
            code, line, status if code == "641" else MappingStatus.APPROVED, MappingSource.HUMAN
        )
        for code, line in sample_truth.items()
    ]
    position = list(sample_truth).index("641")
    with pytest.raises(
        SavedMappingsError, match=f"1 of {len(decisions)} decisions are not final .*{position}"
    ):
        save_final_mappings(decisions, sample_tb, "sample_sal", ifrs, APPROVAL)


def test_duplicate_decisions_refuse_the_save(sample_tb: TrialBalance, ifrs: Taxonomy) -> None:
    d = decision(
        "512", "sofp.cash_and_cash_equivalents", MappingStatus.APPROVED, MappingSource.HUMAN
    )
    with pytest.raises(SavedMappingsError, match="positions 0, 1 share an account code"):
        save_final_mappings([d, d], sample_tb, "sample_sal", ifrs, APPROVAL)


def test_decision_for_an_account_not_in_the_tb_refuses_the_save(
    sample_tb: TrialBalance, ifrs: Taxonomy
) -> None:
    d = decision(
        "999", "sofp.cash_and_cash_equivalents", MappingStatus.APPROVED, MappingSource.HUMAN
    )
    with pytest.raises(
        SavedMappingsError, match=r"positions 0 are for accounts that are not in the trial balance"
    ):
        save_final_mappings([d], sample_tb, "sample_sal", ifrs, APPROVAL)


def test_error_messages_carry_no_account_names(sample_tb: TrialBalance, ifrs: Taxonomy) -> None:
    d = MappingDecision(
        account=AccountRef(code="999", name="Secret Client Account"),
        target_line_id="sofp.cash_and_cash_equivalents",
        confidence=1.0,
        rationale="test",
        source=MappingSource.HUMAN,
        status=MappingStatus.NEEDS_REVIEW,
    )
    for bad in ([d], [d, d]):
        with pytest.raises(SavedMappingsError) as exc_info:
            save_final_mappings(bad, sample_tb, "sample_sal", ifrs, APPROVAL)
        assert "Secret" not in str(exc_info.value)
        assert "999" not in str(exc_info.value)


def test_mixed_currency_account_records_its_side(ifrs: Taxonomy) -> None:
    rows = (
        TrialBalanceRow(
            account_code="512", account_name="Bank", debit=D(100), credit=D(0), currency="USD"
        ),
        TrialBalanceRow(
            account_code="101", account_name="Capital", debit=D(0), credit=D(100), currency="USD"
        ),
        TrialBalanceRow(
            account_code="512", account_name="Bank", debit=D(0), credit=D(5), currency="LBP"
        ),
        TrialBalanceRow(
            account_code="401", account_name="Supplier", debit=D(5), credit=D(0), currency="LBP"
        ),
    )
    tb = TrialBalance(
        entity="Dual SAL", period_start=date(2025, 1, 1), period_end=date(2025, 12, 31), rows=rows
    )
    decisions = [
        decision(
            "512", "sofp.cash_and_cash_equivalents", MappingStatus.APPROVED, MappingSource.HUMAN
        ),
        decision("101", "sofp.issued_capital", MappingStatus.APPROVED, MappingSource.HUMAN),
        decision(
            "401",
            "sofp.trade_and_other_current_payables",
            MappingStatus.APPROVED,
            MappingSource.HUMAN,
        ),
    ]
    model = save_final_mappings(decisions, tb, "dual_sal", ifrs, APPROVAL)
    assert model.by_code()["512"].balance_side is BalanceSide.MIXED


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([(D(10), D(0))], BalanceSide.DEBIT),
        ([(D(0), D(10))], BalanceSide.CREDIT),
        ([(D(0), D(0))], BalanceSide.ZERO),
        ([(D(7), D(7))], BalanceSide.ZERO),
        ([(D(10), D(0)), (D(3), D(0))], BalanceSide.DEBIT),
        ([(D(10), D(0)), (D(0), D(0))], BalanceSide.DEBIT),
        ([(D(10), D(0)), (D(0), D(3))], BalanceSide.MIXED),
    ],
)
def test_balance_side(rows: list[tuple[Decimal, Decimal]], expected: BalanceSide) -> None:
    assert balance_side(rows) is expected
