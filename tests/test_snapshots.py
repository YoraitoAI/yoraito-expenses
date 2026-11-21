from datetime import date

from conftest import ALICE, BOB
from yoraito_core.storage import SnapshotStore

from yoraito_expenses import snapshots


def test_snapshots_are_queryable_and_idempotent(svc, tmp_path):
    eid = svc.create(ALICE, "100", "USD", "Cafe", date(2026, 11, 1))["id"]
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid, "fine")
    store = SnapshotStore(tmp_path / "storage")
    first = snapshots.sync(store, "t1", svc.log.read())
    assert first["expenses"][1] is True
    assert snapshots.sync(store, "t1", svc.log.read())["expenses"][1] is False  # unchanged: no new snapshot
    table = store.sql("t1", "select status, base_amount from expenses")
    assert table.to_pylist()[0]["status"] == "approved"
    assert store.sql("t1", "select approver_id from expense_approvals").to_pylist() == [{"approver_id": "bob"}]


def test_rejected_expense_is_recorded_as_a_rejection(svc, tmp_path):
    from conftest import CAROL

    eid = svc.create(ALICE, "600", "USD", "Hotel", date(2026, 11, 1))["id"]
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid)
    svc.reject(CAROL, eid, "no receipt")
    store = SnapshotStore(tmp_path / "storage")
    snapshots.sync(store, "t1", svc.log.read())
    rows = store.sql("t1", "select status, approver_id, comment from expense_approvals order by level").to_pylist()
    assert [r["status"] for r in rows] == ["approved", "rejected"]
    assert rows[1]["approver_id"] == "carol" and rows[1]["comment"] == "no receipt"


def test_foreign_currency_keeps_rate_and_base_amount_in_the_dataset(svc, tmp_path):
    svc.create(ALICE, "100", "EUR", "Hotel", date(2026, 11, 1), fx_rate="1.0825")
    store = SnapshotStore(tmp_path / "storage")
    snapshots.sync(store, "t1", svc.log.read())
    row = store.sql("t1", "select currency, amount, fx_rate, base_amount, base_currency from expenses").to_pylist()[0]
    assert (row["currency"], str(row["amount"]), str(row["base_amount"]), row["base_currency"]) == (
        "EUR", "100.0000", "108.2500", "USD")
