"""The diary — user entries that carry their provenance, the contract they are
written against, and the UI pieces that ride on them.

An entry here is a fact about the user's own day, and like every value foodcore
stores it carries provenance: ``manual`` when a person wrote it, ``imported``
when it arrived through an import.

The shape of a contract entry and the closed provenance vocabulary live in
:mod:`foodcore.diary.contract` — the one versioned contract module — and
nothing else in this package re-declares them, so the write seam, the storage
``CHECK`` and the undo snapshots all agree on the shape instead of drifting.

The only way an entry is created or updated is :meth:`EntryStore.upsert`, which
validates it at that single seam: the synced store only ever receives final
entries with valid provenance; snapshots never cross.

On top of the seam sit the UI pieces — the transient post-log toast with its
one-tap Undo, and the inline edit sheet — which own only their in-memory state
and delegate every write to handlers supplied by the component that owns the
entries.
"""
from __future__ import annotations

from .contract import (
    CONTRACT_VERSION,
    SNAPSHOT_VERSION,
    DiaryFood,
    Entry,
    PROVENANCE_VOCABULARY,
    UndoSnapshot,
)
from .store import (
    ORIGINS,
    PROVENANCES,
    DiaryEntry,
    DiaryProvenanceError,
    EntryStore,
)
from .ui import (
    DELETE_LABEL,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    EditSheet,
    LogEntry,
    LogToast,
    delete_handler_for,
    save_handler_for,
    undo_handler_for,
)


__all__ = [
    # the contract: the one versioned entry shape and its closed vocabulary
    "CONTRACT_VERSION",
    "SNAPSHOT_VERSION",
    "DiaryFood",
    "Entry",
    "PROVENANCE_VOCABULARY",
    "UndoSnapshot",
    # the store: the single provenance-stamped entry write seam
    "ORIGINS",
    "PROVENANCES",
    "DiaryEntry",
    "DiaryProvenanceError",
    "EntryStore",
    # the toast / inline edit sheet: in-memory UI state over the write seam
    "DELETE_LABEL",
    "SAVE_LABEL",
    "TOAST_WINDOW_SECONDS",
    "UNDO_LABEL",
    "EditSheet",
    "LogEntry",
    "LogToast",
    "delete_handler_for",
    "save_handler_for",
    "undo_handler_for",
]