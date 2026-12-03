"""The device-local diary subpackage.

A diary entry is a household fact: what was eaten, when, how much, in which meal
slot, with notes — and who wrote it down (``manual``) or where it came from
(``import``). Everything about the entry's *shape* is owned by :mod:`foodcore.diary.contract`;
everything about *where it lives* by :mod:`foodcore.diary.store`.
"""
from .contract import (
    DIARY_SCHEMA_VERSION,
    PROVENANCE_IMPORT,
    PROVENANCE_MANUAL,
    PROVENANCES,
    ENTRY_FIELDS,
    ENTRY_OPTIONAL_FIELDS,
    ENTRY_REQUIRED_FIELDS,
    DiaryContractError,
    DiaryEntry,
    validate,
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
from .store import DiaryStore, DiaryStoreError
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
    "DIARY_SCHEMA_VERSION",
    "DIARY_REDACTED_KEYS",
    "DIARY_EXPORT_DOCUMENT_KEYS",
    "DIARY_EXPORT_ENTRY_KEYS",
    "DIARY_DELETE_AUDIT_LINE",
    "DIARY_DELETE_AUDIT_LOG",
    "DIARY_DELETE_TABLES",
    "PROVENANCE_IMPORT",
    "PROVENANCE_MANUAL",
    "PROVENANCES",
    "ENTRY_FIELDS",
    "ENTRY_OPTIONAL_FIELDS",
    "ENTRY_REQUIRED_FIELDS",
    "DiaryContractError",
    "DiaryDeleteError",
    "DiaryEntry",
    "validate",
    "redact",
    "export_diary",
    "delete_all",
    "DiaryStore",
    "DiaryStoreError",
    # the transient toast / inline edit sheet of the diary
    "TOAST_WINDOW_SECONDS",
    "UNDO_LABEL",
    "SAVE_LABEL",
    "DELETE_LABEL",
    "UndoHandler",
    "SaveHandler",
    "DeleteHandler",
    "LogEntry",
    "LogToast",
    "EditSheet",
    "undo_handler_for",
    "save_handler_for",
    "delete_handler_for",
]
