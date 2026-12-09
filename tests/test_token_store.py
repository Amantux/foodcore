"""The export-token store: single-use consumption, durable state, closed vocabulary.

``tokens.py`` proves a token is genuine; this module is what makes it
*spendable at most once*. These tests exist for the invariants a
single-use credential lives and dies by:

* the first successful verify flips the row ``issued`` → ``consumed`` and
  stamps ``consumed_at`` exactly once; every verify after that returns
  ``revoked`` and never ``ok`` again — a retry cannot resurrect a spent
  token;
* the flip is atomic: verifiers racing on one token produce exactly one
  ``ok``, never two;
* state lives in the SQLite file and nowhere else — it survives closing
  the store, reopening it, and a whole separate process reading it;
* expiry is classified with the bounded clock tolerance and persisted
  (``issued`` → ``expired``), and the tolerance is applied in exactly that
  one place — never at issue, never at revoke;
* the MAC is checked before any state is touched, so a forged token
  cannot consume (or learn about) a real row;
* a token the store never recorded is ``invalid``, never ``ok`` — the
  store honors only tokens it issued;
* the stored-state vocabulary is closed by a CHECK constraint, and a
  reused nonce is refused rather than allowed to REPLACE a live row;
* a full delete leaves no live token behind: every outstanding row is
  revoked in one sweep, and the receipt counts the kill and fingerprints
  the tokens by one-way identity — never by raw token or nonce — while
  consumed and expired rows are never double-counted.
"""

import hashlib
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from foodcore.token_store import (
    CONSUMED,
    EXPIRED,
    ISSUED,
    REVOKED,
    TokenStore,
    TokenStoreError,
    full_delete,
    token_fingerprint,
)
from foodcore.tokens import (
    CLOCK_TOLERANCE_SECONDS,
    INVALID,
    OK,
    ExportTokenError,
    MalformedTokenError,
    issue as stateless_issue,
    nonce_of,
    verify as stateless_verify,
)

# Test host secrets, built at runtime so no credential-shaped literal exists
# in this file (or in whatever log the test run lands in).
HOST_MATERIAL = "host-material-store"
OTHER_MATERIAL = "host-material-other"
HOST_KEY = bytes(HOST_MATERIAL, "utf-8")
OTHER_KEY = bytes(OTHER_MATERIAL, "utf-8")
PAYLOAD = "the quick brown export payload: 412 rows, household 7"
DIGEST = hashlib.sha256(PAYLOAD.encode("utf-8")).hexdigest()
NOW = 1_760_000_000
EXPIRES = NOW + 300

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def store(tmp_path):
    return TokenStore(str(tmp_path / "export-tokens.sqlite"))


def db_path(store) -> str:
    return store.path


def mint(store, nonce, digest=DIGEST, expires_at=EXPIRES, now=NOW, material=None):
    """issue() with the module fixtures, overridable per test."""
    return store.issue(digest, expires_at, nonce, HOST_KEY if material is None else material, now=now)


def raw_fetchone(db, sql, params=()):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql, params).fetchone()
    finally:
        con.close()


def raw_execute(db, sql, params=()):
    con = sqlite3.connect(db)
    try:
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


# -- issuance ---------------------------------------------------------------


def test_issue_records_an_issued_row(store):
    token = mint(store, "nonce-issue")

    # The token is a genuine stateless token AND a recorded row: the
    # record and the token are one operation, so neither can exist alone.
    assert stateless_verify(token, DIGEST, NOW, HOST_KEY) == OK
    assert store.state("nonce-issue") == ISSUED

    row = raw_fetchone(
        db_path(store),
        "SELECT payload_digest, expires_at, state, created_at, consumed_at"
        " FROM export_tokens WHERE nonce = ?",
        ("nonce-issue",),
    )
    assert row == (DIGEST, EXPIRES, ISSUED, float(NOW), None)


def test_issue_defaults_created_at_to_the_wall_clock(tmp_path):
    store = TokenStore(str(tmp_path / "wall.sqlite"))
    before = time.time()
    store.issue(DIGEST, EXPIRES, "nonce-wall", HOST_KEY)
    after = time.time()

    row = raw_fetchone(
        db_path(store), "SELECT created_at FROM export_tokens WHERE nonce = ?",
        ("nonce-wall",),
    )
    assert before <= row[0] <= after


