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

Apply it to any text that leaves the export path and might mention a token,
a digest, or a nonce: host log lines, operator output, provenance notes. It
is a scrub, not a licence to interpolate secrets in the first place — the
emitting layers still curate their messages so secrets never enter them.
"""

from __future__ import annotations

from typing import Iterable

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

    Anything that is not a string is refused rather than coerced or skipped:
    a redactor that silently skips what it cannot process is a redactor that
    silently fails to redact, and the failure would be invisible in the very
    output it was supposed to clean. A bare string passed as ``secrets`` is
    refused because it is the classic mistake — iterated as characters, it
    would "redact" single letters and hand back a clean-looking result that
    redacted nothing.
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
    return text