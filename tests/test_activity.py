from datetime import date, datetime, timedelta, timezone

from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import activity
from yoraito_expenses.daemon import create_app
from yoraito_expenses.service import Actor

NOW = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)
ERIN = Actor.of("erin", "employee")


def feed(svc, user):
    return activity.feed(svc.log.read(), svc.all(), user)


def texts(svc, user):
    return [i["text"] for i in reversed(feed(svc, user))]  # oldest first reads like a story


def submitted(svc, owner=ALICE, amount="100", vendor="Taxi"):
    eid = svc.create(owner, amount, "USD", vendor, NOW.date(), receipt_sha256="ab" * 32)["id"]
    svc.submit(owner, eid)
    return eid


def test_nothing_for_someone_with_no_activity(svc):
    submitted(svc)
    assert feed(svc, "zed") == []


def test_the_owner_hears_about_the_whole_journey_but_not_their_own_actions(svc):
    eid = submitted(svc)
    svc.approve(BOB, eid)
    batch = svc.schedule(CAROL, [eid], "ach", date(2026, 11, 30))["batch_id"]
    svc.pay_batch(CAROL, batch, date(2026, 11, 30), "R1")
    assert texts(svc, "alice") == [
        "bob approved your Taxi (100.00 USD) at the manager step, and it is fully approved",
        "Your Taxi (100.00 USD) is scheduled for payment on 2026-11-30 by ach",
        "Your Taxi (100.00 USD) was paid on 2026-11-30, reference R1",
    ]  # no "you created / submitted" echo


def test_a_multi_level_approval_only_says_fully_approved_on_the_last(svc):
    eid = submitted(svc, amount="900")
    svc.approve(BOB, eid)
    svc.approve(CAROL, eid)
    got = texts(svc, "alice")
    assert got[0].endswith("at the manager step") and got[1].endswith("at the finance step, and it is fully approved")


def test_a_rejection_carries_the_reason(svc):
    eid = submitted(svc)
    svc.reject(BOB, eid, "not business related")
    assert texts(svc, "alice") == ["bob rejected your Taxi (100.00 USD): not business related"]


def test_auto_approval_is_reported_as_automatic(tmp_path):
    from yoraito_expenses.events import EventLog
    from yoraito_expenses.policy import Policy
    from decimal import Decimal
    from yoraito_expenses.service import ExpenseService

    auto = ExpenseService(EventLog(tmp_path / "e.jsonl"), Policy(auto_approve_limit=Decimal("50")), base_currency="USD")
    submitted(auto, amount="20")
    assert texts(auto, "alice") == ["Your Taxi (20.00 USD) was approved automatically"]


def test_only_the_owner_hears_about_their_expenses(svc):
    eid = submitted(svc)
    svc.approve(BOB, eid)
    assert feed(svc, "bob") == [] and feed(svc, "carol") == []


def test_a_delegator_hears_about_approvals_made_on_their_behalf(svc):
    svc.delegate(BOB, "erin", "manager", NOW.date(), NOW.date() + timedelta(days=3), now=NOW)
    eid = submitted(svc)
    svc.approve(ERIN, eid, now=NOW)
    assert texts(svc, "bob")[-1] == "erin approved alice's Taxi (100.00 USD) on your behalf"
    assert texts(svc, "alice") == ["erin approved your Taxi (100.00 USD) at the manager step, for bob, and it is fully approved"]
    assert [t for t in texts(svc, "erin") if "approved" in t] == []  # erin did it herself


def test_a_delegate_hears_when_given_and_taken_back(svc):
    d = svc.delegate(BOB, "erin", "manager", date(2026, 11, 10), date(2026, 11, 12), now=NOW)
    svc.revoke_delegation(BOB, d["delegation_id"], now=NOW)
    assert texts(svc, "erin") == ["bob delegated the manager role to you, 2026-11-10 to 2026-11-12",
                                  "bob took back the manager role they had delegated to you"]
    assert all(i["expense_id"] is None for i in feed(svc, "erin"))
    assert feed(svc, "bob") == []  # the delegator did these things themselves


def test_an_owners_own_void_is_not_echoed_back(svc):
    eid = svc.create(ALICE, "5", "USD", "V", NOW.date())["id"]
    svc.void(ALICE, eid)
    assert feed(svc, "alice") == []


def test_newest_first_with_sequence_numbers_that_only_go_up_and_a_limit(svc):
    for _ in range(3):
        svc.reject(BOB, submitted(svc), "no")
    items = feed(svc, "alice")
    assert [i["seq"] for i in items] == sorted((i["seq"] for i in items), reverse=True) and len(items) == 3
    assert len(activity.feed(svc.log.read(), svc.all(), "alice", limit=2)) == 2


def test_activity_api(svc):
    c = TestClient(create_app(svc, guard=False))
    assert c.get("/api/activity").status_code == 401
    assert c.get("/api/activity", headers={"X-Yoraito-User": "alice"}).json() == {"items": [], "latest_seq": 0}
    eid = submitted(svc)
    svc.approve(BOB, eid)
    body = c.get("/api/activity", headers={"X-Yoraito-User": "alice"}).json()
    assert len(body["items"]) == 1 and body["latest_seq"] == body["items"][0]["seq"]
    assert body["items"][0]["expense_id"] == eid and body["items"][0]["kind"] == "approval"
    assert c.get("/api/activity", headers={"X-Yoraito-User": "bob"}).json()["items"] == []
