"""The export-token store — the stateful half of the export-token system.

``tokens.py`` is a stateless verifier: it can say a token is genuine,
unexpired, and bound to a payload, but it knows nothing about whether this
token has already been spent. Single-use is *state*, and state lives here —
in one SQLite file on the host's disk, under the same conventions as the
dataset layer (host-owned path, stdlib ``sqlite3``, parameterized
statements, curated errors), with one difference that matters:

**Why its own file and not the reference dataset.** The dataset is read-only
reference data: ``Dataset`` opens it ``mode=ro`` so a mistake cannot corrupt
it, ``build-usda`` replaces it atomically by rename, and a file built for a
different schema version is refused rather than mis-read. Token state has
the opposite lifecycle on every axis — written on every issue and every
verify, mutated in place (consumed / revoked / expired), and it must SURVIVE
a dataset rebuild: a rebuild that discarded outstanding tokens would be a
denial of service, and one that discarded *consumed* rows would silently
reopen a replay window. Mutable host state and immutable reference data do
not share a file; the token store is its own SQLite file and nothing else.

The state machine
-----------------
One row per issued token, keyed by its nonce — the token's own identity.
The store never holds the token string itself, so a dump of this file
without the host key reveals no usable credential:

    issued ──first successful verify──▶ consumed
      │
      ├──revoke() / full-delete────────▶ revoked
      │
      └──past expires_at + tolerance──▶ expired

``consumed``, ``revoked`` and ``expired`` are terminal. The flip is a
guarded ``UPDATE … WHERE state = 'issued'``, which makes it atomic: two
verifiers racing on one token produce exactly one ``ok`` and the rest
``revoked`` — never two ``ok``. A second verify of a consumed token returns
``revoked`` and never touches the row again (``consumed_at`` is stamped
once), which is what makes retrying a verify safe.

The full-delete pass (``full_delete``) is the host-facing flip over
this vocabulary: one atomic sweep marks every outstanding row
revoked — the same transition ``revoke_outstanding`` counts — and
returns a ``FullDeleteReceipt`` naming the killed tokens by one-way
fingerprint, never by token material. A deleted host leaves no live
export token behind, and the receipt is the host-visible proof of
that fact.

Ordering, inherited from ``tokens.py``: the MAC is checked *before* any
state is read or written, so a forged token cannot consume a real row (a
burn denial) and cannot learn from the store's verdict. A token the store
never recorded is ``invalid``, never ``ok`` — the store honors only tokens
it issued itself.

Clock tolerance is applied in exactly one place — the expiry classification
inside ``tokens.verify`` — and nowhere else here: ``issue`` records what it
is given, ``revoke`` knows nothing of clocks, and the lazy
issued → expired mark merely persists the classification it was handed.
"""

from __future__ import annotations

import hashlib
import math
import os
import sqlite3
import threading
import time
from dataclasses import dataclass

from . import tokens

__all__ = [
    "ISSUED",
    "CONSUMED",
    "REVOKED",
    "EXPIRED",
    "FullDeleteReceipt",
    "TokenStore",
    "TokenStoreError",
    "full_delete",
    "token_fingerprint",
    "verify_export_token",
]

#: The stored-state vocabulary of the export-token system. These are the
#: values of the ``state`` column — the lifecycle of a token *row* — and are
#: deliberately distinct from ``tokens``' status vocabulary (what a verify
#: *returns*): a consumed row maps to the status :data:`tokens.REVOKED`,
#: never to a status of its own. The DDL below pins the same four words with
#: a CHECK constraint; the two must never drift.
ISSUED = "issued"
CONSUMED = "consumed"
REVOKED = "revoked"
EXPIRED = "expired"

_CREATE_EXPORT_TOKENS = """
CREATE TABLE IF NOT EXISTS export_tokens (
    nonce          TEXT PRIMARY KEY,
    payload_digest TEXT NOT NULL,
    expires_at     INTEGER NOT NULL,
    state          TEXT NOT NULL DEFAULT 'issued'
                   CHECK (state IN ('issued', 'consumed', 'revoked', 'expired')),
    created_at     REAL NOT NULL,
    consumed_at    REAL
);
"""
# The nonce is the row's identity — "id/nonce" in one column: it is what the
# token itself carries, so no separate surrogate key is needed. consumed_at
# stays NULL until the issued → consumed flip; it records the verify clock
# of the one successful verification, and only that.


class TokenStoreError(Exception):
    """The store file is unusable, or a write was refused by the store.

    Raised for store-layer failures — an unopenable or corrupt path, a reused
    nonce, a non-finite clock — with a curated message that names the path
    and the problem, never the driver's text. Argument errors about the token
    itself (bad digest, expiry, nonce, key, clock) propagate from
    :mod:`foodcore.tokens` as :class:`~foodcore.tokens.ExportTokenError` and
    its subclasses, so one taxonomy covers the token and the other covers
    the store.
    """


