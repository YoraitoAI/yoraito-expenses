"""Image preparation shared by every engine, so they all see the same pixels."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

Image.MAX_IMAGE_PIXELS = 60_000_000  # a decompression-bomb guard for untrusted uploads

TARGET_LONG_SIDE = 2000  # phone photos are bigger; tiny scans get upscaled so thin text has enough pixels


def load(source: bytes | str | Path) -> Image.Image:
    """Open an image from bytes or a path, honouring the camera's rotation flag."""
    img = Image.open(io.BytesIO(source) if isinstance(source, bytes) else source)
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
