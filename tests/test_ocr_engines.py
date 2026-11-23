"""Engine smoke tests: skipped when an engine is not installed, so CI without OCR still passes."""

from decimal import Decimal as D

import pytest

pytest.importorskip("PIL", reason="install the ocr extra: pip install -e .[ocr]")
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from yoraito_expenses.ocr import scan
from yoraito_expenses.ocr.engines import RapidOcrEngine, TesseractEngine, get_engines


@pytest.fixture
def receipt(tmp_path):
    rows = ["BLUE BOTTLE CAFE", "Date: 2026-11-14", "Latte            4.50", "Croissant        3.75",
            "Subtotal         8.25", "Tax (8%)         0.66", "TOTAL            8.91"]
    img = Image.new("RGB", (760, 420), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("consola.ttf", 34)
    except OSError:
        font = ImageFont.load_default(size=34)
    for i, row in enumerate(rows):
        draw.text((30, 20 + i * 52), row, fill="black", font=font)
    path = tmp_path / "r.png"
    img.save(path)
    return path


def test_unknown_engine_is_an_error():
    with pytest.raises(ValueError):
        get_engines(["nope"])


@pytest.mark.skipif(not TesseractEngine().available(), reason="tesseract not installed")
def test_tesseract_reads_the_total(receipt):
    out = scan(receipt, ["tesseract"])
    assert out["suggestion"]["total"]["value"] == str(D("8.91"))


@pytest.mark.skipif(not RapidOcrEngine().available(), reason="rapidocr not installed")
def test_rapidocr_reads_the_total(receipt):
    out = scan(receipt, ["rapidocr"])
    assert out["suggestion"]["total"]["value"] == str(D("8.91"))


@pytest.mark.skipif(len(get_engines()) < 2, reason="needs two engines")
def test_ensemble_is_high_confidence_and_result_is_cached(receipt, tmp_path):
    cache = tmp_path / "cache"
    first = scan(receipt, cache_dir=cache)
    assert first["suggestion"]["total"]["confidence"] == "high"
    assert any(cache.iterdir())
    again = scan(receipt, cache_dir=cache)
    assert again["engines"].keys() == first["engines"].keys()


def test_no_engine_installed_reports_clearly(monkeypatch, receipt):
    monkeypatch.setattr("yoraito_expenses.ocr.pipeline.get_engines", lambda names=None: [])
    assert scan(receipt)["error"] == "no OCR engine is installed"


def test_scan_keeps_the_size_of_the_image_the_engines_read(receipt):
    """Line boxes are in pixels of the prepared image, so the result must say how big it was."""
    out = scan(receipt, ["tesseract"])
    width, height = out["image"]["width"], out["image"]["height"]
    assert width > 0 and height > 0
    source = Image.open(receipt)
    assert abs(width / height - source.width / source.height) < 0.01  # resized, never stretched
    boxes = [line["box"] for line in out["engines"]["tesseract"]["lines"]]
    assert boxes and all(0 <= x0 < x1 <= width + 2 and 0 <= y0 < y1 <= height + 2 for x0, y0, x1, y1 in boxes)
