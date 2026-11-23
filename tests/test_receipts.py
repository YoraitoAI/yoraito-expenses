import hashlib

import pytest

from yoraito_expenses import receipts

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.7\n" + b"x" * 32


def test_store_is_content_addressed_and_idempotent(tmp_path):
    first = receipts.store(PNG, tmp_path)
    assert first.sha256 == hashlib.sha256(PNG).hexdigest() and not first.already_stored
    assert first.path.read_bytes() == PNG and first.media_type == "image/png"
    again = receipts.store(PNG, tmp_path)
    assert again.already_stored and again.path == first.path


def test_file_type_comes_from_the_bytes_not_a_name(tmp_path):
    assert receipts.store(PDF, tmp_path).extension == "pdf"
    with pytest.raises(receipts.ReceiptError):
        receipts.store(b"MZ\x90\x00 an executable pretending to be a receipt.jpg", tmp_path)
    with pytest.raises(receipts.ReceiptError):  # RIFF that is not WebP (e.g. a WAV)
        receipts.store(b"RIFF\x00\x00\x00\x00WAVEfmt ", tmp_path)


def test_empty_and_oversized_files_are_refused(tmp_path, monkeypatch):
    with pytest.raises(receipts.ReceiptError):
        receipts.store(b"", tmp_path)
    monkeypatch.setattr(receipts, "MAX_BYTES", 10)
    with pytest.raises(receipts.ReceiptError):
        receipts.store(PNG, tmp_path)


def test_find_never_follows_a_path(tmp_path):
    stored = receipts.store(PNG, tmp_path)
    assert receipts.find(stored.sha256, tmp_path).path == stored.path
    for bad in ("../../etc/passwd", "ab", "", stored.sha256.upper(), stored.sha256 + "/.."):
        assert receipts.find(bad, tmp_path) is None


def test_verify_detects_a_tampered_file(tmp_path):
    stored = receipts.store(PNG, tmp_path)
    assert receipts.verify(stored.sha256, tmp_path)
    stored.path.write_bytes(PNG + b"edited")
    assert not receipts.verify(stored.sha256, tmp_path)
    assert not receipts.verify("0" * 64, tmp_path)
