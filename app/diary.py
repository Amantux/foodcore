"""The diary delete control — the full-delete trigger and its explicit name.

The diary's full delete takes every entry on the device, so the control that
asks for it has to be unmistakable to a screen reader and to a keyboard user.
It keeps its icon and adds an explicit text name, so the button is never an
icon-only control and never relies on colour or icon alone: the text is the
button's accessible name, which a screen reader announces, and the icon beside
it stays decorative. A keyboard user reaches the control by tab order like any
other button and activates it with Enter or Space like any other button.

That button opens a modal confirmation. The dialog carries the plain-language
consequence copy (what is deleted and that it cannot be undone), traps keyboard
focus inside it — Tab and Shift+Tab cycle within the dialog — dismisses on
Escape, and hands focus back to the delete trigger when it is dismissed without
deleting. The destructive confirm button keeps the icon and adds a text label,
and is given a distinct border and weight, so the irreversible action is told
apart from the safe cancel by more than colour.

Once the destructive confirm is used, the full delete is confirmed and the
outcome is announced: the plain-language confirmation that every diary entry has
been deleted goes into the delete flow's polite live region, which carries the
announcement and is never the focus target. Focus then lands on a meaningful
control — the diary export control, the next focusable element in the document
once the diary is empty. The live region announces; the export control receives
the focus, because a polite live region (``role="status"``) is not focusable, so
focus aimed at it silently fails.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

__all__ = [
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


#: The explicit accessible name of the delete button. The delete control keeps
#: its icon and adds this text name, so the destructive delete-all action is
#: named rather than icon-only, and never relies on colour or icon alone: the
#: text is the button's accessible name, which a screen reader announces, and
#: the icon beside it stays decorative. A keyboard user reaches the control by
#: tab order like any other button and activates it with Enter or Space like
#: any other button.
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
