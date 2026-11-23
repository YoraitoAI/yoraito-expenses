"""Content-addressed receipt storage.

A receipt is stored once, under the SHA-256 of its bytes, and never modified: the hash on an expense is proof of
exactly which file the claim was made on, and uploading the same file twice is detectable. Only images and PDFs
are accepted, identified by their leading bytes (a ``.jpg`` extension proves nothing), and size is capped, because
this is the one place untrusted files enter the daemon.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .paths import receipts_dir

MAX_BYTES = int(os.environ.get("YORAITO_MAX_RECEIPT_BYTES", 15 * 1024 * 1024))
_SHA = re.compile(r"^[0-9a-f]{64}$")

# magic prefix -> (extension, media type)
_SIGNATURES = [
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"%PDF-", "pdf", "application/pdf"),
    (b"RIFF", "webp", "image/webp"),  # confirmed below: bytes 8-12 must be WEBP
]


class ReceiptError(ValueError):
    """The upload is not an acceptable receipt."""


@dataclass(frozen=True)
class StoredReceipt:
    sha256: str
    extension: str
    media_type: str
    size: int
    path: Path
    already_stored: bool


def sniff(data: bytes) -> tuple[str, str]:
    """``(extension, media type)`` from the file's own bytes, or raise :class:`ReceiptError`."""
    for prefix, ext, media in _SIGNATURES:
        if data.startswith(prefix):
            if ext == "webp" and data[8:12] != b"WEBP":
                continue
            return ext, media
    raise ReceiptError("receipts must be PNG, JPEG, WebP or PDF files")


def store(data: bytes, root: Path | None = None) -> StoredReceipt:
    """Save ``data`` by hash. Storing the same bytes again returns the existing file untouched."""
    if not data:
        raise ReceiptError("the file is empty")
    if len(data) > MAX_BYTES:
        raise ReceiptError(f"the file is larger than the {MAX_BYTES // (1024 * 1024)} MB limit")
    ext, media = sniff(data)
    digest = hashlib.sha256(data).hexdigest()
    folder = (root or receipts_dir()) / digest[:2]
    path = folder / f"{digest}.{ext}"
    existed = path.exists()
    if not existed:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return StoredReceipt(digest, ext, media, len(data), path, existed)


def find(sha256: str, root: Path | None = None) -> StoredReceipt | None:
    """The stored receipt with this hash, or ``None``. The hash is validated, so it can never name a path."""
    if not _SHA.match(sha256 or ""):
        return None
    folder = (root or receipts_dir()) / sha256[:2]
    for ext, media in (("png", "image/png"), ("jpg", "image/jpeg"), ("pdf", "application/pdf"),
                       ("webp", "image/webp")):
        path = folder / f"{sha256}.{ext}"
        if path.exists():
            return StoredReceipt(sha256, ext, media, path.stat().st_size, path, True)
    return None


def preview(sha256: str, root: Path | None = None, cache: Path | None = None) -> tuple[Path, str] | None:
    """A file a browser can draw for this receipt, and its media type, or ``None`` if there is no such receipt.

    An image is its own preview. A PDF is rendered once (page 1, the page that is read) to a PNG kept beside the
    receipts, so the highlight boxes from OCR, which are percentages of that page, line up with what is shown.
    Raises ``UnreadablePdf`` (a ``ValueError``) for a PDF that cannot be rendered.
    """
    found = find(sha256, root)
    if found is None:
        return None
    if found.extension != "pdf":
        return found.path, found.media_type
    from .paths import previews_dir

    out = (cache or previews_dir()) / f"{sha256}.png"
    if not out.exists():
        from .ocr.preprocess import render_pdf  # needs the 'ocr' extra, like reading the receipt does

        image, _ = render_pdf(found.path.read_bytes())
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".png.tmp")
        image.save(tmp, "PNG")
        tmp.replace(out)
    return out, "image/png"


def verify(sha256: str, root: Path | None = None) -> bool:
    """Does the stored file still hash to its name? False if it is missing or was altered."""
    found = find(sha256, root)
    return found is not None and hashlib.sha256(found.path.read_bytes()).hexdigest() == sha256
