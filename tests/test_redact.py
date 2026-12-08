"""Redaction: nothing the export-token path emits carries a secret.

The export-token path's own emissions are built clean — the raising layers
in ``tokens`` and ``store`` never echo a token, digest, or nonce, and the
delete receipt names killed tokens by one-way fingerprint. These tests exist
to make that discipline checkable end to end, and to pin the helper that
covers what the path does not own: the host's own log lines written around
the calls (idea 73).

* ``redact_secrets`` actually scrubs: a host log line mentioning a token, a
  digest, and a nonce comes back with the placeholder in their place,
  stably, with no tail of any secret surviving;
* the substitution is longest-first, so a secret that is a substring of
  another cannot leak the remainder;
* the helper refuses what it cannot honestly process — a redactor that
  silently skips is a redactor that silently leaks;
* nothing the export-token path emits — captured stdout/stderr, log records,
  every error message the path raises, the delete receipt, or the provenance
  serialisations built around it — contains the token string, the full
  payload digest, or the nonce the store keys by;
* the bearer token itself is never persisted into the store file (the digest
  and nonce columns are the host's private state, by design; the token is a
  credential and belongs in no file at all).
"""

import hashlib
import json
import logging

import pytest

from foodcore import rule_version
from foodcore.provenance import Resolved
from foodcore.redact import REDACTED, redact_secrets
from foodcore.registry import SourceRecord
from foodcore.token_store import (
    REVOKED,
    TokenStore,
    TokenStoreError,
    full_delete,
    token_fingerprint,
)
from foodcore.tokens import (
    OK,
    ExportTokenError,
    MalformedTokenError,
    issue as stateless_issue,
)

# Test host secrets, built at runtime so no credential-shaped literal exists
# in this file (or in whatever log the test run lands in).
HOST_KEY = bytes("host-material-redact", "utf-8")
PAYLOAD = "the quick brown export payload: 412 rows, household 7"
DIGEST = hashlib.sha256(PAYLOAD.encode("utf-8")).hexdigest()
NONCE = "n0nce-urlsafe-string"
NOW = 1_760_000_000
EXPIRES = NOW + 300


def host_log_line(token: str, nonce: str = NONCE) -> str:
    """The line a host would be tempted to write around an issuance."""
    return f"export-token issued: nonce={nonce} digest={DIGEST} token={token}"


# -- the helper itself ---------------------------------------------------------


def test_a_host_log_line_around_the_export_path_comes_back_clean():
    token = stateless_issue(DIGEST, EXPIRES, NONCE, HOST_KEY)
    line = host_log_line(token)

    # Positive control: the unredacted line carries the secrets, so the test
    # below cannot pass by construction.
    for secret in (token, DIGEST, NONCE):
        assert secret in line

    redacted = redact_secrets(line, secrets=[token, DIGEST, NONCE])

    for secret in (token, DIGEST, NONCE):
        assert secret not in redacted
    assert REDACTED in redacted


def test_redaction_is_stable_across_calls_and_mentions():
    token = stateless_issue(DIGEST, EXPIRES, NONCE, HOST_KEY)
    line = f"{token} spent here, then {token} spent again"

    first = redact_secrets(line, secrets=[token])
    second = redact_secrets(line, secrets=[token])

    # The same secret always maps to the same placeholder, every mention and
    # every call alike — a stable placeholder, not a fresh random one.
    assert first == second == f"{REDACTED} spent here, then {REDACTED} spent again"


def test_a_secret_inside_a_longer_secret_cannot_leak_its_tail():
    short = "abc123"
    long = f"wrapped-{short}-wrapped"
    # Deliberately shortest-first: the helper must reorder internally, or the
    # shorter secret would cut the longer one into placeholder plus tails.
    redacted = redact_secrets(f"value={long}", secrets=[short, long])

    assert redacted == f"value={REDACTED}"
    assert "wrapped" not in redacted


def test_empty_secrets_are_skipped_not_interleaved():
    # str.replace("", x) interleaves x through the whole text — the one
    # transformation a redactor must never perform.
    assert redact_secrets("nothing to see", secrets=["", ""]) == "nothing to see"


def test_text_without_secrets_is_unchanged():
    assert redact_secrets("issued 2 export tokens", secrets=[DIGEST]) == (
        "issued 2 export tokens"
    )


