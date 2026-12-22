"""Keeping export-token material out of anything that reaches a log or a screen.

The export-token system handles two kinds of secret: the token string itself
— a bearer credential, spendable by whoever holds it until it expires or is
revoked — and the payload digest it is bound to. The layers that hold those
values are built never to emit them: the errors in :mod:`foodcore.tokens` and
:mod:`foodcore.token_store` are curated and never echo a token, digest, or nonce (a
credential in an exception message is a credential one log away from a file),
and the delete receipt names revoked tokens by one-way fingerprint
(:func:`foodcore.token_store.token_fingerprint`) rather than by token material.

That discipline covers foodcore's own emissions. It does not cover what a
host app writes around a call: a host that logs ``issued token <token> for
digest <digest>`` has put a bearer credential and a payload identity into a
log file — and log files are copied, shipped to aggregators, and read by
people who should not hold credentials. The token's opacity protects the
PAYLOAD (the token carries nothing about what it stands for); it does not
make the token safe to log, because the token IS the credential.

This module is the second line of defence: :func:`redact_secrets` replaces
every occurrence of each secret in a string with a stable placeholder. The
placeholder is a constant, chosen over a fingerprint of the secret because a
constant puts no secret-derived material in the output at all — a fingerprint
is still derived from the secret. Where a log or receipt needs to CORRELATE
mentions of the same secret (the delete receipt does), the established form
is the one-way :func:`foodcore.token_store.token_fingerprint`; where it does not,
the constant is the answer.

The secret list is what the caller holds; the token's shape is what the
format guarantees. After the literal pass, :func:`redact_secrets` also
scrubs token-shaped values it was not given — anything matching
:data:`foodcore.tokens.TOKEN_SHAPE`, the single source of truth for the
format — because an unlisted token is still a bearer credential. Those
become the receipt's own one-way fingerprint
(:func:`foodcore.token_store.token_fingerprint` of the decoded nonce), not
the constant: it correlates the log line with the delete receipt's
``token_ids``, and over a high-entropy nonce it publishes nothing the
receipt does not already. A token-shaped value that survives the passes
raises instead of being returned — losing the line beats leaking the
token.

Apply it to any text that leaves the export path and might mention a token,
a digest, or a nonce: host log lines, operator output, provenance notes. It
is a scrub, not a licence to interpolate secrets in the first place — the
emitting layers still curate their messages so secrets never enter them.
"""

from __future__ import annotations

import base64
import re
from typing import Iterable

from .token_store import token_fingerprint
from .tokens import TOKEN_SHAPE

__all__ = [
    "REDACTED",
    "redact_secrets",
]

#: The placeholder every redacted secret becomes. A constant, so the output
#: carries no secret-derived material — not even a fingerprint of a secret.
#: "Stable" in the sense that matters: the same secret always maps to the
#: same placeholder, so a line mentioning it twice is redacted consistently.
REDACTED = "[redacted]"


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Return ``text`` with every occurrence of each secret replaced.

    ``secrets`` is the credential material to scrub — typically an issued
    token string, the payload digest it is bound to, and the nonce the store
    keys its row by. Every occurrence of every secret becomes
    :data:`REDACTED`.

    Secrets are replaced longest-first, so a secret that happens to be a
    substring of another cannot leak its tail: the longer value is scrubbed
    before the shorter one can cut into it and leave ``[redacted]`` plus the
    remainder behind. Empty strings are skipped — ``str.replace("", x)``
    interleaves the placeholder through the whole text, which is the one
    transformation a redactor must never perform.

    After the literal pass, a shape pass scrubs what the caller did not
    list: any remaining token-shaped value — the format :func:`issue`
    emits, as :data:`foodcore.tokens.TOKEN_SHAPE` documents, the single
    source of truth for the shape — becomes the one-way fingerprint the
    store's receipts carry, built by
    :func:`foodcore.token_store.token_fingerprint` over the decoded nonce
    segment, so a log-side fingerprint equals the receipt's ``token_ids``
    entry and the two correlate. When the segment does not decode, the raw
    match is fingerprinted under the same construction. Known secrets keep
    the constant replacement, and the shape pass runs even when no secrets
    are listed — an unlisted token is still a token.

    Anything that is not a string is refused rather than coerced or skipped:
    a redactor that silently skips what it cannot process is a redactor that
    silently fails to redact, and the failure would be invisible in the very
    output it was supposed to clean. A bare string passed as ``secrets`` is
    refused because it is the classic mistake — iterated as characters, it
    would "redact" single letters and hand back a clean-looking result that
    redacted nothing.

    The helper also fails closed: after the passes the text is re-scanned
    for the shape, and a survivor raises :class:`RuntimeError` instead of
    being returned — losing the line beats leaking the token, and the raise
    never echoes the survivor.
    """
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if isinstance(secrets, str):
        raise ValueError(
            "secrets must be an iterable of strings, not a bare string"
        )
    values = set()
    for secret in secrets:
        if not isinstance(secret, str):
            raise ValueError("secrets must be strings")
        if secret:
            values.add(secret)
    # Longest first, so a shorter secret can never cut into a longer one
    # and leave the remainder of the longer value exposed.
    for secret in sorted(values, key=len, reverse=True):
        text = text.replace(secret, REDACTED)

    # Shape pass: the caller's list is what the caller holds; the token's
    # shape is what the format guarantees. Anything still token-shaped after
    # the literal pass is a token the caller did not list — scrub it too,
    # with the receipt's own one-way fingerprint so the two correlate.
    def _replace_shape(match: re.Match[str]) -> str:
        segment = match.group(0).split(".", 1)[0]
        try:
            nonce = base64.urlsafe_b64decode(
                segment + "=" * (-len(segment) % 4)
            ).decode("utf-8")
        except ValueError:
            # Segment 0 is not decodable text (bad padding length, or bytes
            # that are not UTF-8): the shape is still credential-shaped, so
            # fingerprint what was matched, under the same construction.
            return token_fingerprint(match.group(0))
        return token_fingerprint(nonce)

    text = TOKEN_SHAPE.sub(_replace_shape, text)

    # Fail-closed post-scan: the shape pass must have removed every match.
    # A survivor means the pattern itself is defective — refuse the line
    # rather than return it, and never echo the survivor (it may be the
    # token).
    if TOKEN_SHAPE.search(text):
        raise RuntimeError(
            "a token-shaped value survived redaction; refusing to "
            "return the line"
        )
    return text