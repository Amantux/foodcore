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
* a token the host did not list is still scrubbed: the shape pass replaces
  it with the receipt's own one-way fingerprint, leaves versions, short
  dotted ids, and prose untouched, and refuses the line rather than return
  a token-shaped survivor;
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
import secrets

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


# -- the shape pass: tokens the host did not list ------------------------------------


def test_a_token_the_host_did_not_list_is_scrubbed_by_shape(tmp_path):
    """The gap the shape pass closes: an unlisted token must not pass through.

    The nonce is minted the way the documented issuance path mints it
    (``secrets.token_urlsafe``), so the test proves the shape matches what
    real tokens look like — and the replacement must be exactly the
    fingerprint the delete receipt would carry for that nonce.
    """
    store = TokenStore(str(tmp_path / "shape-unlisted.sqlite"))
    nonce = secrets.token_urlsafe(16)
    token = store.issue(DIGEST, EXPIRES, nonce, HOST_KEY, now=NOW)
    line = f"export-token issued: {token}"

    # Nothing is listed: the shape pass runs on its own.
    redacted = redact_secrets(line, secrets=[])

    assert token not in redacted
    assert redacted == f"export-token issued: {token_fingerprint(nonce)}"


def test_a_listed_secret_keeps_the_placeholder_while_an_unlisted_one_is_fingerprinted(
    tmp_path,
):
    store = TokenStore(str(tmp_path / "shape-mixed.sqlite"))
    listed_nonce = secrets.token_urlsafe(16)
    unlisted_nonce = secrets.token_urlsafe(16)
    listed = store.issue(DIGEST, EXPIRES, listed_nonce, HOST_KEY, now=NOW)
    unlisted = store.issue(DIGEST, EXPIRES, unlisted_nonce, HOST_KEY, now=NOW)
    line = f"listed={listed} unlisted={unlisted}"

    redacted = redact_secrets(line, secrets=[listed])

    # The literal pass runs first: a listed secret is still the constant,
    # and the shape pass fingerprints only what it did not cover.
    assert redacted == (
        f"listed={REDACTED} unlisted={token_fingerprint(unlisted_nonce)}"
    )


def test_the_same_token_in_two_lines_yields_the_same_fingerprint(tmp_path):
    store = TokenStore(str(tmp_path / "shape-stable.sqlite"))
    nonce = secrets.token_urlsafe(16)
    token = store.issue(DIGEST, EXPIRES, nonce, HOST_KEY, now=NOW)

    first = redact_secrets(f"first mention: {token}", secrets=[])
    second = redact_secrets(f"second mention: {token}", secrets=[])

    fingerprint = token_fingerprint(nonce)
    assert first == f"first mention: {fingerprint}"
    assert second == f"second mention: {fingerprint}"


def test_versions_short_dotted_ids_and_prose_are_unchanged():
    # The shape pass must never touch ordinary text: the per-segment minima
    # are derived from what issue() emits, and no run of words reaches them.
    for text in (
        "1.2.3",
        "v1.2.3",
        "10.0.0.1",
        "a.b.c",
        "2026.12.22",
        "see section 1.2.3 for details",
        "issued 2 export tokens",
        "the flour is 1.2 kg per batch, versioned 3.1.4",
    ):
        assert redact_secrets(text, secrets=[]) == text


def test_a_token_shape_that_survives_scrubbing_raises_instead_of_returning_the_line(
    monkeypatch,
):
    """The fail-closed post-scan: a defective pattern must refuse the line.

    The guard is only reachable when the replacement pass malfunctions — a
    correct pattern cannot leave a match behind — so the stub stands in for
    that defect: ``sub`` removes nothing, ``search`` finds a survivor, and
    the call must raise rather than return the text.
    """

    class _StubbornShape:
        def sub(self, repl, text):
            return text

        def search(self, text):
            return True

    monkeypatch.setattr("foodcore.redact.TOKEN_SHAPE", _StubbornShape())
    with pytest.raises(RuntimeError):
        redact_secrets("a line with a token-shaped value", secrets=[])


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
    # The stamp seam refuses a raw token outright — and the refusal message
    # must not echo it either: an error that repeats the secret is itself a
    # leak. Its message joins the surfaces below like every other refusal.
    with pytest.raises(ValueError) as refused:
        record.provenance(
            source_id=token,
            method="calculated",
            version=rule_version("convert"),
            confidence=1.0,
        )
    messages.append(str(refused.value))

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