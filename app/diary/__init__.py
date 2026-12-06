"""The diary — user entries that carry their provenance, and the UI pieces that ride on them.

An entry here is a fact about the user's own day, and like every value foodcore
stores it carries provenance: ``manual`` when a person wrote it, ``imported``
when it arrived through an import. The provenance is a closed vocabulary (see
``foodcore.diary.store.PROVENANCES``) and the only way an entry is created or
updated is :meth:`EntryStore.upsert`, which validates it.

THE CONTRACT, in one line, at the seam that enforces it::

    the synced store only ever receives final entries with valid provenance;
    snapshots never cross.

The package also carries the household SQLite food log
(:mod:`foodcore.diary.db`): one file, one table, no stored totals.
"""
from __future__ import annotations

from .db import (
    DEFAULT_DB_PATH,
    add_entry,
    day_totals,
    delete_entry,
    get_entry,
    import_csv,
    init_db,
    list_entries,
    update_entry,
)
from .store import (
    ORIGINS,
    PROVENANCES,
    DiaryEntry,
    DiaryProvenanceError,
    EntryStore,
)
from .ui import (
    DELETE_CANCEL_VARIANT,
    DELETE_CONFIRM_VARIANT,
    DELETE_LABEL,
    DELETE_OUTCOME_FOCUS_TARGET,
    DELETE_OUTCOME_LIVE_REGION_ID,
    DELETE_OUTCOME_LIVE_REGION_ROLE,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    DeleteButton,
    DeleteConfirmation,
    EditSheet,
    LogEntry,
    LogToast,
    delete_handler_for,
    next_focus,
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
    # the SQLite household food log: one file, one table, no stored totals
    "DEFAULT_DB_PATH",
    "add_entry",
    "day_totals",
    "delete_entry",
    "get_entry",
    "import_csv",
    "init_db",
    "list_entries",
    "update_entry",
    # the toast / inline edit sheet / full delete: in-memory UI state over the
    # write seam, and the delete flow's named trigger, confirmation and outcome
    "DELETE_CANCEL_VARIANT",
    "DELETE_CONFIRM_VARIANT",
    "DELETE_LABEL",
    "DELETE_OUTCOME_FOCUS_TARGET",
    "DELETE_OUTCOME_LIVE_REGION_ID",
    "DELETE_OUTCOME_LIVE_REGION_ROLE",
    "SAVE_LABEL",
    "TOAST_WINDOW_SECONDS",
    "UNDO_LABEL",
    "DeleteButton",
    "DeleteConfirmation",
    "EditSheet",
    "LogEntry",
    "LogToast",
    "delete_handler_for",
    "next_focus",
    "save_handler_for",
    "undo_handler_for",
]