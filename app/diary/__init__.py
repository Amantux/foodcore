"""The diary — user entries that carry their provenance, and the UI pieces that ride on them.

An entry here is a fact about the user's own day, and like every value foodcore
stores it carries provenance: ``manual`` when a person wrote it, ``imported``
when it arrived through an import. The provenance is a closed vocabulary (see
``foodcore.diary.store.PROVENANCES``) and the only way an entry is created or
updated is :meth:`EntryStore.upsert`, which validates it.

THE CONTRACT, in one line, at the seam that enforces it::

    the synced store only ever receives final entries with valid provenance;
    snapshots never cross.
"""
from __future__ import annotations

from .store import (
    ORIGINS,
    PROVENANCES,
    DiaryEntry,
    DiaryProvenanceError,
    EntryStore,
)
from .ui import (
    DELETE_LABEL,
    LOG_AGAIN_LIMIT,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    EditSheet,
    LogAgainChip,
    LogAgainRow,
    LogEntry,
    LogToast,
    delete_handler_for,
    log_again_write,
    logged_after_write,
    save_handler_for,
    undo_handler_for,
)


__all__ = [
    # the store: the single provenance-stamped entry write seam
    "ORIGINS",
    "PROVENANCES",
    "DiaryEntry",
    "DiaryProvenanceError",
    "EntryStore",
    # the toast / inline edit sheet / 'Log again' row: in-memory UI state over
    # the write seam, and the one-tap re-log that writes through foodcore.store
    "DELETE_LABEL",
    "LOG_AGAIN_LIMIT",
    "SAVE_LABEL",
    "TOAST_WINDOW_SECONDS",
    "UNDO_LABEL",
    "EditSheet",
    "LogAgainChip",
    "LogAgainRow",
    "LogEntry",
    "LogToast",
    "delete_handler_for",
    "log_again_write",
    "logged_after_write",
    "save_handler_for",
    "undo_handler_for",
]
