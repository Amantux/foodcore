"""The diary export — the one-tap write of the device-local diary out.

The export is the write path by which diary content leaves the device, and the
only one: the caller chooses the destination (``dest_path``) and nothing about it
is defaulted or inferred.

The document it writes is versioned and closed — ``schemaVersion``, the diary's
entries under ``entries``, and the explicit ``tombstone`` marker when the diary
holds none. An export that follows a purge therefore writes the tombstoned,
zero-entry document: the file never carries stale content, and it states plainly
that there is nothing left to export rather than leaving a bare empty list behind.

The export reads the diary's entries table — the live store — and nothing else.
Undo snapshots, favourites and the last-used cache are derived stores, and are
not part of the export's view, so a stale snapshot cannot resurrect a record the
purge already cleared.

The restore is the format's read path back: ``restore_diary`` validates the
whole backup before it opens the database, so every refusal leaves the store
untouched, and a tombstoned backup — the document a purge leaves behind — is
refused rather than restored, so the write that records a purge can never be
the one that writes entries back.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import suppress
from pathlib import Path
from typing import Any

from .diary.seam import ALLOWED_PROVENANCES
from .purge import DIARY_PURGE_ENTRIES_TABLE

__all__ = [
    "DIARY_EXPORT_DOCUMENT_KEYS",
    "DIARY_EXPORT_EMPTY_STATE",
    "DIARY_EXPORT_ENTRY_KEYS",
    "DIARY_EXPORT_SCHEMA_VERSION",
    "DIARY_EXPORT_TOMBSTONE_KEY",
    "DiaryExportError",
    "export_diary",
    "restore_diary",
]

#: The schema version of the exported diary document. Bumped only on an
#: incompatible change; a document from any other version is refused rather than
#: guessed at, mirroring the dataset loader's refusal of a future dataset file.
DIARY_EXPORT_SCHEMA_VERSION: int = 1

#: The top-level keys an exported diary document may carry.
DIARY_EXPORT_DOCUMENT_KEYS: frozenset[str] = frozenset(
    {"schemaVersion", "entries", "tombstone"}
)

#: The key of the explicit tombstone marker. An export whose diary holds no
#: entries carries it, and the marker's ``state`` names the diary's emptiness
#: rather than leaving a bare empty list to speak for itself.
DIARY_EXPORT_TOMBSTONE_KEY: str = "tombstone"

#: The state an exported diary that holds no entries is in.
DIARY_EXPORT_EMPTY_STATE: str = "empty"

#: The keys one exported diary entry may carry — exactly the plain-data shape the
#: diary's contract round-trips, and nothing more. Anything else is refused.
DIARY_EXPORT_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "entryId",
        "day",
        "food",
        "portion",
        "slot",
        "notes",
        "provenance",
        "createdAt",
        "updatedAt",
        "schemaVersion",
    }
)

#: The keys every exported diary document carries.
_REQUIRED_DOCUMENT_KEYS: frozenset[str] = frozenset({"schemaVersion", "entries"})

#: The entry keys whose values are plain text: every entry key but the schema
#: version, which the export writes as an integer.
_TEXT_ENTRY_KEYS: frozenset[str] = DIARY_EXPORT_ENTRY_KEYS - {"schemaVersion"}

#: The DDL that creates the entries table the backup format writes into — the
#: very table the export reads, column for column. No module in this package
#: creates the table (the host apps own it); this is the one place the restore
#: needs it to exist, and the shape is the one ``_read_entries`` reads and
#: ``export_diary`` writes out, so the round trip — export, restore, export —
#: is the identity.
_RESTORE_ENTRIES_DDL = (
    f"CREATE TABLE IF NOT EXISTS {DIARY_PURGE_ENTRIES_TABLE} ("
    "entry_id TEXT PRIMARY KEY, "
    "day TEXT NOT NULL, "
    "food TEXT NOT NULL, "
    "portion TEXT NOT NULL, "
    "slot TEXT NOT NULL, "
    "notes TEXT NOT NULL, "
    "provenance TEXT NOT NULL, "
    "created_at TEXT NOT NULL, "
    "updated_at TEXT NOT NULL, "
    "schema_version TEXT NOT NULL)"
)

#: The write of one backup entry: keyed by ``entry_id``, the table's primary
#: key and the backup's idempotency key, so restoring the same backup twice
#: writes its entries once. ``day`` and ``slot`` are written exactly as the
#: backup carries them — never re-keyed.
_RESTORE_UPSERT_SQL = (
    f"INSERT INTO {DIARY_PURGE_ENTRIES_TABLE} "
    "(entry_id, day, food, portion, slot, notes, provenance, "
    "created_at, updated_at, schema_version) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT(entry_id) DO UPDATE SET "
    "day = excluded.day, "
    "food = excluded.food, "
    "portion = excluded.portion, "
    "slot = excluded.slot, "
    "notes = excluded.notes, "
    "provenance = excluded.provenance, "
    "created_at = excluded.created_at, "
    "updated_at = excluded.updated_at, "
    "schema_version = excluded.schema_version"
)


class DiaryExportError(Exception):
    """The diary export could not be written as an explicit document."""


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()
        is not None
    )


def _export_entry(row: sqlite3.Row) -> dict[str, Any]:
    """The exported plain-data form of one stored entry, refusing anything else."""
    exported = {
        "entryId": row["entry_id"],
        "day": row["day"],
        "food": row["food"],
        "portion": row["portion"],
        "slot": row["slot"],
        "notes": row["notes"],
        "provenance": row["provenance"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "schemaVersion": int(row["schema_version"]),
    }
    if set(exported) != DIARY_EXPORT_ENTRY_KEYS:
        raise DiaryExportError(
            f"the exported diary entry may only carry {sorted(DIARY_EXPORT_ENTRY_KEYS)}."
        )
    return exported


def _read_entries(db_path: str) -> list[dict[str, Any]]:
    """Read every diary entry from the live entries table, in export shape."""
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, DIARY_PURGE_ENTRIES_TABLE):
            return []
        rows = conn.execute(
            "SELECT entry_id, day, food, portion, slot, notes, provenance, "
            "created_at, updated_at, schema_version FROM "
            f"{DIARY_PURGE_ENTRIES_TABLE} ORDER BY day, entry_id"
        ).fetchall()
    except sqlite3.Error as exc:
        raise DiaryExportError(
            f"the foodcore diary export from {db_path!r} could not read its entries: "
            f"{type(exc).__name__}."
        ) from None
    finally:
        conn.close()
    return [_export_entry(row) for row in rows]


def _entries_document(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The document an export carries when the diary it read holds entries."""
    return {"schemaVersion": DIARY_EXPORT_SCHEMA_VERSION, "entries": entries}


