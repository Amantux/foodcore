"""Opaque export tokens: a host-keyed receipt that stands in for an export payload.

A token is a short string proving "this consumer may read *this* payload,
until *this* moment" — without carrying any of the payload. Three
properties make it safe to hand to a consumer, log, and lose:

1. **Opaque.** The token is ``base64url(nonce) . base64url(expires_at) .
   base64url(mac)`` and nothing else. The payload never enters it — not
   even its digest travels in the clear; the digest is bound *through*
   the MAC, which is one-way, so a token cannot be replayed against a
   different payload while reading a token reveals nothing about it.
2. **Host-keyed.** The MAC is HMAC-SHA256 over a length-prefixed
   canonicalisation of ``(payload_digest, expires_at, nonce)``, keyed with
   a secret only the issuing host holds. The length prefixes make the
   canonicalisation injective — no field contents can smuggle a boundary
   that forges another field — and ``hmac.compare_digest`` does the
   comparison, so there is no timing side channel either.
3. **Bounded clock trust.** ``verify`` does not believe ``now`` to the
   second: a token counts as expired only once ``now`` is strictly past
   ``expires_at + CLOCK_TOLERANCE_SECONDS``, so a few seconds of skew
   between the issuing and verifying host cannot reject a live token —
   and the window is bounded, so it cannot resurrect a dead one either.

Order matters: the MAC is checked *before* the expiry is classified, so
an unauthenticated token is never classified — a tampered token is
``invalid``, never ``expired`` (which would confirm that the rest of it
was real), and never ``ok``.

Refusals are typed, never silent. A token string that cannot be parsed at
all raises :class:`MalformedTokenError`; a token that parses but fails
its MAC returns :data:`INVALID`. There is no input for which ``verify``
returns :data:`OK` without the MAC, the digest binding, and the expiry
window all checking out.

:data:`REVOKED` completes the vocabulary but is never returned here:
revocation is *state*, and state lives in the host's store, not in a
stateless verifier. The layer that persists token rows maps a
consumed/revoked row to :data:`REVOKED`; the vocabulary is defined here so
every layer speaks the same four words.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import math
import re

__all__ = [
    "CLOCK_TOLERANCE_SECONDS",
    "TOKEN_SHAPE",
    "OK",
    "EXPIRED",
    "INVALID",
    "REVOKED",
    "ExportTokenError",
    "MalformedTokenError",
    "issue",
    "verify",
    "nonce_of",
]

#: How far past ``expires_at`` a token still verifies as :data:`OK`. This is
#: bounded clock skew between two hosts, not a validity window: the token is
#: expired the moment ``now`` passes ``expires_at + CLOCK_TOLERANCE_SECONDS``.
CLOCK_TOLERANCE_SECONDS = 60

#: The status vocabulary of the export-token system. ``verify`` returns the
#: first three; :data:`REVOKED` is produced by the stateful layer above (see
#: the module docstring) and lives here so the vocabulary has one home.
OK = "ok"
EXPIRED = "expired"
INVALID = "invalid"
REVOKED = "revoked"


class ExportTokenError(ValueError):
    """Base class for every error this module raises.

    A ``ValueError`` subclass, following the package's other typed errors
    (``provenance.VocabularyError``): every raise here means "the arguments
    or the token you handed me are not what this contract accepts".
    """


class MalformedTokenError(ExportTokenError):
    """The token string is not a token at all — wrong shape, not encodable,
    or not in the canonical form :func:`issue` emits.

    Raised instead of returning a status: there is no honest classification
    for a string that is not a token, and returning one would invent a
    meaning for garbage.
    """


_B64URL = re.compile(r"[A-Za-z0-9_-]+")
_DECIMAL = re.compile(r"[0-9]+")


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(segment: str, field: str) -> bytes:
    # The value is never echoed into the message: token segments are parts of
    # a bearer credential, and an exception message is one log away from a
    # file. The field name says enough to find the defect.
    if not _B64URL.fullmatch(segment):
        raise MalformedTokenError(f"token {field} segment is not base64url")
    try:
        return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    except (binascii.Error, ValueError) as exc:
        raise MalformedTokenError(
            f"token {field} segment is not decodable base64url"
        ) from exc


def _canonical(payload_digest: str, expires_at: int, nonce: str) -> bytes:
    """The exact bytes the MAC covers: the three fields, each length-prefixed.

    Length prefixes, not delimiters: a delimiter scheme lets a field's
    contents fake another field's boundary (a digest ending in what looks
    like a separator bleeds into the expiry), while a length makes the
    encoding injective — three fields, one byte string, no ambiguity.
    """
    parts = (
        payload_digest.encode("utf-8"),
        str(expires_at).encode("ascii"),
        nonce.encode("utf-8"),
    )
    return b"".join(len(p).to_bytes(4, "big") + p for p in parts)


def _mac(payload_digest: str, expires_at: int, nonce: str, key: bytes) -> bytes:
    canonical = _canonical(payload_digest, expires_at, nonce)
    return hmac.new(key, canonical, hashlib.sha256).digest()


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        # The value is never echoed: a digest or nonce in an error message is
        # a digest or nonce in whatever log the message lands in.
        raise ExportTokenError(f"{field} must be a non-empty string")
    return value


def _require_key(key: object) -> bytes:
    if not isinstance(key, bytes) or not key:
        raise ExportTokenError("key must be a non-empty bytes host secret")
    return key


def _require_timestamp(expires_at: object) -> int:
    if isinstance(expires_at, bool) or not isinstance(expires_at, int) or expires_at <= 0:
        raise ExportTokenError("expires_at must be a positive int of Unix seconds")
    return expires_at


def _require_clock(now: object) -> int | float:
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise ExportTokenError("now must be an int or float of Unix seconds")
    if isinstance(now, float) and not math.isfinite(now):
        # NaN would make every comparison in verify() False — including the
        # expiry check — which is precisely a silent-accept path.
        raise ExportTokenError("now must be finite")
    return now


#: The token format :func:`issue` emits, compiled once: three non-empty
#: base64url segments — nonce, expiry, MAC — separated by dots, matched only
#: at base64url word boundaries. This is the SINGLE SOURCE OF TRUTH for the
#: shape: :mod:`foodcore.redact` scrubs with it, and any seam that must
#: refuse credential-shaped material imports it rather than defining a second
#: regex.
#:
#: The per-segment minima are derived from what :func:`issue` actually emits,
#: so no token the documented issuance path mints can be shorter than this
#: and no ordinary text is long enough to reach it:
#:
#: * nonce segment >= 22 chars — nonces come from ``secrets.token_urlsafe``
#:   (the source :func:`issue` names), a 22-char string whose base64url
#:   segment is 30 chars; the floor is the nonce's own length, so every
#:   documented-path token matches with room to spare. A caller-chosen nonce
#:   shorter than that mints a shorter token — the floor holds rather than
#:   risk matching prose;
#: * expiry segment >= 8 chars — :func:`issue` base64url-encodes canonical
#:   decimal Unix seconds; a realistic clock (10 digits) encodes to 14, so 8
#:   is a conservative floor below anything a live token carries;
#: * MAC segment >= 43 chars — a 32-byte HMAC-SHA256 digest is exactly 43
#:   base64url chars once padding is stripped; the floor catches the digest
#:   and anything glued behind it.
#:
#: Together the minima imply a total of at least 75 chars (22 + 1 + 8 + 1 +
#: 43), which is what keeps "1.2.3"-style versions, short dotted identifiers,
#: and prose out: no run of ordinary words reaches 22 base64url chars before
#: the first dot. The lookarounds refuse to match inside a longer base64url
#: run, so a partial match can never scrub a fragment of something else.
TOKEN_SHAPE = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"[A-Za-z0-9_-]{22,}"
    r"\.[A-Za-z0-9_-]{8,}"
    r"\.[A-Za-z0-9_-]{43,}"
    r"(?![A-Za-z0-9_-])"
)


def issue(payload_digest: str, expires_at: int, nonce: str, key: bytes) -> str:
    """Mint an opaque export token for one payload, until one moment.

    ``payload_digest`` is the caller's digest of the payload being exported —
    foodcore never sees the payload itself, which is the point.
    ``expires_at`` is a positive Unix timestamp in seconds. ``nonce`` is a
    fresh random string (``secrets.token_urlsafe`` is the obvious source)
    that makes two tokens for the same payload distinct. ``key`` is the host
    secret: the same key must be presented to :func:`verify`.

    Returns the token string. Raises :class:`ExportTokenError` on an argument
    of the wrong shape, because a token minted from garbage arguments is a
    token that will not verify, and saying so here beats debugging the
    mismatch at the far end.
    """
    digest = _require_text(payload_digest, "payload_digest")
    expiry = _require_timestamp(expires_at)
    nonce_text = _require_text(nonce, "nonce")
    key_bytes = _require_key(key)

    mac = _mac(digest, expiry, nonce_text, key_bytes)
    return ".".join(
        (
            _b64encode(nonce_text.encode("utf-8")),
            _b64encode(str(expiry).encode("ascii")),
            _b64encode(mac),
        )
    )


def _decode_nonce(segment: str) -> str:
    raw = _b64decode(segment, "nonce")
    try:
        nonce = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MalformedTokenError("token nonce segment is not valid UTF-8") from exc
    if not nonce:
        raise MalformedTokenError("token nonce segment is empty")
    return nonce


def _decode_expiry(segment: str) -> int:
    raw = _b64decode(segment, "expiry")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise MalformedTokenError("token expiry segment is not ASCII") from exc
    if not _DECIMAL.fullmatch(text):
        raise MalformedTokenError("token expiry segment is not a decimal integer")
    expires_at = int(text)
    if expires_at <= 0 or str(expires_at) != text:
        # Canonical form only. "007" parses to the same instant as "7", but
        # it is not a string issue() could have emitted, and a segment that
        # is not canonical is a segment somebody rewrote.
        raise MalformedTokenError("token expiry segment is not canonical")
    return expires_at


def verify(token: str, payload_digest: str, now: int | float, key: bytes) -> str:
    """Classify ``token`` against ``payload_digest`` at Unix time ``now``.

    Returns :data:`OK`, :data:`EXPIRED`, or :data:`INVALID` — see the module
    docstring for what each commits to, and why :data:`REVOKED` never comes
    out of a stateless verifier. Raises :class:`ExportTokenError` (a
    :class:`MalformedTokenError` for a token string that is not a token)
    rather than classifying something it cannot parse.

    The MAC is checked before the expiry is classified: an unauthenticated
    token is never classified, so a tampered token cannot learn — from the
    verdict — that anything about it was real.
    """
    if not isinstance(token, str):
        raise ExportTokenError("token must be a string")
    digest = _require_text(payload_digest, "payload_digest")
    when = _require_clock(now)
    key_bytes = _require_key(key)

    segments = token.split(".")
    if len(segments) != 3 or not all(segments):
        raise MalformedTokenError("token must be three non-empty dot-separated segments")

    nonce = _decode_nonce(segments[0])
    expires_at = _decode_expiry(segments[1])
    mac = _b64decode(segments[2], "mac")

    if not hmac.compare_digest(mac, _mac(digest, expires_at, nonce, key_bytes)):
        return INVALID
    if when > expires_at + CLOCK_TOLERANCE_SECONDS:
        return EXPIRED
    return OK


def nonce_of(token: str) -> str:
    """The nonce a token carries — the identity the stateful store keys rows by.

    A parse, not a verification: it validates the token's shape and decodes
    the nonce, but does NOT check the MAC (that is :func:`verify`'s job) and
    says nothing about expiry. Call it only on tokens already cleared by
    :func:`verify`; the store layer looks rows up by nonce exactly there, so
    an unauthenticated token never reaches a row. Raises
    :class:`MalformedTokenError` for a string that is not a token at all.
    """
    if not isinstance(token, str):
        raise ExportTokenError("token must be a string")
    segments = token.split(".")
    if len(segments) != 3 or not all(segments):
        raise MalformedTokenError("token must be three non-empty dot-separated segments")
    return _decode_nonce(segments[0])
