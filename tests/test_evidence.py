import hashlib
import io
import json
import zipfile
from datetime import date

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import evidence, receipts
from yoraito_expenses.daemon import create_app

NOV = date(2026, 11, 10)
PNG = b"\x89PNG\r\n\x1a\n" + b"fake image body"


@pytest.fixture
def root(tmp_path):
    return tmp_path / "receipts"


def pack(svc, root, **kw):
    buf = io.BytesIO()
    intact, broken = svc.log.verify()
    manifest = evidence.build(buf, kw.pop("rows", list(svc.all().values())), svc.log.read(), log_intact=intact,
                              first_break_line=broken, receipts_root=root, **kw)
    return zipfile.ZipFile(io.BytesIO(buf.getvalue())), manifest


def with_receipt(svc, root, owner=ALICE, amount="30", data=PNG):
    sha = receipts.store(data, root).sha256
    return svc.create(owner, amount, "USD", "V", NOV, receipt_sha256=sha)["id"], sha


def test_pack_has_the_four_parts_and_every_file_matches_the_manifest(svc, root):
    eid, sha = with_receipt(svc, root)
    zf, m = pack(svc, root)
    assert sorted(zf.namelist()) == sorted(["expenses.csv", f"receipts/{sha}.png", "history.jsonl", "README.txt", "manifest.json"])
    assert set(m["files"]) == set(zf.namelist()) - {"manifest.json"}
    for name, info in m["files"].items():
        assert hashlib.sha256(zf.read(name)).hexdigest() == info["sha256"] and len(zf.read(name)) == info["bytes"]
    assert json.loads(zf.read("manifest.json")) == m
    assert zf.read(f"receipts/{sha}.png") == PNG and eid in zf.read("expenses.csv").decode()


def test_the_receipt_file_name_is_its_hash(svc, root):
    _, sha = with_receipt(svc, root)
    zf, _ = pack(svc, root)
    name = next(n for n in zf.namelist() if n.startswith("receipts/"))
    assert name == f"receipts/{hashlib.sha256(zf.read(name)).hexdigest()}.png" == f"receipts/{sha}.png"


def test_a_receipt_shared_by_two_expenses_is_included_once(svc, root):
    _, sha = with_receipt(svc, root)
    svc.create(ALICE, "5", "USD", "W", NOV, receipt_sha256=sha)
    zf, m = pack(svc, root)
    assert [n for n in zf.namelist() if n.startswith("receipts/")] == [f"receipts/{sha}.png"]
    assert m["receipts"]["included"] == 1 and m["expenses"] == 2


def test_missing_and_altered_receipts_are_reported_not_hidden(svc, root):
    _, good = with_receipt(svc, root, data=PNG)
    _, bad = with_receipt(svc, root, data=PNG + b"2")
    svc.create(ALICE, "1", "USD", "Gone", NOV, receipt_sha256="ab" * 32)
    receipts.find(bad, root).path.write_bytes(b"tampered")
    zf, m = pack(svc, root)
    assert m["receipts"] == {"included": 1, "missing": ["ab" * 32], "altered": [bad]}
    assert [n for n in zf.namelist() if n.startswith("receipts/")] == [f"receipts/{good}.png"]  # no tampered file in the pack


def test_history_has_the_approval_trail_line_for_line_and_the_batch(svc, root):
    eid, _ = with_receipt(svc, root)
    other = svc.create(ALICE, "9", "USD", "Other", NOV)["id"]
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid)
    batch = svc.schedule(CAROL, [eid], "ach", date(2026, 11, 30))["batch_id"]
    svc.pay_batch(CAROL, batch, date(2026, 11, 30), "R1")
    zf, m = pack(svc, root, rows=[svc.get(eid)])
    events = [json.loads(ln) for ln in zf.read("history.jsonl").decode().splitlines()]
    assert [e["type"] for e in events] == [
        "expense.created", "expense.submitted", "expense.approval", "expense.approved", "batch.created", "expense.scheduled", "expense.paid"]
    assert {e["expense_id"] for e in events} == {eid, batch} and other not in {e["expense_id"] for e in events}
    assert next(e for e in events if e["type"] == "expense.approval")["actor"] == "bob"
    assert m["events"] == 7
    stored = {e["id"]: e for e in svc.log.read()}
    assert all(stored[e["id"]] == e for e in events)  # exactly as stored, nothing rewritten


def test_manifest_records_whether_the_log_was_intact(svc, root):
    with_receipt(svc, root)
    svc.create(ALICE, "1", "USD", "W", NOV)
    _, m = pack(svc, root)
    assert m["log"] == {"intact": True, "first_break_line": None, "events_in_log": 2}
    svc.log.path.write_text(svc.log.path.read_text().replace('"vendor": "V"', '"vendor": "X"'))
    _, broken = pack(svc, root)
    # an edited line is caught where the next line's link to it no longer matches
    assert broken["log"]["intact"] is False and broken["log"]["first_break_line"] == 2


def test_an_empty_pack_is_valid(svc, root):
    zf, m = pack(svc, root, rows=[])
    assert zf.read("history.jsonl") == b"" and m["expenses"] == 0 and m["receipts"]["included"] == 0
    assert zf.testzip() is None


def test_evidence_api_is_finance_only_and_cleans_up(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    sha = receipts.store(PNG).sha256
    svc.create(ALICE, "30", "USD", "V", NOV, receipt_sha256=sha)
    svc.create(ALICE, "2", "USD", "Late", date(2026, 12, 20))
    c = TestClient(create_app(svc, guard=False))
    url = "/api/exports/evidence.zip"
    assert c.get(url).status_code == 401  # who is asking is required
    assert c.get(url, headers={"X-Yoraito-User": "alice"}).status_code == 409
    assert c.get(url, headers={"X-Yoraito-User": "bob", "X-Yoraito-Roles": "manager"}).status_code == 409
    fin = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}
    r = c.get(url, headers=fin)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "evidence-pack.zip" in r.headers["content-disposition"]
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert f"receipts/{sha}.png" in zf.namelist() and json.loads(zf.read("manifest.json"))["expenses"] == 2
    some = zipfile.ZipFile(io.BytesIO(c.get(url + "?end=2026-11-30", headers=fin).content))
    assert json.loads(some.read("manifest.json"))["expenses"] == 1
    assert c.get(url + "?start=nope", headers=fin).status_code == 422