def _tombstone_document() -> dict[str, Any]:
    """The document an export carries when the diary it read holds none.

    The explicit tombstone marker is what makes a purged diary's export clearly
    empty rather than merely an empty list: the marker names the diary's state,
    and the entries list stays at zero.
    """
    return {
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
        "entries": [],
        DIARY_EXPORT_TOMBSTONE_KEY: {"state": DIARY_EXPORT_EMPTY_STATE},
    }


def _validate_document(document: dict[str, Any]) -> None:
    keys = set(document)
    missing = _REQUIRED_DOCUMENT_KEYS - keys
    if missing:
        raise DiaryExportError(
            f"the exported diary document is missing required key(s): {', '.join(sorted(missing))}."
        )
    unknown = keys - DIARY_EXPORT_DOCUMENT_KEYS
    if unknown:
        raise DiaryExportError(
            f"the exported diary document may only carry {sorted(DIARY_EXPORT_DOCUMENT_KEYS)}: "
            f"{', '.join(sorted(unknown))}."
        )
    if DIARY_EXPORT_TOMBSTONE_KEY in keys and document["entries"]:
        raise DiaryExportError(
            "the exported diary document may not carry a tombstone alongside entries."
        )


def export_diary(
    entries_db_path: str,
    dest_path: str | Path,
) -> dict[str, Any]:
    """Write the diary store out as a versioned JSON file at ``dest_path``.

    Reads the very store the purge sweep clears — a read-only view, no duplicate
    store — and writes the user-chosen destination.

    A diary that holds entries exports as ``{"schemaVersion": .., "entries": [...]}``.
    A diary that holds none — which is what a purge leaves behind — exports as the
    tombstoned document, carrying the explicit ``tombstone`` marker and a zero-entry
    list: the next export after a purge is therefore clearly empty, and never stale.

    Returns the exported document.
    """
    entries = _read_entries(entries_db_path)
    document = _tombstone_document() if not entries else _entries_document(entries)
    _validate_document(document)
    Path(dest_path).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return document


