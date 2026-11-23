from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient
from yoraito_core.storage import SnapshotStore

from yoraito_expenses import snapshots
from yoraito_expenses.categories import check_parent
from yoraito_expenses.daemon import create_app
from yoraito_expenses.policy import PolicyError
from yoraito_expenses.service import NotFound

D0 = date(2026, 11, 10)


def travel(svc):
    svc.set_category(CAROL, "travel", "Travel", gl_account_code="6200")
    return svc


def test_only_finance_manages_categories_and_rules(svc):
    for who in (ALICE, BOB):
        with pytest.raises(PolicyError):
            svc.set_category(who, "travel", "Travel")
    travel(svc)
    with pytest.raises(PolicyError):
        svc.set_vendor_rule(ALICE, "uber", "travel")
    with pytest.raises(PolicyError):
        svc.remove_category(BOB, "travel")


@pytest.mark.parametrize("bad_id", ["", "Travel", "has space", "-lead", "x" * 65, "a/b"])
def test_category_ids_are_restricted(svc, bad_id):
    with pytest.raises(ValueError):
        svc.set_category(CAROL, bad_id, "Name")


def test_a_category_needs_a_name_and_a_positive_limit(svc):
    with pytest.raises(ValueError):
        svc.set_category(CAROL, "travel", "  ")
    with pytest.raises(ValueError):
        svc.set_category(CAROL, "travel", "Travel", limit_amount="0")
    assert svc.set_category(CAROL, "travel", "Travel", limit_amount="250")["limit_amount"] == D("250.00")


def test_parents_must_exist_and_never_loop(svc):
    travel(svc)
    svc.set_category(CAROL, "flights", "Flights", parent_id="travel")
    with pytest.raises(ValueError):
        svc.set_category(CAROL, "x", "X", parent_id="missing")
    with pytest.raises(ValueError):
        svc.set_category(CAROL, "travel", "Travel", parent_id="flights")  # travel -> flights -> travel
    with pytest.raises(ValueError):
        check_parent(svc.categories(), "travel", "travel")


def test_once_categories_exist_the_list_is_enforced(svc):
    assert svc.create(ALICE, "5", "USD", "V", D0, category_id="anything")["category_id"] == "anything"  # none defined
    travel(svc)
    assert svc.create(ALICE, "5", "USD", "V", D0, category_id="travel")["category_id"] == "travel"
    with pytest.raises(ValueError, match="unknown category"):
        svc.create(ALICE, "5", "USD", "V", D0, category_id="typo")
    draft = svc.create(ALICE, "5", "USD", "V", D0)["id"]
    with pytest.raises(ValueError):
        svc.update(ALICE, draft, category_id="typo")
    assert svc.update(ALICE, draft, category_id="travel")["category_id"] == "travel"


def test_a_category_limit_becomes_a_policy_flag(svc):
    svc.set_category(CAROL, "meals", "Meals", limit_amount="50")
    eid = svc.create(ALICE, "80", "USD", "V", D0, category_id="meals", receipt_sha256="ab" * 32)["id"]
    sub = svc.submit(ALICE, eid)
    assert any("meals category limit of 50" in f for f in sub["flags"])
    ok = svc.create(ALICE, "40", "USD", "V", D0, category_id="meals", receipt_sha256="cd" * 32)["id"]
    assert not any("limit" in f for f in svc.submit(ALICE, ok)["flags"])


def test_removal_is_refused_while_in_use(svc):
    travel(svc)
    svc.set_category(CAROL, "flights", "Flights", parent_id="travel")
    rule = svc.set_vendor_rule(CAROL, "delta", "flights")["rule_id"]
    with pytest.raises(ValueError, match="1 sub-categor"):
        svc.remove_category(CAROL, "travel")
    with pytest.raises(ValueError, match="1 vendor rule"):
        svc.remove_category(CAROL, "flights")
    svc.remove_vendor_rule(CAROL, rule)
    svc.create(ALICE, "5", "USD", "Delta", D0, category_id="flights")
    with pytest.raises(ValueError, match="1 expense"):
        svc.remove_category(CAROL, "flights")
    with pytest.raises(NotFound):
        svc.remove_category(CAROL, "nope")


def test_unused_category_can_be_removed_and_it_is_all_in_the_audit_trail(svc):
    travel(svc)
    svc.remove_category(CAROL, "travel")
    assert svc.categories() == {}
    assert [e["type"] for e in svc.log.read()] == ["category.set", "category.removed"]
    assert svc.log.verify() == (True, None)


def test_vendor_rule_beats_history_and_the_longest_pattern_wins(svc):
    travel(svc)
    svc.set_category(CAROL, "meals", "Meals")
    svc.set_category(CAROL, "taxi", "Taxi")
    svc.set_vendor_rule(CAROL, "uber", "travel")
    svc.set_vendor_rule(CAROL, "uber eats", "meals")
    assert svc.suggest_category("UBER *TRIP help.uber.com") == {
        "category_id": "travel", "confidence": "high", "reason": "vendor rule: 'uber'"}
    assert svc.suggest_category("Uber Eats Order")["category_id"] == "meals"
    for _ in range(2):
        svc.create(ALICE, "5", "USD", "Uber Eats Order", D0, category_id="taxi")  # history disagrees; rule wins
    assert svc.suggest_category("Uber Eats Order")["category_id"] == "meals"


