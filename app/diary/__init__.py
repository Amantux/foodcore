"""The diary — the household food log, its write seam, its persisted store, and the UI.

The package carries two diary subsystems, and they stay apart:

* the **household food log** (:mod:`foodcore.diary.db`) and the write seam
  (:mod:`foodcore.diary.store`): an entry is a fact about the user's own day,
  and like every value foodcore stores it carries provenance: ``manual`` when a
  person wrote it, ``imported`` when it arrived through an import. The
  provenance is a closed vocabulary (see ``foodcore.diary.store.PROVENANCES``)
  and the only way an entry is created or updated is
  :meth:`EntryStore.upsert`, which validates it.
* the **device-local diary** (:mod:`foodcore.diary.contract`,
  :mod:`foodcore.diary.store`, :mod:`foodcore.diary.delete`,
  :mod:`foodcore.diary.export`, :mod:`foodcore.diary.redact`): a diary entry is
  a household fact — what was eaten, when, how much, in which meal slot, with
  notes — and who wrote it down (``manual``) or where it came from (``import``).
  Everything about the entry's *shape* is owned by :mod:`foodcore.diary.contract`;
  everything about *where it lives* by :class:`DiaryStore`.

THE CONTRACT, in one line, at the seam that enforces it::

    the synced store only ever receives final entries with valid provenance;
    snapshots never cross.

The package also carries the UI pieces that ride on the entries: the transient
post-log toast and the inline edit sheet (:mod:`foodcore.diary.ui`).
"""
from __future__ import annotations

from .contract import (
    DIARY_SCHEMA_VERSION,
    ENTRY_FIELDS,
    ENTRY_OPTIONAL_FIELDS,
    ENTRY_REQUIRED_FIELDS,
    PROVENANCE_IMPORT,
    PROVENANCE_MANUAL,
    DiaryContractError,
    validate,
)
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
from .delete import (
    DIARY_DELETE_AUDIT_LINE,
    DIARY_DELETE_AUDIT_LOG,
    DIARY_DELETE_TABLES,
    DiaryDeleteError,
    delete_all,
)
from .export import (
    DIARY_EXPORT_DOCUMENT_KEYS,
    DIARY_EXPORT_ENTRY_KEYS,
    export_diary,
)
from .redact import DIARY_REDACTED_KEYS, redact
from .store import (
    # The write seam's closed vocabulary. The persisted store's own vocabulary
    # (``manual`` | ``import``) is foodcore.diary.contract.PROVENANCES.
    ORIGINS,
    PROVENANCES,
    DiaryEntry,
    DiaryProvenanceError,
    DiaryStore,
    DiaryStoreError,
    EntryStore,
)
from .ui import (
    DELETE_LABEL,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    DeleteHandler,
    EditSheet,
    LogEntry,
    LogToast,
    SaveHandler,
    UndoHandler,
    delete_handler_for,
    save_handler_for,
    undo_handler_for,
)

__all__ = [
    # the write seam: the single provenance-stamped entry write path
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
    # the device-local diary: the contract, the store, the privacy gate
    "DIARY_SCHEMA_VERSION",
    "DIARY_REDACTED_KEYS",
    "DIARY_EXPORT_DOCUMENT_KEYS",
    "DIARY_EXPORT_ENTRY_KEYS",
    "DIARY_DELETE_AUDIT_LINE",
    "DIARY_DELETE_AUDIT_LOG",
    "DIARY_DELETE_TABLES",
    "PROVENANCE_IMPORT",
    "PROVENANCE_MANUAL",
    "ENTRY_FIELDS",
    "ENTRY_OPTIONAL_FIELDS",
    "ENTRY_REQUIRED_FIELDS",
    "DiaryContractError",
    "DiaryDeleteError",
    "validate",
    "redact",
    "export_diary",
    "delete_all",
    "DiaryStore",
    "DiaryStoreError",
    # the toast / inline edit sheet: in-memory UI state over the write seam
    "DELETE_LABEL",
    "SAVE_LABEL",
    "TOAST_WINDOW_SECONDS",
    "UNDO_LABEL",
    "DeleteHandler",
    "EditSheet",
    "LogEntry",
    "LogToast",
    "SaveHandler",
    "UndoHandler",
    "delete_handler_for",
    "save_handler_for",
    "undo_handler_for",
]