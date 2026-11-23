"""PDF receipts: page 1 is rendered for OCR and for the browser preview. Needs the 'ocr' extra (Pillow, pypdfium2)."""

import io

import pytest

pytest.importorskip("PIL", reason="install the ocr extra: pip install -e .[ocr]")
pytest.importorskip("pypdfium2", reason="install the ocr extra: pip install -e .[ocr]")
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from yoraito_expenses import receipts  # noqa: E402
from yoraito_expenses.capture import ScanService  # noqa: E402
from yoraito_expenses.daemon import create_app  # noqa: E402
from yoraito_expenses.ocr import scan  # noqa: E402
from yoraito_expenses.ocr.engines import get_engines  # noqa: E402
from yoraito_expenses.ocr.preprocess import UnreadablePdf, is_pdf, load, page_count, render_pdf  # noqa: E402

ROWS = ["BLUE BOTTLE CAFE", "Date: 2026-11-14", "Latte            4.50", "Croissant        3.75",
        "Subtotal         8.25", "Tax (8%)         0.66", "TOTAL            8.91"]


def receipt_image(width=760, height=420) -> Image.Image:
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("consola.ttf", 34)
    except OSError:
        font = ImageFont.load_default(size=34)
    for i, row in enumerate(ROWS):
        draw.text((30, 20 + i * 52), row, fill="black", font=font)
    return image


def pdf_bytes(*pages: Image.Image) -> bytes:
    buf = io.BytesIO()
    first, rest = pages[0], list(pages[1:])
    first.save(buf, format="PDF", save_all=bool(rest), append_images=rest)
    return buf.getvalue()


@pytest.fixture
def one_page():
    return pdf_bytes(receipt_image())


def test_a_pdf_is_recognised_by_its_bytes_and_an_image_is_not(one_page):
    assert is_pdf(one_page) and not is_pdf(b"\x89PNG\r\n\x1a\n")


def test_page_one_is_rendered_at_a_sensible_size(one_page):
    image, pages = render_pdf(one_page)
    assert pages == 1 and abs(max(image.size) - 2000) <= 2  # long side normalised (pdfium rounds a pixel up)
    assert abs(image.width / image.height - 760 / 420) < 0.02  # the page's shape is kept


def test_a_huge_page_cannot_exhaust_memory():
    # resolution=1 makes the page 600 x 300 *inches*: 43,200 x 21,600 points, which unscaled would be ~900 megapixels.
    buf = io.BytesIO()
    Image.new("RGB", (600, 300), "white").save(buf, format="PDF", resolution=1.0)
    image, pages = render_pdf(buf.getvalue())
    assert pages == 1 and max(image.size) <= 2002
    assert abs(image.width / image.height - 2.0) < 0.02


def test_a_tiny_page_is_scaled_up_so_small_print_has_enough_pixels():
    buf = io.BytesIO()
    Image.new("RGB", (60, 30), "white").save(buf, format="PDF", resolution=300.0)  # a 14 x 7 point page
    image, _ = render_pdf(buf.getvalue())
    assert abs(max(image.size) - 2000) <= 2


def test_the_page_count_is_reported_for_a_multi_page_pdf():
    two = pdf_bytes(receipt_image(), receipt_image(), receipt_image())
    assert render_pdf(two)[1] == 3 and page_count(two) == 3
    assert page_count(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20) == 1  # an image counts as one page


def test_load_accepts_pdf_bytes_and_a_pdf_path(one_page, tmp_path):
    path = tmp_path / "r.pdf"
    path.write_bytes(one_page)
    assert load(one_page).size == load(path).size


@pytest.mark.parametrize("bad", [b"%PDF-1.7 this is not really a pdf", b"%PDF-", b"%PDF-1.4\n%%EOF"])
def test_a_damaged_pdf_is_a_clear_error_not_a_crash(bad):
    with pytest.raises(UnreadablePdf, match="could not be read|no pages"):
        render_pdf(bad)


def test_unreadable_pdfs_are_a_value_error_so_the_daemon_answers_422():
    assert issubclass(UnreadablePdf, ValueError)


@pytest.mark.skipif(not get_engines(), reason="no OCR engine installed")
def test_a_pdf_receipt_is_read_like_an_image_and_says_how_many_pages(one_page, tmp_path):
    path = tmp_path / "r.pdf"
    path.write_bytes(one_page)
    out = scan(path)
    assert out["error"] is None and out["pages"] == 1
    assert out["suggestion"]["total"]["value"] == "8.91" and out["suggestion"]["vendor"]["value"].startswith("BLUE BOTTLE")
    assert out["image"]["width"] > 0 and out["image"]["height"] > 0


@pytest.mark.skipif(not get_engines(), reason="no OCR engine installed")
def test_only_page_one_of_a_multi_page_pdf_is_read_and_the_count_is_kept(tmp_path):
    blank = Image.new("RGB", (760, 420), "white")
    path = tmp_path / "r.pdf"
    path.write_bytes(pdf_bytes(receipt_image(), blank, blank))
    out = scan(path)
    assert out["pages"] == 3 and out["suggestion"]["total"]["value"] == "8.91"


def test_a_damaged_pdf_scans_to_an_error_result_with_the_reason(tmp_path):
    if not get_engines():
        pytest.skip("no OCR engine installed")
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"%PDF-1.7 broken")
    out = scan(path)
    assert out["error"] and "could not be read" in out["error"] and out["suggestion"] == {}


def test_preview_of_a_pdf_is_page_one_as_a_png_and_of_an_image_is_itself(one_page, tmp_path):
    root, cache = tmp_path / "r", tmp_path / "c"
    pdf = receipts.store(one_page, root)
    path, media = receipts.preview(pdf.sha256, root, cache)
    assert media == "image/png" and path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert abs(max(Image.open(path).size) - 2000) <= 2
    again, _ = receipts.preview(pdf.sha256, root, cache)  # served from the cache the second time
    assert again == path

    buf = io.BytesIO()
    receipt_image().save(buf, format="PNG")
    png = receipts.store(buf.getvalue(), root)
    assert receipts.preview(png.sha256, root, cache) == (png.path, "image/png")
    assert receipts.preview("0" * 64, root, cache) is None


def test_preview_endpoint(svc, one_page):
    c = TestClient(create_app(svc, guard=False, scans=ScanService(scan_fn=lambda p: {"suggestion": {}}, executor=_Inline())))
    sha = c.post("/api/receipts", headers={"X-Yoraito-User": "alice"},
                 files={"file": ("r.pdf", io.BytesIO(one_page), "application/pdf")}).json()["sha256"]
    r = c.get(f"/api/receipts/{sha}/preview")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"
    assert c.get(f"/api/receipts/{'0' * 64}/preview").status_code == 404
    assert c.get("/api/receipts/..%2f..%2fsecret/preview").status_code == 404


def test_preview_of_a_pdf_that_cannot_be_rendered_is_a_422(svc, tmp_path):
    broken = b"%PDF-1.7 broken but it has the right first bytes"
    c = TestClient(create_app(svc, guard=False, scans=ScanService(scan_fn=lambda p: {"suggestion": {}}, executor=_Inline())))
    sha = c.post("/api/receipts", headers={"X-Yoraito-User": "alice"},
                 files={"file": ("r.pdf", io.BytesIO(broken), "application/pdf")}).json()["sha256"]
    r = c.get(f"/api/receipts/{sha}/preview")
    assert r.status_code == 422 and "could not be read" in r.json()["error"]


class _Inline:
    def submit(self, fn, *args, **kwargs):
        fn(*args, **kwargs)
