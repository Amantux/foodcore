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

The package also carries the household SQLite food log
(:mod:`foodcore.diary.db`): one file, one table, no stored totals.

And the versioned diary-entry surface: :mod:`foodcore.diary.contract` decides
what an entry *is*, versioned so a shape change ships as a new version instead
of a silent reinterpretation; :mod:`foodcore.diary.persistence` privately owns
the SQLite file and the schema behind it; and :class:`DiaryStore` — the store
facade — is the single boundary every versioned diary read and write lands on.
The persistence module is private: nothing outside the package imports it.

And the SQLite storage seam (:mod:`foodcore.diary.seam`): the ``diary`` table
whose write paths assign ``provenance`` themselves and whose column CHECK
refuses anything else, even a raw write that never went through the seam.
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
    DiaryStore,
    EntryStore,
)
from .ui import (
    DELETE_CANCEL_VARIANT,
    DELETE_CONFIRM_VARIANT,
    DELETE_LABEL,
    DELETE_OUTCOME_FOCUS_TARGET,
    DELETE_OUTCOME_LIVE_REGION_ID,
    DELETE_OUTCOME_LIVE_REGION_ROLE,
    EDIT_SAVED_SUMMARY,
    EDIT_UNDO_OUTCOME_FOCUS_TARGET,
    EDIT_UNDO_OUTCOME_LIVE_REGION_ID,
    EDIT_UNDO_OUTCOME_LIVE_REGION_ROLE,
    LOG_AGAIN_LIMIT,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    DeleteButton,
    DeleteConfirmation,
    EditSheet,
    LogAgainChip,
    LogAgainRow,
    LogEntry,
    LogToast,
    delete_handler_for,
    log_again_write,
    logged_after_write,
    next_focus,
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
    # the toast / inline edit sheet / 'Log again' row / full delete: in-memory
    # UI state over the write seam, the one-tap re-log that writes through
    # foodcore.store, and the delete flow's named trigger, confirmation and outcome
    "DELETE_CANCEL_VARIANT",
    "DELETE_CONFIRM_VARIANT",
    "DELETE_LABEL",
    "DELETE_OUTCOME_FOCUS_TARGET",
    "DELETE_OUTCOME_LIVE_REGION_ID",
    "DELETE_OUTCOME_LIVE_REGION_ROLE",
    "EDIT_SAVED_SUMMARY",
    "EDIT_UNDO_OUTCOME_FOCUS_TARGET",
    "EDIT_UNDO_OUTCOME_LIVE_REGION_ID",
    "EDIT_UNDO_OUTCOME_LIVE_REGION_ROLE",
    "LOG_AGAIN_LIMIT",
    "SAVE_LABEL",
    "TOAST_WINDOW_SECONDS",
    "UNDO_LABEL",
    "DeleteButton",
    "DeleteConfirmation",
    "EditSheet",
    "LogAgainChip",
    "LogAgainRow",
    "LogEntry",
    "LogToast",
    "delete_handler_for",
    "log_again_write",
    "logged_after_write",
    "next_focus",
    "save_handler_for",
    "undo_handler_for",
]