class TokenStore:
    """The persistent, single-use export-token store for one host.

    ``TokenStore(path)`` opens (creating if needed) the SQLite file at
    ``path`` and ensures the ``export_tokens`` table exists; reopening an
    existing store is a no-op that never wipes rows. Each thread gets its
    own connection (the dataset layer's pattern, for the same reason: the
    host app runs request threads), every statement autocommits, so state
    written here is visible to the next process that opens the file — which
    is the point: tokens outlive the process that issued them.
    """

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = os.fspath(path)
        self._local = threading.local()
        try:
            self._connect().executescript(_CREATE_EXPORT_TOKENS)
        except sqlite3.Error as exc:
            raise TokenStoreError(
                f"could not initialize the export-token store at {self.path!r}: "
                f"{type(exc).__name__}."
            ) from None

    # -- plumbing ---------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        """This thread's connection to the store file, opened on first use.

        Autocommit (``isolation_level=None``) is deliberate: every mutation
        is a single statement that commits immediately, so a reader in
        another process never sees half a transition, and the cross-process
        persistence tests are testing the real thing. The default 5-second
        busy timeout covers contention between threads and processes.
        """
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        try:
            conn = sqlite3.connect(self.path, isolation_level=None)
        except sqlite3.Error as exc:
            raise TokenStoreError(
                f"could not open the export-token store at {self.path!r}: "
                f"{type(exc).__name__}."
            ) from None
        conn.row_factory = sqlite3.Row
        self._local.conn = conn
        return conn

    def _execute(self, sql: str, params: tuple) -> sqlite3.Cursor:
        """Run one statement, curating storage failures at the boundary."""
        try:
            return self._connect().execute(sql, params)
        except sqlite3.Error as exc:
            raise TokenStoreError(
                f"the export-token store at {self.path!r} is unusable: "
                f"{type(exc).__name__}."
            ) from None

    # -- the token lifecycle ------------------------------------------------

    def issue(
        self,
        payload_digest: str,
        expires_at: int,
        nonce: str,
        key: bytes,
        *,
        now: int | float | None = None,
    ) -> str:
        """Mint a token and record it :data:`ISSUED`; return the token string.

        The record and the token are one operation on purpose: a token the
        store never recorded would verify :data:`~foodcore.tokens.INVALID`
        here forever, and a record without a token would be dead weight.
        Validation of the token arguments is :func:`tokens.issue`'s — its
        typed errors propagate unchanged; only store-layer failures (a
        reused nonce, an unusable file, a non-finite clock) raise
        :class:`TokenStoreError`. ``now`` stamps ``created_at`` and defaults
        to the wall clock.
        """
        token = tokens.issue(payload_digest, expires_at, nonce, key)
        stamp = time.time() if now is None else _require_now(now)
        try:
            self._connect().execute(
                "INSERT INTO export_tokens"
                " (nonce, payload_digest, expires_at, state, created_at, consumed_at)"
                " VALUES (?, ?, ?, ?, ?, NULL)",
                (nonce, payload_digest, expires_at, ISSUED, stamp),
            )
        except sqlite3.IntegrityError:
            # The nonce is the row's identity, so a second issuance under a
            # used nonce would REPLACE a live row — resurrecting a consumed
            # token's identity with fresh contents. Refuse instead. Nonces
            # are minted fresh per token (secrets.token_urlsafe) precisely
            # so this cannot happen by accident; the nonce is never echoed.
            raise TokenStoreError(
                "a token has already been issued with this nonce — nonces are "
                "single-use identities; mint a fresh one"
            ) from None
        except sqlite3.Error as exc:
            raise TokenStoreError(
                f"could not record the export token in the store at "
                f"{self.path!r}: {type(exc).__name__}."
            ) from None
        return token

    def verify(self, token: str, payload_digest: str, now: int | float, key: bytes) -> str:
        """Verify a token AND spend it: ``ok`` at most once per token, ever.

        The stateless checks run first, exactly as :func:`tokens.verify`
        runs them — MAC, digest binding, expiry classification with the
        bounded clock tolerance — so a forged token never reaches the state
        machine and cannot burn a real row. Then the store decides
        single-use:

        * no row for the nonce → :data:`~foodcore.tokens.INVALID` — the
          store honors only tokens it issued; a genuine but unrecorded
          token fails closed rather than becoming a back door;
        * the row disagrees with the token about the payload digest →
          :data:`~foodcore.tokens.INVALID` — the MAC passed, so this is
          corruption or tampering, not a caller error; the store refuses
          rather than guesses;
        * ``issued`` → flipped atomically to ``consumed`` (``consumed_at``
          stamped with ``now``) and :data:`~foodcore.tokens.OK` returned.
          The flip is guarded by ``WHERE state = 'issued'``, so verifiers
          racing on one token produce exactly one ``ok``;
        * ``consumed`` / ``revoked`` → :data:`~foodcore.tokens.REVOKED`,
          never ``ok`` again, and the row is not touched a second time;
        * ``expired`` → :data:`~foodcore.tokens.EXPIRED`.

        Verifying an expired token also persists the classification (the
        lazy ``issued`` → ``expired`` transition), so the store's state
        converges to the truth without a sweeper. Malformed input raises
        through from :mod:`foodcore.tokens` unchanged.
        """
        status = tokens.verify(token, payload_digest, now, key)
        if status == tokens.INVALID:
            # Forged or tampered: the state machine never sees it. Checking
            # the MAC first is what stops a forged token from consuming (or
            # learning about) a real row.
            return tokens.INVALID
        # From here the token is well-formed and MAC-clear, so its nonce is
        # safe to use as a row key.
        nonce = tokens.nonce_of(token)
        if status == tokens.EXPIRED:
            # Persist the classification lazily. Guarded: a consumed or
            # revoked row is terminal and is never rewritten to 'expired'.
            self._execute(
                "UPDATE export_tokens SET state = ? WHERE nonce = ? AND state = ?",
                (EXPIRED, nonce, ISSUED),
            )
            return tokens.EXPIRED
        # status == tokens.OK: genuine and live; single-use is the store's
        # call to make.
        row = self._execute(
            "SELECT state, payload_digest FROM export_tokens WHERE nonce = ?",
            (nonce,),
        ).fetchone()
        if row is None:
            return tokens.INVALID
        if row["payload_digest"] != payload_digest:
            return tokens.INVALID
        if row["state"] == ISSUED:
            cur = self._execute(
                "UPDATE export_tokens SET state = ?, consumed_at = ? "
                "WHERE nonce = ? AND state = ?",
                (CONSUMED, now, nonce, ISSUED),
            )
            if cur.rowcount == 1:
                return tokens.OK
            # Lost the race: another verifier consumed, revoked, or expired
            # this token between the read and the write. Verdict on the
            # committed state instead.
            row = self._execute(
                "SELECT state FROM export_tokens WHERE nonce = ?",
                (nonce,),
            ).fetchone()
        if row is None:
            return tokens.INVALID
        if row["state"] == EXPIRED:
            return tokens.EXPIRED
        # consumed or revoked — both dead, both map to REVOKED. ('issued'
        # here is unreachable: the guarded UPDATE just found no row in that
        # state, and autocommit means this re-read sees the committed
        # truth. Fail closed to REVOKED regardless.)
        return tokens.REVOKED

    def state(self, nonce: str) -> str | None:
        """The stored state for a nonce, or ``None`` if never issued here.

        A read-only window onto the state machine, for tests, receipts, and
        the full-delete path's accounting. It changes nothing.
        """
        _require_nonce(nonce)
        row = self._execute(
            "SELECT state FROM export_tokens WHERE nonce = ?",
            (nonce,),
        ).fetchone()
        return row["state"] if row is not None else None

    def revoke(self, nonce: str) -> bool:
        """Mark one outstanding token :data:`REVOKED`; ``True`` if flipped.

        Only ``issued`` rows can be revoked: consumed, revoked, and expired
        rows are terminal, so a second call is a no-op ``False`` —
        revocation is idempotent, like consumption. The host-side
        "kill this token" flow and the full-delete path go through here.
        """
        _require_nonce(nonce)
        cur = self._execute(
            "UPDATE export_tokens SET state = ? WHERE nonce = ? AND state = ?",
            (REVOKED, nonce, ISSUED),
        )
        return cur.rowcount == 1

    def revoke_outstanding(self) -> int:
        """Revoke every :data:`ISSUED` token; return how many rows flipped.

        The count-only view of the full-delete flip: :func:`full_delete`
        drives the same transition and additionally receipts it, so a
        deleted host leaves no live export tokens behind. Consumed,
        revoked, and expired rows are terminal and are never touched, so
        a token that was already dead is never double-counted.
        Deliberately clock-free: a token past its expiry but not yet
        classified is still ``issued`` and is revoked here — revoking a
        dead token is harmless, and this operation answers no clock.
        """
        return len(self._revoke_outstanding_nonces())

    def _revoke_outstanding_nonces(self) -> tuple[str, ...]:
        """Flip every :data:`ISSUED` row to :data:`REVOKED` atomically.

        Returns the nonces of the flipped rows. The read of the
        identities and the flip run inside one ``BEGIN IMMEDIATE`` write
        transaction, so the nonces a receipt names and the rows the flip
        touches can never disagree: a verifier racing on this store
        cannot consume a token between the two statements. Plain SQL
        with no version-dependent syntax — the transaction is the
        mechanism, which is why this is not a single autocommitted
        statement like the rest of this module.
        """
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            nonces = tuple(
                row[0]
                for row in conn.execute(
                    "SELECT nonce FROM export_tokens WHERE state = ?", (ISSUED,)
                )
            )
            conn.execute(
                "UPDATE export_tokens SET state = ? WHERE state = ?",
                (REVOKED, ISSUED),
            )
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise TokenStoreError(
                f"the export-token store at {self.path!r} is unusable: "
                f"{type(exc).__name__}."
            ) from None
        return nonces


def _require_nonce(nonce: object) -> str:
    if not isinstance(nonce, str) or not nonce:
        # Never echoed: a nonce in an error message is a nonce in whatever
        # log the message lands in.
        raise TokenStoreError("nonce must be a non-empty string")
    return nonce


def _require_now(now: object) -> int | float:
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise TokenStoreError("now must be an int or float of Unix seconds")
    if isinstance(now, float) and not math.isfinite(now):
        # NaN would poison created_at and, worse, pass silently into a
        # consumed_at stamp — the store's bookkeeping fails closed or not
        # at all.
        raise TokenStoreError("now must be finite")
    return now


@dataclass(frozen=True)
class FullDeleteReceipt:
    """What a full delete did to the export-token store — host-visible.

    ``revoked`` counts the outstanding (:data:`ISSUED`) tokens the delete
    revoked; consumed, revoked, and expired rows were already dead and are
    never counted. ``token_ids`` names each revoked token by a one-way
    fingerprint of its nonce (see :func:`token_fingerprint`) — the store's
    identity for the token — so a receipt can be logged or shown without
    carrying token material. The raw token never appears here: the store
    never held one, and the nonce the store never echoes stays out too.
    """

    revoked: int
    token_ids: tuple[str, ...]


def token_fingerprint(nonce: str) -> str:
    """The one-way identity of a token's nonce, for host-visible receipts.

    SHA-256 over the nonce's UTF-8 bytes, first 16 hex characters. A host
    that issued with a known nonce recomputes this to match a delete
    receipt's entries; the fingerprint reveals nothing replayable, because
    the nonce alone is not the token — the MAC is.
    """
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()[:16]


def full_delete(store: TokenStore) -> FullDeleteReceipt:
    """The export-token pass of a host full delete: revoke, then receipt.

    Every outstanding (:data:`ISSUED`) export token is marked
    :data:`REVOKED` in one atomic sweep, so a deleted host leaves no live
    export token behind, and the returned :class:`FullDeleteReceipt` is
    the host-visible proof of what the delete killed: the count, and the
    tokens identified by fingerprint — never by raw token, never by
    nonce. Consumed, revoked, and expired rows are already dead:
    untouched, uncounted, never double-counted — a second delete counts
    nothing, again.
    """
    nonces = store._revoke_outstanding_nonces()
    return FullDeleteReceipt(
        revoked=len(nonces),
        token_ids=tuple(sorted(token_fingerprint(nonce) for nonce in nonces)),
    )


def verify_export_token(
    store: TokenStore,
    token: str,
    payload_digest: str,
    now: int | float,
    key: bytes,
) -> str:
    """The host-facing gate: verify an export token, and spend it.

    This is the contract a host calls BEFORE trusting an export. The
    return is one word of the status vocabulary: :data:`~foodcore.tokens.OK`
    only when the MAC, the digest binding, the expiry window, and the
    store's single-use state all check out; :data:`~foodcore.tokens.EXPIRED`,
    :data:`~foodcore.tokens.INVALID`, or
    :data:`~foodcore.tokens.REVOKED` for every honest refusal. A token
    string that is not a token raises
    :class:`~foodcore.tokens.MalformedTokenError`; arguments of the wrong
    shape raise :class:`~foodcore.tokens.ExportTokenError`. There is no
    input for which the gate opens silently — the matrix in
    ``tests/test_export_contract.py`` pins that against wrong keys, wrong
    digests, tampered segments, unrecorded tokens, replays, and garbage.

    A thin public face over :meth:`TokenStore.verify`, so the contract
    has one name in the package namespace while the stateful machine
    stays in the layer that owns it. Replaying a token that already
    verified returns :data:`~foodcore.tokens.REVOKED`, never a second
    :data:`~foodcore.tokens.OK`.
    """
    return store.verify(token, payload_digest, now, key)