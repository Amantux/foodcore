"""The host-facing export-token contract, end to end.

The layer test files each pin one half of the export-token system:
``test_tokens.py`` the stateless verifier (opaque issuance, honest
classification), ``test_token_store.py`` the stateful single-use machine,
``test_redact.py`` the secret-free emissions. This file pins what a host
app actually MEETS: the public ``foodcore`` names, driven through the
full lifecycle and nothing else — a host app has nothing else to import.

* the lifecycle: issue -> ``verify_export_token`` returns ``ok`` and the
  host trusts the export -> a replay returns ``revoked``, never ``ok``
  again -> a full delete revokes every outstanding token and hands back a
  receipt proving it, fingerprinted and never double-counting;
* **no silent accept**: across an adversarial matrix — wrong key, wrong
  digest, tampered segments, another store's token, spent, revoked,
  expired, garbage — the gate returns a non-``ok`` status or raises a
  typed ``ExportTokenError``. ``ok`` comes back only when the MAC, the
  digest binding, the expiry window, and the store's state all check
  out, and it comes back exactly once. This is the mutation guard for
  the whole contract;
* typed refusals are a branch, not an accident: a string that is not a
  token raises ``MalformedTokenError`` (an ``ExportTokenError``), broken
  arguments raise ``ExportTokenError`` — and no refusal consumes the row;
* nothing the contract emits — the receipt, an error message, a log line
  the host scrubs with ``redact_secrets`` — carries a token, a digest, or
  a nonce.
"""

import base64
import hashlib
import logging

import pytest

from foodcore import (
    EXPIRED,
    INVALID,
    OK,
    REVOKED,
    ExportTokenError,
    FullDeleteReceipt,
    MalformedTokenError,
    TokenStore,
    full_delete,
    redact_secrets,
    token_fingerprint,
    verify_export_token,
)
from foodcore.token_store import CONSUMED

# Test host secrets, built at runtime so no credential-shaped literal exists
# in this file (or in whatever log the test run lands in).
HOST_KEY = bytes("host-material-contract", "utf-8")
OTHER_KEY = bytes("host-material-contract-other", "utf-8")
PAYLOAD = "the quick brown export payload: 412 rows, household 7"
DIGEST = hashlib.sha256(PAYLOAD.encode("utf-8")).hexdigest()
OTHER_DIGEST = hashlib.sha256(b"a different export payload").hexdigest()
NONCE = "n0nce-urlsafe-string"
NOW = 1_760_000_000
EXPIRES = NOW + 300


@pytest.fixture
def store(tmp_path):
    return TokenStore(str(tmp_path / "export-tokens.sqlite"))


# -- the full lifecycle, through the public API only ----------------------------


def test_the_full_lifecycle_from_issue_to_receipt(store):
    # -- issue: the host mints a token standing in for the export payload.
    token = store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)

    # -- verify ok: the gate opens, the row is spent, and the host trusts
    # the export...
    assert verify_export_token(store, token, DIGEST, NOW, HOST_KEY) == OK
    assert store.state(NONCE) == CONSUMED

    # -- ...once. A replay — now, or as often as it is tried — comes back
    # revoked, never ok again.
    assert verify_export_token(store, token, DIGEST, NOW, HOST_KEY) == REVOKED
    assert verify_export_token(store, token, DIGEST, NOW + 60, HOST_KEY) == REVOKED

    # A replay AFTER the token's expiry also refuses — the verdict is
    # 'expired' (the stateless layer owns the clock), but the row keeps
    # its 'consumed' state: terminal states are never rewritten, so the
    # spend is never forgotten. The refusal is the guarantee; the row is
    # the record.
    assert verify_export_token(store, token, DIGEST, NOW + 10**6, HOST_KEY) == EXPIRED
    assert store.state(NONCE) == CONSUMED

    # -- full delete: the host leaves, and every OUTSTANDING token is
    # revoked in one sweep. The token above is terminal already (spent):
    # untouched and never double-counted by the delete.
    spare = store.issue(DIGEST, EXPIRES, "nonce-lifecycle-spare", HOST_KEY, now=NOW)
    receipt = full_delete(store)
    assert isinstance(receipt, FullDeleteReceipt)
    assert receipt.revoked == 1
    assert receipt.token_ids == (token_fingerprint("nonce-lifecycle-spare"),)
    assert verify_export_token(store, spare, DIGEST, NOW, HOST_KEY) == REVOKED

    # -- and a second delete counts nothing, again.
    again = full_delete(store)
    assert (again.revoked, again.token_ids) == (0, ())


