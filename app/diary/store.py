"""The device-local diary store — SQLite, entries only, no derived tables yet.

One file, like the reference dataset: the host owns the path (or accepts the
device-local default), ``sqlite3`` is stdlib, and there is no database server.
The diary is per-device local data, so it lives next to the host app's own data
directory rather than in a hardcoded foodcore location.

The schema is deliberately minimal — one ``entries`` table plus a ``meta`` row
naming the diary schema version. No undo snapshots, no favourites, no
last-used cache yet: those are future features with their own write paths, and
they will get their own tables rather than piggy-backing on this one. The
delete-all control (:func:`foodcore.diary.delete.delete_all`) knows the derived
table names and purges each when it exists, so those tables slot in without a
delete-side migration.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import replace
from datetime import datetime
from typing import Any, Mapping

from .contract import (
    DIARY_SCHEMA_VERSION,
    DiaryEntry,
    validate,
)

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
    def _entry_from_row(row: sqlite3.Row) -> DiaryEntry:
        """Map one stored row onto a :class:`DiaryEntry`, fail-closed."""
        return DiaryEntry(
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

    def _read(self, entry_id: str) -> DiaryEntry:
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

    def list_entries(self) -> list[DiaryEntry]:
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
    ) -> DiaryEntry:
        """Stamp provenance + contract version, then write, then return.

        Fail-closed: a payload that fails the contract raises
        ``DiaryContractError`` before anything is written, so an invalid entry
        can never be stored — not silently, and not half-stamped.
        """
        entry = validate(payload)
        if provenance is not None:
            entry = replace(entry, provenance=provenance)
        now = datetime.now().isoformat()
        stored = DiaryEntry(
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
