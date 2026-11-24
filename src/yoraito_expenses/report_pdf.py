"""A printable expense report as a PDF: the list, totals by category and GL account, and the receipt images.

Built with ReportLab (the standard Python PDF library; its Platypus layer) and Pillow, rather than anything of our own:
a document template with repeating table headers, a "Page x of y" footer, document metadata, compressed streams, and an
embedded TrueType font so accented and non-Latin names print instead of turning into boxes.

Things that are easy to get wrong, and are not:

* **Markup injection.** ReportLab's ``Paragraph`` parses a small markup language, including ``<img src="...">`` that reads
  a file from disk. A vendor name or description comes from a receipt or a person, so *every* piece of text is escaped
  before it reaches a ``Paragraph``; ``<img src="/etc/passwd">`` prints as the literal characters.
* **Characters the font lacks.** A glyph missing from the font prints as a blank or a box with no warning. The font is the
  best one the system has (DejaVu Sans, Arial, else the Latin-1 Bitstream Vera inside ReportLab), and any character it still
  cannot draw becomes a visible ``?``, is counted, and page 1 says so and points to the exports that hold the exact text.
* **Money.** Amounts are the exact decimal strings from the ledger, summed as ``Decimal``, never a float.
* **Receipts.** Each file is re-hashed before it is embedded. A receipt that is missing, altered, or cannot be drawn is
  listed on the page that would have shown it, never silently skipped and never shown unverified. Images are corrected for
  their EXIF orientation and downscaled to JPEG, so a report of many phone photos stays a sensible size.

This is a human-readable report, not an archival (PDF/A) or tagged (accessible) document; the evidence pack is the
machine-checkable record, and the footer says whether the audit log's hash chain was intact when this was made.
"""

from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import IO
from xml.sax.saxutils import escape as _xml_escape

from . import receipts

MAX_IMAGE_PX = 1400  # longest side of an embedded receipt
JPEG_QUALITY = 82
MAX_RECEIPTS = 300  # one report; above this the caller is asked to narrow the selection
# Fonts to try, best coverage first: DejaVu Sans (Latin, Greek, Cyrillic; Linux and the Docker image), then Arial (Windows,
# macOS). The Bitstream Vera that ships inside ReportLab (Latin-1 only, always present) is the last resort.
FONT_CANDIDATES = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def esc(value: object) -> str:
    """Text made safe for a ReportLab ``Paragraph``: markup characters escaped and control characters removed."""
    return _xml_escape(_CONTROL.sub("", "" if value is None else str(value)))


def printable(text: str, supported: set[int] | None) -> tuple[str, int]:
    """``text`` with every character the font cannot draw replaced by ``?``, and how many were replaced.

    ``supported`` is the font's set of code points; ``None`` means do not check.
    """
    if supported is None:
        return text, 0
    out, lost = [], 0
    for ch in text:
        if ch.isspace() or ord(ch) in supported:
            out.append(ch)
        else:
            out.append("?")
            lost += 1
    return "".join(out), lost


def _reportlab():
    try:
        import reportlab.lib.colors  # noqa: F401
        from reportlab import platypus  # noqa: F401
    except ImportError as error:
        raise ImportError("the PDF report needs reportlab: pip install 'yoraito-expenses[pdf]'") from error


def register_fonts() -> tuple[str, str]:
    """Register an embeddable Unicode font and return ``(regular, bold)`` names. Safe to call repeatedly."""
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "YX" in pdfmetrics.getRegisteredFontNames():
        return "YX", "YX-Bold"
    import reportlab

    bundled = Path(reportlab.__file__).parent / "fonts"
    choices = [(Path(r), Path(b)) for r, b in FONT_CANDIDATES] + [(bundled / "Vera.ttf", bundled / "VeraBd.ttf")]
    for regular, bold in choices:
        if regular.exists() and bold.exists():
            pdfmetrics.registerFont(TTFont("YX", str(regular)))
            pdfmetrics.registerFont(TTFont("YX-Bold", str(bold)))
            pdfmetrics.registerFontFamily("YX", normal="YX", bold="YX-Bold", italic="YX", boldItalic="YX-Bold")
            addMapping("YX", 0, 0, "YX")
            addMapping("YX", 1, 0, "YX-Bold")
            return "YX", "YX-Bold"
    raise RuntimeError("no TrueType font is available for the PDF report")


def font_codepoints() -> set[int]:
    """The code points the registered report font can draw."""
    from reportlab.pdfbase import pdfmetrics

    register_fonts()
    return set(pdfmetrics.getFont("YX").face.charToGlyph)


def receipt_jpeg(path: Path) -> tuple[bytes, tuple[int, int]]:
    """The receipt as upright, downscaled JPEG bytes and its size in pixels. Raises ValueError if it cannot be read."""
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as opened:
            image = ImageOps.exif_transpose(opened)  # a phone photo is stored sideways with a rotation flag
            if image.mode in ("RGBA", "LA", "P"):
                rgba = image.convert("RGBA")
                flat = Image.new("RGB", rgba.size, "white")
                flat.paste(rgba, mask=rgba.split()[3])
                image = flat
            else:
                image = image.convert("RGB")
            image.thumbnail((MAX_IMAGE_PX, MAX_IMAGE_PX))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
            return out.getvalue(), image.size
    except Exception as error:  # noqa: BLE001 - any unreadable or hostile image is a note, not a failed report
        raise ValueError(f"the image could not be read ({type(error).__name__})") from None


