"""The full delete-all control — a confirmed, fact-only purge of the diary.

Deleting a household diary is a destructive, user-facing action, so it is gated
behind an explicit confirmation and it writes an audit line that carries fact
and nothing else: how many entries were purged, and when. The line never carries
content, never entry ids, never filenames — the diary's privacy boundary
(:mod:`foodcore.diary.redact`) governs how diary data may cross outward, and the
audit line is deliberately not the redacted shape: it is the fact of the delete.

The purge removes the diary's own data: the ``entries`` table plus any derived
tables the host app has created alongside it (undo snapshots, favourites, the
last-used cache). A derived table that does not exist yet is recorded as a no-op
rather than created — delete purges what is there, it does not migrate.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from .store import DiaryStore, DiaryStoreError

__all__ = [
    "DIARY_DELETE_AUDIT_LINE",
    "DIARY_DELETE_AUDIT_LOG",
    "DIARY_DELETE_TABLES",
    "DiaryDeleteError",
    "delete_all",
]

#: The logger the audit line is emitted through: the diary's own namespace, so
#: host logging configuration still sees it and the diary's log boundary stays
#: single.
DIARY_DELETE_AUDIT_LOG = "foodcore.diary"

#: The audit line's shape: the fact (how many entries were purged) and the
#: timestamp, and nothing else. Built here from numbers, never from entry content.
DIARY_DELETE_AUDIT_LINE = "diary deleted: entries={count} at {timestamp}"

#: The derived tables delete-all purges, in order. Each is deleted from when it
#: exists; a missing one is a no-op, not a creation.
DIARY_DELETE_TABLES: tuple[str, ...] = (
    "undo_snapshots",
    "favorites",
    "last_used",
)


class DiaryDeleteError(DiaryStoreError):
    """A diary delete-all was attempted without an explicit confirmation."""


def _is_confirmed(confirm: Any) -> bool:
    """An explicit confirmation is a typed ``True`` flag or a non-blank token."""
    if isinstance(confirm, bool):
        return confirm
    if isinstance(confirm, str) and confirm.strip():
        # A confirm token: any non-blank token is an explicit yes.
        return True
    return False


def delete_all(store: DiaryStore, confirm: bool | str | None = None) -> int:
    """Purge the diary store after an explicit confirmation.

    Destructive, user-facing: the diary is deleted only when the caller has
    explicitly confirmed — a typed ``True`` flag or a confirm token. Anything
    else (absent, ``False``, blank) raises :class:`DiaryDeleteError` and leaves
    the store untouched.

    Once confirmed, every diary entry is purged, together with any derived
    tables the host app keeps alongside the store (undo snapshots, favourites,
    last-used cache) when they exist. Missing derived tables are no-ops.

    After the purge, exactly one audit-friendly log line is emitted through the
    diary's own logger, carrying the fact and the timestamp only:

        ``diary deleted: entries=<n> at <timestamp>``

    No diary content, entry ids or filenames ever cross that boundary.

    Returns the number of diary entries purged.
    """
    if not _is_confirmed(confirm):
        raise DiaryDeleteError(
            "the foodcore diary delete-all requires an explicit confirmation; "
            "pass confirm=True or a confirm token before purging the diary."
        )
    count = store.delete_entries()
    for table in DIARY_DELETE_TABLES:
        store.purge_derived_table(table)
    logging.getLogger(DIARY_DELETE_AUDIT_LOG).info(
        DIARY_DELETE_AUDIT_LINE.format(count=count, timestamp=datetime.now().isoformat())
    )
    return count
