"""The diary's transient toast, inline edit sheet, 'Log again' row and full-delete control.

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

A deleted entry gets the same time-boxed undo. After a delete that went through,
the host mints the delete toast -- :func:`delete_toast_for` -- which holds the
deleted entry as the toast's recent-entry pointer for the window and a restore
handler (:func:`restore_handler_for`) that re-inserts it through the host's write
path. The delete handler's optional ``on_deleted`` hook is what tells the host
the delete went through, so a failed delete never mints a toast. Only one deleted
entry is ever held: no history is kept, nothing is persisted, and the full-delete
flow is untouched.

Tapping a logged entry opens the diary's small inline edit sheet -- not a full
page -- with controls for the entry's quantity, meal slot and time, plus Save and
Delete actions.

Like the toast, the sheet owns the draft the controls edit and the actions the
user can take; the writes are delegated to handlers supplied by the component
that owns the entries. Saving persists the edited entry through the host's
upsert; deleting removes the entry being edited.

No schema change: the owning session keeps the sheet's state in memory and the
storage keeps whatever writes it receives.

The home / day view also renders the diary's 'Log again' row: a horizontally
scrollable strip of one-tap re-log chips, best first, at most ``LOG_AGAIN_LIMIT``
of them, taken from the user's per-user last-used ranking. Each chip is a single
tap that writes today's entry -- the same entry, with its own meal-time and
quantity -- through the store's single writer path, so re-logging lands as an
upsert on the log slot instead of duplicating, and bumps the last-used roll
behind it.

When the user has fewer than ``LOG_AGAIN_LIMIT`` known entries the remaining row
slots are filled with the search-first add affordance: the add sheet opens with a
search field as its primary control, rather than logging a known entry.

The row owns the slots and the write; the host owns the scrolling and the tap.
That keeps the storage policy in one place and the rendering a thin choice.

Once the tap's write covers today's slot -- the upsert lands, so today's slot now
has an entry for that meal-time -- the home shows the 'Logged' confirmation for
that slot, minted by :func:`logged_after_write` from the write's outcome.

The diary's full delete takes every entry on the device, so the control that
asks for it has to be unmistakable to a screen reader and to a keyboard user.
It keeps its icon and adds an explicit text name, so the button is never an
icon-only control and never relies on colour or icon alone: the text is the
button's accessible name, which a screen reader announces, and the icon beside
it stays decorative. A keyboard user reaches the control by tab order like any
other button and activates it with Enter or Space like any other button.

That button opens a modal confirmation. The dialog carries the plain-language
consequence copy (what is deleted and that it cannot be undone), traps keyboard
focus inside it -- Tab and Shift+Tab cycle within the dialog -- dismisses on
Escape, and hands focus back to the delete trigger when it is dismissed without
deleting. The destructive confirm button keeps the icon and adds a text label,
and is given a distinct border and weight, so the irreversible action is told
apart from the safe cancel by more than colour.

Once the destructive confirm is used, the full delete is confirmed and the
outcome is announced: the plain-language confirmation that every diary entry has
been deleted goes into the delete flow's polite live region, which carries the
announcement and is never the focus target. Focus then lands on a meaningful
control -- the diary export control, the next focusable element in the document
once the diary is empty. The live region announces; the export control receives
the focus, because a polite live region (``role="status"``) is not focusable, so
focus aimed at it silently fails.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable, Mapping, Sequence

# The write surface lives one package up: ``foodcore.store`` owns the diary's
# SQLite tables (the slot upsert and the last-used roll). ``.store`` — this
# package's own store — is the provenance-stamped entry seam, a different layer.
from ..store import add_entry, record_use

__all__ = [
    # the post-log toast and the inline edit sheet
    "TOAST_WINDOW_SECONDS",
    "UNDO_LABEL",
    "SAVE_LABEL",
    "DELETE_LABEL",
    "LOG_AGAIN_LIMIT",
    "UndoHandler",
    "SaveHandler",
    "DeleteHandler",
    "LogEntry",
    "undo_handler_for",
    "save_handler_for",
    "delete_handler_for",
    "restore_handler_for",
    "LogToast",
    "delete_toast_for",
    "EditSheet",
    # the 'Log again' row: the one-tap re-log over foodcore.store's writer path
    "LogAgainChip",
    "LogAgainRow",
    "log_again_write",
    "logged_after_write",
    # the full-delete control and its confirmation dialog
    "DELETE_BUTTON_LABEL",
    "DeleteButton",
    "DELETE_CONFIRMATION_WARNING",
    "DELETE_CONFIRM_LABEL",
    "DELETE_CANCEL_LABEL",
    "DELETE_CANCEL_VARIANT",
    "DELETE_CONFIRM_VARIANT",
    "DELETE_CANCEL_KEY",
    "DeleteConfirmation",
    "next_focus",
    "DELETE_OUTCOME_MESSAGE",
    "DELETE_OUTCOME_LIVE_REGION_ID",
    "DELETE_OUTCOME_LIVE_REGION_ROLE",
    "DELETE_OUTCOME_FOCUS_TARGET",
]

#: How long the post-log toast stays on screen before it auto-expires, in seconds.
TOAST_WINDOW_SECONDS = 10

#: The label of the Undo control the toast renders.
UNDO_LABEL = "Undo"

#: The label of the Save control the edit sheet renders.
SAVE_LABEL = "Save"

#: The label of the Delete control the edit sheet renders.
DELETE_LABEL = "Delete"

#: How many entries the 'Log again' row offers -- the top of the per-user
#: last-used ranking, best first, and the whole window the row renders.
LOG_AGAIN_LIMIT = 5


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


#: The one-tap Undo: take back the just-logged entry. Returns whether it went through.
UndoHandler = Callable[[], bool]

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


def restore_handler_for(
    entry: LogEntry,
    *,
    restore: Callable[[LogEntry], bool],
    refresh: RefreshHandler | None = None,
) -> UndoHandler:
    """Mint the one-tap Restore handler that puts the deleted ``entry`` back.

    The mirror of :func:`undo_handler_for` for the delete toast: the
    storage-facing callable ``restore`` re-inserts the deleted entry through the
    host's write path instead of removing it. The handler closes over the
    deleted entry -- the toast's recent-entry pointer -- and delegates to
    :func:`undo_handler_for`, so the refresh hook fires after the attempt,
    including on failure (rollback), exactly as it does for a log undo. The
    toast's auto-expiry window is enforced by the toast itself before it ever
    reaches the handler.
    """
    return undo_handler_for(entry, remove=restore, refresh=refresh)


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
    on_deleted: Callable[[LogEntry], None] | None = None,
) -> DeleteHandler:
    """Mint the one-tap Delete handler that takes back the diary entry being edited.

    The handler closes over the entry being edited and delegates the removal to
    ``remove``, the storage-facing callable of the component that owns the
    entries.

    ``refresh`` is the mutation hook: after the delete attempt it recomputes the
    summary card, so the card never lags a mutation and -- on a failed delete --
    rolls the display back rather than leaving a stale card behind.

    ``on_deleted`` is the optional hook that mints the delete toast: after a
    delete that went through -- and after the refresh hook -- it is called with
    the deleted entry, so the host can show the time-boxed restore toast
    (:func:`delete_toast_for`). A failed delete never calls it, so a failed
    delete never mints a toast. With no hook the handler behaves exactly as it
    always has: remove + refresh, and the return value says whether the delete
    went through.
    """

    def _delete() -> bool:
        went_through = bool(remove(entry))
        if refresh is not None:
            refresh()
        if went_through and on_deleted is not None:
            on_deleted(entry)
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


def delete_toast_for(
    deleted: LogEntry,
    *,
    summary: str,
    restore: UndoHandler | None,
    window_seconds: int = TOAST_WINDOW_SECONDS,
    now: datetime | None = None,
    undo_label: str = UNDO_LABEL,
) -> LogToast:
    """Mint the delete toast: the time-boxed one-tap undo of a deleted entry.

    The thin semantic factory beside :meth:`LogToast.after_log`: the same toast
    component, the same summary / undo / expires_at / entry fields, and the same
    auto-expiry and confirm semantics. The deleted entry is the toast's
    recent-entry pointer for the window, and ``restore`` is the undo handler the
    rendered control taps -- mint it with :func:`restore_handler_for` so the
    entry is re-inserted through the host's write path instead of removed.

    ``summary`` is the delete outcome the user reads and the outcome live region
    announces; the host passes it pre-built -- ``describe_outcome("delete",
    remaining, detail)`` -- and the factory does not compute it. Only one deleted
    entry is ever held: no history is kept, nothing is persisted, and once the
    window elapses the entry stays deleted.
    """
    return LogToast.after_log(
        summary,
        entry=deleted,
        undo=restore,
        window_seconds=window_seconds,
        now=now,
        undo_label=undo_label,
    )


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


@dataclass(frozen=True)
class LogAgainChip:
    """One slot of the 'Log again' row.

    An entry chip carries the entry text plus the meal-time and quantity the
    one-tap write lands on. A slot with no entry is the search-first add
    affordance: the host opens the add sheet with a search field instead of
    logging a known entry.
    """

    entry: str | None
    meal: str | None = None
    kcal: float | None = None

    @property
    def is_add(self) -> bool:
        """Whether this slot is the search-first add affordance."""
        return self.entry is None


@dataclass(frozen=True)
class LogAgainRow:
    """The 'Log again' row: the day it writes to, and its slots."""

    chips: tuple[LogAgainChip, ...]
    today: str

    @classmethod
    def for_top_used(
        cls,
        top_used: Iterable[Mapping[str, Any]],
        *,
        limit: int = LOG_AGAIN_LIMIT,
        today: str | None = None,
    ) -> "LogAgainRow":
        """Build the row from a top-used ranking, best first.

        ``top_used`` is the task-1 query's answer -- most recently used first,
        already capped at ``limit``. The row renders those entries and fills the
        remaining slots with the search-first add chip, so a strip always offers
        ``limit`` affordances and never fewer.
        """
        chips = tuple(
            LogAgainChip(entry=row["entry"], meal=row["meal"], kcal=row["kcal"])
            for row in top_used
        )[:limit]
        while len(chips) < limit:
            chips = chips + (LogAgainChip(entry=None, meal=None, kcal=None),)
        return cls(chips=chips, today=today if today is not None else date.today().isoformat())

    @property
    def add_chips(self) -> tuple[LogAgainChip, ...]:
        """The row slots that are the search-first add affordance."""
        return tuple(chip for chip in self.chips if chip.is_add)

    def chip_at(self, index: int) -> LogAgainChip:
        """The slot at ``index`` -- the render reads slots off the row."""
        return self.chips[index]


def log_again_write(
    conn: sqlite3.Connection,
    user_id: str,
    row: LogAgainRow,
    chip: LogAgainChip,
) -> bool:
    """One-tap write for a tapped chip, through the store's single writer path.

    The write lands on ``row.today`` with the chip's own meal-time and quantity,
    via :func:`foodcore.store.add_entry` -- the upsert on the log slot -- and bumps
    the last-used roll. Returns ``True`` when an entry was written, ``False`` when
    the slot is the search-first add affordance, in which case the host opens the
    add sheet with a search field instead of logging.
    """
    if chip.is_add or chip.entry is None or chip.meal is None or chip.kcal is None:
        return False
    add_entry(conn, user_id, row.today, chip.meal, chip.entry, chip.kcal, "")
    record_use(conn, user_id, chip.entry, chip.meal, chip.kcal)
    return True


def logged_after_write(
    conn: sqlite3.Connection,
    user_id: str,
    row: LogAgainRow,
    chip: LogAgainChip,
    *,
    undo: UndoHandler | None = None,
    window_seconds: int = TOAST_WINDOW_SECONDS,
    now: datetime | None = None,
) -> LogToast | None:
    """One-tap log that ends in the 'Logged' confirmation for today's slot.

    The tap writes through :func:`log_again_write` -- the upsert on the log slot --
    so a ``True`` return means today's slot is covered and the write landed. When
    it did, mint the transient 'Logged' confirmation for that slot via
    :meth:`LogToast.after_log` and return it for the home to render; ``None`` means
    the slot was the search-first add affordance, so no entry was written and there
    is nothing logged to confirm.
    """
    if not log_again_write(conn, user_id, row, chip) or chip.entry is None:
        return None
    return LogToast.after_log(
        f"Logged: {chip.entry}",
        undo=undo,
        window_seconds=window_seconds,
        now=now,
    )


#: The explicit accessible name of the delete button. The delete control keeps
#: its icon and adds this text name, so the destructive delete-all action is
#: named rather than icon-only, and never relies on colour or icon alone: the
#: text is the button's accessible name, which a screen reader announces, and
#: the icon beside it stays decorative. A keyboard user reaches the control by
#: tab order like any other button and activates it with Enter or Space like any
#: other button.
DELETE_BUTTON_LABEL = "Delete all diary entries"

#: The plain-language consequence copy of the full-delete confirmation: what
#: is deleted (every diary entry on this device) and that it cannot be undone.
DELETE_CONFIRMATION_WARNING = (
    "This deletes every diary entry on this device. This cannot be undone."
)

#: The destructive confirm button's label: the icon is kept and this text name
#: is added, so the irreversible action is named rather than icon-only.
DELETE_CONFIRM_LABEL = "Delete all diary entries"

#: The safe dismiss button's label.
DELETE_CANCEL_LABEL = "Cancel"

#: The destructive button's visual variant: a distinct border and weight, so
#: the destructive action is told apart from the safe cancel by more than colour.
DELETE_CONFIRM_VARIANT = "destructive"

#: The safe dismiss button's visual variant.
DELETE_CANCEL_VARIANT = "secondary"

#: The dismiss key that cancels the confirmation without deleting.
DELETE_CANCEL_KEY = "Escape"

#: The outcome announced in the delete flow's live region once the full delete is
#: confirmed and every diary entry has been purged: plain language, no content.
DELETE_OUTCOME_MESSAGE = "All entries deleted"

#: The aria-live region the deletion outcome is announced through, by stable id,
#: and the politeness screen readers apply to it: polite (``role="status"``), so the
#: outcome is announced as a status without interrupting the user mid-task. The
#: outcome message is written into this region when the delete is confirmed; the
#: region carries the announcement, and the post-delete focus lands on the focusable
#: export control instead of on the region itself.
DELETE_OUTCOME_LIVE_REGION_ID = "delete-outcome"

#: The politeness of the outcome live region: polite (``role="status"``).
DELETE_OUTCOME_LIVE_REGION_ROLE = "status"

#: The focusable element the post-delete focus lands on after a confirmed full
#: delete: the diary export control — the meaningful next action once every diary
#: entry is gone, the export control the host builds (ideas 48/50). It is a real,
#: focusable control, so actual keyboard focus moves to it once the delete is
#: confirmed; the outcome live region carries the announcement and is never the
#: focus target, because a polite live region (``role="status"``) is not focusable
#: and focus aimed at it silently fails.
DELETE_OUTCOME_FOCUS_TARGET = "diary-export"


@dataclass(frozen=True)
class DeleteButton:
    """The full-delete trigger: the icon is kept, the text name is added."""

    label: str = DELETE_BUTTON_LABEL

    @property
    def accessible_name(self) -> str:
        """The accessible name: the control's text, never the icon alone."""
        return self.label


