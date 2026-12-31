"""The diary's one-tap day move: the move control, its outcome sentence, the
live-region announcement, the one-tap undo, and the edit sheet's move hook.

Moving a logged entry to another day is one tap with a modal to confirm the
target: the move control offers 'Move to yesterday', 'Move to tomorrow' and a
day picker. The confirmation mirrors the preserved product's full-delete
dialog -- focus trapped inside, Escape dismisses, the safe choice first --
without its destructive confirm, because moving an entry takes nothing away:
every option moves it, and cancel moves it nowhere.

The outcome sentence is DAY-carrying ('Moved to Tue 22 Dec.'), unlike the
preserved product's outcome table, which is COUNT-carrying ('N entries today')
and closed: a move is not a count, so the sentence lives here, following the
``DELETE_OUTCOME_MESSAGE`` precedent, and the count-carrying table is not
extended. The announcement goes through the move flow's polite live region
(:data:`MOVE_OUTCOME_LIVE_REGION_ID` with :data:`MOVE_OUTCOME_LIVE_REGION_ROLE`);
focus then lands on the diary's entry list, where the moved entry appears on
its new day. The sentence is plain language -- no ISO string, id, or enum
value -- and the day is rendered by :func:`human_day_label`, which refuses a
day the storage seam would refuse.

The undo reverts ONLY the day: the entry goes back to the day it came from and
nothing else is touched -- meal, quantity and note are exactly as the move left
them -- and the undo announces 'Move undone.'.

The handlers mint their writes with the refresh hook, the entry-owning
component's mutation callback, so the summary card never lags the mutation: it
runs after a move whether or not the move went through, so a successful move
refreshes both days the entry touched and a failed one rolls the display back
to what the store holds.

Tapping a logged entry opens the inline edit sheet, and the sheet now offers
the move control alongside Save and Delete: the same entry-owning component
mints the handlers, so the card the move updates is the card that owns the
entry.

This module is stack-agnostic: it models a logged entry as :class:`LogEntry`
and actions as closures the owning component supplies, so it drives against
the SQLite storage seam (:mod:`foodcore.diary.db`) or a host's own list alike.

Provenance: idea 418's one-tap day move (card t_8ce64f42). The
DeleteConfirmation / handler-mint pattern is reused verbatim from the
preserved diary product (``e299905``, byte-identical at the plan's base
``d879d11f``); PR #54 removed that product from the engine and this module is
the move-scoped piece of it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Callable

__all__ = [
    # Labels and constants.
    "SAVE_LABEL",
    "DELETE_LABEL",
    "MOVE_LABEL",
    "MOVE_YESTERDAY_LABEL",
    "MOVE_TOMORROW_LABEL",
    "MOVE_DAY_PICKER_LABEL",
    "MOVE_CANCEL_LABEL",
    "MOVE_CANCEL_KEY",
    "MOVE_OUTCOME_LIVE_REGION_ID",
    "MOVE_OUTCOME_LIVE_REGION_ROLE",
    "MOVE_OUTCOME_FOCUS_TARGET",
    "MOVE_UNDO_OUTCOME_MESSAGE",
    # Handler types and mints.
    "LogEntry",
    "RefreshHandler",
    "SaveHandler",
    "DeleteHandler",
    "MoveHandler",
    "MoveUndoHandler",
    "save_handler_for",
    "delete_handler_for",
    "move_handler_for",
    "move_undo_handler_for",
    # The move control and its sentences.
    "human_day_label",
    "move_outcome_message",
    "MoveConfirmation",
    "next_focus",
    "EditSheet",
]


# --- the logged entry the controls work on -----------------------------------


@dataclass(frozen=True)
class LogEntry:
    """A logged entry as the diary UI sees it: day, meal, kcal, note."""

    day: str
    meal: str
    kcal: float
    note: str = ""


# --- the mutation hook --------------------------------------------------------

#: The owner's mutation hook: an entry-owning component passes one into the
#: handler mints below so a successful write refreshes its own displayed state
#: (the inline edit row, the summary card) instead of leaving it stale.
RefreshHandler = Callable[[], None]


# --- handler aliases and mints --------------------------------------------------

#: The save control's handler, minted by :func:`save_handler_for`: it takes the
#: edited entry and reports whether the save went through.
SaveHandler = Callable[[LogEntry], bool]

#: The delete control's handler, minted by :func:`delete_handler_for`: it takes
#: the entry to delete and reports whether the delete went through.
DeleteHandler = Callable[[LogEntry], bool]

#: The move control's handler, minted by :func:`move_handler_for`: it takes the
#: target ISO day and reports whether the move went through.
MoveHandler = Callable[[str], bool]

#: The move undo's one-tap handler, minted by :func:`move_undo_handler_for`: it
#: takes nothing and reports whether the undo went through.
MoveUndoHandler = Callable[[], bool]

#: The inline edit sheet's control labels, and the move control's label on it.
SAVE_LABEL = "Save"
DELETE_LABEL = "Delete"
MOVE_LABEL = "Move"


def save_handler_for(
    entry: LogEntry,
    *,
    save: Callable[[LogEntry], bool],
    refresh: RefreshHandler | None = None,
) -> SaveHandler:
    """Mint the handler the edit sheet taps: the host's ``save`` callable runs
    for this entry, and the save is reported as it happened.

    ``refresh``, when given, is the entry-owning component's mutation hook, and
    it runs after a successful save only: a save that did not go through leaves
    the card alone, because there is nothing new to show.
    """

    def _save(edited: LogEntry) -> bool:
        went_through = bool(save(edited))
        if went_through and refresh is not None:
            refresh()
        return went_through

    return _save


def delete_handler_for(
    entry: LogEntry,
    *,
    remove: Callable[[LogEntry], bool],
    refresh: RefreshHandler | None = None,
) -> DeleteHandler:
    """Mint the handler the delete button taps: the host's ``remove`` callable
    runs for this entry, and the delete is reported as it happened.

    ``refresh``, when given, is the entry-owning component's mutation hook, and
    it runs after a successful delete only, so the list never shows a row the
    store has already dropped.
    """

    def _delete() -> bool:
        went_through = bool(remove(entry))
        if went_through and refresh is not None:
            refresh()
        return went_through

    return _delete


def move_handler_for(
    entry: LogEntry,
    *,
    move: Callable[[LogEntry, str], bool],
    refresh: RefreshHandler | None = None,
) -> MoveHandler:
    """Mint the handler the move control taps: the host's ``move`` callable runs
    for this entry to the chosen day, and the move is reported as it happened.

    ``refresh``, when given, is the entry-owning component's mutation hook, and
    it runs after the move whether or not it went through -- unlike the save and
    delete mints, which refresh on success only. A move touches two days at
    once: the day the entry left and the day it joined. A successful move
    refreshes so the summary card recomputes both and never lags the mutation;
    a failed move refreshes too, so the card rolls back to what the store holds
    instead of claiming a move that did not happen.

    :param entry: the entry being moved.
    :param move: the host callable that moves ``entry`` to ``target_day`` and
        reports whether the move went through.
    :param refresh: the owner's mutation hook, run after the move either way.
    :return: the handler: the target ISO day in, ``True`` when the move went through.
    """

    def _move(target_day: str) -> bool:
        went_through = bool(move(entry, target_day))
        if refresh is not None:
            refresh()
        return went_through

    return _move


def move_undo_handler_for(
    entry: LogEntry,
    *,
    from_day: str,
    move: Callable[[LogEntry, str], bool],
    refresh: RefreshHandler | None = None,
) -> MoveUndoHandler:
    """Mint the one-tap undo that reverts a move: the entry goes back to the day
    it came from, and nothing else.

    ``entry`` is the entry as the move left it -- on the day it was moved to --
    and ``from_day`` the day it came from. The undo is a move like any other,
    back: the host applies ``when = from_day`` through the same ``move``
    callable, so meal, quantity and note are exactly as the move left them --
    the undo reverts the day and nothing else.

    ``refresh`` runs after the undo whether or not it went through, so the
    summary card follows the entry back: off the day it was moved to and onto
    the day it came from. The undo announces :data:`MOVE_UNDO_OUTCOME_MESSAGE`.

    :param entry: the moved entry, as it stands after the move.
    :param from_day: the day to put it back on -- the day it came from.
    :param move: the host callable that moves ``entry`` to a day and reports
        whether the move went through.
    :param refresh: the owner's mutation hook, run after the undo either way.
    :return: the one-tap undo handler: no argument, ``True`` when the undo went through.
    """

    def _undo() -> bool:
        went_through = bool(move(entry, from_day))
        if refresh is not None:
            refresh()
        return went_through

    return _undo


# --- the human day label and the outcome sentences ------------------------------

#: The day names the diary speaks: fixed English abbreviations, because the
#: announced sentence must read the same in every host app and locale -- no
#: ``strftime``, whose ``%a``/``%b`` follow the machine's locale.
_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTH_NAMES = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)

#: The shape of a diary day -- the same guard :func:`foodcore.diary.db.move_entry`
#: applies before it writes, so a malformed day never reaches UI text on any
#: Python version (``date.fromisoformat`` grew more lenient in 3.11).
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def human_day_label(iso_day: str) -> str:
    """Render an ISO day the way the diary speaks it: ``'Tue 22 Dec'``.

    Pure -- no store, no clock, no locale: the same ISO day always renders the
    same label. A day the storage seam would refuse (not a real ISO-8601 date)
    raises ``ValueError`` here too, so a malformed day never reaches an
    announced sentence.

    :param iso_day: an ISO-8601 date (``YYYY-MM-DD``).
    :return: the human label, e.g. ``'Tue 22 Dec'``.

    :raises ValueError: when ``iso_day`` is not a real calendar day.
    """
    if not isinstance(iso_day, str) or not _ISO_DAY.fullmatch(iso_day):
        raise ValueError(
            "human_day_label: iso_day must be a non-empty ISO-8601 date "
            f"(YYYY-MM-DD), got {iso_day!r}"
        )
    try:
        day = date.fromisoformat(iso_day)
    except ValueError:
        raise ValueError(
            f"human_day_label: iso_day {iso_day!r} is not a real calendar day"
        ) from None
    return f"{_WEEKDAY_NAMES[day.weekday()]} {day.day} {_MONTH_NAMES[day.month - 1]}"


def move_outcome_message(target_day_human: str) -> str:
    """The outcome sentence announced after a move: ``'Moved to Tue 22 Dec.'``.

    Plain language carrying the day and nothing else -- no ISO string, no id,
    no enum value. It lives here, following the preserved product's
    ``DELETE_OUTCOME_MESSAGE`` precedent, and not in the count-carrying outcome
    table (``'N entries today'``): that table is a closed set of totals and
    takes no day, and a move sentence is a different kind of sentence.

    :param target_day_human: the target day as :func:`human_day_label` renders it.
    :return: the announced sentence.
    """
    return f"Moved to {target_day_human}."


#: The outcome announced after the one-tap undo: the entry is back on the day
#: it came from, and the announcement says so in plain language -- no day, id,
#: or enum value, because the undo always lands on a day the person already saw.
MOVE_UNDO_OUTCOME_MESSAGE = "Move undone."


# --- the move confirmation -------------------------------------------------------

#: The move control's options, in plain language: the two one-tap days and the
#: day picker. No ISO string, id, or enum value reaches the screen.
MOVE_YESTERDAY_LABEL = "Move to yesterday"
MOVE_TOMORROW_LABEL = "Move to tomorrow"
MOVE_DAY_PICKER_LABEL = "Choose a day"

#: The move dialog's dismiss: Escape closes it and nothing moves.
MOVE_CANCEL_LABEL = "Cancel"
MOVE_CANCEL_KEY = "Escape"

#: The move flow's outcome live region: the polite ``status`` region the
#: day-carrying outcome sentence is announced through (``aria-live="polite"``
#: with ``role="status"``), whose id the host renders once and updates.
MOVE_OUTCOME_LIVE_REGION_ID = "move-outcome"
MOVE_OUTCOME_LIVE_REGION_ROLE = "status"

#: The focusable element focus lands on after a move goes through: the diary's
#: entry list -- where the moved entry now appears, on its new day. The live
#: region carries the announcement; it is not focusable and never receives it.
MOVE_OUTCOME_FOCUS_TARGET = "diary-entries"


@dataclass(frozen=True)
class MoveConfirmation:
    """The modal move confirmation: options, focus trap, cancel, outcome, post-move focus.

    Non-destructive, where the full-delete dialog is destructive: every option
    here moves the entry somewhere, and cancel dismisses without moving -- so
    there is no confirm button to guard against a wrong tap, and the modal's
    shape follows the delete dialog's: focus stays inside it, Escape dismisses,
    and the safe choice comes first.

    ``target_day`` is the ISO day the move will land on, known once the person
    has chosen: 'Move to yesterday' or 'Move to tomorrow' compute it, the day
    picker returns it. ``outcome_message`` is the plain, day-carrying sentence
    announced once the move goes through -- 'Moved to Tue 22 Dec.' -- and
    ``post_move_focus`` is the focusable element focus lands on afterwards: the
    diary's entry list, where the moved entry now appears on its new day. The
    outcome live region (:data:`MOVE_OUTCOME_LIVE_REGION_ID` with
    :data:`MOVE_OUTCOME_LIVE_REGION_ROLE`) carries the announcement; it never
    receives focus.
    """

    target_day: str
    yesterday_label: str = MOVE_YESTERDAY_LABEL
    tomorrow_label: str = MOVE_TOMORROW_LABEL
    day_picker_label: str = MOVE_DAY_PICKER_LABEL
    cancel_label: str = MOVE_CANCEL_LABEL

    @property
    def destructive(self) -> bool:
        """Whether the confirmation guards a destructive act: never -- moving an
        entry takes nothing away, and every option moves it."""
        return False

    @property
    def cancel_key(self) -> str:
        """The key that dismisses the dialog without moving: Escape, as in the
        delete dialog."""
        return MOVE_CANCEL_KEY

    @property
    def focus_order(self) -> tuple[str, ...]:
        """The modal's tab order: the safe cancel first -- where the delete
        dialog puts its cancel -- then the move options: yesterday, tomorrow,
        the day picker."""
        return (
            self.cancel_label,
            self.yesterday_label,
            self.tomorrow_label,
            self.day_picker_label,
        )

    @property
    def initial_focus(self) -> str:
        """Where focus lands when the dialog opens: inside the modal, on the
        safe cancel -- the same place the delete dialog puts it."""
        return self.cancel_label

    @property
    def outcome_message(self) -> str:
        """The outcome announced in the live region once the move goes through:
        the day-carrying sentence, e.g. 'Moved to Tue 22 Dec.'"""
        return move_outcome_message(human_day_label(self.target_day))

    @property
    def post_move_focus(self) -> str:
        """The focusable element focus lands on after a confirmed move: the
        diary's entry list, where the moved entry now appears on its new day.
        The outcome live region carries the announcement; it never receives
        focus."""
        return MOVE_OUTCOME_FOCUS_TARGET


# --- the focus trap ----------------------------------------------------------------

def next_focus(
    current: str, order: tuple[str, ...], *, forward: bool = True
) -> str:
    """Return the next focusable label in ``order``, wrapping at the ends.

    ``forward=True`` is Tab, ``forward=False`` is Shift+Tab; the wrap keeps the
    focus inside the dialog, so a keyboard user can never tab out of it.
    """
    try:
        index = order.index(current)
    except ValueError:
        return order[0]
    step = 1 if forward else -1
    return order[(index + step) % len(order)]


# --- the inline edit sheet ----------------------------------------------------------


@dataclass(frozen=True)
class EditSheet:
    """The inline edit sheet opened by tapping a logged entry.

    Carries the entry being edited, the draft the host renders, and the write
    handlers the owning component supplies, so the sheet itself owns no state
    and depends on no store: ``save`` writes the draft back, ``delete`` removes
    the entry, and -- the move control the sheet now offers alongside them --
    ``move`` takes the entry to another day. Each handler is optional, as in
    the preserved sheet: a sheet built without one simply does not offer that
    control, and tapping it reports ``False`` instead of raising.

    The handlers are the mints above -- :func:`save_handler_for`,
    :func:`delete_handler_for`, :func:`move_handler_for` -- so the sheet taps
    the same closure the entry-owning component wired to the store, and the
    move arrives with the refresh hook that keeps the summary card honest.
    """

    entry: LogEntry
    draft: LogEntry
    save: SaveHandler | None = None
    delete: DeleteHandler | None = None
    move: MoveHandler | None = None
    save_label: str = SAVE_LABEL
    delete_label: str = DELETE_LABEL
    move_label: str = MOVE_LABEL

    @classmethod
    def for_editing(
        cls,
        entry: LogEntry,
        *,
        save: SaveHandler | None = None,
        delete: DeleteHandler | None = None,
        move: MoveHandler | None = None,
        save_label: str = SAVE_LABEL,
        delete_label: str = DELETE_LABEL,
        move_label: str = MOVE_LABEL,
    ) -> "EditSheet":
        """Build the sheet for ``entry``, with the draft seeded from its fields."""
        return cls(
            entry=entry,
            draft=LogEntry(**vars(entry)),
            save=save,
            delete=delete,
            move=move,
            save_label=save_label,
            delete_label=delete_label,
            move_label=move_label,
        )

    def edited_entry(self) -> LogEntry:
        """The entry the sheet currently holds: the draft the host is editing."""
        return self.draft

    def save_edits(self) -> bool:
        """Write the draft back: ``True`` when the save went through."""
        if self.save is None:
            return False
        return bool(self.save(self.draft))

    def delete_entry(self) -> bool:
        """Delete the entry being edited: ``True`` when the delete went through."""
        if self.delete is None:
            return False
        return bool(self.delete(self.entry))

    def move_to(self, target_day: str) -> bool:
        """Move the entry being edited to ``target_day``: ``True`` when the move
        went through, ``False`` when the sheet carries no move control.

        The sheet hands the day to the minted move handler and reports the move
        as it happened; the undo of that move is :func:`move_undo_handler_for`,
        minted by the owner from the day the entry came from.
        """
        if self.move is None:
            return False
        return bool(self.move(target_day))