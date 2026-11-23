"""Image preparation shared by every engine, so they all see the same pixels."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

Image.MAX_IMAGE_PIXELS = 60_000_000  # a decompression-bomb guard for untrusted uploads

TARGET_LONG_SIDE = 2000  # phone photos are bigger; tiny scans get upscaled so thin text has enough pixels


PDF_RENDER_LONG_SIDE = 2000  # pixels: enough for small print, and a hard cap so a huge page size cannot exhaust memory
_PDF_MAGIC = b"%PDF-"


class UnreadablePdf(ValueError):
    """The PDF cannot be rendered (damaged, password-protected, or not really a PDF)."""


def is_pdf(data: bytes) -> bool:
    return data[:5] == _PDF_MAGIC


def render_pdf(data: bytes) -> tuple[Image.Image, int]:
    """Page 1 of a PDF as an image, and how many pages the document has.

    Receipts and invoices are one page in practice, so only the first is read; the page count is returned so the
    caller can say so rather than silently ignore the rest. The render is scaled so its long side is about
    ``PDF_RENDER_LONG_SIDE`` pixels whatever the page size, which also bounds memory.
    """
    import pypdfium2 as pdfium  # imported here: it is only needed for PDFs, and ships with the 'ocr' extra

    try:
        document = pdfium.PdfDocument(data)
        pages = len(document)
        if pages == 0:
            raise UnreadablePdf("the PDF has no pages")
        page = document[0]
        width, height = page.get_size()  # in points
        if width <= 0 or height <= 0:
            raise UnreadablePdf("the PDF page has no size")
        image = page.render(scale=PDF_RENDER_LONG_SIDE / max(width, height)).to_pil().convert("RGB")
    except UnreadablePdf:
        raise
    except Exception as exc:  # noqa: BLE001 - pdfium raises its own error types for damaged or encrypted files
        raise UnreadablePdf(f"the PDF could not be read ({type(exc).__name__}); it may be damaged or password-protected") from exc
    return image, pages


def page_count(source: bytes | str | Path) -> int:
    """1 for an image; the number of pages for a PDF."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    return render_pdf(data)[1] if is_pdf(data) else 1


def load(source: bytes | str | Path) -> Image.Image:
    """Open a receipt from bytes or a path: an image (honouring the camera's rotation flag) or page 1 of a PDF."""
    data = source if isinstance(source, bytes) else None
    if data is None and Path(source).suffix.lower() == ".pdf":
        data = Path(source).read_bytes()
    if data is not None and is_pdf(data):
        return render_pdf(data)[0]
    img = Image.open(io.BytesIO(data) if data is not None else source)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def prepare(image: Image.Image, variant: str = "raw") -> Image.Image:
    """``raw``: only size-normalised. ``clean``: grayscale, auto-contrast and a light sharpen."""
    w, h = image.size
    long_side = max(w, h)
    if long_side < 1200 or long_side > TARGET_LONG_SIDE:
        scale = TARGET_LONG_SIDE / long_side if long_side > TARGET_LONG_SIDE else 1500 / long_side
        image = image.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    if variant == "raw":
        return image
    if variant == "clean":
        return ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1).filter(ImageFilter.SHARPEN).convert("RGB")
    raise ValueError(f"unknown preprocess variant {variant!r}")
