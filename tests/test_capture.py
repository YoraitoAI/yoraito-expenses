import io
from concurrent.futures import Executor, Future

from fastapi.testclient import TestClient

from yoraito_expenses import receipts
from yoraito_expenses.capture import DONE, FAILED, PROCESSING, ScanService, review
from yoraito_expenses.daemon import create_app

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
PDF = b"%PDF-1.7\n" + b"x" * 64
ALICE = {"X-Yoraito-User": "alice"}

SCAN = {"suggestion": {"total": {"value": "8.91", "confidence": "high"},
                       "date": {"value": "2026-11-14", "confidence": "high"},
                       "vendor": {"value": "BLUE BOTTLE CAFE", "confidence": "medium"},
                       "currency": {"value": None, "confidence": "low"}}}


class Inline(Executor):
    """Runs jobs immediately, so tests do not race a background thread."""

    def submit(self, fn, *args, **kwargs):
        future = Future()
        future.set_result(fn(*args, **kwargs))
        return future


class Held(Executor):
    """Holds jobs until released, to observe the 'processing' state."""

    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args, **kwargs):
        self.jobs.append((fn, args, kwargs))
        return Future()

    def release(self):
        for fn, args, kwargs in self.jobs:
            fn(*args, **kwargs)


def client(svc, scan_fn=lambda path: SCAN, executor=None):
    scans = ScanService(root=None, scan_fn=scan_fn, executor=executor or Inline())
    return TestClient(create_app(svc, guard=False, scans=scans)), scans


def upload(c, data=PNG, name="r.png"):
    return c.post("/api/receipts", headers=ALICE, files={"file": (name, io.BytesIO(data), "image/png")})


def test_upload_stores_the_receipt_and_scans_it(svc):
    c, _ = client(svc)
    r = upload(c).json()
    assert r["scan_status"] == DONE and not r["already_stored"] and r["media_type"] == "image/png"
    assert receipts.verify(r["sha256"])
    scan = c.get(f"/api/receipts/{r['sha256']}/scan").json()
    assert scan["status"] == DONE and scan["result"]["suggestion"]["total"]["value"] == "8.91"
    assert c.get(f"/api/receipts/{r['sha256']}/file").content == PNG


def test_scan_runs_in_the_background_and_reports_processing(svc):
    held = Held()
    c, _ = client(svc, executor=held)
    sha = upload(c).json()["sha256"]
    assert c.get(f"/api/receipts/{sha}/scan").json()["status"] == PROCESSING
    assert upload(c).json()["scan_status"] == PROCESSING and len(held.jobs) == 1  # not started twice
    held.release()
    assert c.get(f"/api/receipts/{sha}/scan").json()["status"] == DONE


def test_a_failing_scan_is_reported_not_raised(svc):
    def boom(path):
        raise RuntimeError("engine exploded")

    c, _ = client(svc, scan_fn=boom)
    sha = upload(c).json()["sha256"]
    state = c.get(f"/api/receipts/{sha}/scan").json()
    assert state["status"] == FAILED and "engine exploded" in state["error"]


def test_a_pdf_is_scanned_like_an_image(svc):
    seen = []
    c, _ = client(svc, scan_fn=lambda path: seen.append(path.suffix) or SCAN)
    sha = upload(c, PDF, "r.pdf").json()["sha256"]
    state = c.get(f"/api/receipts/{sha}/scan").json()
    assert state["status"] == DONE and seen == [".pdf"]  # the scanner is handed the PDF; it renders page 1 itself


def test_a_pdf_that_cannot_be_read_is_a_failed_scan_with_the_reason(svc):
    c, _ = client(svc, scan_fn=lambda path: {"error": "the PDF could not be read (PdfiumError); it may be damaged or password-protected"})
    sha = upload(c, PDF, "r.pdf").json()["sha256"]
    state = c.get(f"/api/receipts/{sha}/scan").json()
    assert state["status"] == FAILED and "damaged or password-protected" in state["error"]


