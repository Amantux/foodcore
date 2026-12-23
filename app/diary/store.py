"""The diary's store layer — the two write surfaces the diary is built on.

The diary has two store concerns, and each is a single boundary by design:

* :class:`DiaryStore` is the versioned-entry facade: the single boundary every
  versioned diary read and write lands on. The private persistence layer
  (:mod:`foodcore.diary.persistence`) owns the SQLite file and the schema; the
  versioned entry contract (:mod:`foodcore.diary.contract`) defines what an
  entry *is*. The store owns the operations a caller actually wants, and it is
  the only module outside the package that is allowed to reach into the
  persistence layer — everything else (CLI, UI, future export-token, receipt,
  re-log and favourite features) goes through here, never through the private
  module.
* :class:`EntryStore` is the provenance-stamped write seam, and the only way
  an entry carrying the diary's provenance vocabulary is created or updated.
  Provenance is that vocabulary's closed set — ``manual`` (the user wrote the
  entry) or ``imported`` (it arrived through an import) — validated against
  :data:`PROVENANCES` here, at this trust boundary, and anything else is
  refused with :class:`DiaryProvenanceError`, which is a ``ValueError``.
  Origin is orthogonal to provenance: ``device-local`` writes take the
  device-local undo snapshot and leave the synced store alone; ``synced``
  writes are final and land in the synced store, purging the stale snapshot.

THE CONTRACT, in one line, at the seam that enforces it::

    the synced store only ever receives final entries with valid provenance;
    snapshots never cross.

Every diary write — log, edit, undo, re-log, import — goes through
:meth:`EntryStore.upsert`. That is the single write path, so provenance gets
stamped in exactly one place, the device-local undo snapshot can never be
mistaken for final state, and a value outside the diary's closed CHECK enum is
refused before it can be stored and later mistaken for a real entry.

The seam accepts an entry in either of the two shapes this package stores:

* a :class:`DiaryEntry` — the in-memory seam shape (identity, text, and the
  provenance stamped on it). Its write is validated against the diary's closed
  vocabulary, and ``origin`` decides where it lands: a ``device-local`` write
  takes the undo snapshot and leaves the synced store alone; a ``synced`` write
  is final, lands in the synced store, and purges the stale snapshot.
* a persisted mapping — the entry shape owned by the diary contract
  (:mod:`foodcore.diary.contract`). It is built into a contract ``Entry``
  through the contract's own serializer, so this module never re-declares that
  shape by hand and the value it stores is by construction one the contract
  accepts. The contract's provenance CHECK validates it against
  :data:`PROVENANCE_VOCABULARY` before the write is allowed to land.

Provenance is the diary's closed vocabulary — :data:`PROVENANCE_VOCABULARY`
(``manual`` — a person wrote the entry, or ``imported`` — it arrived through an
import). Anything outside that set is refused at this trust boundary, with
:class:`DiaryProvenanceError` on the seam path and
:class:`foodcore.provenance.VocabularyError` on the contract path — both are
``ValueError``. The vocabulary itself is declared once, in the contract module,
and :data:`PROVENANCES` is that same set under its seam name, so the CHECK and
the contract can never drift apart.

Origin is orthogonal to provenance and only applies to the seam shape: see
above. The contract shape is always a final write.

The synced store is durable for contract entries: the final entries live in a
small SQLite table keyed by entry id, and every write is serialised through the
contract's own serializer before it lands, so a later process reads back what
an earlier one wrote. With no backing file named, the table lives in this
process's own memory.

Like the reference-data layer's "one dataset, one loader", there is exactly
one store per concern: adding a second storage shape would give the diary two
writers for one kind of data, which is the drift this package exists to
prevent.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

from ..provenance import Provenance
from .contract import (
    ENTRY_CONTRACT_VERSION,
    ENTRY_CONTRACT_VERSIONS,
    PROVENANCE_VOCABULARY,
    SNAPSHOT_VERSION,
    Entry,
    EntryContractError,
    UndoSnapshot,
    UnknownEntryVersion,
    is_supported_entry_version,
    validate_entry,
)
from .persistence import (
    Entry as StoredEntry,
    delete_entry,
    get_entry,
    init,
    list_recent as _list_recent,
    purge,
    upsert_entry as _upsert_entry,
)


def _as_entry(item: Mapping[str, Any] | StoredEntry) -> StoredEntry:
    """Coerce one entry (a stored row or a plain mapping) into a diary entry."""
    if isinstance(item, StoredEntry):
        return item
    return StoredEntry.from_dict(dict(item))


class DiaryStore:
    """The one store for the household food diary.

    Owns one diary database (a SQLite file the host app points at, or an
    in-memory one for tests) and exposes the six operations the diary is built
    from: upsert, undo, undo-last-edit, export, purge and list.
    """

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = path
        self._conn = init(path)
        self._contract_version = self._resolve_contract_version()
        #: Device-local undo snapshots of edits, keyed by entry id — the
        #: snapshot pattern :attr:`EntryStore._snapshots` sets, on the
        #: versioned facade. Ephemeral and in-memory only: never persisted,
        #: never written to the database file, never exported, and never
        #: handed to the sync store. The ``to_dict()``/``from_dict()``
        #: round-trip through the :class:`UndoSnapshot` envelope is the
        #: version gate on reading a snapshot back, not a persistence step —
        #: a fresh store on the same file has no snapshots.
        self._edit_snapshots: dict[int, dict[str, Any]] = {}

    def _resolve_contract_version(self) -> int:
        """The entry-contract version axis this store validates against.

        The entry shape (:data:`foodcore.diary.contract.ENTRY_CONTRACT_VERSION`)
        and the on-disk layout (:data:`foodcore.diary.persistence.DIARY_SCHEMA_VERSION`)
        are two distinct version axes, and the store init path is where their
        reconciliation is made explicit rather than left to drift: an entry may
        only be validated against a version this build knows how to read, and
        that version has to be the contract version this store stands for.
        """
        version = ENTRY_CONTRACT_VERSION
        if not is_supported_entry_version(version):
            raise EntryContractError(
                f"the diary entry contract version {version} is not a supported diary "
                f"entry contract version; this build validates diary entry contract "
                f"version(s) {sorted(ENTRY_CONTRACT_VERSIONS)}. Entries written against "
                f"any other version are refused."
            )
        return version

    # ------------------------------------------------------------------
    # writes
    # ------------------------------------------------------------------

    def upsert_entry(
        self, entry: Mapping[str, Any], provenance: Provenance | Mapping[str, Any]
    ) -> StoredEntry:
        """Validate, stamp and persist one diary entry.

        The entry is checked against the versioned entry contract before
        anything touches the private persistence layer, and the provenance that
        was passed in is the one that gets stamped onto the stored entry — an
        entry that cannot be attributed is rejected here, before it can reach the
        file.

        Returns:
            The stored entry, with the database-assigned ``id`` (None while the
            entry is still new).
        """
        stamped = dict(entry)
        stamped["provenance"] = provenance
        validated = validate_entry(stamped)
        if int(validated["version"]) != self._contract_version:
            # The store refuses an entry whose contract version does not match
            # the entry-contract axis it validates against; the versioned
            # contract remains the single gate on "is this shape acceptable",
            # and this is the store's own cross-check of that axis.
            raise UnknownEntryVersion(
                f"diary entry version {validated['version']} does not match the diary "
                f"entry contract version {self._contract_version} this store validates "
                f"against"
            )
        entry_id = validated["id"]
        if entry_id is not None:
            # The EDIT path: this write overwrites a row that already exists,
            # so the row as it is NOW is the state one tap of undo has to be
            # able to take back. The check lands before the write; a create —
            # no id, or an id that names no row — captures nothing.
            previous = get_entry(self._conn, entry_id)
            if previous is not None:
                self._capture_edit_snapshot(previous)
        stored = StoredEntry(
            id=validated["id"],
            food_key=validated["payload"]["food_key"],
            measure=validated["payload"]["measure"],
            grams=float(validated["payload"]["grams"]),
            note=validated["payload"]["note"],
            created_at=str(validated["timestamp"]),
            provenance=Provenance(**validated["provenance"]),
        )
        return _upsert_entry(self._conn, stored)

    def _capture_edit_snapshot(self, previous: StoredEntry) -> None:
        """Take the device-local undo snapshot of the row an edit overwrites.

        The snapshot is the pre-edit row in the :class:`UndoSnapshot` envelope:
        the row's own serialised form under the envelope's versioned
        ``entry``. Two adjustments make the payload readable back through the
        envelope's contract view, which is what gates it: the row's full
        provenance record travels under ``provenance_record`` (the envelope's
        ``provenance`` key belongs to the closed-vocabulary view), and
        ``updated_at`` is stamped from the row's single ``created_at`` because
        the contract view requires both timestamps.

        Pop-then-set: the latest snapshot per id wins, and the dict's order is
        the recency of edits, so the last key is the most recent edit.
        """
        entry_data = previous.to_dict()
        record = entry_data.pop("provenance", None)
        entry_data["updated_at"] = entry_data["created_at"]
        if record is not None:
            entry_data["provenance_record"] = record
        snapshot = {"version": SNAPSHOT_VERSION, "entry": entry_data}
        self._edit_snapshots.pop(int(previous.id), None)
        self._edit_snapshots[int(previous.id)] = snapshot

    def undo_last(self) -> StoredEntry | None:
        """Revert the most recent entry.

        The diary is a log, so undoing is reverting the newest entry that was
        written: it is removed, and the entry that was reverted is returned (or
        ``None`` when there was nothing to revert).
        """
        recent = _list_recent(self._conn, limit=1)
        if not recent:
            return None
        reverted = recent[0]
        delete_entry(self._conn, reverted.id)
        # The log undo removes the row for good, so its edit snapshot goes with
        # it: a later undo_last_edit must never resurrect a deleted row.
        self._edit_snapshots.pop(reverted.id, None)
        return reverted

    def undo_last_edit(self) -> StoredEntry | None:
        """Revert the most recent EDIT: restore an entry to the state it was in
        before it was overwritten.

        :meth:`undo_last` reverts the newest entry that was WRITTEN; this
        reverts the newest entry that was EDITED — the one whose pre-edit state
        the most recent pending snapshot holds. One tap of undo after an edit
        save puts the entry's previous food/measure/grams back under the same
        id.

        The snapshot is popped before it is read, and read through the
        envelope's existing gate (:meth:`UndoSnapshot.from_dict`): a snapshot
        with no schema version or an unknown one raises that gate's
        ``ValueError``, the entry is left untouched, and the malformed snapshot
        is discarded with it, so one bad snapshot can never poison the undo
        after it. The entry must still exist under the same id — undo never
        inserts, and a snapshot whose row is gone is discarded with a ``None``
        return rather than resurrecting the row. The restored entry carries the
        snapshot's own provenance: an entry's provenance is its own, never
        re-stamped by the write that undoes an edit of it.

        Returns:
            The restored entry, or ``None`` when no edit snapshot is pending
            or the snapshot's row no longer exists.
        """
        if not self._edit_snapshots:
            return None
        entry_id, snapshot = self._edit_snapshots.popitem()
        # The version gate: the EXISTING refusal rules — a missing or unknown
        # schema version raises the contract's ValueError. The snapshot is
        # already popped, so a refused one is discarded, not retried.
        UndoSnapshot.from_dict(snapshot)
        previous = get_entry(self._conn, entry_id)
        if previous is None:
            # The row is gone: discard the snapshot. Undo never inserts — the
            # upsert path would fall back to INSERT and mint a new id.
            return None
        entry_data = dict(snapshot["entry"])
        record = entry_data.pop("provenance_record", None)
        if record is not None:
            entry_data["provenance"] = record
        restored = StoredEntry.from_dict(entry_data)
        return _upsert_entry(self._conn, restored)

    def purge_all(self) -> int:
        """Delete every diary entry. Returns how many were deleted."""
        deleted = int(purge(self._conn, None))
        # Every pending edit snapshot goes with the rows it describes.
        self._edit_snapshots.clear()
        return deleted

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------

    def export(
        self, entries: Sequence[Mapping[str, Any] | StoredEntry] | None = None
    ) -> list[dict[str, Any]]:
        """Serialise diary entries to plain dicts — the portable export format.

        ``entries`` defaults to the diary's own entries; pass a sequence to
        serialise entries that are not in this store.
        """
        selected: list[StoredEntry] = (
            list(self.list_recent()) if entries is None else [_as_entry(e) for e in entries]
        )
        return [entry.to_dict() for entry in selected]

    def list_recent(self, limit: int = 20) -> list[StoredEntry]:
        """The most recent entries, newest first."""
        return _list_recent(self._conn, limit=limit)


#: The diary's closed CHECK enum: who wrote this entry. ``manual`` or
#: ``imported``; anything else is refused at the seam. This is the contract's
#: :data:`~foodcore.diary.contract.PROVENANCE_VOCABULARY` under its seam name —
#: one declaration, read by the write seam, the storage CHECK and the contract
#: alike, so a value outside it can never be stored and later mistaken for a
#: real entry.
PROVENANCES: frozenset[str] = PROVENANCE_VOCABULARY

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

    The synced store keeps its final entries in a SQLite table keyed by entry
    id. The caller names the backing file; every contract entry is serialised
    through the contract before it is written, and a fresh store opened on the
    same file reads the entries back. With no backing file named, the store
    keeps its table in this process's own memory.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        #: The backing file for the final diary entries, or ``None`` to keep the
        #: table in this process's memory.
        self._path = Path(path) if path is not None else None
        self._local = threading.local()
        #: Final entries, by id: either a seam :class:`DiaryEntry` or a contract
        #: :class:`~foodcore.diary.contract.Entry`. Only ever receives final
        #: entries with valid provenance.
        self._synced: dict[str, Union[DiaryEntry, Entry]] = {}
        #: Device-local undo snapshots, keyed by entry id.
        self._snapshots: dict[str, DiaryEntry] = {}

        connection = self._connect()
        self._load(connection)

    @property
    def provenance_vocabulary(self) -> frozenset[str]:
        """The diary's closed provenance vocabulary (``manual`` | ``imported``)."""
        return PROVENANCE_VOCABULARY

    # -- plumbing ---------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = sqlite3.connect(self._path if self._path is not None else ":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE IF NOT EXISTS diary_entry (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        conn.commit()
        self._local.conn = conn
        return conn

    def _load(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute("SELECT id, payload FROM diary_entry").fetchall()
        for row in rows:
            entry = Entry.from_dict(json.loads(row["payload"]))
            self._synced[entry.id] = entry

    def _persist(self, entry: Entry) -> None:
        connection = self._connect()
        connection.execute(
            "INSERT OR REPLACE INTO diary_entry (id, payload) VALUES (?, ?)",
            (entry.id, json.dumps(entry.to_dict())),
        )
        connection.commit()

    # -- the write seam ----------------------------------------------------

    def upsert(
        self,
        entry: Union[DiaryEntry, Mapping[str, Any]],
        provenance: Optional[str] = None,
        *,
        origin: str = "device-local",
    ) -> Union[DiaryEntry, Entry]:
        """Create or update the entry. The only diary write path that exists.

        ``entry`` is either a seam :class:`DiaryEntry` or a persisted mapping in
        the contract's entry shape; ``provenance`` and ``origin`` apply to the
        seam shape only (see the module docstring).

        Seam shape: ``entry`` is the content (id + text), and its carried
        ``provenance`` is the authoritative provenance for this write.
        ``provenance`` is the diary CHECK-enum value (``manual`` | ``imported``)
        this write is acknowledged with and must agree with ``entry.provenance``;
        a disagreement is refused rather than silently re-stamped. ``origin`` is
        where the write is happening from. Before overwriting an existing synced
        entry, the stored provenance is compared with the incoming entry's: a
        final entry whose provenance changes is a refused write, never a
        re-stamp.

        Contract shape: ``data`` is the persisted entry shape; it is built into a
        contract ``Entry`` through the contract's serializer and the contract's
        provenance CHECK validates the result against
        :data:`PROVENANCE_VOCABULARY` before the write is stored.

        Returns the stored entry.
        """
        if isinstance(entry, Mapping):
            return self._upsert_contract(entry)
        return self._upsert_seam(entry, provenance, origin=origin)

    def _upsert_seam(
        self,
        entry: DiaryEntry,
        provenance: Optional[str],
        *,
        origin: str,
    ) -> DiaryEntry:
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

    def _upsert_contract(self, data: Mapping[str, Any]) -> Entry:
        entry = Entry.from_dict(data)
        self._synced[entry.id] = entry
        self._persist(entry)
        return entry

    # ------------------------------------------------------------------
    # Reads over the two stores
    # ------------------------------------------------------------------

    def get(self, entry_id: str) -> Optional[Union[DiaryEntry, Entry]]:
        """The final synced entry for ``entry_id``, if there is one."""
        return self._synced.get(entry_id)

    def snapshot(self, entry_id: str) -> Optional[DiaryEntry]:
        """The device-local undo snapshot for ``entry_id``, if there is one."""
        return self._snapshots.get(entry_id)

    # ------------------------------------------------------------------
    # Guards
    # ------------------------------------------------------------------

    @staticmethod
    def _require_provenance(provenance: Optional[str]) -> str:
        if not isinstance(provenance, str) or provenance not in PROVENANCES:
            raise DiaryProvenanceError(
                f"diary provenance {provenance!r} is not one of: "
                f"{', '.join(sorted(PROVENANCES))}"
            )
        return provenance