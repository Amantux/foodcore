"""The diary privacy gate — the only path diary data may cross outward.

A diary entry is personal: what was eaten, how much, in which meal slot, with
notes. The device-local store is where that content lives; every other boundary
a diary fact can reach — a log line, an analytics event, a crash report, a
future recommender input — may only ever carry the *redacted* shape defined
here.

The gate takes an already-validated :class:`~foodcore.diary.contract.DiaryEntry`
and emits a redacted shape that holds only identifiers (the entry id, the day,
the provenance class) plus the diary schema version, for the receiving consumer
to read back. Any portion amount, food name, meal slot, note or free text is
dropped before the payload crosses the boundary — so no diary content can end
up in a log, analytics, crash or recommender payload even if a future caller
forgets to strip it by hand.

The invariant itself is owned by :mod:`foodcore.diary.contract`, which documents
it so future features inherit it; this module is the single implementation of
the boundary.
"""
from __future__ import annotations

from typing import Any

from .contract import DiaryEntry

#: The only keys a redacted diary payload may carry. Content fields (``food``,
#: ``portion``, ``slot``, ``notes``, ``createdAt``, ``updatedAt``) are never part
#: of it, so a redacted payload cannot carry diary content.
DIARY_REDACTED_KEYS: frozenset[str] = frozenset(
    {
        "entryId",
        "day",
        "provenance",
        "schemaVersion",
    }
)


def redact(entry: DiaryEntry) -> dict[str, Any]:
    """Reduce one diary entry to the redacted shape that may cross outward.

    This is the single path by which diary data may appear in a log line, an
    analytics event, a crash report or recommender input: the caller hands over
    the validated entry and receives back only the allowlisted identifiers. The
    entry's content is dropped here, before it can cross a boundary.
    """
    return {
        "entryId": entry.entry_id,
        "day": entry.day,
        "provenance": entry.provenance,
        "schemaVersion": entry.schema_version,
    }
