"""Plain-language outcome sentences for the diary operations.

A host app diary needs to tell the user what just happened in words, not just
in a status code: the confirmation line, the toast, the screen-reader announcement
all want the same one-sentence answer the human actually reads.

**This module is pure.** No I/O, no DOM, no HTML, no ARIA live regions, no
logging. It returns a string; the host owns the interface that speaks it.

The shape is always the same: the consequence, then the state that follows it.

* ``log``         -> ``"Entry logged. 5 entries today."``
* ``edit``        -> ``"Entry edited. 1 entry today."``
* ``undo``        -> ``"Last entry undone. 4 entries today."``
* ``re-log``      -> ``"Entry re-logged. 2 entries today."``
* ``delete``      -> ``"Deleted: 2 eggs + toast. 1 entry today."``
* ``export``      -> ``"Diary exported."``
* ``full-delete`` -> ``"Diary deleted. 0 entries remain."``

The trailing clause states the entry count *remaining* after the action, in the
plain-language words the UI speaks: ``1 entry`` for a single one, ``N entries``
for many, ``0 entries`` for the empty state. ``full-delete`` always speaks of the
state it leaves behind — nothing remains — so its sentence never varies.

``detail`` names what a ``delete`` removed (for example ``"2 eggs + toast"``);
for every other action it is accepted and ignored.
"""
from __future__ import annotations

__all__ = ["describe_outcome"]


def _entries_word(remaining: int | None) -> str:
    """The remaining-entry count as a plain-language phrase.

    ``1`` becomes ``"1 entry"``, anything else (``2``, ``5``, ``0``) becomes
    ``"N entries"`` — ``0`` reads as the plural form of none, which is the
    wording the empty state speaks.
    """
    count = 0 if remaining is None else int(remaining)
    if count == 1:
        return "1 entry"
    return f"{count} entries"


def describe_outcome(
    action: str, remaining: int | None = None, detail: str | None = None
) -> str:
    """Return the one plain-language sentence describing a diary action's outcome.

    Pure and total: no I/O, no DOM, no HTML, no ARIA attributes, no logging, no
    default sentence for an unknown action. An unknown action raises
    ``ValueError`` rather than quietly inventing a consequence.
    """
    if action == "log":
        return f"Entry logged. {_entries_word(remaining)} today."
    if action == "edit":
        return f"Entry edited. {_entries_word(remaining)} today."
    if action == "undo":
        return f"Last entry undone. {_entries_word(remaining)} today."
    if action == "re-log":
        return f"Entry re-logged. {_entries_word(remaining)} today."
    if action == "delete":
        return f"Deleted: {detail}. {_entries_word(remaining)} today."
    if action == "export":
        return "Diary exported."
    if action == "full-delete":
        return "Diary deleted. 0 entries remain."
    raise ValueError(f"unknown outcome action: {action!r}")
