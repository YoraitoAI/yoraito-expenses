"""Trips: approved before spending, expenses linked under strict rules, budgets flagged, and visible only to the right people."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import policy as pol
from yoraito_expenses import trips
from yoraito_expenses.daemon import create_app
from yoraito_expenses.states import TransitionError

START, END = date(2026, 12, 1), date(2026, 12, 5)


def trip(svc, who=ALICE, budget="1000", **kw):
    return svc.request_trip(who, kw.pop("name", "Berlin conference"), "Berlin", START, END, kw.pop("purpose", "talk"), budget)["trip_id"]


def approved(svc, **kw):
    t = trip(svc, **kw)
    svc.decide_trip(BOB, t, True)
    return t


def expense(svc, t, amount="100", on=date(2026, 12, 2), who=ALICE, **kw):
    return svc.create(who, amount, "USD", "Hotel", on, trip_id=t, receipt_sha256=uuid.uuid4().hex * 2, **kw)["id"]  # a different receipt each time (the same one is a duplicate)


# ── requesting and deciding ──

def test_a_trip_is_requested_with_validation(svc):
    t = svc.request_trip(ALICE, " Berlin ", " Berlin ", START, END, "talk", "1500.5")
    assert t["name"] == "Berlin" and t["status"] == "requested" and t["budget"] == "1500.50" and t["owner"] == "alice"
    for args, word in [(("", "x", START, END), "name and a destination"), (("a", "b", END, START), "ends before"),
                       (("a", "b", START, date(2027, 6, 1)), "at most 90 days"), (("x" * 81, "b", START, END), "80 characters")]:
        with pytest.raises(ValueError, match=word):
            svc.request_trip(ALICE, *args)
    for bad in ("0", "-5"):
        with pytest.raises(ValueError, match="more than zero"):
            svc.request_trip(ALICE, "a", "b", START, END, "", bad)
    assert svc.request_trip(ALICE, "a", "b", START, END)["budget"] is None


def test_only_someone_else_with_an_approving_role_decides_and_only_once(svc):
    t = trip(svc)
    with pytest.raises(pol.PolicyError, match="only a manager"):
        svc.decide_trip(ALICE, t, True)
    own = trip(svc, who=BOB)
    with pytest.raises(pol.PolicyError, match="own trip"):
        svc.decide_trip(BOB, own, True)
    assert svc.decide_trip(CAROL, own, True)["status"] == "approved"
    assert svc.decide_trip(BOB, t, True)["decided_by"] == "bob"
    with pytest.raises(TransitionError, match="already approved"):
        svc.decide_trip(BOB, t, False, "changed my mind")


def test_a_rejection_needs_a_reason_and_stops_expenses(svc):
    t = trip(svc)
    with pytest.raises(ValueError, match="reason"):
        svc.decide_trip(BOB, t, False, "  ")
    assert svc.decide_trip(BOB, t, False, "no budget this quarter")["decision_comment"] == "no budget this quarter"
    with pytest.raises(ValueError, match="approved trip"):
        expense(svc, t)


def test_cancelling_is_for_the_traveller_and_blocked_while_expenses_are_on_it(svc):
    t = approved(svc)
    with pytest.raises(pol.PolicyError):
        svc.cancel_trip(CAROL, t)
    e = expense(svc, t)
    with pytest.raises(ValueError, match="still on this trip"):
        svc.cancel_trip(ALICE, t)
    svc.void(ALICE, e)
    assert svc.cancel_trip(ALICE, t)["status"] == "cancelled"
    with pytest.raises(TransitionError):
        svc.cancel_trip(ALICE, t)


# ── expenses on a trip ──

def test_an_expense_goes_only_on_your_own_approved_trip_within_a_week_of_it(svc):
    t = approved(svc)
    assert svc.get(expense(svc, t))["trip_id"] == t
    assert svc.get(expense(svc, t, on=date(2026, 12, 12)))["trip_id"] == t      # a week after: still the trip
    with pytest.raises(ValueError, match="more than 7 days away"):
        expense(svc, t, on=date(2026, 12, 13))
    with pytest.raises(ValueError, match="more than 7 days away"):
        expense(svc, t, on=date(2026, 11, 23))
    with pytest.raises(ValueError, match="not your trip"):
        svc.create(BOB, "5", "USD", "Taxi", date(2026, 12, 2), trip_id=t)
    with pytest.raises(Exception, match="no trip"):
        svc.create(ALICE, "5", "USD", "Taxi", date(2026, 12, 2), trip_id="trip-nope")
    pending = trip(svc)
    with pytest.raises(ValueError, match="requested"):
        expense(svc, pending)


def test_a_draft_can_be_moved_onto_or_off_a_trip_and_the_date_is_rechecked(svc):
    t = approved(svc)
    loose = svc.create(ALICE, "20", "USD", "Taxi", date(2026, 12, 2))["id"]
    assert svc.update(ALICE, loose, trip_id=t)["trip_id"] == t
    with pytest.raises(ValueError, match="more than 7 days"):
        svc.update(ALICE, loose, date=date(2027, 3, 1))                        # moving the date away from its trip
    assert svc.update(ALICE, loose, trip_id="")["trip_id"] is None             # empty takes it off
    assert svc.update(ALICE, loose, date=date(2027, 3, 1))["date"] == "2027-03-01"


def test_going_over_the_trip_budget_flags_the_expense_but_does_not_block_it(svc):
    t = approved(svc, budget="150")
    first, second = expense(svc, t, "100"), expense(svc, t, "80")
    assert svc.submit(ALICE, first)["flags"] == []
    flags = svc.submit(ALICE, second)["flags"]
    assert any("over the trip budget of 150.00" in f and "would be 180" in f for f in flags)
    assert svc.get(second)["status"] == "submitted"


def test_the_summary_counts_committed_spend_and_shows_drafts_only_to_the_traveller(svc):
    t = approved(svc, budget="500")
    e1, e2 = expense(svc, t, "100"), expense(svc, t, "40")  # e2 stays a draft
    svc.submit(ALICE, e1)
    draft = expense(svc, t, "25")
    everything = list(svc.all().values())
    row = svc.trips()[t]
    mine = trips.summarize(row, everything, owner_view=True)
    theirs = trips.summarize(row, everything, owner_view=False)
    assert mine["spent"] == Decimal("100") and mine["remaining"] == Decimal("400") and mine["draft_count"] == 2
    assert mine["draft_total"] == Decimal("65") and "draft_count" not in theirs
    assert theirs["spent"] == Decimal("100") and not theirs["over_budget"] and e2 and draft


def test_every_decision_is_in_the_audit_trail(svc):
    t = approved(svc)
    svc.cancel_trip(ALICE, t)
    assert [(e["type"], e["actor"]) for e in svc.log.read() if e["type"].startswith("trip.")] == [
        ("trip.requested", "alice"), ("trip.approved", "bob"), ("trip.cancelled", "alice")]


# ── through the API ──

def test_the_api_end_to_end_and_scoping_when_signed_in(svc, tmp_path, monkeypatch):
    from yoraito_expenses import users as users_mod
    from yoraito_expenses.users import UserStore

    monkeypatch.setattr(users_mod, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})
    store = UserStore(tmp_path / "auth", b"p")
    pw = "correct horse battery staple"
    for name, roles in (("root", ["admin"]), ("alice", []), ("erin", []), ("bob", ["manager"])):
        store.create(name, pw, roles, must_change=False)
    app = create_app(svc, port=8787, users=store)

    def client(who):
        c = TestClient(app, base_url="http://127.0.0.1:8787")
        assert c.post("/api/auth/login", json={"user": who, "password": pw}).status_code == 200
        return c

    alice, erin, bob = client("alice"), client("erin"), client("bob")
    body = {"name": "Berlin", "destination": "Berlin", "start": "2026-12-01", "end": "2026-12-05", "budget": "300", "purpose": "talk"}
    r = alice.post("/api/trips", json=body)
    assert r.status_code == 200
    tid = r.json()["trip_id"]
    assert alice.post("/api/trips", json={"name": "x"}).status_code == 422
    assert alice.post(f"/api/trips/{tid}/approve").status_code == 409                  # not an approver
    assert [t["trip_id"] for t in alice.get("/api/trips").json()] == [tid]
    assert erin.get("/api/trips").json() == []                                         # an unrelated employee sees nothing
    assert erin.post(f"/api/trips/{tid}/cancel").status_code == 404                    # and cannot touch it
    assert erin.post("/api/trips/trip-nope/cancel").status_code == 404                 # same answer as for one that does not exist
    assert [t["trip_id"] for t in bob.get("/api/trips").json()] == [tid]               # a manager sees it, to decide it
    assert bob.post(f"/api/trips/{tid}/reject", json={}).status_code == 422
    assert bob.post(f"/api/trips/{tid}/approve", json={"comment": "ok"}).json()["status"] == "approved"
    e = alice.post("/api/expenses", json={"amount": "120", "currency": "USD", "vendor": "Hotel", "date": "2026-12-02", "trip_id": tid})
    assert e.status_code == 200 and e.json()["trip_id"] == tid
    assert alice.post("/api/expenses", json={"amount": "1", "currency": "USD", "vendor": "x", "date": "2027-02-02", "trip_id": tid}).status_code == 422
    assert erin.post("/api/expenses", json={"amount": "1", "currency": "USD", "vendor": "x", "date": "2026-12-02", "trip_id": tid}).status_code == 422
    alice.post(f"/api/expenses/{e.json()['id']}/submit")
    seen_by_bob = bob.get("/api/trips").json()[0]["summary"]
    seen_by_alice = alice.get("/api/trips").json()[0]["summary"]
    assert Decimal(seen_by_bob["spent"]) == Decimal("120") and "draft_count" not in seen_by_bob and seen_by_alice["draft_count"] == 0
