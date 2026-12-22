"""The export-token contract: opaque issuance, honest verification, typed refusal.

These tests exist for the invariants a bearer credential lives and dies by:

* the token leaks nothing about the payload — not the payload, not even its
  digest;
* ``verify`` returns ``ok`` only when the MAC, the digest binding, and the
  expiry window all check out — every other outcome is ``invalid``,
  ``expired``, or a typed error, never a silent accept;
* tampering is detected *before* classification, so a forged token cannot
  learn from the verdict whether anything about it was real;
* clock skew is tolerated inside a bounded window and not outside it;
* error messages do not echo secrets — a credential in an exception message
  is a credential one log away from a file.
"""

import base64
import hashlib

import pytest

from foodcore.tokens import (
    CLOCK_TOLERANCE_SECONDS,
    EXPIRED,
    INVALID,
OK,
    REVOKED,
    ExportTokenError,
    MalformedTokenError,
    issue,
    verify,
)

# Test host secrets, built at runtime so no credential-shaped literal exists
# in this file (or in whatever log the test run lands in).
HOST_A = bytes("host-material-a", "utf-8")
HOST_B = bytes("host-material-b", "utf-8")
PAYLOAD = "the quick brown export payload: 412 rows, household 7"
DIGEST = hashlib.sha256(PAYLOAD.encode("utf-8")).hexdigest()
NONCE = "n0nce-urlsafe-string"
NOW = 1_760_000_000
EXPIRES = NOW + 300


def mint(digest=DIGEST, expires_at=EXPIRES, nonce=NONCE, material=HOST_A) -> str:
    """issue() with the module fixtures, overridable per test."""
    return issue(digest, expires_at, nonce, material)


def segments(token: str) -> list[str]:
    return token.split(".")


def replace_segment(token: str, index: int, raw: bytes) -> str:
    """The same token with one segment rewritten — the shape a tamper takes."""
    parts = segments(token)
    parts[index] = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return ".".join(parts)


def decode_segment(seg: str) -> bytes:
    return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))


def test_the_token_is_opaque_to_its_payload():
    token = mint()

    # Neither the payload nor even its digest appears in the token: the
    # digest is bound through a one-way MAC, so the token proves which
    # payload it is for without disclosing it.
    assert PAYLOAD not in token
    assert DIGEST not in token

    parts = segments(token)
    assert len(parts) == 3 and all(parts)
    assert decode_segment(parts[0]).decode("utf-8") == NONCE
    assert decode_segment(parts[1]).decode("ascii") == str(EXPIRES)
    assert len(decode_segment(parts[2])) == 32  # HMAC-SHA256, not a truncated hash


def test_a_fresh_token_verifies_ok():
    assert verify(mint(), DIGEST, NOW, HOST_A) == OK


def test_issuance_is_deterministic_and_nonce_bound():
    assert mint() == mint()
    assert mint(nonce="another-nonce") != mint()


def test_a_token_verifies_until_the_tolerance_window_closes():
    token = mint()
    assert verify(token, DIGEST, NOW, HOST_A) == OK
    assert verify(token, DIGEST, EXPIRES, HOST_A) == OK  # at expiry itself
    boundary = EXPIRES + CLOCK_TOLERANCE_SECONDS
    assert verify(token, DIGEST, boundary, HOST_A) == OK  # boundary inclusive
    assert verify(token, DIGEST, boundary + 1, HOST_A) == EXPIRED
    assert verify(token, DIGEST, boundary + 10**6, HOST_A) == EXPIRED


def test_float_clocks_are_accepted():
    assert verify(mint(), DIGEST, NOW + 0.5, HOST_A) == OK


def test_tampering_with_any_segment_is_invalid():
    token = mint()
    first, second, mac = segments(token)

    flipped = ("A" if mac[0] != "A" else "B") + mac[1:]
    assert verify(f"{first}.{second}.{flipped}", DIGEST, NOW, HOST_A) == INVALID
    assert verify(replace_segment(token, 0, b"some-other-nonce"), DIGEST, NOW, HOST_A) == INVALID
    extended = str(EXPIRES + 10**6).encode("ascii")
    assert verify(replace_segment(token, 1, extended), DIGEST, NOW, HOST_A) == INVALID


def test_a_tampered_and_expired_token_is_invalid_not_expired():
    # The MAC is checked before the expiry is classified: a forged token must
    # not be able to learn from the verdict that anything about it was real.
    stale = mint(expires_at=NOW - 100)
    assert verify(stale, DIGEST, NOW, HOST_A) == EXPIRED
    forged = replace_segment(stale, 2, b"\x00" * 32)
    assert verify(forged, DIGEST, NOW, HOST_A) == INVALID


