"""The one-tap diary export — a read-only view over the diary store.

The export is the write path by which diary content leaves the device, and the
only one: the caller chooses the destination (``dest_path``) and nothing about it
is defaulted or inferred. The written file is the diary's own household facts —
what was eaten, when, how much, in which meal slot, with notes — plus, per entry,
the provenance class (``manual`` / ``import``) and the diary contract version
the entry was accepted under.

No host-account or third-party-bound identifier ever crosses into the export.
The diary contract's closed shape already refuses unknown fields at the write
seam, and the export re-checks the emitted entry shape before writing, so a field
tied to the host account or to a third-party boundary (account id, device or app
install id, account email or name) is refused rather than carried into the file
the user chose.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .contract import DIARY_SCHEMA_VERSION, DiaryContractError, DiaryEntry
from .store import DiaryStore

__all__ = [
    "DIARY_EXPORT_DOCUMENT_KEYS",
    "DIARY_EXPORT_ENTRY_KEYS",
    "export_diary",
]

#: The top-level keys of an exported diary document.
DIARY_EXPORT_DOCUMENT_KEYS: frozenset[str] = frozenset({"schemaVersion", "entries"})

#: The keys one exported diary entry may carry — exactly the plain-data shape
#: :meth:`DiaryEntry.to_dict` emits, and nothing more. Anything else is refused.
DIARY_EXPORT_ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "entryId",
        "day",
        "food",
        "portion",
        "slot",
        "notes",
        "provenance",
        "createdAt",
        "updatedAt",
        "schemaVersion",
    }
)


def _export_entry(entry: DiaryEntry) -> dict[str, Any]:
    """The exported plain-data form of one entry, refusing anything else."""
    exported = entry.to_dict()
    carried = sorted(set(exported) - DIARY_EXPORT_ENTRY_KEYS)
    if carried:
        raise DiaryContractError(
            f"refusing to export a diary entry carrying field(s) {', '.join(carried)}: the "
            f"export shape {sorted(DIARY_EXPORT_ENTRY_KEYS)} is closed and carries no "
            "host-account or third-party-bound identifiers."
        )
    return exported


def export_diary(store: DiaryStore, dest_path: str | Path) -> dict[str, Any]:
    """Write the diary store out as a versioned JSON file at ``dest_path``.

    Reads the very store the upsert seam writes through — a read-only view, no
    duplicate store — and writes the user-chosen destination. The document
    carries the diary schema version and, per entry, the provenance class and the
    entry fields.

    The write is the only path by which diary content leaves the device, and the
    user chooses the destination; there is deliberately no default path here.

    Returns the exported document.
    """
    entries: Iterable[DiaryEntry] = store.list_entries()
    document: dict[str, Any] = {
        "schemaVersion": DIARY_SCHEMA_VERSION,
        "entries": [_export_entry(entry) for entry in entries],
    }
    if set(document) - DIARY_EXPORT_DOCUMENT_KEYS:
        raise DiaryContractError(
            f"the exported diary document may only carry {sorted(DIARY_EXPORT_DOCUMENT_KEYS)}."
        )
    Path(dest_path).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return document
