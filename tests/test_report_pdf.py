import glob
import io
import os
import tempfile
from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

pytest.importorskip("reportlab")
PIL = pytest.importorskip("PIL")
pdfium = pytest.importorskip("pypdfium2")

import pypdfium2.raw as pdfium_c  # noqa: E402
from PIL import Image  # noqa: E402

from yoraito_expenses import receipts, report_pdf  # noqa: E402
from yoraito_expenses.daemon import create_app  # noqa: E402

NOV = date(2026, 11, 10)
FIN = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}


def png(size=(200, 300), color="white", mode="RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, "PNG")
    return out.getvalue()


def make(svc, vendor="V", amount="10.00", currency="USD", on=NOV, sha=None, **kw):
    fx = kw.pop("fx_rate", None if currency == "USD" else "1.1")
    return svc.create(ALICE, amount, currency, vendor, on, receipt_sha256=sha, fx_rate=fx, **kw)["id"]


def render(svc, root, tmp_path, *, include_receipts=True, expenses=None, **kw):
    buf = io.BytesIO()
    rows = svc.with_gl_account(list(svc.all().values())) if expenses is None else expenses
    intact, broken = svc.log.verify()
    kw.setdefault("log_intact", intact)
    kw.setdefault("first_break_line", broken)
    summary = report_pdf.build(buf, rows, category_names={c["category_id"]: c["name"] for c in svc.categories().values()},
                               events_in_log=len(svc.log.read()), generated_by=kw.pop("generated_by", "carol"),
                               include_receipts=include_receipts, receipts_root=root, previews=tmp_path / "previews", **kw)
    return buf.getvalue(), summary


def pages(data: bytes):
    return pdfium.PdfDocument(data)


def text_of(data: bytes) -> str:
    """All the text in the PDF, every run of whitespace (a PDF reader returns CR LF) collapsed to one space."""
    doc = pages(data)
    return " ".join(" ".join(doc[i].get_textpage().get_text_range().split()) for i in range(len(doc)))


def images_per_page(data: bytes) -> list[int]:
    doc = pages(data)
    return [sum(1 for _ in doc[i].get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE])) for i in range(len(doc))]


@pytest.fixture
def root(tmp_path):
    return tmp_path / "receipts"


# ── content ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_report_is_a_real_pdf_with_metadata_and_page_numbers(svc, root, tmp_path):
    make(svc, "Taxi", "12.50")
    data, summary = render(svc, root, tmp_path)
    assert data.startswith(b"%PDF-") and summary["expenses"] == 1
    meta = pages(data).get_metadata_dict()
    assert meta["Title"] == "Expense report" and meta["Author"] == "carol" and meta["Creator"] == "yoraito-expenses"
    text = text_of(data)
    assert "Taxi" in text and "12.50" in text and "Page 1 of 1" in text and "1 expense" in text


def test_text_in_any_script_the_font_covers_prints_and_the_font_is_embedded(svc, root, tmp_path):
    make(svc, "Café Crème Söhne Hôtel Ñandú Ærø")  # Latin-1 and Nordic: every candidate font, even the bundled one, covers these
    data, summary = render(svc, root, tmp_path)
    assert "".join("Café Crème Söhne Hôtel Ñandú Ærø".split()) in "".join(text_of(data).split())
    assert summary["unprintable"] == 0
    assert b"/FontFile2" in data  # a TrueType font is embedded, not left to the viewer to substitute


def test_a_character_the_font_cannot_draw_is_never_lost_silently(svc, root, tmp_path):
    """Whatever font this machine has, each character either prints or becomes a counted '?' with a notice on page 1."""
    covered = report_pdf.font_codepoints()
    vendor = "Łódź Αθήνα Москва 東京 القاهرة"
    make(svc, vendor)
    data, summary = render(svc, root, tmp_path)
    text = "".join(text_of(data).split())
    expected_lost = sum(1 for ch in vendor if not ch.isspace() and ord(ch) not in covered)
    assert summary["unprintable"] == expected_lost
    if expected_lost:
        assert "could not be printed with the font available" in text_of(data) and "?" in text
    else:
        assert "".join(vendor.split()) in text


def test_printable_replaces_only_what_the_font_lacks_and_counts_it():
    assert report_pdf.printable("abc é 東", {ord(c) for c in "abc é"}) == ("abc é ?", 1)
    assert report_pdf.printable("anything 東", None) == ("anything 東", 0)
    assert report_pdf.printable("a b\tc\nd", set(map(ord, "abcd"))) == ("a b\tc\nd", 0)  # whitespace is never "lost"