def _load_backup(source_path: str | Path) -> dict[str, Any]:
    """Read the backup file as a JSON document, refusing anything else.

    An unreadable path is the caller's problem and propagates as ``OSError``;
    a file that does not hold a single JSON object is the backup format's
    problem and is refused here.
    """
    try:
        document = json.loads(Path(source_path).read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise DiaryExportError(
            "the diary backup is not valid JSON: the file could not be read "
            "as an exported diary document."
        ) from None
    if not isinstance(document, dict):
        raise DiaryExportError(
            "the diary backup must be a single JSON object: the exported diary "
            "document is an object, not a list or a bare value."
        )
    return document


def _is_supported_schema_version(value: Any) -> bool:
    """True only for the one schema version this build restores.

    ``True`` is an ``int`` in Python, so the boolean is excluded by name: a
    backup carrying ``true`` where the version belongs is refused rather than
    read as version 1.
    """
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value == DIARY_EXPORT_SCHEMA_VERSION
    )


def _validate_backup(document: dict[str, Any]) -> None:
    """Refuse the documents only a backup may be refused for.

    The closed document shape is the shared ``_validate_document``'s business;
    this is what the restore adds on top of it — the tombstone, the versions,
    and the entries' closed shape — all of it before the database is opened.
    """
    if DIARY_EXPORT_TOMBSTONE_KEY in document:
        raise DiaryExportError(
            "the diary backup is tombstoned: it records a diary the purge has "
            "cleared, and restoring it must not resurrect the entries the "
            "purge deleted."
        )
    if not _is_supported_schema_version(document["schemaVersion"]):
        raise DiaryExportError(
            "the diary backup carries a schema version this foodcore does not "
            f"restore: only version {DIARY_EXPORT_SCHEMA_VERSION} is supported."
        )
    entries = document["entries"]
    if not isinstance(entries, list):
        raise DiaryExportError(
            "the diary backup's entries must be a list: the exported diary "
            "writes its entries as a list."
        )
    for position, entry in enumerate(entries, start=1):
        _validate_entry(entry, position)


def _validate_entry(entry: Any, position: int) -> None:
    """Refuse one backup entry that is not the closed entry shape."""
    if not isinstance(entry, dict):
        raise DiaryExportError(
            f"the diary backup's entries must each be a JSON object: entry "
            f"{position} is not."
        )
    keys = set(entry)
    missing = DIARY_EXPORT_ENTRY_KEYS - keys
    if missing:
        raise DiaryExportError(
            f"the diary backup's entry {position} is missing required key(s): "
            f"{', '.join(sorted(missing))}."
        )
    unknown = keys - DIARY_EXPORT_ENTRY_KEYS
    if unknown:
        raise DiaryExportError(
            f"the diary backup's entry {position} may only carry "
            f"{sorted(DIARY_EXPORT_ENTRY_KEYS)}: {', '.join(sorted(unknown))}."
        )
    for key in sorted(_TEXT_ENTRY_KEYS):
        if not isinstance(entry[key], str):
            raise DiaryExportError(
                f"the diary backup's entry {position} carries a non-text value "
                f"for {key}: the exported diary writes it as text."
            )
    if entry["provenance"] not in ALLOWED_PROVENANCES:
        raise DiaryExportError(
            "the diary backup's entry carries a provenance the diary does not "
            "allow."
        )
    if not _is_supported_schema_version(entry["schemaVersion"]):
        raise DiaryExportError(
            f"the diary backup's entry {position} carries a schema version this "
            "foodcore does not restore: only version "
            f"{DIARY_EXPORT_SCHEMA_VERSION} is supported."
        )