def next_focus(current: str, order: Sequence[str], *, forward: bool = True) -> str:
    """Return the next focus target within a focus-trapped container.

    ``Tab`` (``forward=True``) and ``Shift+Tab`` (``forward=False``) cycle
    within ``order``: the last target wraps to the first and the first wraps to
    the last, so focus never escapes a modal dialog.
    """
    if not order:
        return current
    index = order.index(current) if current in order else -1
    step = 1 if forward else -1
    return order[(index + step) % len(order)]


@dataclass(frozen=True)
class DeleteConfirmation:
    """The modal full-delete confirmation: copy, focus trap, cancel, focus return,
    outcome, post-delete focus."""

    warning: str = DELETE_CONFIRMATION_WARNING
    confirm_label: str = DELETE_CONFIRM_LABEL
    cancel_label: str = DELETE_CANCEL_LABEL

    @property
    def destructive(self) -> bool:
        """Whether the confirm button is the destructive action."""
        return True

    @property
    def cancel_key(self) -> str:
        """The key that dismisses the dialog without deleting."""
        return DELETE_CANCEL_KEY

    @property
    def focus_return(self) -> DeleteButton:
        """The delete trigger that regains focus when the dialog is dismissed."""
        return DeleteButton()

    @property
    def focus_order(self) -> tuple[str, ...]:
        """The modal's tab order: the safe cancel first, the destructive last."""
        return (self.cancel_label, self.confirm_label)

    @property
    def initial_focus(self) -> str:
        """Where focus lands when the dialog opens: inside the modal."""
        return self.cancel_label

    @property
    def outcome_message(self) -> str:
        """The outcome announced in the live region once the delete is confirmed."""
        return DELETE_OUTCOME_MESSAGE

    @property
    def post_delete_focus(self) -> str:
        """The focusable element focus lands on after a confirmed delete: the diary
        export control — the meaningful next action once the diary is empty. The
        outcome live region announces the result; it never receives focus."""
        return DELETE_OUTCOME_FOCUS_TARGET