def test_history_suggests_the_most_used_category_for_a_similar_vendor(svc):
    travel(svc)
    svc.set_category(CAROL, "meals", "Meals")
    svc.create(ALICE, "5", "USD", "Blue Bottle Cafe", D0, category_id="meals")
    svc.create(ALICE, "6", "USD", "BLUE BOTTLE CAFE", D0, category_id="meals")
    svc.create(ALICE, "7", "USD", "Blue Bottle Cafe", D0, category_id="travel")
    got = svc.suggest_category("Blue B0ttle Cafe")  # OCR noise still matches
    assert got["category_id"] == "meals" and got["confidence"] == "medium" and "2 times" in got["reason"]
    assert svc.suggest_category("Totally Unknown Shop") is None
    assert svc.suggest_category("") is None and svc.suggest_category(None) is None


def test_void_expenses_do_not_teach_the_history(svc):
    travel(svc)
    eid = svc.create(ALICE, "5", "USD", "Blue Bottle Cafe", D0, category_id="travel")["id"]
    svc.void(ALICE, eid)
    assert svc.suggest_category("Blue Bottle Cafe") is None


def test_a_vendor_pattern_must_be_specific_and_point_at_a_real_category(svc):
    travel(svc)
    for pattern in ("", "ab", " . "):
        with pytest.raises(ValueError):
            svc.set_vendor_rule(CAROL, pattern, "travel")
    with pytest.raises(ValueError):
        svc.set_vendor_rule(CAROL, "uber", "missing")


def test_categories_are_projected_to_parquet(svc, tmp_path):
    svc.set_category(CAROL, "meals", "Meals", gl_account_code="6100", limit_amount="75")
    store = SnapshotStore(tmp_path / "storage")
    snapshots.sync(store, "t1", svc.log.read())
    row = store.sql("t1", "select name, gl_account_code, limit_amount from expense_categories").to_pylist()[0]
    assert (row["name"], row["gl_account_code"], str(row["limit_amount"])) == ("Meals", "6100", "75.0000")


def test_category_api_and_scan_suggestion(svc):
    c = TestClient(create_app(svc, guard=False))
    fin = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}
    assert c.post("/api/categories", headers={"X-Yoraito-User": "alice"},
                  json={"category_id": "meals", "name": "Meals"}).status_code == 409
    assert c.post("/api/categories", headers=fin, json={"name": "Meals"}).status_code == 422
    assert c.post("/api/categories", headers=fin, json={"category_id": "Bad Id", "name": "X"}).status_code == 422
    c.post("/api/categories", headers=fin, json={"category_id": "meals", "name": "Meals"})
    rule = c.post("/api/vendor-rules", headers=fin, json={"pattern": "blue bottle", "category_id": "meals"}).json()
    assert [x["category_id"] for x in c.get("/api/categories").json()] == ["meals"]
    got = c.get("/api/categories/suggest", params={"vendor": "BLUE BOTTLE CAFE"}).json()
    assert got["suggestion"]["category_id"] == "meals"
    assert c.get("/api/categories/suggest", params={"vendor": "zzz"}).json()["suggestion"] is None
    assert c.delete("/api/categories/meals", headers=fin).status_code == 422  # rule still points at it
    assert c.delete(f"/api/vendor-rules/{rule['rule_id']}", headers=fin).status_code == 200
    assert c.delete("/api/categories/meals", headers=fin).json()["removed"] == "meals"
    assert c.delete("/api/vendor-rules/nope", headers=fin).status_code == 404


def test_a_finished_scan_comes_with_a_category_suggestion(svc):
    import io

    from yoraito_expenses.capture import ScanService

    scan = {"suggestion": {"vendor": {"value": "BLUE BOTTLE CAFE", "confidence": "high"}}}

    class Inline:
        def submit(self, fn, *a, **k):
            fn(*a, **k)

    c = TestClient(create_app(svc, guard=False, scans=ScanService(scan_fn=lambda p: scan, executor=Inline())))
    fin = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}
    c.post("/api/categories", headers=fin, json={"category_id": "meals", "name": "Meals"})
    c.post("/api/vendor-rules", headers=fin, json={"pattern": "blue bottle", "category_id": "meals"})
    png = b"\x89PNG\r\n\x1a\n" + b"\x07" * 40
    sha = c.post("/api/receipts", headers={"X-Yoraito-User": "alice"},
                 files={"file": ("r.png", io.BytesIO(png), "image/png")}).json()["sha256"]
    state = c.get(f"/api/receipts/{sha}/scan").json()
    assert state["status"] == "done" and state["category_suggestion"]["category_id"] == "meals"
