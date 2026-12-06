"""The diary: minimal SQLite-backed diary with a provenance CHECK, and its UI.

A diary entry is either something a human actually wrote down (``manual``) or
something that arrived through an import (``imported``). The two are different
facts, and the storage layer has to refuse to let one silently become the
other.

The trust boundary sits at this module, not at the payload: the diary assigns
``provenance`` itself and reads the payload's claim only to refuse it, so an
import cannot claim ``manual`` or mint a provenance of its own. The ``CHECK``
constraint on the ``provenance`` column is the backstop that keeps even a raw,
seam-less write inside the allowed vocabulary.

Why SQLite, and why a CHECK:

* the diary is small rows a host app keeps in its own data dir -- the same
  reasoning as the reference dataset: a file, not a server, not in-memory JSON;
* ``sqlite3`` is the standard library, so the zero-dependency rule holds;
* a CHECK makes the vocabulary a property of the storage, so a write that never
  went through the seam is still refused rather than silently stored.

After a successful log the diary shows a transient toast that carries the logged
summary and an Undo control. The toast is time-boxed: it auto-expires after
``TOAST_WINDOW_SECONDS`` and once it has expired the just-logged entry is left
exactly as it was written -- an Undo that arrives late, or is never used, keeps
the entry in place.

The toast owns the window and the undo control; the destructive step -- taking
back the just-logged entry -- is delegated to a handler supplied by the component
that owns the entries, bound to the recent-entry pointer the successful log
minted. That split keeps the removal next to the storage it may remove while the
toast stays a small, clock-driven piece of state that a host renders and a user
acts on.

The same split carries the mutation hook: the handlers mint their writes with the
refresh hook of the component that owns the entries, so the summary card a host
renders is refreshed from the store after every log/edit/undo -- and rolled back
on a failed one -- instead of lagging the mutation.

Only the last logged entry is ever undoable. Each successful log mints a fresh
recent-entry pointer and a fresh undo handler; no history is kept, so an Undo can
only ever take back the entry it was minted for.

Tapping a logged entry opens the diary's small inline edit sheet -- not a full
page -- with controls for the entry's quantity, meal slot and time, plus Save and
Delete actions.

Like the toast, the sheet owns the draft the controls edit and the actions the
user can take; the writes are delegated to handlers supplied by the component
that owns the entries. Saving persists the edited entry through the host's
upsert; deleting removes the entry being edited.

No schema change: the owning session keeps the sheet's state in memory and the
storage keeps whatever writes it receives.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from .provenance import VocabularyError

#: The provenance vocabulary of the diary. ``manual`` is set only by an
#: explicit human/operator path; ``imported`` is what an import assigns.
PROVENANCE_MANUAL = "manual"
PROVENANCE_IMPORTED = "imported"
ALLOWED_PROVENANCES: frozenset[str] = frozenset({PROVENANCE_MANUAL, PROVENANCE_IMPORTED})

#: The provenance an import assigns -- and the only one an import may claim.
#: Assigned here, never copied from the payload: an import is, by definition, not
#: a human entry, so a payload claiming anything else (``manual`` included) is a
#: manual entry trying to ride an import and is refused at the seam.
IMPORTED_PROVENANCE = PROVENANCE_IMPORTED
IMPORT_ALLOWED_PROVENANCES: frozenset[str] = frozenset({PROVENANCE_IMPORTED})

#: The diary table. The CHECK keeps ``provenance`` inside the allowed
#: vocabulary at the database level; the seam assigns the value and this is the
#: part that actually refuses anything else.
DIARY_SCHEMA = """
CREATE TABLE IF NOT EXISTS diary (
    id INTEGER PRIMARY KEY,
    body TEXT NOT NULL,
    provenance TEXT NOT NULL DEFAULT 'imported',
    created_at TEXT NOT NULL,
    CHECK (provenance IN ('manual', 'imported'))
)
"""


def open_diary(path: str) -> sqlite3.Connection:
    """Open the diary database file, creating it (and its schema) if needed."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute(DIARY_SCHEMA)
    return conn


def _write_entry(db: sqlite3.Connection, payload: Mapping[str, Any], provenance: str) -> int:
    """Insert one diary row carrying the provenance the calling path assigns."""
    body = payload.get("body")
    if not isinstance(body, str) or not body.strip():
        raise ValueError("diary body is required and must be a non-empty string")
    created_at = payload.get("created_at") or datetime.now(timezone.utc).isoformat()
    cursor = db.execute(
        "INSERT INTO diary (body, provenance, created_at) VALUES (?, ?, ?)",
        (body, provenance, created_at),
    )
    db.commit()
    return int(cursor.lastrowid)