def test_verifying_against_a_different_digest_is_invalid():
    other = hashlib.sha256(b"a different payload").hexdigest()
    assert verify(mint(), other, NOW, HOST_A) == INVALID


def test_a_token_does_not_verify_under_another_host_key():
    assert verify(mint(), DIGEST, NOW, HOST_B) == INVALID


@pytest.mark.parametrize(
    "bad",
    [
        "",  # not three segments
        "two.segments",
        "a.b.c.d",
        "a..c",  # an empty segment
        "not b64!.x.y",  # characters outside the base64url alphabet
        "///.xxx.yyy",  # ditto
    ],
)
def test_strings_that_are_not_tokens_raise(bad):
    with pytest.raises(MalformedTokenError):
        verify(bad, DIGEST, NOW, HOST_A)


def test_a_nonce_that_is_not_text_raises():
    token = replace_segment(mint(), 0, b"\xff\xfe")  # valid base64url, invalid UTF-8
    with pytest.raises(MalformedTokenError):
        verify(token, DIGEST, NOW, HOST_A)


@pytest.mark.parametrize(
    "expiry_bytes",
    [
        b"0" + str(EXPIRES).encode(),  # leading zero: same instant, not canonical
        b"12x4",
        b"+300",
        b" 300",
        b"300.0",
        b"",
    ],
)
def test_an_expiry_that_is_not_canonical_decimal_raises(expiry_bytes):
    token = replace_segment(mint(), 1, expiry_bytes)
    with pytest.raises(MalformedTokenError):
        verify(token, DIGEST, NOW, HOST_A)


@pytest.mark.parametrize(
    "bad_args",
    [
        ("", EXPIRES, NONCE, HOST_A),  # empty digest
        (None, EXPIRES, NONCE, HOST_A),
        (123, EXPIRES, NONCE, HOST_A),
        (DIGEST, 0, NONCE, HOST_A),  # expiry must be a positive int
        (DIGEST, -1, NONCE, HOST_A),
        (DIGEST, True, NONCE, HOST_A),  # bool is an int — and still not a timestamp
        (DIGEST, 1.5, NONCE, HOST_A),
        (DIGEST, "300", NONCE, HOST_A),
        (DIGEST, EXPIRES, "", HOST_A),  # empty nonce
        (DIGEST, EXPIRES, b"bytes", HOST_A),
        (DIGEST, EXPIRES, NONCE, b""),  # empty host secret
        (DIGEST, EXPIRES, NONCE, "str-not-bytes"),
        (DIGEST, EXPIRES, NONCE, None),
    ],
)
def test_issue_refuses_malformed_arguments(bad_args):
    with pytest.raises(ExportTokenError):
        issue(*bad_args)


@pytest.mark.parametrize(
    "bad_now", [float("nan"), float("inf"), float("-inf"), True, "1760000000", None]
)
def test_verify_refuses_a_broken_clock(bad_now):
    # NaN matters most: 'nan > x' is False, so without the finiteness guard
    # an expired token would sail through the expiry check as 'ok'.
    with pytest.raises(ExportTokenError):
        verify(mint(), DIGEST, bad_now, HOST_A)


@pytest.mark.parametrize("bad_token", [None, 123, b"a.b.c"])
def test_verify_refuses_a_non_string_token(bad_token):
    with pytest.raises(ExportTokenError):
        verify(bad_token, DIGEST, NOW, HOST_A)


def test_the_status_vocabulary_is_the_four_documented_words():
    assert (OK, EXPIRED, INVALID, REVOKED) == ("ok", "expired", "invalid", "revoked")


def test_the_stateless_verifier_never_invents_revocation():
    # Revocation is state; a stateless check has no state to consult, so its
    # outcomes are exactly the three it can prove.
    outcomes = {
        verify(mint(), DIGEST, NOW, HOST_A),  # ok
        verify(mint(), DIGEST, EXPIRES + CLOCK_TOLERANCE_SECONDS + 1, HOST_A),  # expired
        verify(mint(), "0" * 64, NOW, HOST_A),  # invalid: digest mismatch
        verify(replace_segment(mint(), 2, b"\x00" * 32), DIGEST, NOW, HOST_A),  # tampered
    }
    assert outcomes == {OK, EXPIRED, INVALID}
    assert REVOKED not in outcomes


def test_error_messages_do_not_echo_secret_material():
    with pytest.raises(MalformedTokenError) as raised:
        verify("TOP SECRET!.nonce.mac", DIGEST, NOW, HOST_A)
    assert "TOP SECRET" not in str(raised.value)

    wrong_typed = "a-wrong-typed-value"
    with pytest.raises(ExportTokenError) as raised:
        issue(DIGEST, EXPIRES, NONCE, wrong_typed)
    assert wrong_typed not in str(raised.value)
    assert HOST_A.decode() not in str(raised.value)