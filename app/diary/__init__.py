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
(:mod:`foodcore.diary.db`): one file, one table, no stored totals. And the
SQLite storage seam (:mod:`foodcore.diary.seam`): the ``diary`` table whose
write paths assign ``provenance`` themselves and whose column CHECK refuses
anything else, even a raw write that never went through the seam.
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
from .seam import (
    ALLOWED_PROVENANCES,
    DIARY_SCHEMA,
    IMPORTED_PROVENANCE,
    IMPORT_ALLOWED_PROVENANCES,
    PROVENANCE_IMPORTED,
    PROVENANCE_MANUAL,
    add_manual_entry,
    open_diary,
    upsert_entry,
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
    # the SQLite storage seam: the diary table, its provenance CHECK, and the
    # write paths that assign provenance themselves and refuse a claimed one
    "ALLOWED_PROVENANCES",
    "DIARY_SCHEMA",
    "IMPORTED_PROVENANCE",
    "IMPORT_ALLOWED_PROVENANCES",
    "PROVENANCE_IMPORTED",
    "PROVENANCE_MANUAL",
    "add_manual_entry",
    "open_diary",
    "upsert_entry",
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