"""Time-based one-time passwords (RFC 6238), the codes authenticator apps show. Standard library only.

Written to the RFC and checked against its published test vectors, because the usual ways to get this wrong are silent:
using the *text* of the base32 secret as the HMAC key instead of the bytes it encodes (codes then never match a real
authenticator app), comparing codes with ``==`` (a timing leak), and accepting the same code twice (replay).

* The secret is 20 random bytes (the size of the SHA-1 output, RFC 4226 section 4), shown to people as unpadded base32.
* A code is HOTP (RFC 4226) of the 30-second time step, 6 digits, HMAC-SHA1: the combination every authenticator app supports.
* A code is accepted for the current step and one either side (a phone clock a few seconds off), with every candidate checked
  in constant time and without an early exit.
* **Replay**: a code is accepted only for a step *later* than the last one used for that account, so a code that was just used
  (or observed over someone's shoulder) is worthless the moment it works once.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote

DIGITS = 6
PERIOD = 30
WINDOW = 1  # steps either side of now


def new_secret() -> bytes:
    return secrets.token_bytes(20)


def to_base32(secret: bytes) -> str:
    """The secret as authenticator apps expect it: uppercase base32 without padding."""
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def from_base32(text: str) -> bytes:
    """Decode a base32 secret, tolerating the spaces, dashes and lower case people type. Raises ValueError if it is not base32."""
    cleaned = "".join(text.split()).replace("-", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def hotp(secret: bytes, counter: int, digits: int = DIGITS) -> str:
    """RFC 4226: the code for one counter value. The HMAC key is the secret's bytes."""
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(binary % 10 ** digits).zfill(digits)


def step_at(now: float) -> int:
    return int(now) // PERIOD


def code_at(secret: bytes, now: float, digits: int = DIGITS) -> str:
    """RFC 6238: the code at a moment in time."""
    return hotp(secret, step_at(now), digits)


def normalise_code(text: str) -> str | None:
    """The digits of a typed code (spaces allowed, as authenticator apps print them as '123 456'), or None if it is not one."""
    digits = "".join(str(text).split())
    return digits if len(digits) == DIGITS and digits.isascii() and digits.isdigit() else None


def verify(secret: bytes, code: str, now: float, last_used_step: int = -1) -> int | None:
    """The time step ``code`` is valid for, or None.

    Only a step later than ``last_used_step`` is accepted (no replay). Every step in the window is checked, in constant time,
    with no early exit, so how long this takes reveals nothing about which digits were right.
    """
    wanted = normalise_code(code)
    if wanted is None:
        return None
    current = step_at(now)
    matched: int | None = None
    for step in range(current - WINDOW, current + WINDOW + 1):
        same = hmac.compare_digest(hotp(secret, step).encode("ascii"), wanted.encode("ascii"))
        if same and step > last_used_step and (matched is None or step > matched):
            matched = step
    return matched


def otpauth_uri(issuer: str, account: str, secret: bytes) -> str:
    """The ``otpauth://`` link authenticator apps import (scanned as a QR code, or opened on a phone)."""
    label = f"{quote(issuer, safe='')}:{quote(account, safe='')}"
    return f"otpauth://totp/{label}?secret={to_base32(secret)}&issuer={quote(issuer, safe='')}&algorithm=SHA1&digits={DIGITS}&period={PERIOD}"