def test_markup_in_names_and_descriptions_is_printed_literally_and_reads_no_files(svc, root, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_bytes(png())  # a real image on disk that an <img> tag would pull in if markup were parsed
    evil = f'<img src="{secret.as_posix()}" width="50" height="50"/> <b>bold</b> <font color="red">red</font> a < b & c &amp; d'
    make(svc, evil, description=f'<img src="{secret.as_posix()}"/>')
    data, _ = render(svc, root, tmp_path, include_receipts=False)
    squashed = "".join(text_of(data).split())  # a long name wraps mid-word, so compare the characters, not where lines broke
    for literal in ("<b>bold</b>", '<font color="red">red</font>', "a < b & c &amp; d", '<img src="'):
        assert "".join(literal.split()) in squashed, literal
    assert images_per_page(data) == [0]  # nothing was embedded from disk


def test_awkward_text_does_not_break_the_layout(svc, root, tmp_path):
    make(svc, "x" * 400, description="line\x00one\x07 \x1ftwo " + "y" * 300)  # unbroken, and control characters
    make(svc, "")  # no vendor
    data, _ = render(svc, root, tmp_path)
    text = text_of(data)
    assert "(no vendor)" in text and "\x00" not in text and "lineone" in text.replace(" ", "")


def test_amounts_are_exact_decimals_and_foreign_amounts_show_the_original(svc, root, tmp_path):
    make(svc, "A", "0.10")
    make(svc, "B", "0.20")
    make(svc, "Big", "1234567.89")
    make(svc, "Hotel", "40.00", currency="EUR", fx_rate="1.1")
    data, _ = render(svc, root, tmp_path)
    text = text_of(data)
    assert "1234568.19" in text or "1234612.19" in text  # the grand total is a Decimal sum, not a float
    total = sum(D(str(e["base_amount"])) for e in svc.all().values())
    assert f"total {total} USD" in text.replace("\n", " ")
    assert "44.00" in text and "40.00 EUR" in text and "0.30" not in text.replace("0.30 USD", "")  # no stray float noise


def test_totals_by_category_and_gl_account_add_up(svc, root, tmp_path):
    svc.set_category(CAROL, "travel", "Travel", gl_account_code="6200")
    svc.set_category(CAROL, "taxi", "Taxi", parent_id="travel")
    make(svc, "T1", "30.00", category_id="taxi")
    make(svc, "T2", "20.00", category_id="taxi")
    make(svc, "M", "5.00")
    text = text_of(render(svc, root, tmp_path)[0]).replace("\n", " ")
    assert "Totals by category and GL account" in text and "50.00 USD" in text and "(none) (none) 1 5.00 USD" in text
    assert "Taxi 6200 2 50.00 USD" in text


def test_the_integrity_line_says_whether_the_log_was_intact(svc, root, tmp_path):
    make(svc)
    assert "hash chain was intact" in text_of(render(svc, root, tmp_path)[0])
    broken = text_of(render(svc, root, tmp_path, log_intact=False, first_break_line=7)[0])
    assert "BROKEN at line 7" in broken and "do not rely on this report" in broken


def test_an_empty_selection_is_a_valid_one_page_report(svc, root, tmp_path):
    data, summary = render(svc, root, tmp_path, expenses=[])
    assert summary["expenses"] == 0 and len(pages(data)) == 1 and "No expenses match" in text_of(data)


def test_a_long_list_paginates_with_the_header_repeated_and_the_footer_consistent(svc, root, tmp_path):
    for i in range(140):
        make(svc, f"Vendor {i:03d}", "1.00", on=date(2026, 1, 1 + i % 28))
    data, summary = render(svc, root, tmp_path)
    doc = pages(data)
    n = len(doc)
    assert n >= 3 and summary["expenses"] == 140
    for i in range(n):
        assert f"Page {i + 1} of {n}" in doc[i].get_textpage().get_text_range()
    assert sum("Vendor" in doc[i].get_textpage().get_text_range().split("\n")[0:6].__str__() or "Amount" in doc[i].get_textpage().get_text_range()
               for i in range(2)) == 2  # the table header comes back on the next page


# ── receipts ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_each_verified_receipt_is_embedded_as_an_image_on_its_own_page(svc, root, tmp_path):
    a = receipts.store(png((300, 500), "red"), root).sha256
    b = receipts.store(png((500, 300), "blue"), root).sha256
    make(svc, "One", sha=a)
    make(svc, "Two", sha=b)
    data, summary = render(svc, root, tmp_path)
    assert summary["receipts_shown"] == 2 and summary["missing"] == [] and summary["altered"] == []
    counts = images_per_page(data)
    assert sum(counts) == 2 and counts[0] == 0 and all(c <= 1 for c in counts)
    assert "SHA-256 " + a[:16] in text_of(data) and "SHA-256 " + b[:16] in text_of(data)


def test_a_receipt_shared_by_several_expenses_is_shown_once_naming_all_of_them(svc, root, tmp_path):
    sha = receipts.store(png(), root).sha256
    for vendor in ("First", "Second", "Third"):
        make(svc, vendor, sha=sha)
    data, summary = render(svc, root, tmp_path)
    assert summary["receipts_shown"] == 1 and sum(images_per_page(data)) == 1
    text = text_of(data)
    assert all(v in text.split("Receipts")[1] for v in ("First", "Second", "Third"))


def test_a_missing_receipt_is_reported_on_its_page(svc, root, tmp_path):
    make(svc, "Gone", sha="ab" * 32)
    data, summary = render(svc, root, tmp_path)
    assert summary["missing"] == ["ab" * 32] and sum(images_per_page(data)) == 0
    assert "missing from this install" in text_of(data).replace("\n", " ")


def test_an_altered_receipt_is_never_shown(svc, root, tmp_path):
    good = receipts.store(png(color="green"), root)
    bad = receipts.store(png(color="red"), root)
    make(svc, "Good", sha=good.sha256)
    make(svc, "Tampered", sha=bad.sha256)
    bad.path.write_bytes(png(color="black"))  # same name, different bytes
    data, summary = render(svc, root, tmp_path)
    assert summary["altered"] == [bad.sha256] and summary["receipts_shown"] == 1 and sum(images_per_page(data)) == 1
    assert "no longer matches its hash" in text_of(data).replace("\n", " ")


def test_a_file_that_is_not_really_an_image_is_a_note_not_a_failed_report(svc, root, tmp_path):
    junk = receipts.store(b"\x89PNG\r\n\x1a\n" + b"this is not a picture", root).sha256  # right signature, nothing inside
    make(svc, "Junk", sha=junk)
    make(svc, "Fine", sha=receipts.store(png(), root).sha256)
    data, summary = render(svc, root, tmp_path)
    assert summary["unreadable"] == [junk] and summary["receipts_shown"] == 1 and sum(images_per_page(data)) == 1
    assert "could not be drawn" in text_of(data).replace("\n", " ")


def test_a_pdf_receipt_shows_its_first_page(svc, root, tmp_path):
    out = io.BytesIO()
    Image.new("RGB", (400, 600), "white").save(out, "PDF")
    sha = receipts.store(out.getvalue(), root).sha256
    make(svc, "PDF vendor", sha=sha)
    data, summary = render(svc, root, tmp_path)
    assert summary["receipts_shown"] == 1 and sum(images_per_page(data)) == 1


def test_receipts_can_be_left_out(svc, root, tmp_path):
    make(svc, "R", sha=receipts.store(png(), root).sha256)
    data, summary = render(svc, root, tmp_path, include_receipts=False)
    assert summary["receipts_shown"] == 0 and summary["receipts_included"] is False
    assert "Receipts" not in text_of(data).split("Totals")[0] and sum(images_per_page(data)) == 0


def test_a_sideways_phone_photo_is_stood_upright(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 degrees to view": how phones store a portrait shot
    path = tmp_path / "phone.jpg"
    Image.new("RGB", (200, 100), "white").save(path, "JPEG", exif=exif)
    data, size = report_pdf.receipt_jpeg(path)
    assert size == (100, 200) and data[:2] == b"\xff\xd8"


def test_a_huge_receipt_is_downscaled_and_a_transparent_one_gets_a_white_background(tmp_path):
    big = tmp_path / "big.png"
    Image.new("RGB", (4000, 3000), "white").save(big)
    _, size = report_pdf.receipt_jpeg(big)
    assert max(size) == report_pdf.MAX_IMAGE_PX and size == (1400, 1050)
    clear = tmp_path / "clear.png"
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(clear)
    data, _ = report_pdf.receipt_jpeg(clear)
    assert Image.open(io.BytesIO(data)).getpixel((5, 5))[0] > 240  # white, not the black a naive JPEG conversion gives


def test_an_unreadable_image_raises_a_value_error_with_no_path_in_the_message(tmp_path):
    bad = tmp_path / "secret-folder-name.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(ValueError) as caught:
        report_pdf.receipt_jpeg(bad)
    assert "secret-folder-name" not in str(caught.value)


# ── fonts ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_fonts_register_once():
    first = report_pdf.register_fonts()
    assert first == ("YX", "YX-Bold") and report_pdf.register_fonts() == first
    from reportlab.pdfbase import pdfmetrics

    assert "YX" in pdfmetrics.getRegisteredFontNames()


def test_esc_escapes_markup_and_drops_control_characters():
    assert report_pdf.esc("a <b> & \x00c") == "a &lt;b&gt; &amp; c" and report_pdf.esc(None) == ""


def test_with_no_system_font_the_one_bundled_with_reportlab_is_used():
    """Checked in a fresh process, because a font can only be registered once per process."""
    import subprocess
    import sys

    code = ("from yoraito_expenses import report_pdf as r; r.FONT_CANDIDATES = (); print(r.register_fonts());"
            "from reportlab.pdfbase import pdfmetrics; print(pdfmetrics.getFont('YX').face.name)")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "Vera" in out.stdout


# ── the API ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    monkeypatch.setattr("yoraito_expenses.paths.previews_dir", lambda: tmp_path / "pv")
    sha = receipts.store(png()).sha256
    make(svc, "Taxi", "12.50", sha=sha)
    make(svc, "Lunch", "8.00", on=date(2026, 12, 20))
    return TestClient(create_app(svc, guard=False)), svc


def temp_reports() -> int:
    return len(glob.glob(os.path.join(tempfile.gettempdir(), "report-*.pdf")))


def test_finance_gets_the_report_with_receipts_and_no_temp_file_is_left(api):
    client, svc = api
    before = temp_reports()
    r = client.get("/api/exports/report.pdf", headers=FIN)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF-")
    assert "expense-report.pdf" in r.headers["content-disposition"]
    assert sum(images_per_page(r.content)) == 1 and "carol" in text_of(r.content)
    assert temp_reports() == before


def test_the_report_follows_the_status_and_date_filters(api):
    client, svc = api
    only_nov = client.get("/api/exports/report.pdf?end=2026-11-30", headers=FIN).content
    text = text_of(only_nov)
    assert "Taxi" in text and "Lunch" not in text and "to: 2026-11-30" in text
    assert "No expenses match" in text_of(client.get("/api/exports/report.pdf?status=paid", headers=FIN).content)


def test_receipts_are_finance_only_but_the_list_alone_is_for_any_identified_person(api):
    client, svc = api
    url = "/api/exports/report.pdf"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"X-Yoraito-User": "alice"}).status_code == 409  # receipts included by default
    assert client.get(url, headers={"X-Yoraito-User": "bob", "X-Yoraito-Roles": "manager"}).status_code == 409
    plain = client.get(url + "?receipts=0", headers={"X-Yoraito-User": "alice"})
    assert plain.status_code == 200 and sum(images_per_page(plain.content)) == 0
    assert client.get(url, headers={"X-Yoraito-User": "root", "X-Yoraito-Roles": "admin"}).status_code == 200