def add_manual_entry(db: sqlite3.Connection, payload: Mapping[str, Any]) -> int:
    """Insert one diary entry as a manual (human-written) entry.

    The explicit counterpart of :func:`upsert_entry`: it is the only path that
    may assign ``provenance="manual"``, and it assigns that itself rather than
    reading it from the payload -- a manual entry is a human decision, not
    something an import (or any other caller) could claim.
    """
    return _write_entry(db, payload, PROVENANCE_MANUAL)


def upsert_entry(db: sqlite3.Connection, payload: Mapping[str, Any]) -> int:
    """Insert one diary entry through the import seam, assigning provenance here.

    The payload carries the entry's ``body`` and may carry a ``created_at``; a
    ``provenance`` it claims is read only to refuse it. An import is always
    ``imported``, so a payload claiming ``manual`` -- or any other value that is
    not an allowed import provenance -- is rejected here instead of being stored
    under a provenance it does not deserve. A clean (or absent) claim lands as
    ``imported``, and who wrote an entry is decided by the explicit path, not by
    whoever supplied the data.

    Values are bound as parameters, never interpolated into the SQL text.

    Returns the new row's ``id``.
    """
    claimed = payload.get("provenance")
    if claimed is not None and claimed not in IMPORT_ALLOWED_PROVENANCES:
        # Fixed, non-echoing refusal: the message names the constraint only. The
        # claimed value is caller-influenced input, so it is never interpolated
        # into -- or repr'd through -- the error text: no payload value, no raw
        # input, no echoed claim.
        raise VocabularyError("provenance value not permitted")
    return _write_entry(db, payload, IMPORTED_PROVENANCE)


#: How long the post-log toast stays on screen before it auto-expires, in seconds.
TOAST_WINDOW_SECONDS = 10

#: The label of the Undo control the toast renders.
UNDO_LABEL = "Undo"

#: The label of the Save control the edit sheet renders.
SAVE_LABEL = "Save"

#: The label of the Delete control the edit sheet renders.
DELETE_LABEL = "Delete"

#: The one-tap Undo: take back the just-logged entry. Returns whether it went through.
UndoHandler = Callable[[], bool]


@dataclass(frozen=True)
class LogEntry:
    """A diary entry: the day, meal slot, quantity and note.

    Plain in-memory data rather than a schema change: the owning session keeps it
    as the recent-entry pointer for undo or as the draft of the inline edit sheet,
    and nothing persists it.
    """

    day: str
    meal: str
    kcal: float
    note: str | None = None


#: The one-tap Save: persist the edited diary entry. Returns whether it went through.
SaveHandler = Callable[[LogEntry], bool]

#: The one-tap Delete: take back the diary entry being edited. Returns whether it went through.
DeleteHandler = Callable[[], bool]

#: The mutation hook: the single function the owning component supplies to refresh
#: the summary card after a log/edit/undo mutation. It recomputes the card from
#: the store -- or applies the optimistic entry -- before rendering, and on a
#: failed mutation rolls the display back: recomputing an unchanged store yields
#: the pre-mutation truth, so the card never lags a mutation or keeps a stale one.
RefreshHandler = Callable[[], None]


def undo_handler_for(
    entry: LogEntry,
    *,
    remove: Callable[[LogEntry], bool],
    refresh: RefreshHandler | None = None,
) -> UndoHandler:
    """Mint the one-tap Undo handler that takes back the just-logged ``entry``.

    The handler closes over the recent-entry pointer and delegates the actual
    removal -- or restoration, should a host prefer to restore rather than drop --
    to ``remove``, the storage-facing callable of the component that owns the
    entries. The toast's auto-expiry window is enforced by the toast itself before
    it ever reaches the handler.

    ``refresh`` is the mutation hook: after the undo attempt it recomputes the
    summary card, so the card never lags a mutation and -- on a failed undo --
    rolls the display back rather than leaving a stale card behind.
    """

    def _undo() -> bool:
        went_through = bool(remove(entry))
        if refresh is not None:
            refresh()
        return went_through

    return _undo


def save_handler_for(
    *,
    save: Callable[[LogEntry], bool],
    refresh: RefreshHandler | None = None,
) -> SaveHandler:
    """Mint the one-tap Save handler that persists an edited diary entry.

    The handler takes the edited entry the user saved -- the sheet's draft once the
    quantity, meal slot and time controls have been applied -- and delegates the
    write to ``save``, the storage-facing upsert of the component that owns the
    entries. The diary owns no schema of its own, so persisting an edit is the
    host's upsert and nothing more: saving an edited entry may mint a fresh write
    when the edit moves it to another day or meal slot.

    ``refresh`` is the mutation hook: after the save attempt it recomputes the
    summary card, so the card never lags a mutation and -- on a failed save --
    rolls the display back rather than leaving a stale card behind.
    """

    def _save(entry: LogEntry) -> bool:
        went_through = bool(save(entry))
        if refresh is not None:
            refresh()
        return went_through

    return _save


