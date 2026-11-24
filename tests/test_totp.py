import pytest

from yoraito_expenses import totp

# RFC 6238 appendix B, SHA-1: the secret is the ASCII string "12345678901234567890" and the published 8-digit codes are
# below. Our codes are the last 6 digits of the same HOTP value, so each must match the published 8-digit one's tail.
RFC_SECRET = b"12345678901234567890"
RFC_VECTORS = [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"),
               (2000000000, "69279037"), (20000000000, "65353130")]


@pytest.mark.parametrize("when,published", RFC_VECTORS)
def test_the_codes_match_the_rfc_6238_published_vectors(when, published):
    assert totp.code_at(RFC_SECRET, when, digits=8) == published  # the full 8 digits the RFC lists
    assert totp.code_at(RFC_SECRET, when) == published[-6:]  # and the 6 digits an authenticator app shows


def test_hotp_matches_the_rfc_4226_vectors():
    expected = ["755224", "287082", "359152", "969429", "338314", "254676", "287922", "162583", "399871", "520489"]
    assert [totp.hotp(RFC_SECRET, n) for n in range(10)] == expected


def test_the_key_is_the_secrets_bytes_not_the_text_of_its_base32_form():
    """The classic bug: HMAC keyed with the ASCII of the base32 string never matches a real authenticator app."""
    text = totp.to_base32(RFC_SECRET)
    wrong = totp.hotp(text.encode("ascii"), 1)
    assert totp.hotp(totp.from_base32(text), 1) == totp.hotp(RFC_SECRET, 1) != wrong


def test_base32_round_trips_and_is_forgiving_of_how_people_type_it():
    secret = totp.new_secret()
    shown = totp.to_base32(secret)
    assert len(secret) == 20 and shown == shown.upper() and "=" not in shown and len(shown) == 32
    grouped = " ".join(shown[i:i + 4] for i in range(0, len(shown), 4)).lower()
    assert totp.from_base32(grouped) == secret and totp.from_base32("-".join(shown[i:i + 8] for i in range(0, 32, 8))) == secret
    with pytest.raises(ValueError):
        totp.from_base32("not base32 !!")


def test_secrets_are_random_and_the_right_size():
    assert len({totp.new_secret() for _ in range(50)}) == 50


def test_a_current_code_verifies_and_reports_its_step():
    now = 1_700_000_015
    code = totp.code_at(RFC_SECRET, now)
    assert totp.verify(RFC_SECRET, code, now) == totp.step_at(now)


def test_one_step_either_side_is_allowed_for_clock_drift_but_no_more():
    now = 1_700_000_015
    step = totp.step_at(now)
    for offset, ok in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
        code = totp.hotp(RFC_SECRET, step + offset)
        assert (totp.verify(RFC_SECRET, code, now) is not None) is ok, offset


def test_a_code_cannot_be_used_twice_or_after_a_later_one():
    now = 1_700_000_015
    step = totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, now), now)
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, now), now, last_used_step=step) is None  # the same code again
    earlier = totp.hotp(RFC_SECRET, step - 1)
    assert totp.verify(RFC_SECRET, earlier, now, last_used_step=step) is None  # an older code once a newer one was used
    later = totp.hotp(RFC_SECRET, step + 1)
    assert totp.verify(RFC_SECRET, later, now, last_used_step=step) == step + 1  # a genuinely later one is fine


def test_the_newest_matching_step_is_the_one_recorded():
    """If a code could match two steps in the window (a collision), the later step is recorded so replay stays closed."""
    now = 1_700_000_015
    code = totp.hotp(RFC_SECRET, totp.step_at(now) + 1)
    assert totp.verify(RFC_SECRET, code, now) == totp.step_at(now) + 1


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", "12 34 5", "１２３４５６", "123456\n7", None, 123456.0])
def test_malformed_codes_never_verify(bad):
    assert totp.verify(RFC_SECRET, bad, 1_700_000_015) is None


def test_a_code_typed_the_way_apps_display_it_is_accepted():
    now = 1_700_000_015
    code = totp.code_at(RFC_SECRET, now)
    assert totp.verify(RFC_SECRET, f"{code[:3]} {code[3:]}", now) is not None
    assert totp.verify(RFC_SECRET, f" {code} ", now) is not None


def test_a_wrong_code_does_not_verify():
    now = 1_700_000_015
    right = totp.code_at(RFC_SECRET, now)
    wrong = str((int(right) + 1) % 10 ** 6).zfill(6)
    assert totp.verify(RFC_SECRET, wrong, now) is None


def test_every_step_in_the_window_is_checked_without_an_early_exit(monkeypatch):
    """Constant-time shape: a correct current-step code still computes all three candidates."""
    calls = []
    real = totp.hotp
    monkeypatch.setattr(totp, "hotp", lambda secret, counter, digits=totp.DIGITS: calls.append(counter) or real(secret, counter, digits))
    now = 1_700_000_015
    totp.verify(RFC_SECRET, real(RFC_SECRET, totp.step_at(now)), now)
    assert len(calls) == 3


def test_the_comparison_is_constant_time_not_equals(monkeypatch):
    seen = []
    real = totp.hmac.compare_digest
    monkeypatch.setattr(totp.hmac, "compare_digest", lambda a, b: seen.append((a, b)) or real(a, b))
    totp.verify(RFC_SECRET, "123456", 1_700_000_015)
    assert len(seen) == 3


def test_the_otpauth_link_is_what_authenticator_apps_import():
    uri = totp.otpauth_uri("Yoraito Expenses", "alice@example.com", RFC_SECRET)
    assert uri == ("otpauth://totp/Yoraito%20Expenses:alice%40example.com?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
                   "&issuer=Yoraito%20Expenses&algorithm=SHA1&digits=6&period=30")
    hostile = totp.otpauth_uri("A&B", "x y?z", RFC_SECRET)
    assert " " not in hostile and "&issuer=A%26B" in hostile and ":x%20y%3Fz?" in hostile  # nothing in a name can add a parameter