def test_a_revoked_token_is_refused(store):
    token = store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)
    assert store.revoke(NONCE) is True
    assert verify_export_token(store, token, DIGEST, NOW, HOST_KEY) == REVOKED


def test_an_expired_token_is_refused(store):
    token = store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)
    assert verify_export_token(store, token, DIGEST, NOW + 10**6, HOST_KEY) == EXPIRED


# -- no silent accept ----------------------------------------------------------------


def test_no_silent_accept_path_exists(store, tmp_path):
    """The mutation guard for the whole contract.

    Every refusal shape must come back as a non-``ok`` status or raise a
    typed ``ExportTokenError``. The only input allowed to open the gate is
    the positive control, and it opens it exactly once.
    """
    live = store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)
    spent = store.issue(DIGEST, EXPIRES, "nonce-matrix-spent", HOST_KEY, now=NOW)
    assert verify_export_token(store, spent, DIGEST, NOW, HOST_KEY) == OK
    revoked = store.issue(DIGEST, EXPIRES, "nonce-matrix-revoked", HOST_KEY, now=NOW)
    assert store.revoke("nonce-matrix-revoked") is True
    lapsed = store.issue(DIGEST, EXPIRES, "nonce-matrix-lapsed", HOST_KEY, now=NOW)
    # A token from ANOTHER store: genuine under the same key, but this
    # store never recorded it.
    foreign_store = TokenStore(str(tmp_path / "other-host.sqlite"))
    foreign = foreign_store.issue(
        DIGEST, EXPIRES, "nonce-matrix-foreign", HOST_KEY, now=NOW
    )

    parts = live.split(".")
    tampered_mac = parts[2][:-1] + ("A" if parts[2][-1] != "A" else "B")
    extended_expiry = (
        base64.urlsafe_b64encode(str(EXPIRES + 10**6).encode("ascii"))
        .decode("ascii")
        .rstrip("=")
    )

    refusals = [
        ("a replay of a spent token",
         lambda: verify_export_token(store, spent, DIGEST, NOW, HOST_KEY)),
        ("a revoked token",
         lambda: verify_export_token(store, revoked, DIGEST, NOW, HOST_KEY)),
        ("an expired token",
         lambda: verify_export_token(store, lapsed, DIGEST, NOW + 10**6, HOST_KEY)),
        ("the wrong host key",
         lambda: verify_export_token(store, live, DIGEST, NOW, OTHER_KEY)),
        ("the wrong payload digest",
         lambda: verify_export_token(store, live, OTHER_DIGEST, NOW, HOST_KEY)),
        ("a tampered MAC",
         lambda: verify_export_token(
             store, ".".join(parts[:2] + [tampered_mac]), DIGEST, NOW, HOST_KEY)),
        ("a token with its expiry extended by tampering",
         lambda: verify_export_token(
             store, ".".join((parts[0], extended_expiry, parts[2])),
             DIGEST, NOW, HOST_KEY)),
        ("a genuine token another store issued",
         lambda: verify_export_token(store, foreign, DIGEST, NOW, HOST_KEY)),
        ("a string that is not a token",
         lambda: verify_export_token(store, "not-a-token", DIGEST, NOW, HOST_KEY)),
        ("a non-string token",
         lambda: verify_export_token(store, None, DIGEST, NOW, HOST_KEY)),
        ("a broken clock",
         lambda: verify_export_token(store, live, DIGEST, float("nan"), HOST_KEY)),
        ("an empty digest",
         lambda: verify_export_token(store, live, "", NOW, HOST_KEY)),
        ("an empty host key",
         lambda: verify_export_token(store, live, DIGEST, NOW, b"")),
    ]

    for label, attempt in refusals:
        try:
            status = attempt()
        except ExportTokenError:
            # The contract's raise branch: a typed refusal, never a
            # status, and never a silent accept.
            continue
        assert status != OK, f"silent accept: {label}"
        assert status in {EXPIRED, INVALID, REVOKED}, (
            f"{label} returned an unclassified status {status!r}"
        )

    # The foreign token failed closed AND created nothing: the store
    # honors only tokens it issued itself, and a refusal never writes.
    assert store.state("nonce-matrix-foreign") is None

    # The positive control: the one input allowed to open the gate —
    # genuine, recorded, live, right digest, right key — and none of the
    # refusals above consumed it on the way.
    assert verify_export_token(store, live, DIGEST, NOW, HOST_KEY) == OK