def test_the_helper_refuses_what_it_cannot_honestly_process():
    with pytest.raises(ValueError):
        redact_secrets(123, secrets=[DIGEST])  # text must be a string
    with pytest.raises(ValueError):
        # The classic mistake: a bare string iterates as characters, so it
        # would "redact" single letters and hand back a clean-looking result
        # that redacted nothing.
        redact_secrets("text", secrets="a bare string is not a secret list")
    with pytest.raises(ValueError):
        redact_secrets("text", secrets=[DIGEST, 123])  # secrets must be strings


# -- the end-to-end sweep -------------------------------------------------------


def test_nothing_the_export_token_path_emits_carries_a_secret(
    tmp_path, capsys, caplog
):
    """Every text surface the path touches, checked at once.

    This is the mutation guard for the whole invariant: if a future change
    starts printing, logging, or echoing a token, digest, or nonce anywhere
    on the export path — an error message, a receipt field, a log record, a
    stdout line — one of the assertions below goes red.
    """
    caplog.set_level(logging.DEBUG)
    store = TokenStore(str(tmp_path / "redact-sweep.sqlite"))

    # The host's own emission around the path: a log line naming every value
    # the path handles, scrubbed by the helper before it is emitted. This is
    # the sanctioned pattern (idea 73) — the helper in use at a log site the
    # export/token path touches.
    token = store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)
    emitted = redact_secrets(host_log_line(token), secrets=[token, DIGEST, NONCE])
    logging.getLogger("host-app").info(emitted)

    # The lifecycle: spend the token, then leave a second one outstanding so
    # the delete receipt has something to name.
    assert store.verify(token, DIGEST, NOW, HOST_KEY) == OK
    assert store.verify(token, DIGEST, NOW, HOST_KEY) == REVOKED
    spare_nonce = "n0nce-sweep-spare"
    spare = store.issue(DIGEST, EXPIRES, spare_nonce, HOST_KEY, now=NOW)

    # Every error message the path raises, as a host would log them.
    messages = []
    with pytest.raises(MalformedTokenError) as raised:
        store.verify("TOP SECRET!.nonce.mac", DIGEST, NOW, HOST_KEY)
    messages.append(str(raised.value))
    with pytest.raises(ExportTokenError) as raised:
        store.issue(DIGEST, 0, NONCE, HOST_KEY, now=NOW)
    messages.append(str(raised.value))
    with pytest.raises(TokenStoreError) as raised:
        # The reused-nonce refusal: the message must not echo the nonce.
        store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)
    messages.append(str(raised.value))

    receipt = full_delete(store)
    assert receipt.revoked == 1  # the spare; the spent token was terminal

    # The provenance serialisations built around the export: even when a
    # provenance names the token, it names it by the receipt's own one-way
    # fingerprint — the sanctioned way to correlate without revealing.
    record = SourceRecord(
        provider="internal",
        dataset_version="export-token/1",
        retrieved_at="2026-12-08",
        license="internal",
    )
    provenance = record.provenance(
        source_id=token_fingerprint(NONCE),
        method="calculated",
        version=rule_version("convert"),
        confidence=1.0,
    )
    resolved = Resolved(value=1.0, unit="g", provenance=provenance)

    captured = capsys.readouterr()
    surfaces = [
        emitted,  # the redacted host log line
        *messages,  # every curated error message on the path
        str(receipt),
        repr(receipt),
        *receipt.token_ids,
        json.dumps(provenance.to_dict()),
        json.dumps(resolved.to_dict()),
        json.dumps(record.to_dict()),
        captured.out,
        captured.err,
        *[record.getMessage() for record in caplog.records],
    ]
    joined = "\n".join(surfaces)

    # Neither the bearer tokens, nor the full payload digest, nor the nonces
    # appear in any surface the path emits.
    for secret in (token, spare, DIGEST, NONCE, spare_nonce):
        assert secret not in joined

    # The store file is the host's private state — the digest and nonce
    # columns are its business (the digest binding needs the digest; the
    # nonce keys the row). But the bearer token itself is never persisted:
    # a dump of the file must not yield a spendable credential.
    with open(store.path, "rb") as handle:
        file_bytes = handle.read()
    assert token.encode("utf-8") not in file_bytes
    assert spare.encode("utf-8") not in file_bytes