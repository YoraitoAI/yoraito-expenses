from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB
from fastapi.testclient import TestClient

from yoraito_expenses.daemon import _policy_from_env, create_app
from yoraito_expenses.events import EventLog
from yoraito_expenses.policy import Policy
from yoraito_expenses.service import ExpenseService

NOV = date(2026, 11, 10)


@pytest.fixture
def msvc(tmp_path):
    return ExpenseService(EventLog(tmp_path / "events.jsonl"), Policy(mileage_rate=D("0.67")), base_currency="USD")


def test_the_amount_is_distance_times_rate_in_exact_decimals(msvc):
    e = msvc.create_mileage(ALICE, "120", NOV, "Office", "Client HQ")
    assert (e["amount"], e["base_amount"], e["currency"], e["vendor"]) == (D("80.40"), D("80.40"), "USD", "Mileage")
    assert e["mileage"] == {"distance": "120", "unit": "km", "rate": "0.67", "origin": "Office",
                            "destination": "Client HQ", "round_trip": False}
    assert e["description"] == "Office to Client HQ: 120 km"


def test_round_trip_doubles_the_distance_and_says_so(msvc):
    e = msvc.create_mileage(ALICE, "12.5", NOV, "A", "B", round_trip=True, purpose="site visit")
    assert e["amount"] == D("16.75") and e["mileage"]["distance"] == "25" and e["mileage"]["round_trip"] is True
    assert e["description"] == "A to B, round trip: 25 km (site visit)"


def test_the_amount_is_rounded_to_the_cent_bankers_style(msvc):
    assert msvc.create_mileage(ALICE, "0.75", NOV, "A", "B")["amount"] == D("0.50")  # 0.5025 -> 0.50


def test_not_set_up_without_a_rate(svc):
    with pytest.raises(ValueError, match="not set up"):
        svc.create_mileage(ALICE, "10", NOV, "A", "B")
    assert svc.all() == {}  # nothing half-recorded


@pytest.mark.parametrize("distance", ["0", "-5", "10000.01", "abc", "nan"])
def test_unreasonable_distances_are_refused(msvc, distance):
    with pytest.raises(ValueError):
        msvc.create_mileage(ALICE, distance, NOV, "A", "B")
    assert msvc.all() == {}


def test_a_trip_needs_both_ends(msvc):
    for origin, dest in (("", "B"), ("A", "  ")):
        with pytest.raises(ValueError, match="started and where it ended"):
            msvc.create_mileage(ALICE, "5", NOV, origin, dest)


def test_a_distance_worth_nothing_is_refused(tmp_path):
    tiny = ExpenseService(EventLog(tmp_path / "e.jsonl"), Policy(mileage_rate=D("0.0001")), base_currency="USD")
    with pytest.raises(ValueError, match="smallest unit"):
        tiny.create_mileage(ALICE, "1", NOV, "A", "B")


def test_a_later_rate_change_never_alters_an_old_claim(tmp_path):
    log = EventLog(tmp_path / "e.jsonl")
    old = ExpenseService(log, Policy(mileage_rate=D("0.50")), base_currency="USD").create_mileage(ALICE, "100", NOV, "A", "B")
    newer = ExpenseService(log, Policy(mileage_rate=D("0.90")), base_currency="USD")
    assert newer.get(old["id"])["amount"] == D("50.00") and newer.get(old["id"])["mileage"]["rate"] == "0.50"


def test_no_receipt_flag_and_normal_approval_routing(msvc):
    big = msvc.create_mileage(ALICE, "1000", NOV, "A", "B")  # 670.00, over the receipt limit and the manager limit
    msvc.submit(ALICE, big["id"])
    got = msvc.get(big["id"])
    assert not any("receipt" in f for f in got["flags"])
    assert got["levels"] == ["manager", "finance"]
    msvc.approve(BOB, big["id"])


def test_the_amount_cannot_be_edited_away_from_the_distance(msvc):
    e = msvc.create_mileage(ALICE, "10", NOV, "A", "B")
    with pytest.raises(ValueError, match="comes from its distance"):
        msvc.update(ALICE, e["id"], amount="999")
    assert msvc.update(ALICE, e["id"], description="new note")["description"] == "new note"  # other edits are fine


def test_a_payment_expense_is_not_a_mileage_claim(msvc):
    assert msvc.create(ALICE, "10", "USD", "V", NOV)["mileage"] is None


def test_api(msvc):
    c = TestClient(create_app(msvc, guard=False))
    h = {"X-Yoraito-User": "alice"}
    assert c.get("/api/config").json()["mileage_rate"] == "0.67" and c.get("/api/config").json()["mileage_unit"] == "km"
    r = c.post("/api/expenses/mileage", headers=h, json={"distance": "100", "date": "2026-11-10", "origin": "A", "destination": "B"})
    assert r.status_code == 200 and r.json()["amount"] == "67.00" and r.json()["status"] == "draft"
    assert c.post("/api/expenses/mileage", headers=h, json={"date": "2026-11-10"}).status_code == 422
    assert c.post("/api/expenses/mileage", headers=h, json={"distance": "-1", "date": "2026-11-10", "origin": "A", "destination": "B"}).status_code == 422


def test_rate_from_the_environment(monkeypatch):
    monkeypatch.delenv("YORAITO_MILEAGE_RATE", raising=False)
    assert _policy_from_env().mileage_rate == 0
    monkeypatch.setenv("YORAITO_MILEAGE_RATE", "0.67")
    monkeypatch.setenv("YORAITO_MILEAGE_UNIT", "mi")
    p = _policy_from_env()
    assert (p.mileage_rate, p.mileage_unit) == (D("0.67"), "mi")
    for bad in ("lots", "-1"):
        monkeypatch.setenv("YORAITO_MILEAGE_RATE", bad)
        with pytest.raises(SystemExit):
            _policy_from_env()