def test_the_status_vocabulary_is_the_four_contract_words():
    # What the gate may return, and nothing else. REVOKED is the stateful
    # layer's to produce (a spent or revoked row); a stateless check has
    # no state to consult and never invents it.
    assert (OK, EXPIRED, INVALID, REVOKED) == ("ok", "expired", "invalid", "revoked")


# -- typed refusals ------------------------------------------------------------------


def test_malformed_input_raises_a_typed_error_never_a_status(store):
    # The error taxonomy is closed: everything the token layer raises is
    # an ExportTokenError, so one `except` covers every refusal.
    assert issubclass(MalformedTokenError, ExportTokenError)
    assert issubclass(ExportTokenError, ValueError)

    live = store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)
    with pytest.raises(MalformedTokenError):
        verify_export_token(store, "not-a-token", DIGEST, NOW, HOST_KEY)
    with pytest.raises(MalformedTokenError):
        verify_export_token(store, "two.segments", DIGEST, NOW, HOST_KEY)
    with pytest.raises(ExportTokenError):
        verify_export_token(store, None, DIGEST, NOW, HOST_KEY)
    with pytest.raises(ExportTokenError):
        verify_export_token(store, live, DIGEST, float("nan"), HOST_KEY)
    with pytest.raises(ExportTokenError):
        verify_export_token(store, live, DIGEST, NOW, "not-bytes")
    with pytest.raises(ExportTokenError):
        verify_export_token(store, live, "", NOW, HOST_KEY)

    # And no refusal consumed the row: the token is still live, and still
    # spends exactly once.
    assert verify_export_token(store, live, DIGEST, NOW, HOST_KEY) == OK
    assert verify_export_token(store, live, DIGEST, NOW, HOST_KEY) == REVOKED


# -- redaction at the contract level ---------------------------------------------------


def test_nothing_the_contract_emits_carries_a_secret(store, capsys, caplog):
    """The contract's own text surfaces: the receipt, the errors, the logs.

    The host's log line is the sanctioned pattern — scrubbed with
    ``redact_secrets`` before it is emitted — and every surface foodcore
    itself produces (the receipt's str/repr and fingerprints, every error
    message it raises) must be clean without any scrubbing.
    """
    caplog.set_level(logging.DEBUG)
    token = store.issue(DIGEST, EXPIRES, NONCE, HOST_KEY, now=NOW)
    line = f"export-token issued: token={token} digest={DIGEST} nonce={NONCE}"
    logging.getLogger("host-app").info(
        redact_secrets(line, secrets=[token, DIGEST, NONCE])
    )

    assert verify_export_token(store, token, DIGEST, NOW, HOST_KEY) == OK
    with pytest.raises(MalformedTokenError) as raised:
        verify_export_token(store, "TOP SECRET!.nonce.mac", DIGEST, NOW, HOST_KEY)
    spare = store.issue(DIGEST, EXPIRES, "nonce-contract-spare", HOST_KEY, now=NOW)
    receipt = full_delete(store)
    assert receipt.revoked == 1  # the spare; the spent token was terminal

    captured = capsys.readouterr()
    surfaces = [
        str(receipt),
        repr(receipt),
        *receipt.token_ids,
        str(raised.value),
        captured.out,
        captured.err,
        *[record.getMessage() for record in caplog.records],
    ]
    joined = "\n".join(surfaces)
    for secret in (token, spare, DIGEST, NONCE, "nonce-contract-spare"):
        assert secret not in joined