def test_issue_argument_errors_propagate_and_write_nothing(store):
    with pytest.raises(ExportTokenError):
        store.issue("", EXPIRES, "nonce-bad", HOST_KEY)
    with pytest.raises(ExportTokenError):
        store.issue(DIGEST, 0, "nonce-bad", HOST_KEY)
    with pytest.raises(ExportTokenError):
        store.issue(DIGEST, EXPIRES, "", HOST_KEY)
    with pytest.raises(ExportTokenError):
        store.issue(DIGEST, EXPIRES, "nonce-bad", b"")
    with pytest.raises(TokenStoreError):
        store.issue(DIGEST, EXPIRES, "nonce-bad", HOST_KEY, now="noon")
    with pytest.raises(TokenStoreError):
        store.issue(DIGEST, EXPIRES, "nonce-bad", HOST_KEY, now=float("nan"))
    with pytest.raises(TokenStoreError):
        store.issue(DIGEST, EXPIRES, "nonce-bad", HOST_KEY, now=True)

    assert store.state("nonce-bad") is None


def test_a_reused_nonce_is_refused_not_replaced(store):
    mint(store, "nonce-once")
    with pytest.raises(TokenStoreError, match="nonce"):
        mint(store, "nonce-once")

    # The first row is untouched: the refusal happened at the INSERT, not
    # by mutating anything.
    assert store.state("nonce-once") == ISSUED


def test_a_consumed_nonce_come_back_never(store):
    token = mint(store, "nonce-spent")
    assert store.verify(token, DIGEST, NOW, HOST_KEY) == OK

    # Re-issuing under a spent nonce must not resurrect the row's identity
    # with fresh contents — that would be a second life for a spent nonce.
    with pytest.raises(TokenStoreError, match="nonce"):
        mint(store, "nonce-spent")
    assert store.state("nonce-spent") == CONSUMED


# -- single-use consumption ---------------------------------------------------


def test_first_verify_consumes_the_token(store):
    token = mint(store, "nonce-first")

    assert store.verify(token, DIGEST, NOW, HOST_KEY) == OK
    assert store.state("nonce-first") == CONSUMED

    row = raw_fetchone(
        db_path(store),
        "SELECT consumed_at, state FROM export_tokens WHERE nonce = ?",
        ("nonce-first",),
    )
    assert row == (float(NOW), CONSUMED)


def test_second_verify_is_revoked_never_ok_and_stamps_nothing_again(store):
    token = mint(store, "nonce-second")

    assert store.verify(token, DIGEST, NOW, HOST_KEY) == OK
    later = NOW + 99
    assert store.verify(token, DIGEST, later, HOST_KEY) == REVOKED
    assert store.verify(token, DIGEST, later + 1, HOST_KEY) == REVOKED

    # consumed_at records the ONE successful verification — the retries
    # changed neither the state nor the stamp.
    row = raw_fetchone(
        db_path(store),
        "SELECT consumed_at, state FROM export_tokens WHERE nonce = ?",
        ("nonce-second",),
    )
    assert row == (float(NOW), CONSUMED)


def test_two_tokens_for_the_same_payload_are_independent(store):
    first = mint(store, "nonce-payload-a")
    second = mint(store, "nonce-payload-b")  # same digest, fresh nonce

    assert store.verify(first, DIGEST, NOW, HOST_KEY) == OK
    assert store.verify(second, DIGEST, NOW, HOST_KEY) == OK
    assert store.verify(first, DIGEST, NOW, HOST_KEY) == REVOKED
    assert store.verify(second, DIGEST, NOW, HOST_KEY) == REVOKED


