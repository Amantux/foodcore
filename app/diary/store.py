"""The diary's stores — the provenance-stamped write seam, and the device-local SQLite store.

This module owns the two ways a diary entry gets written, and the two stay
apart:

* :class:`EntryStore` is the write seam — the only way an entry is created or
  updated in the synced store. Provenance is stamped in exactly one place, the
  device-local undo snapshot can never be mistaken for final state, and a value
  outside the diary's closed CHECK enum is refused before it can be stored and
  later mistaken for a real entry.
* :class:`DiaryStore` is the device-local SQLite store — one file per device,
  the contract's entry shape (:mod:`foodcore.diary.contract`), fail-closed
  writes, and the delete seam that purges entries and derived tables.

THE CONTRACT, in one line, at the seam that enforces it::

    the synced store only ever receives final entries with valid provenance;
    snapshots never cross.

Provenance is the write seam's closed vocabulary — ``manual`` (the user wrote
the entry) or ``imported`` (it arrived through an import). It is validated
against that set here, at this trust boundary, and anything else is refused
with :class:`DiaryProvenanceError`, which is a ``ValueError``. Origin is
orthogonal to provenance: ``device-local`` writes take the device-local undo
snapshot and leave the synced store alone; ``synced`` writes are final and land
in the synced store, purging the stale snapshot.

The SQLite store is per-device local data, so it lives next to the host app's
own data directory rather than in a hardcoded foodcore location, and ``sqlite3``
is stdlib — there is no database server. Its schema is deliberately minimal: one
``entries`` table (the contract's shape, with provenance ``manual`` or
``import``) plus a ``meta`` row naming the diary schema version. No undo
snapshots, no favourites, no last-used cache yet: those are future features
with their own write paths, and they will get their own tables rather than
piggy-backing on this one. The delete-all control
(:func:`foodcore.diary.delete.delete_all`) knows the derived table names and
purges each when it exists, so those tables slot in without a delete-side
migration.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Mapping, Optional

from .contract import DIARY_SCHEMA_VERSION, validate
# The contract owns the persisted entry shape. The write seam below owns the
# name ``DiaryEntry`` in this module (and the package re-exports it), so the
# contract's entry is imported under the name that says where it comes from.
from .contract import DiaryEntry as ContractDiaryEntry


# ---------------------------------------------------------------------------
# The write seam — the only way an entry is created or updated
# ---------------------------------------------------------------------------

#: The diary's closed CHECK enum: who wrote this entry. ``manual`` or
#: ``imported``; anything else is refused at the seam.
PROVENANCES: frozenset[str] = frozenset({"manual", "imported"})

#: Where a write is being acknowledged from: a provisional local write, or a
#: final, synced write.
ORIGINS: frozenset[str] = frozenset({"device-local", "synced"})


class DiaryProvenanceError(ValueError):
    """A diary entry was written with a provenance outside the CHECK enum."""


@dataclass(frozen=True)
class DiaryEntry:
    """One diary entry: its identity, its text, and the provenance stamped on it."""

    id: str
    text: str
    provenance: str

    def __post_init__(self) -> None:
        if not isinstance(self.provenance, str) or self.provenance not in PROVENANCES:
            raise DiaryProvenanceError(
                f"diary provenance {self.provenance!r} is not one of: "
                f"{', '.join(sorted(PROVENANCES))}"
            )


class EntryStore:
    """The single write path for diary entries.

    Two stores live behind it, and they are never confused:

    * the **synced** store, which holds final entries;
    * the **device-local** undo snapshot space, which holds only provisional
      local state.

    A device-local snapshot is not a final entry, so it never enters the synced
    store — see the contract above.
    """

    def __init__(self) -> None:
        #: Final entries. Only ever receives final entries with valid provenance.
        self._synced: dict[str, DiaryEntry] = {}
        #: Device-local undo snapshots, keyed by entry id.
        self._snapshots: dict[str, DiaryEntry] = {}

    # ------------------------------------------------------------------
    # The seam — the only way an entry is created or updated
    # ------------------------------------------------------------------

    def upsert(
        self,
        entry: DiaryEntry,
        provenance: str,
        *,
        origin: str = "device-local",
    ) -> DiaryEntry:
        """Create or update the entry. The only diary write path that exists.

        ``entry`` is the content (id + text), and its carried ``provenance`` is
        the authoritative provenance for this write. ``provenance`` is the
        diary CHECK-enum value (``manual`` | ``imported``) this write is
        acknowledged with and must agree with ``entry.provenance``; a
        disagreement is refused rather than silently re-stamped. ``origin`` is
        where the write is happening from.

        Before overwriting an existing synced entry, the stored provenance is
        compared with the incoming entry's: a final entry whose provenance
        changes is a refused write, never a re-stamp.
        """
        entry_provenance = self._require_provenance(entry.provenance)
        stamped_provenance = self._require_provenance(provenance)
        if stamped_provenance != entry_provenance:
            raise DiaryProvenanceError(
                f"diary entry {entry.id!r} carries provenance {entry_provenance!r} "
                f"but this write was offered {stamped_provenance!r}; the entry's own "
                f"provenance is authoritative and the write is refused"
            )
        if origin not in ORIGINS:
            raise ValueError(
                f"diary origin {origin!r} is not one of: {', '.join(sorted(ORIGINS))}"
            )

        stamped = DiaryEntry(id=entry.id, text=entry.text, provenance=entry_provenance)

        if origin == "device-local":
            # Provisional local write: take the undo snapshot, leave the synced
            # store alone. Snapshots never cross into it.
            self._snapshots[entry.id] = stamped
            return stamped

        existing = self._synced.get(entry.id)
        if existing is not None and existing.provenance != entry_provenance:
            raise DiaryProvenanceError(
                f"refusing to overwrite diary entry {entry.id!r}: synced provenance is "
                f"{existing.provenance!r}, incoming provenance is {entry_provenance!r}"
            )

        # Final write: the synced store receives the stamped entry, and the
        # now-superseded device-local snapshot is purged.
        self._synced[entry.id] = stamped
        self._snapshots.pop(entry.id, None)
        return stamped

    # ------------------------------------------------------------------
    # Reads over the two stores
    # ------------------------------------------------------------------

    def get(self, entry_id: str) -> Optional[DiaryEntry]:
        """The final synced entry for ``entry_id``, if there is one."""
        return self._synced.get(entry_id)

    def snapshot(self, entry_id: str) -> Optional[DiaryEntry]:
        """The device-local undo snapshot for ``entry_id``, if there is one."""
        return self._snapshots.get(entry_id)

    # ------------------------------------------------------------------
    # Guards
    # ------------------------------------------------------------------

    @staticmethod
    def _require_provenance(provenance: str) -> str:
        if not isinstance(provenance, str) or provenance not in PROVENANCES:
            raise DiaryProvenanceError(
                f"diary provenance {provenance!r} is not one of: "
                f"{', '.join(sorted(PROVENANCES))}"
            )
        return provenance


# ---------------------------------------------------------------------------
# The device-local SQLite store — entries only, no derived tables yet
# ---------------------------------------------------------------------------

#: The device-local default. A host app that wants the diary somewhere else
#: passes its own path; foodcore never guesses at a second hardcoded location.
DEFAULT_DIARY_DB = "~/.foodcore/diary.db"

_META_KEY_SCHEMA_VERSION = "schema_version"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS entries (
    entry_id    TEXT PRIMARY KEY,
    day         TEXT NOT NULL,
    food        TEXT NOT NULL,
    portion     TEXT NOT NULL,
    slot        TEXT NOT NULL,
    notes       TEXT NOT NULL,
    provenance  TEXT NOT NULL CHECK (provenance IN ('manual', 'import')),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    schema_version TEXT NOT NULL
);
"""

