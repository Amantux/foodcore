"""The diary write seam — the only way an entry is created or updated.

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
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Union

from .contract import PROVENANCE_VOCABULARY, Entry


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