def test_racing_verifiers_produce_exactly_one_ok(store):
    token = mint(store, "nonce-race")
    results = [None] * 6
    barrier = threading.Barrier(len(results))

    def verify_in_thread(index):
        barrier.wait()
        results[index] = store.verify(token, DIGEST, NOW, HOST_KEY)

    threads = [threading.Thread(target=verify_in_thread, args=(i,)) for i in range(len(results))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    # The guarded UPDATE … WHERE state = 'issued' makes the flip atomic:
    # six verifiers, one spend, five honest refusals.
    assert results.count(OK) == 1
    assert results.count(REVOKED) == len(results) - 1
    assert store.state("nonce-race") == CONSUMED


# -- expiry -------------------------------------------------------------------


def test_expired_token_transitions_and_persists(store):
    token = mint(store, "nonce-expired", expires_at=NOW)

    past = NOW + CLOCK_TOLERANCE_SECONDS + 1
    assert store.verify(token, DIGEST, past, HOST_KEY) == EXPIRED
    # The classification is persisted lazily — no sweeper needed.
    assert store.state("nonce-expired") == EXPIRED

    # And it stays expired: an expired row is terminal, never consumed.
    assert store.verify(token, DIGEST, past + 1, HOST_KEY) == EXPIRED
    row = raw_fetchone(
        db_path(store),
        "SELECT consumed_at, state FROM export_tokens WHERE nonce = ?",
        ("nonce-expired",),
    )
    assert row == (None, EXPIRED)


def test_tolerance_is_applied_only_at_expiry_classification(store):
    # Inside the window (now == expires_at + tolerance, the inclusive
    # boundary the stateless verifier defines): still live, and spending
    # it works.
    live = mint(store, "nonce-live", expires_at=NOW)
    assert store.verify(live, DIGEST, NOW + CLOCK_TOLERANCE_SECONDS, HOST_KEY) == OK

    # Strictly past the window: expired.
    dead = mint(store, "nonce-dead", expires_at=NOW)
    assert store.verify(dead, DIGEST, NOW + CLOCK_TOLERANCE_SECONDS + 1, HOST_KEY) == EXPIRED

    # Issue applies no clock judgment at all: a token whose expiry is
    # already in the past relative to the issue clock is still recorded
    # 'issued' — expiry is classified at verify, nowhere else.
    late = mint(store, "nonce-late", expires_at=NOW - 1000, now=NOW)
    assert store.state("nonce-late") == ISSUED
    assert store.verify(late, DIGEST, NOW, HOST_KEY) == EXPIRED


# -- durability ----------------------------------------------------------------


def test_state_persists_across_reloads(tmp_path):
    path = str(tmp_path / "reload.sqlite")
    first = TokenStore(path)
    spent = mint(first, "nonce-reload-spent")
    unspent = mint(first, "nonce-reload-unspent")
    assert first.verify(spent, DIGEST, NOW, HOST_KEY) == OK

    # A fresh instance over the same file — the store was closed and
    # reopened; nothing was lost.
    second = TokenStore(path)
    assert second.state("nonce-reload-spent") == CONSUMED
    assert second.verify(spent, DIGEST, NOW, HOST_KEY) == REVOKED
    assert second.state("nonce-reload-unspent") == ISSUED
    assert second.verify(unspent, DIGEST, NOW, HOST_KEY) == OK


def test_state_persists_across_processes(tmp_path):
    """The committed state is authoritative for a process that never saw it.

    The parent issues a token and exits the story; two separate Python
    processes then drive the lifecycle over the same file — the first
    spends it, the second is refused. This is the real cross-process
    proof: no shared memory, no shared connections, only the SQLite file.
    """
    path = str(tmp_path / "cross-process.sqlite")
    store = TokenStore(path)
    token = mint(store, "nonce-process")

    script = tmp_path / "verify_in_another_process.py"
    # The same registration the test conftest does: the package directory
    # is `app/` but the package is `foodcore`, and the subprocess must
    # import it exactly the way a host app does.
    script.write_text(
        "import importlib.util, pathlib, sys\n"
        "pkg_dir = pathlib.Path(sys.argv[1]) / 'app'\n"
        "spec = importlib.util.spec_from_file_location(\n"
        "    'foodcore', pkg_dir / '__init__.py',\n"
        "    submodule_search_locations=[str(pkg_dir)])\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules['foodcore'] = module\n"
        "spec.loader.exec_module(module)\n"
        "from foodcore.token_store import TokenStore\n"
        "store = TokenStore(sys.argv[2])\n"
        "print(store.verify(sys.argv[3], sys.argv[4], float(sys.argv[5]),\n"
        "                   bytes.fromhex(sys.argv[6])))\n",
        encoding="utf-8",
    )

    def verify_in_child():
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                str(REPO_ROOT),
                path,
                token,
                DIGEST,
                str(NOW),
                HOST_KEY.hex(),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    assert verify_in_child() == OK
    assert verify_in_child() == REVOKED

    # And the parent sees what the children committed: autocommit means
    # there is no unread tail of the story.
    assert store.state("nonce-process") == CONSUMED


# -- refusal edges --------------------------------------------------------------


def test_a_forged_token_never_touches_state(store):
    token = mint(store, "nonce-forged")
    parts = token.split(".")
    # Flip one bit of the MAC segment: the shape of tampering.
    tampered_mac = parts[2][:-1] + ("A" if parts[2][-1] != "A" else "B")
    tampered = ".".join(parts[:2] + [tampered_mac])

    assert store.verify(tampered, DIGEST, NOW, HOST_KEY) == INVALID
    assert store.verify(token, DIGEST, NOW, OTHER_KEY) == INVALID

    # Neither forged attempt consumed the real row: the MAC is checked
    # before any state is read or written.
    assert store.state("nonce-forged") == ISSUED
    assert store.verify(token, DIGEST, NOW, HOST_KEY) == OK


def test_an_unrecorded_token_is_invalid(store):
    # A genuine stateless token the store never recorded: another store's
    # token, or one minted without going through issue(). Fail closed.
    token = stateless_issue(DIGEST, EXPIRES, "nonce-ghost", HOST_KEY)

    assert store.verify(token, DIGEST, NOW, HOST_KEY) == INVALID
    assert store.state("nonce-ghost") is None


def test_a_row_that_disagrees_with_its_token_is_invalid(store):
    token = mint(store, "nonce-tampered-row")
    # Tamper with the STORE (not the token): the MAC still passes, so the
    # only defense left is the row's own record of what was issued.
    raw_execute(
        db_path(store),
        "UPDATE export_tokens SET payload_digest = ? WHERE nonce = ?",
        ("0" * 64, "nonce-tampered-row"),
    )

    assert store.verify(token, DIGEST, NOW, HOST_KEY) == INVALID
    assert store.state("nonce-tampered-row") == ISSUED


def test_malformed_input_raises_through(store):
    with pytest.raises(MalformedTokenError):
        store.verify("not-a-token", DIGEST, NOW, HOST_KEY)
    with pytest.raises(ExportTokenError):
        store.verify(None, DIGEST, NOW, HOST_KEY)


# -- revocation -------------------------------------------------------------------


def test_revoke_blocks_and_is_idempotent(store):
    first = mint(store, "nonce-revoke-a")
    second = mint(store, "nonce-revoke-b")

    assert store.revoke("nonce-revoke-a") is True
    assert store.state("nonce-revoke-a") == REVOKED
    assert store.verify(first, DIGEST, NOW, HOST_KEY) == REVOKED
    # Terminal states are terminal: a second revoke is a no-op False, and
    # the consumed row is not rewritten.
    assert store.revoke("nonce-revoke-a") is False
    assert store.revoke("nonce-unknown") is False

    spent = mint(store, "nonce-revoke-c")
    assert store.verify(spent, DIGEST, NOW, HOST_KEY) == OK
    assert store.revoke("nonce-revoke-c") is False
    assert store.state("nonce-revoke-c") == CONSUMED

    # An issued row is still revocable alongside all of that.
    assert store.revoke("nonce-revoke-b") is True
    assert store.verify(second, DIGEST, NOW, HOST_KEY) == REVOKED


def test_revoke_outstanding_flips_only_issued_rows(store):
    issued = mint(store, "nonce-outstanding")
    spent = mint(store, "nonce-outstanding-spent")
    expired = mint(store, "nonce-outstanding-expired", expires_at=NOW)
    assert store.verify(spent, DIGEST, NOW, HOST_KEY) == OK
    assert store.verify(expired, DIGEST, NOW + CLOCK_TOLERANCE_SECONDS + 1, HOST_KEY) == EXPIRED

    assert store.revoke_outstanding() == 1
    assert store.state("nonce-outstanding") == REVOKED
    assert store.verify(issued, DIGEST, NOW, HOST_KEY) == REVOKED
    # Consumed and expired rows are already dead — never touched, never
    # double-counted by a delete.
    assert store.state("nonce-outstanding-spent") == CONSUMED
    assert store.state("nonce-outstanding-expired") == EXPIRED
    assert store.revoke_outstanding() == 0


# -- full delete ------------------------------------------------------------------


def test_full_delete_revokes_every_outstanding_token_and_receipts_it(store):
    live_a = mint(store, "nonce-delete-live-a")
    live_b = mint(store, "nonce-delete-live-b")
    spent = mint(store, "nonce-delete-spent")
    lapsed = mint(store, "nonce-delete-lapsed", expires_at=NOW)
    assert store.verify(spent, DIGEST, NOW, HOST_KEY) == OK
    assert (
        store.verify(lapsed, DIGEST, NOW + CLOCK_TOLERANCE_SECONDS + 1, HOST_KEY)
        == EXPIRED
    )

    receipt = full_delete(store)

    # The outstanding tokens are revoked — a deleted host leaves none live
    # — and the revocation is committed state, not a memory of this
    # connection: a fresh open of the same file sees it.
    assert store.state("nonce-delete-live-a") == REVOKED
    assert store.state("nonce-delete-live-b") == REVOKED
    assert store.verify(live_a, DIGEST, NOW, HOST_KEY) == REVOKED
    assert store.verify(live_b, DIGEST, NOW, HOST_KEY) == REVOKED
    assert TokenStore(store.path).state("nonce-delete-live-a") == REVOKED

    # The receipt: the count, and the killed tokens identified by
    # fingerprint — never by raw token, never by nonce.
    assert receipt.revoked == 2
    assert receipt.token_ids == tuple(
        sorted(
            (
                token_fingerprint("nonce-delete-live-a"),
                token_fingerprint("nonce-delete-live-b"),
            )
        )
    )
    for token in (live_a, live_b, spent, lapsed):
        assert token not in repr(receipt)
    for nonce in (
        "nonce-delete-live-a",
        "nonce-delete-live-b",
        "nonce-delete-spent",
        "nonce-delete-lapsed",
    ):
        assert nonce not in repr(receipt)

    # Consumed and expired rows were already dead: untouched, and never
    # double-counted — and a second delete counts nothing, again.
    assert store.state("nonce-delete-spent") == CONSUMED
    assert store.state("nonce-delete-lapsed") == EXPIRED
    again = full_delete(store)
    assert (again.revoked, again.token_ids) == (0, ())


# -- the store file itself ----------------------------------------------------------


def test_the_state_vocabulary_is_closed_by_the_schema(tmp_path):
    path = str(tmp_path / "closed.sqlite")
    TokenStore(path)
    # All four states exist in the vocabulary...
    assert {ISSUED, CONSUMED, REVOKED, EXPIRED} == {
        "issued", "consumed", "revoked", "expired",
    }
    # ...and nothing else can be written into the column.
    with pytest.raises(sqlite3.IntegrityError):
        raw_execute(
            path,
            "INSERT INTO export_tokens"
            " (nonce, payload_digest, expires_at, state, created_at)"
            " VALUES ('n', 'd', 1, 'bogus', 0)",
        )


def test_an_unopenable_store_raises_a_curated_error(tmp_path):
    missing = tmp_path / "no-such-dir" / "tokens.sqlite"
    with pytest.raises(TokenStoreError) as excinfo:
        TokenStore(str(missing))
    message = str(excinfo.value)
    # The message names the path and the problem — never the driver's text.
    assert str(missing) in message
    assert "unable to open database file" not in message


def test_nonce_of_reads_the_row_identity(store):
    token = mint(store, "nonce-parse")
    assert nonce_of(token) == "nonce-parse"
    with pytest.raises(MalformedTokenError):
        nonce_of("two.segments")