"""The private diary persistence layer.

Owns the SQLite file and the schema behind :class:`Entry`. Nothing outside the
``app/diary`` package imports this module — the public surface is the store
facade that lands with the diary's versioned entry contract, and it decides what
a diary entry *is*. This module only knows how to store one kind of thing, which
is the same "one thing, one loader" rule ``datasets.py`` applies to the
reference data.

The shape mirrors the reference-data layer on purpose: one schema version, one
connect/init path, curated errors, and parameterized SQL throughout.
"""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

from ..provenance import Provenance

#: Bumped when the diary table layout changes incompatibly; a diary file
#: written for another version is refused rather than mis-read.
#: 2: diary entries now carry the ``provenance`` of the answer behind the grams
#:    they logged, so a stored entry stays attributable after the fact.
#:
#: This is the ON-DISK LAYOUT axis of the diary. The ENTRY-SHAPE axis — which
#: shape a diary entry must have to be accepted — is named separately,
#: :data:`foodcore.diary.contract.ENTRY_CONTRACT_VERSION`, and is reconciled
#: against this one in the store init path, not here.
DIARY_SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS diary_entry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    food_key TEXT NOT NULL,
    measure TEXT NOT NULL DEFAULT '',
    grams REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    provenance TEXT NOT NULL DEFAULT ''
);
"""

_PROVENANCE_FIELDS = (
    "source",
    "source_id",
    "retrieved",
    "method",
    "version",
    "confidence",
    "license",
)


class DiaryError(Exception):
    """The diary database is missing, unreadable, or of an unusable schema."""


class SchemaVersionError(DiaryError):
    """The diary database was written for a diary schema version this build refuses.

    Curated, like every other error at this boundary: it names the stored version
    and the version this build reads, never the underlying driver text. Refusal is
    deliberate — a diary file stamped for another layout is refused rather than
    silently re-stamped, because re-stamping would make the file look like the
    shape this build expects while it still holds the older one.
    """


def _stamp(entry: Entry) -> str:
    """The provenance of an entry as the stored column value."""
    if entry.provenance is None:
        return ""
    return json.dumps(asdict(entry.provenance), sort_keys=True)


def _read_provenance(raw: Any) -> Provenance | None:
    if not raw:
        return None
    data = json.loads(raw)
    return Provenance(**data) if data else None


def _row_entry(row: sqlite3.Row) -> Entry:
    return Entry(
        id=row["id"],
        food_key=row["food_key"],
        measure=row["measure"] or "",
        grams=float(row["grams"] or 0.0),
        note=row["note"] or "",
        created_at=row["created_at"] or "",
        provenance=_read_provenance(row["provenance"]),
    )


@dataclass(frozen=True)
class Entry:
    """One diary entry: what was eaten, how much, and when."""

    id: int | None = None
    food_key: str = ""
    measure: str = ""
    grams: float = 0.0
    note: str = ""
    created_at: str = ""
    provenance: Provenance | None = None

    def to_dict(self) -> dict[str, Any]:
        """The plain-serializable form of one entry — the export format."""
        data: dict[str, Any] = {
            "id": self.id,
            "food_key": self.food_key,
            "measure": self.measure,
            "grams": self.grams,
            "note": self.note,
            "created_at": self.created_at,
        }
        if self.provenance is not None:
            data["provenance"] = asdict(self.provenance)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Entry:
        """Inverse of ``to_dict``, accepting either snake_case or camelCase keys."""

        def pick(*names: str, default: Any = None) -> Any:
            for name in names:
                if name in data:
                    return data[name]
            return default

        raw_provenance = data.get("provenance")
        provenance: Provenance | None = None
        if isinstance(raw_provenance, Provenance):
            provenance = raw_provenance
        elif isinstance(raw_provenance, Mapping) and raw_provenance.get("source"):
            provenance = Provenance(
                **{name: raw_provenance.get(name) for name in _PROVENANCE_FIELDS}
            )

        return cls(
            id=pick("id"),
            food_key=pick("foodKey", "food_key") or "",
            measure=pick("measure") or "",
            grams=float(pick("grams") or 0.0),
            note=pick("note") or "",
            created_at=pick("createdAt", "created_at") or "",
            provenance=provenance,
        )


def connect(path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    """Open the diary database. Creates the file if it does not exist yet."""
    conn = sqlite3.connect(
        str(path) if path is not None else ":memory:", check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    return conn


def init(path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    """Open the diary database and ensure the schema exists.

    The stored ``schema_version`` is READ, not overwritten: a fresh database is
    stamped with :data:`DIARY_SCHEMA_VERSION` once, a database already stamped
    with that version is left untouched, and one stamped with a different (or
    unparseable) version is refused with a :class:`SchemaVersionError` rather
    than silently re-stamped.
    """
    conn = connect(path)
    try:
        conn.executescript(_SCHEMA)
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None:
            # A fresh database: stamp the current version once, and only now.
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(DIARY_SCHEMA_VERSION),),
            )
        else:
            stored_raw = str(row["value"]).strip()
            try:
                stored = int(stored_raw)
            except ValueError:
                stored = None
            if stored != DIARY_SCHEMA_VERSION:
                raise SchemaVersionError(
                    f"the diary database at {str(path) if path else ':memory:'!r} was written "
                    f"for diary schema version {stored_raw!r}, but this foodcore reads diary "
                    f"schema version {DIARY_SCHEMA_VERSION}; refusing to re-stamp. Rebuild the "
                    f"diary or upgrade foodcore."
                )
        conn.commit()
    except sqlite3.Error as exc:
        raise DiaryError(
            f"could not open the diary database at {str(path) if path else ':memory:'!r}: "
            f"{type(exc).__name__}"
        ) from None
    return conn


def insert_entry(conn: sqlite3.Connection, entry: Entry) -> Entry:
    """Insert one diary entry and return it with its database-assigned id."""
    cursor = conn.execute(
        "INSERT INTO diary_entry (food_key, measure, grams, note, created_at, provenance) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            entry.food_key,
            entry.measure,
            float(entry.grams),
            entry.note,
            entry.created_at,
            _stamp(entry),
        ),
    )
    stored = replace(entry, id=cursor.lastrowid)
    conn.commit()
    return stored


def upsert_entry(conn: sqlite3.Connection, entry: Entry) -> Entry:
    """Insert one diary entry, replacing the row ``entry.id`` names when it exists."""
    if entry.id is not None:
        cursor = conn.execute(
            "UPDATE diary_entry SET food_key = ?, measure = ?, grams = ?, note = ?, "
            "created_at = ?, provenance = ? WHERE id = ?",
            (
                entry.food_key,
                entry.measure,
                float(entry.grams),
                entry.note,
                entry.created_at,
                _stamp(entry),
                int(entry.id),
            ),
        )
        if cursor.rowcount > 0:
            conn.commit()
            row = conn.execute(
                "SELECT id, food_key, measure, grams, note, created_at, provenance "
                "FROM diary_entry WHERE id = ?",
                (int(entry.id),),
            ).fetchone()
            return _row_entry(row)
    stored = insert_entry(conn, entry)
    return stored


def get_entry(conn: sqlite3.Connection, entry_id: int) -> Entry | None:
    """Read one diary entry by id; ``None`` when there is no such row."""
    row = conn.execute(
        "SELECT id, food_key, measure, grams, note, created_at, provenance "
        "FROM diary_entry WHERE id = ?",
        (int(entry_id),),
    ).fetchone()
    return _row_entry(row) if row is not None else None


def delete_entry(conn: sqlite3.Connection, entry_id: int) -> bool:
    """Delete one diary entry by id; False when there was nothing to delete."""
    cursor = conn.execute(
        "DELETE FROM diary_entry WHERE id = ?",
        (int(entry_id),),
    )
    deleted = cursor.rowcount > 0
    conn.commit()
    return deleted


def purge(conn: sqlite3.Connection, before: str | None = None) -> int:
    """Delete diary entries. ``before`` (an ISO-8601 ``created_at``) restricts
    the purge to older entries; ``None`` purges the whole diary."""
    sql = "DELETE FROM diary_entry"
    params: tuple[Any, ...] = ()
    if before is not None:
        sql += " WHERE created_at < ?"
        params = (before,)
    cursor = conn.execute(sql, params)
    deleted = int(cursor.rowcount)
    conn.commit()
    return deleted


def list_recent(conn: sqlite3.Connection, limit: int = 20) -> list[Entry]:
    """The most recent entries, newest first."""
    rows = conn.execute(
        "SELECT id, food_key, measure, grams, note, created_at, provenance "
        "FROM diary_entry ORDER BY id DESC LIMIT ?",
        (max(0, int(limit)),),
    ).fetchall()
    return [_row_entry(row) for row in rows]


def export(conn: sqlite3.Connection, *, limit: int = 20) -> list[dict[str, Any]]:
    """Serialise diary entries to plain dicts — the portable export format."""
    return [entry.to_dict() for entry in list_recent(conn, limit=limit)]