def delete_handler_for(
    entry: LogEntry,
    *,
    remove: Callable[[LogEntry], bool],
    refresh: RefreshHandler | None = None,
) -> DeleteHandler:
    """Mint the one-tap Delete handler that takes back the diary entry being edited.

    The handler closes over the entry being edited and delegates the removal to
    ``remove``, the storage-facing callable of the component that owns the
    entries.

    ``refresh`` is the mutation hook: after the delete attempt it recomputes the
    summary card, so the card never lags a mutation and -- on a failed delete --
    rolls the display back rather than leaving a stale card behind.
    """

    def _delete() -> bool:
        went_through = bool(remove(entry))
        if refresh is not None:
            refresh()
        return went_through

    return _delete


@dataclass(frozen=True)
class LogToast:
    """The transient toast shown after a successful log."""

    summary: str
    undo: UndoHandler | None
    expires_at: datetime
    entry: LogEntry | None = None
    undo_label: str = UNDO_LABEL

    @classmethod
    def after_log(
        cls,
        summary: str,
        *,
        entry: LogEntry | None = None,
        undo: UndoHandler | None = None,
        window_seconds: int = TOAST_WINDOW_SECONDS,
        now: datetime | None = None,
        undo_label: str = UNDO_LABEL,
    ) -> "LogToast":
        """Mint the post-log toast for a successful log.

        ``summary`` is the logged line the user sees, e.g. ``"Logged: 2 eggs + toast"``.
        ``entry`` is the just-logged entry recorded as the toast's recent-entry
        pointer, and ``undo`` is the handler the rendered Undo control taps -- it
        is what removes or restores that entry.
        """
        moment = now if now is not None else datetime.now()
        return cls(
            summary=summary,
            undo=undo,
            expires_at=moment + timedelta(seconds=window_seconds),
            entry=entry,
            undo_label=undo_label,
        )

    def is_expired(self, now: datetime | None = None) -> bool:
        """Whether the toast's auto-expiry window has elapsed."""
        moment = now if now is not None else datetime.now()
        return moment >= self.expires_at

    def confirm(self, now: datetime | None = None) -> bool:
        """Apply the Undo the user tapped, honouring the auto-expiry window.

        Returns True when the just-logged entry was undone; False when there was
        nothing to undo (no handler, or the window had elapsed) -- in which case
        the entry is left exactly as it was written.
        """
        if self.undo is None or self.is_expired(now):
            return False
        return bool(self.undo())


@dataclass(frozen=True)
class EditSheet:
    """The small inline edit sheet shown when a logged entry is tapped for editing.

    The sheet owns the entry being edited and the draft the user's controls left --
    quantity, meal slot and time -- plus the Save and Delete actions the user can
    take on it. Like the post-log toast, the writes are delegated to handlers
    supplied by the component that owns the entries, so the sheet stays a small,
    renderable piece of state that a host turns into controls and a user acts on.

    The sheet is an inline sheet, not a full page, and keeps no history of edits:
    the draft is the entry as the controls left it, and dismissing without saving
    throws the draft away with it.
    """

    entry: LogEntry
    draft: LogEntry
    save: SaveHandler | None = None
    delete: DeleteHandler | None = None
    save_label: str = SAVE_LABEL
    delete_label: str = DELETE_LABEL

    @classmethod
    def for_editing(
        cls,
        entry: LogEntry,
        *,
        save: SaveHandler | None = None,
        delete: DeleteHandler | None = None,
        save_label: str = SAVE_LABEL,
        delete_label: str = DELETE_LABEL,
    ) -> "EditSheet":
        """Open the inline edit sheet for ``entry``.

        ``save`` persists whatever edited entry the user saved, ``delete`` takes
        back ``entry``, and the sheet renders the given Save / Delete labels.
        """
        return cls(
            entry=entry,
            draft=entry,
            save=save,
            delete=delete,
            save_label=save_label,
            delete_label=delete_label,
        )

    def edited_entry(self) -> LogEntry:
        """The entry as the sheet's quantity, meal slot and time controls left it."""
        return self.draft

    def save_edits(self) -> bool:
        """Persist the sheet's draft over the entry being edited.

        Returns True when the edits went through; False when there was no save
        control to tap, in which case the entry is left exactly as it was written.
        """
        if self.save is None:
            return False
        return bool(self.save(self.draft))

    def delete_entry(self) -> bool:
        """Delete the entry being edited.

        Returns True when the entry was taken back; False when there was no delete
        control to tap, in which case the entry is left exactly as it was written.
        """
        if self.delete is None:
            return False
        return bool(self.delete())