def test_uploading_a_non_receipt_is_a_400(svc):
    c, _ = client(svc)
    assert upload(c, b"MZ not an image", "evil.jpg").status_code == 400
    assert upload(c, b"", "empty.png").status_code == 400
    assert c.post("/api/receipts", files={"file": ("r.png", io.BytesIO(PNG))}).status_code == 401  # no user


def test_unknown_receipt_hashes_are_404(svc):
    c, _ = client(svc)
    for path in ("scan", "file"):
        assert c.get(f"/api/receipts/{'0' * 64}/{path}").status_code == 404
        assert c.get(f"/api/receipts/..%2F..%2Fsecret/{path}").status_code == 404


def test_confirming_creates_an_expense_with_the_receipt_and_the_review(svc):
    c, _ = client(svc)
    sha = upload(c).json()["sha256"]
    body = {"amount": "8.91", "currency": "USD", "vendor": "Blue Bottle Coffee", "date": "2026-11-14",
            "receipt_sha256": sha}
    exp = c.post("/api/expenses", headers=ALICE, json=body).json()
    assert exp["receipt_sha256"] == sha
    rev = exp["ocr_result"]["review"]
    assert rev["amount"]["changed"] is False and rev["amount"]["confidence"] == "high"
    assert rev["vendor"]["changed"] is True and rev["vendor"]["suggested"] == "BLUE BOTTLE CAFE"
    assert rev["currency"]["changed"] is True  # OCR found none; the person supplied USD
    assert exp["ocr_result"]["scan"]["suggestion"]["total"]["value"] == "8.91"


def test_a_client_cannot_supply_its_own_ocr_result_or_an_unknown_receipt(svc):
    c, _ = client(svc)
    base = {"amount": "8.91", "currency": "USD", "vendor": "X", "date": "2026-11-14"}
    fake = c.post("/api/expenses", headers=ALICE, json={**base, "receipt_sha256": "ab" * 32})
    assert fake.status_code == 422
    sha = upload(c).json()["sha256"]
    forged = c.post("/api/expenses", headers=ALICE,
                    json={**base, "receipt_sha256": sha, "ocr_result": {"review": {"amount": {"changed": False}}}})
    assert forged.json()["ocr_result"]["scan"] == SCAN  # the daemon's own scan, not the forged field


def test_a_receipt_whose_file_was_altered_is_refused(svc):
    c, _ = client(svc)
    sha = upload(c).json()["sha256"]
    receipts.find(sha).path.write_bytes(PNG + b"tampered")
    body = {"amount": "1", "currency": "USD", "vendor": "X", "date": "2026-11-14", "receipt_sha256": sha}
    assert c.post("/api/expenses", headers=ALICE, json=body).status_code == 422


def test_uploading_a_receipt_already_on_an_expense_warns_about_it(svc):
    c, _ = client(svc)
    sha = upload(c).json()["sha256"]
    body = {"amount": "8.91", "currency": "USD", "vendor": "Cafe", "date": "2026-11-14", "receipt_sha256": sha}
    first = c.post("/api/expenses", headers=ALICE, json=body).json()["id"]
    again = upload(c).json()
    assert again["already_stored"] and again["duplicates"][0]["expense_id"] == first
    assert again["duplicates"][0]["kind"] == "same_receipt"


def test_manual_entry_without_a_receipt_still_works(svc):
    c, _ = client(svc)
    exp = c.post("/api/expenses", headers=ALICE,
                 json={"amount": "5", "currency": "USD", "vendor": "Kiosk", "date": "2026-11-14"}).json()
    assert exp["receipt_sha256"] is None and exp["ocr_result"] is None


def test_review_without_a_scan_marks_everything_as_entered_by_hand():
    rev = review(None, {"amount": "5", "vendor": "Kiosk"})
    assert rev["amount"]["suggested"] is None and rev["amount"]["changed"] is True
    assert review(SCAN, {"amount": "8.910", "date": "2026-11-14", "vendor": "blue bottle cafe"})["amount"][
        "changed"] is False  # 8.910 equals 8.91; vendor case is not a change
