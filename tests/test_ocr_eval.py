"""The benchmark harness itself, on a tiny synthetic CORD-shaped file and a fake engine (no real OCR needed)."""

import io
import json
from decimal import Decimal as D

import pytest

pytest.importorskip("PIL", reason="install the ocr extra: pip install -e .[ocr]")
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402
from PIL import Image  # noqa: E402

from yoraito_expenses.ocr.eval import _gt_value, evaluate  # noqa: E402
from yoraito_expenses.ocr.types import EngineResult, Line  # noqa: E402


class FakeEngine:
    """Reads every receipt as the same text; stands in for a real engine."""

    name = "fake"

    def __init__(self, text_lines):
        self.text_lines = text_lines

    def available(self):
        return True

    def run(self, image):
        return EngineResult(self.name, [Line(t) for t in self.text_lines], 0.01)


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, format="PNG")
    return buf.getvalue()


def _dataset(tmp_path, truths):
    rows = [{"image": {"bytes": _png(), "path": None},
             "ground_truth": json.dumps({"gt_parse": {"total": {"total_price": total},
                                                       "sub_total": {"subtotal_price": sub, "tax_price": tax}}})}
            for total, sub, tax in truths]
    path = tmp_path / "cord.parquet"
    pq.write_table(pa.Table.from_pylist(rows), path)
    return path


@pytest.mark.parametrize("raw,expected", [("365.000", D("365000")), ("365,000", D("365000")),
                                          ("Rp 365,000.00", D("365000.00")), ("1.591.600", D("1591600"))])
def test_ground_truth_uses_the_same_separator_rules_as_the_extractor(raw, expected):
    assert _gt_value({"total": {"total_price": raw}}, "total") == expected


def test_a_list_of_totals_is_not_a_clean_label():
    assert _gt_value({"total": [{"total_price": "1"}, {"total_price": "2"}]}, "total") is None


def test_report_counts_accuracy_and_precision_at_high_confidence(tmp_path):
    path = _dataset(tmp_path, [("8.91", "8.25", "0.66"), ("8.91", "8.25", "0.66"), ("50.00", "45.00", "5.00")])
    # Reads the first two receipts right and the third wrong (its truth is 50.00, the engine says 8.91).
    report = evaluate(path, engines=[FakeEngine(["Subtotal 8.25", "Tax 0.66", "TOTAL 8.91"])])
    assert report.receipts == 3
    tally = report.ensemble["total"]
    assert (tally.n, tally.correct) == (3, 2)
    assert "fake" in report.engines
    rendered = report.render()
    assert "3 receipts" in rendered and "ensemble" in rendered and "precision @ high" in rendered


def test_missing_ground_truth_fields_are_skipped_not_counted_wrong(tmp_path):
    path = _dataset(tmp_path, [("8.91", None, None)])
    report = evaluate(path, engines=[FakeEngine(["Subtotal 8.25", "Tax 0.66", "TOTAL 8.91"])])
    assert report.ensemble["total"].n == 1
    assert report.ensemble["subtotal"].n == 0 and report.ensemble["tax"].n == 0
