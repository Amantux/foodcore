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

And the versioned diary-entry surface: :mod:`foodcore.diary.contract` decides
what an entry *is*, versioned so a shape change ships as a new version instead
of a silent reinterpretation; :mod:`foodcore.diary.persistence` privately owns
the SQLite file and the schema behind it; and :class:`DiaryStore` — the store
facade — is the single boundary every versioned diary read and write lands on.
The persistence module is private: nothing outside the package imports it.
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
    DiaryStore,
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
    # the versioned-entry facade: the public surface over the private layer
    "DiaryStore",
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