def test_bad_dates_and_too_many_receipts_are_refused_with_a_reason(api, monkeypatch):
    client, svc = api
    assert client.get("/api/exports/report.pdf?start=nope", headers=FIN).status_code == 422
    make(svc, "Second receipt", sha=receipts.store(png(color="red")).sha256)
    monkeypatch.setattr(report_pdf, "MAX_RECEIPTS", 1)
    r = client.get("/api/exports/report.pdf", headers=FIN)
    assert r.status_code == 422 and "narrow" in r.json()["detail"] and "receipts=0" in r.json()["detail"]
    assert client.get("/api/exports/report.pdf?receipts=0", headers=FIN).status_code == 200  # leaving them out is the way out


def test_without_reportlab_the_api_says_how_to_get_it_and_leaves_no_file(api, monkeypatch):
    client, svc = api

    def missing():
        raise ImportError("the PDF report needs reportlab: pip install 'yoraito-expenses[pdf]'")

    monkeypatch.setattr(report_pdf, "_reportlab", missing)
    before = temp_reports()
    r = client.get("/api/exports/report.pdf", headers=FIN)
    assert r.status_code == 501 and "yoraito-expenses[pdf]" in r.json()["detail"] and temp_reports() == before


def test_the_report_makes_no_change_to_the_ledger(api):
    client, svc = api
    events = len(svc.log.read())
    client.get("/api/exports/report.pdf", headers=FIN)
    assert len(svc.log.read()) == events and svc.log.verify() == (True, None)