_UPSERT = """
INSERT INTO entries
    (entry_id, day, food, portion, slot, notes, provenance, created_at, updated_at, schema_version)
VALUES
    (:entry_id, :day, :food, :portion, :slot, :notes, :provenance, :created_at, :updated_at, :schema_version)
ON CONFLICT(entry_id) DO UPDATE SET
    day = excluded.day,
    food = excluded.food,
    portion = excluded.portion,
    slot = excluded.slot,
    notes = excluded.notes,
    provenance = excluded.provenance,
    created_at = excluded.created_at,
    updated_at = excluded.updated_at,
    schema_version = excluded.schema_version
"""


class DiaryStoreError(Exception):
    """The diary store could not be opened or read back."""


class DiaryStore:
    """The device-local diary store.

    One instance owns one SQLite file. The connection is thread-local, the way
    the dataset store keeps its reads thread-safe for host apps that serve
    threads, so a single store object is safe to share across threads.
    """

    def __init__(self, path: str | None = None) -> None:
        self.path = str(path) if path is not None else os.path.expanduser(DEFAULT_DIARY_DB)
        self._local = threading.local()
        self._open()

    # -- plumbing ---------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        self._local.conn = conn
        return conn

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        try:
            return self._connect().execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise DiaryStoreError(
                f"the foodcore diary store at {self.path!r} is unusable: {type(exc).__name__}."
            ) from None

    def _open(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(_SCHEMA)
            conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                (_META_KEY_SCHEMA_VERSION, str(DIARY_SCHEMA_VERSION)),
            )
            conn.commit()
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (_META_KEY_SCHEMA_VERSION,)
            ).fetchone()
            raw_version = row["value"] if row is not None else "0"
            try:
                version = int(raw_version)
            except (TypeError, ValueError):
                raise DiaryStoreError(
                    f"the foodcore diary store at {self.path!r} declares a diary schema "
                    f"version of {raw_version!r}, which is not a number."
                ) from None
            if version != DIARY_SCHEMA_VERSION:
                raise DiaryStoreError(
                    f"the foodcore diary store at {self.path!r} was written with diary "
                    f"schema {version}, but this foodcore reads diary schema "
                    f"{DIARY_SCHEMA_VERSION}. Refusing rather than guessing at a future "
                    "diary shape."
                )
        except sqlite3.Error as exc:
            raise DiaryStoreError(
                f"could not open the foodcore diary store at {self.path!r}: {type(exc).__name__}."
            ) from None

    @staticmethod
    def _entry_from_row(row: sqlite3.Row) -> ContractDiaryEntry:
        """Map one stored row onto a :class:`DiaryEntry`, fail-closed."""
        return ContractDiaryEntry(
            entry_id=row["entry_id"],
            day=row["day"],
            food=row["food"],
            portion=row["portion"],
            slot=row["slot"],
            notes=row["notes"],
            provenance=row["provenance"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            schema_version=int(row["schema_version"]),
        )

    def _read(self, entry_id: str) -> ContractDiaryEntry:
        rows = self._query(
            "SELECT entry_id, day, food, portion, slot, notes, provenance, "
            "created_at, updated_at, schema_version FROM entries WHERE entry_id = ?",
            (entry_id,),
        )
        row = rows[0] if rows else None
        if row is None:
            raise DiaryStoreError(
                f"the foodcore diary store at {self.path!r} holds no entry {entry_id!r}."
            )
        return self._entry_from_row(row)

    def list_entries(self) -> list[ContractDiaryEntry]:
        """Read every diary entry — the read-only view behind the export.

        Read-only in effect: nothing here writes, so the store stays the single
        writer and the export reads through it rather than keeping a duplicate
        store of its own.
        """
        rows = self._query(
            "SELECT entry_id, day, food, portion, slot, notes, provenance, "
            "created_at, updated_at, schema_version FROM entries "
            "ORDER BY day, entry_id"
        )
        return [self._entry_from_row(row) for row in rows]

    # -- the delete seam ---------------------------------------------------

    def _execute_write(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        """Run one write statement and commit it; store failures become errors."""
        conn = self._connect()
        try:
            conn.execute(sql, params)
            conn.commit()
        except sqlite3.Error as exc:
            raise DiaryStoreError(
                f"the foodcore diary store at {self.path!r} could not purge its data: {type(exc).__name__}."
            ) from None

    def delete_entries(self) -> int:
        """Purge every diary entry. Returns the number of entries purged."""
        rows = self._query("SELECT count(*) AS n FROM entries")
        count = int(rows[0]["n"]) if rows else 0
        self._execute_write("DELETE FROM entries")
        return count

    def purge_derived_table(self, table: str) -> bool:
        """Delete every row of one derived table; False when the table is absent.

        A derived table that does not exist yet is a no-op rather than a creation:
        delete purges what is there, it does not migrate.
        """
        rows = self._query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        )
        if not rows:
            return False
        self._execute_write(f"DELETE FROM {table}")
        return True

    # -- the seam ---------------------------------------------------------

    def upsert(
        self, payload: Mapping[str, Any], *, provenance: str | None = None
    ) -> ContractDiaryEntry:
        """Stamp provenance + contract version, then write, then return.

        Fail-closed: a payload that fails the contract raises
        ``DiaryContractError`` before anything is written, so an invalid entry
        can never be stored — not silently, and not half-stamped.
        """
        entry = validate(payload)
        if provenance is not None:
            entry = replace(entry, provenance=provenance)
        now = datetime.now().isoformat()
        stored = ContractDiaryEntry(
            entry_id=entry.entry_id,
            day=entry.day,
            food=entry.food,
            portion=entry.portion,
            slot=entry.slot,
            notes=entry.notes,
            provenance=entry.provenance,
            created_at=entry.created_at or now,
            updated_at=entry.updated_at or now,
            schema_version=DIARY_SCHEMA_VERSION,
        )
        conn = self._connect()
        try:
            conn.execute(
                _UPSERT,
                {
                    "entry_id": stored.entry_id,
                    "day": stored.day,
                    "food": stored.food,
                    "portion": stored.portion,
                    "slot": stored.slot,
                    "notes": stored.notes,
                    "provenance": stored.provenance,
                    "created_at": stored.created_at,
                    "updated_at": stored.updated_at,
                    "schema_version": str(stored.schema_version),
                },
            )
            conn.commit()
        except sqlite3.Error as exc:
            raise DiaryStoreError(
                f"failed writing the foodcore diary entry {stored.entry_id!r}: {type(exc).__name__}."
            ) from None
        return self._read(stored.entry_id)