def _entry_row(entry: dict[str, Any]) -> tuple[str, ...]:
    """The stored-row form of one validated backup entry, in column order.

    The schema version is written as text, exactly as the table stores it, so
    the export's ``int(row["schema_version"])`` reads it back unchanged.
    """
    return (
        entry["entryId"],
        entry["day"],
        entry["food"],
        entry["portion"],
        entry["slot"],
        entry["notes"],
        entry["provenance"],
        entry["createdAt"],
        entry["updatedAt"],
        str(entry["schemaVersion"]),
    )


def _write_entries(
    entries_db_path: str,
    entries: list[dict[str, Any]],
) -> dict[str, int]:
    """Write the validated backup entries into the entries table, additively.

    One transaction for the whole write: a failure part-way through leaves
    nothing behind. Rows the database holds but the backup does not are left
    alone — replace and delete semantics are out of scope.
    """
    restored = 0
    skipped = 0
    conn = _connect(entries_db_path)
    try:
        conn.execute("BEGIN")
        conn.execute(_RESTORE_ENTRIES_DDL)
        for entry in entries:
            row = conn.execute(
                "SELECT entry_id, day, food, portion, slot, notes, provenance, "
                "created_at, updated_at, schema_version FROM "
                f"{DIARY_PURGE_ENTRIES_TABLE} WHERE entry_id = ?",
                (entry["entryId"],),
            ).fetchone()
            if row is not None and tuple(row) == _entry_row(entry):
                # The stored row already carries exactly what the backup
                # writes: no write is issued, and the entry counts as skipped.
                skipped += 1
                continue
            conn.execute(_RESTORE_UPSERT_SQL, _entry_row(entry))
            restored += 1
        conn.execute("COMMIT")
    except sqlite3.Error:
        with suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise DiaryExportError(
            "the foodcore diary restore could not write the backup's entries: "
            "the database refused the write."
        ) from None
    finally:
        conn.close()
    return {
        "restored": restored,
        "skipped": skipped,
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
    }


def restore_diary(
    entries_db_path: str,
    source_path: str | Path,
) -> dict[str, int]:
    """Read a diary backup back into the entries table at ``entries_db_path``.

    The reader of the format ``export_diary`` writes. The whole document is
    validated before the database is opened, so every refusal leaves the store
    untouched: a backup that is not valid JSON, is not a single JSON object, is
    not the closed document shape, carries a schema version this build does not
    restore, or holds an entry outside the closed entry shape — a key the
    format does not carry, a non-text field, a provenance the diary does not
    allow — is refused with a plain-language reason.

    A tombstoned backup is refused outright: the tombstone records a diary the
    purge has cleared, and restoring it must not resurrect the entries the
    purge deleted.

    The write is one transaction and additive only: each entry is written by
    ``entry_id`` — the table's primary key and the backup's idempotency key —
    with ``day`` and ``slot`` written exactly as the backup carries them, and
    rows the database holds but the backup does not are left alone. Restoring
    the same backup twice writes its entries once: the second restore finds
    every row already matching and issues no write.

    Returns ``{"restored": .., "skipped": .., "schemaVersion": ..}`` — the
    count of entries written, the count already matching, and the document's
    schema version. Nothing else: no paths, no machine artifacts.
    """
    document = _load_backup(source_path)
    _validate_document(document)
    _validate_backup(document)
    return _write_entries(entries_db_path, document["entries"])
