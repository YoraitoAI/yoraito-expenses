# OCR benchmark

How well do the local OCR engines, and the ensemble that reconciles them (docs/decisions.md D6), read receipts?
This page records the method, the numbers, what they taught us, and what they do **not** show.

## Method

- **Data:** the CORD-v2 test split (`naver-clova-ix/cord-v2` on Hugging Face, CC-BY-4.0): 100 photographed
  Indonesian receipts with labelled `total`, `subtotal` and `tax`. It is not in the repo (`eval_data/` is
  git-ignored); download one file, then run the command below.
- **Scoring:** exact match against the label, as decimals. The label is parsed with the same separator rules as the
  extractor, because CORD writes the same rupiah amount as `365.000`, `365,000` and `365,000.00`.
- **Per field:** an engine is scored on its own top candidate. The ensemble is scored on the reconciled value.
  Receipts without a clean label for a field (missing, or several totals) are skipped for that field, so the
  counts differ per field.
- **Two numbers for the ensemble, because accuracy alone is not enough:**
  - *coverage @ high*: how many readings it called high confidence;
  - *precision @ high*: how many of those were right. If this is not near 100%, "high" is only a colour and a
    person must still check everything.

```bash
# one-time download (234 MB), then:
yoraito-expenses ocr-eval eval_data/cord/test.parquet --limit 100 --cache eval_data/cache \
    --report eval_data/reports/cord.json
```

## Results (100 receipts, `raw` preprocessing)

| | total (n=95) | subtotal (n=65) | tax (n=41) |
|---|---|---|---|
| Tesseract (psm 6) | 34.0% | 18.8% | 10.0% |
| RapidOCR (PP-OCRv6 small) | 88.4% | 67.7% | 70.7% |
| **Ensemble** | **91.6%** | 67.7% | 70.7% |
| Ensemble coverage @ high | 34.7% (33 receipts) | 33.8% (22) | 34.1% (14) |
| Ensemble precision @ high | 100% (33/33) | 100% (22/22) | 92.9% (13/14) |

Time per receipt on the development laptop (Windows, hybrid i5, CPU only): Tesseract 0.5 s, RapidOCR 7.5 s.

## What we learned

1. **The first run said the ensemble was worse than its best engine** (68% vs 76% on totals, and "high" was right
   only 84% of the time). Three causes, all ours and none of them the engines:
   - the benchmark's own label parser stripped the decimal point (`365,000.00` became `36500000`);
   - the extractor treated `Total quantity 3` and cash/change lines as totals;
   - the reconciler broke ties by engine order and counted `total == subtotal` as strong evidence.

   Fixing those moved the ensemble from 68% to 90.5%, ahead of RapidOCR alone. The lesson: measure before
   trusting, and measure the harness too.
2. **Tesseract adds little on photographed receipts.** The correct total appears anywhere in its text for only 40
   of 95 receipts (RapidOCR: 87). Sweeping page-segmentation modes (3, 4, 6, 11) and a "clean" preprocessing variant
   stayed within 19-39% on totals, so this is not a settings problem. The ensemble's gain comes from voting plus
   the arithmetic check, not from Tesseract reading better.
3. **Extraction, not recognition, was the larger loss for the strong engine.** RapidOCR's text contains the right
   total for 87 of 95 receipts. The first extractor found it in only about 72 (that run also used the flawed
   labels, so treat 72 as approximate); the current rules find it in 84.
4. **Detection at full photo resolution dominated RapidOCR's time.** Bounding the detector's long side to 960 px
   and capping ONNX threads kept accuracy (87.4% -> 88.4% on totals) and reduced time per receipt (9.0 s -> 7.5 s).

## Real receipts (25 Nov 2026)

CORD is Indonesian and tidy. Eight freely licensed photos and scans from Wikimedia Commons (US restaurant, fuel and shop receipts, a
skewed photo, an old multi-part form) showed what it does not. The OCR text of each is kept in `tests/data/real_receipt_lines.json` and
pinned in `tests/test_ocr_real_receipts.py`. What they found, and what changed:

- **`1/4/25` read as 1 April on a receipt from the United States.** An American address (a state and ZIP code, or "USD") now makes
  month-first the first reading; the other reading is named in the note. It is still flagged, never "high". A bare `$` does not count:
  Australia, Canada and Singapore use it too.
- **A ticket number taken as the total, with high confidence** (fuel receipts have no "total" label). The fallback total now skips lines
  that name something (ticket, approval, invoice, pump, `#`), and on a receipt that writes money with cents it ignores numbers that are
  not written that way (`55687`; `13.132` gallons, which was being read as thirteen thousand). A total nobody labelled is never "high".
- **A stray `¥` made a US fuel receipt yen.** A currency symbol now counts only next to a digit, and an American address says dollars.
- **Vendor.** Greetings ("Welcome to"), store numbers (`#207`) and stray marks are dropped, and when engines disagree the better
  engine's spelling is the one shown.

Cost, measured on the same 100 CORD receipts: the ensemble's total accuracy is unchanged (91.6%) and precision when "high" is still 100%,
but coverage when "high" fell from 38.9% to 34.7% because totals with no label are now "medium" at best, and Tesseract alone dropped
from 36.2% to 34.0% on the total (the ensemble did not move). Not fixed: a badly skewed photo (the Key West receipt) stays unreadable and
is reported as low confidence, and a two-digit year before 2000 is rejected.

## What this does not show

- **It is one dataset.** CORD is photographed Indonesian receipts. Clean PDF receipts, US/EU formats, thermal
  paper and handwriting may behave differently. SROIE (which also labels vendor and date) and a set of real
  receipts from actual users should be added before any claim beyond "works on this set".
- **Small samples at "high".** 100% on 37 receipts means no high-confidence total was wrong in 37, not that
  mistakes cannot happen; tax is already at 92.9% on 14. **Do not use "high" to skip the review step.** The
  product design keeps a person confirming every field.
- **Vendor, date and currency are not scored here** (CORD has no labels for them); they are covered only by unit
  tests.
- **Subtotal and tax are weak** (about 68-71%): few receipts print them, and extraction there is less reliable.
- **Speed is machine-dependent and noisy.** On the same laptop, a single synthetic receipt took RapidOCR about
  2 s inside the Linux Docker image against 6-10 s on the Windows host. That is one image, not a benchmark, but
  it suggests the Windows ONNX path is the slow one. 7.5 s still means OCR must run in the background of an
  upload, with a "reading receipt" state.
- **Larger RapidOCR model sets** (v6 medium, v5/v4 server) are opt-in and unbenchmarked: they were too slow on this
  machine to evaluate (v6 medium: about 130 s for one small image). Try them with
  `ocr-eval --engines rapidocr,rapidocr-v6m --limit 10` on faster hardware.

## Next

A second strong engine would help more than anything else here. Candidates are a PyTorch-based engine (EasyOCR,
docTR; heavy install) or an opt-in local vision model through the AI gateway. Whichever it is, it should earn its
place on this benchmark first.
