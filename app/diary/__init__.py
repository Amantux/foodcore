"""Diary — the SQLite store for a household's food log, and the UI pieces that ride on it."""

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
    # the store: one SQLite file, one table, no stored totals
    "DEFAULT_DB_PATH",
    "add_entry",
    "day_totals",
    "delete_entry",
    "get_entry",
    "import_csv",
    "init_db",
    "list_entries",
    "update_entry",
    # the toast / inline edit sheet: in-memory UI state over the store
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
