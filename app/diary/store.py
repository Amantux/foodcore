"""The public diary-store facade.

This is the single boundary every diary read and write lands on. The private
persistence layer (:mod:`foodcore.diary.persistence`) owns the SQLite file and
the schema; the versioned entry contract (:mod:`foodcore.diary.contract`)
defines what an entry *is*. The store owns the operations a caller actually
wants, and it is the only module outside the package that is allowed to reach
into the persistence layer — everything else (CLI, UI, future export-token,
receipt, re-log and favourite features) goes through here, never through the
private module.

Like the reference-data layer's "one dataset, one loader", there is exactly one
store: adding a second storage shape would give the diary two writers for one
kind of data, which is the drift this package exists to prevent.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any

from ..provenance import Provenance
from .contract import (
    ENTRY_CONTRACT_VERSION,
    ENTRY_CONTRACT_VERSIONS,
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
