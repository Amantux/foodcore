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

Like the reference-data layer's "one dataset, one loader", there is exactly
one store per concern: adding a second storage shape would give the diary two
writers for one kind of data, which is the drift this package exists to
prevent.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from ..provenance import Provenance
from .contract import (
    ENTRY_CONTRACT_VERSION,
    ENTRY_CONTRACT_VERSIONS,
    EntryContractError,
    UnknownEntryVersion,
    is_supported_entry_version,
    validate_entry,
)
from .persistence import (
    Entry,
    delete_entry,
    init,
    list_recent as _list_recent,
    purge,
    upsert_entry as _upsert_entry,
)


def _as_entry(item: Mapping[str, Any] | Entry) -> Entry:
    """Coerce one entry (a stored row or a plain mapping) into a diary entry."""
    if isinstance(item, Entry):
        return item
    return Entry.from_dict(dict(item))


class DiaryStore:
    """The one store for the household food diary.

    Owns one diary database (a SQLite file the host app points at, or an
    in-memory one for tests) and exposes the five operations the diary is built
    from: upsert, undo, export, purge and list.
    """

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = path
        self._conn = init(path)
        self._contract_version = self._resolve_contract_version()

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
    ) -> Entry:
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
        stored = Entry(
            id=validated["id"],
            food_key=validated["payload"]["food_key"],
            measure=validated["payload"]["measure"],
            grams=float(validated["payload"]["grams"]),
            note=validated["payload"]["note"],
            created_at=str(validated["timestamp"]),
            provenance=Provenance(**validated["provenance"]),
        )
        return _upsert_entry(self._conn, stored)

    def undo_last(self) -> Entry | None:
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
        return reverted

    def purge_all(self) -> int:
        """Delete every diary entry. Returns how many were deleted."""
        return int(purge(self._conn, None))

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------

    def export(
        self, entries: Sequence[Mapping[str, Any] | Entry] | None = None
    ) -> list[dict[str, Any]]:
        """Serialise diary entries to plain dicts — the portable export format.

        ``entries`` defaults to the diary's own entries; pass a sequence to
        serialise entries that are not in this store.
        """
        selected: list[Entry] = (
            list(self.list_recent()) if entries is None else [_as_entry(e) for e in entries]
        )
        return [entry.to_dict() for entry in selected]

    def list_recent(self, limit: int = 20) -> list[Entry]:
        """The most recent entries, newest first."""
        return _list_recent(self._conn, limit=limit)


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