def _dec(value) -> Decimal:
    return Decimal(str(value))


def build(dest: IO[bytes], expenses: list[dict], *, category_names: dict[str, str] | None = None, log_intact: bool,
          first_break_line: int | None, events_in_log: int, generated_by: str, filters: dict | None = None,
          include_receipts: bool = True, receipts_root: Path | None = None, previews: Path | None = None,
          now: datetime | None = None) -> dict:
    """Write the report to ``dest`` and return a summary: counts, and which receipts were missing, altered or unreadable."""
    _reportlab()
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    regular, bold = register_fonts()
    covered = font_codepoints()
    lost_characters = [0]

    def t(value: object) -> str:
        """User-supplied text, made drawable (characters the font lacks become '?', counted) and then markup-safe."""
        text, lost = printable(_CONTROL.sub("", "" if value is None else str(value)), covered)  # control characters are dropped, not counted
        lost_characters[0] += lost
        return esc(text)

    now = now or datetime.now(timezone.utc)
    names = category_names or {}
    stamp = now.strftime("%Y-%m-%d %H:%M UTC")
    navy = colors.HexColor("#0B1E3D")
    grey = colors.HexColor("#555555")

    base = ParagraphStyle("base", fontName=regular, fontSize=8.5, leading=10.5, wordWrap="CJK")
    right = ParagraphStyle("right", parent=base, alignment=TA_RIGHT)
    small = ParagraphStyle("small", parent=base, fontSize=7.5, leading=9.5, textColor=grey)
    title = ParagraphStyle("title", parent=base, fontName=bold, fontSize=18, leading=22, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=base, fontName=bold, fontSize=12, leading=15, spaceBefore=10, spaceAfter=4)
    head = ParagraphStyle("head", parent=base, fontName=bold, textColor=colors.white)
    head_right = ParagraphStyle("head_right", parent=head, alignment=TA_RIGHT)

    class NumberedCanvas(rl_canvas.Canvas):
        """The standard ReportLab pattern for 'Page x of y': remember each page, then draw the footer once the total is known."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages: list[dict] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self.setFont(regular, 7)
                self.setFillColor(colors.HexColor("#666666"))
                self.drawString(15 * mm, 8 * mm, f"Expense report · generated {stamp}")
                self.drawRightString(A4[0] - 15 * mm, 8 * mm, f"Page {self._pageNumber} of {total}")
                super().showPage()
            super().save()

    selected = sorted(expenses, key=lambda e: (str(e["date"]), e["created_at"], e["id"]))
    story = [Paragraph("Expense report", title)]
    scope = [f"{k}: {v}" for k, v in (filters or {}).items() if v]
    meta = [f"Generated {stamp} by {t(generated_by)}", t("; ".join(scope)) if scope else "All expenses"]
    story += [Paragraph(" · ".join(meta), small), Spacer(1, 6)]
    notice_slot = len(story)  # a notice about unprintable characters goes here, once every name has been counted

    totals_by_currency: dict[str, Decimal] = {}
    for e in selected:
        totals_by_currency[e["base_currency"]] = totals_by_currency.get(e["base_currency"], Decimal(0)) + _dec(e["base_amount"])
    total_text = ", ".join(f"{amount} {cur}" for cur, amount in sorted(totals_by_currency.items())) or "0"
    story.append(Paragraph(f"<b>{len(selected)} expense{'s' if len(selected) != 1 else ''}</b> · total {esc(total_text)}", base))
    story.append(Spacer(1, 8))

    # the expense list
    rows = [[Paragraph(h, head) for h in ("Date", "Vendor", "Category", "Owner", "Status")] + [Paragraph("Amount", head_right)]]
    for e in selected:
        detail = f"<br/><font size='7' color='#555555'>{t(e['description'])}</font>" if e.get("description") else ""
        category = t(names.get(e.get("category_id") or "", e.get("category_id")) or "")
        gl = f"<br/><font size='7' color='#555555'>GL {t(e['gl_account'])}</font>" if e.get("gl_account") else ""
        foreign = ""
        if e["currency"] != e["base_currency"]:
            foreign = f"<br/><font size='7' color='#555555'>{esc(e['amount'])} {esc(e['currency'])}</font>"
        rows.append([Paragraph(esc(str(e["date"])[:10]), base),
                     Paragraph(f"{t(e.get('vendor') or '(no vendor)')}{detail}", base),
                     Paragraph(f"{category}{gl}", base), Paragraph(t(e["owner"]), base), Paragraph(esc(e["status"]), base),
                     Paragraph(f"<b>{esc(e['base_amount'])}</b> {esc(e['base_currency'])}{foreign}", right)])
    if len(rows) == 1:
        story.append(Paragraph("No expenses match.", base))
    else:
        table = Table(rows, colWidths=[23 * mm, 51 * mm, 31 * mm, 20 * mm, 19 * mm, 36 * mm], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F5F8")]),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#D5DAE1")),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        story.append(table)

    # totals by category and GL account
    groups: dict[tuple[str, str, str], list] = {}
    for e in selected:
        key = (names.get(e.get("category_id") or "", e.get("category_id")) or "(none)", e.get("gl_account") or "(none)", e["base_currency"])
        bucket = groups.setdefault(key, [0, Decimal(0)])
        bucket[0] += 1
        bucket[1] += _dec(e["base_amount"])
    if groups:
        story.append(Paragraph("Totals by category and GL account", h2))
        trows = [[Paragraph(h, head) for h in ("Category", "GL account", "Expenses")] + [Paragraph("Total", head_right)]]
        for (category, gl, currency), (count, total) in sorted(groups.items(), key=lambda kv: (-kv[1][1], kv[0])):
            trows.append([Paragraph(t(category), base), Paragraph(t(gl), base), Paragraph(str(count), base),
                          Paragraph(f"{total} {esc(currency)}", right)])
        totals_table = Table(trows, colWidths=[70 * mm, 45 * mm, 25 * mm, 40 * mm], repeatRows=1)
        totals_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                          ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#D5DAE1"))]))
        story.append(totals_table)

    ok_colour, bad_colour = colors.HexColor("#1B5E20"), colors.HexColor("#B71C1C")
    integrity = (f"The audit log's hash chain was intact when this report was made ({events_in_log} events)." if log_intact
                 else f"WARNING: the audit log's hash chain is BROKEN at line {first_break_line}; do not rely on this report.")
    story += [Spacer(1, 10), Paragraph(esc(integrity), ParagraphStyle("integrity", parent=small, textColor=ok_colour if log_intact else bad_colour,
                                                                      fontName=regular if log_intact else bold))]

    summary = {"expenses": len(selected), "receipts_shown": 0, "missing": [], "altered": [], "unreadable": [],
               "receipts_included": include_receipts, "unprintable": 0}

    # the receipts, one page each, every file verified before it is drawn
    if include_receipts:
        by_sha: dict[str, list[dict]] = {}
        for e in selected:
            if e.get("receipt_sha256"):
                by_sha.setdefault(e["receipt_sha256"], []).append(e)
        if by_sha:
            story += [PageBreak(), Paragraph("Receipts", title)]
        for index, (sha, owners) in enumerate(sorted(by_sha.items(), key=lambda kv: (str(kv[1][0]["date"]), kv[0]))):
            if index:
                story.append(PageBreak())
            lines = [f"{t(e.get('vendor') or '(no vendor)')} · {esc(str(e['date'])[:10])} · {esc(e['base_amount'])} "
                     f"{esc(e['base_currency'])} · {t(e['owner'])}" for e in owners[:6]]
            if len(owners) > 6:
                lines.append(f"and {len(owners) - 6} more")
            caption = Paragraph("<br/>".join(lines) + f"<br/><font size='7' color='#555555'>SHA-256 {sha[:16]}…</font>", base)
            problem = ParagraphStyle("problem", parent=base, textColor=bad_colour)
            note = None
            if receipts.find(sha, receipts_root) is None:
                summary["missing"].append(sha)
                note = "The receipt file is missing from this install, so it cannot be shown."
            elif not receipts.verify(sha, receipts_root):
                summary["altered"].append(sha)
                note = "The receipt file no longer matches its hash (it was altered after upload), so it is not shown."
            else:
                try:
                    shown, _ = receipts.preview(sha, receipts_root, previews)  # a PDF receipt shows its first page
                    data, (width, height) = receipt_jpeg(shown)
                except Exception as error:  # noqa: BLE001 - e.g. a damaged PDF, or no PDF renderer installed
                    summary["unreadable"].append(sha)
                    note = f"The receipt could not be drawn here ({str(error)[:120]}). The original file is in the evidence pack."
                else:
                    scale = min((180 * mm) / width, (215 * mm) / height)
                    story.append(KeepTogether([caption, Spacer(1, 6), Image(io.BytesIO(data), width=width * scale, height=height * scale)]))
                    summary["receipts_shown"] += 1
                    continue
            story.append(KeepTogether([caption, Spacer(1, 6), Paragraph(esc(note), problem)]))

    summary["unprintable"] = lost_characters[0]
    if lost_characters[0]:
        count = lost_characters[0]
        story.insert(notice_slot, Paragraph(
            esc(f"{count} character{'s' if count != 1 else ''} in names could not be printed with the font available and show as ?. "
                "The exact text is in the CSV, Excel and evidence pack exports."), ParagraphStyle("lost", parent=small, textColor=bad_colour)))

    doc = SimpleDocTemplate(dest, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=16 * mm,
                            title="Expense report", author=_CONTROL.sub("", generated_by), creator="yoraito-expenses",
                            subject=f"{len(selected)} expenses", pageCompression=1)
    doc.build(story, canvasmaker=NumberedCanvas)
    return summary
