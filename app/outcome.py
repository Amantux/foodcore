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
* ``export``      -> ``"Diary exported."``
* ``full-delete`` -> ``"Diary deleted. 0 entries remain."``

The trailing clause states the entry count *remaining* after the action, in the
plain-language words the UI speaks: ``1 entry`` for a single one, ``N entries``
for many, ``0 entries`` for the empty state. ``full-delete`` always speaks of the
state it leaves behind — nothing remains — so its sentence never varies.

``detail`` is the more specific consequence an action carries — the allergen
flag sentence minted at log time, for example — and is appended verbatim after
the outcome sentence when given. The sentence arrives from the write path
exactly as the engine minted it; this module rewords nothing.

The flag vocabulary lives here too: ``flag_marker`` renders the plain-language
marker for an entry's stored ``allergen_flag``, reading the flag alone and
never re-screening, so an entry keeps the wording and the ruleset version it
was logged with even after the ruleset moves on.
"""
from __future__ import annotations

from collections.abc import Mapping

__all__ = ["describe_outcome", "flag_marker"]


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

    ``detail`` is appended verbatim after the outcome sentence when given: an
    entry carrying an allergen flag appends the flag's own sentence to the
    post-log outcome, and the UI rewords nothing.
    """
    if action == "log":
        sentence = f"Entry logged. {_entries_word(remaining)} today."
    elif action == "edit":
        sentence = f"Entry edited. {_entries_word(remaining)} today."
    elif action == "undo":
        sentence = f"Last entry undone. {_entries_word(remaining)} today."
    elif action == "re-log":
        sentence = f"Entry re-logged. {_entries_word(remaining)} today."
    elif action == "export":
        sentence = "Diary exported."
    elif action == "full-delete":
        sentence = "Diary deleted. 0 entries remain."
    else:
        raise ValueError(f"unknown outcome action: {action!r}")
    if detail:
        return f"{sentence} {detail}"
    return sentence


def flag_marker(flag: Mapping[str, str]) -> str:
    """Return the plain-language marker for an entry's stored ``allergen_flag``.

    The marker names the allergen the entry was screened against and stamps
    the ruleset version the flag was produced under, so an entry keeps the
    wording and version it was logged with even after the ruleset moves on:
    this function reads the stored flag and never re-screens, because a flag
    minted under an older ruleset must not be re-judged by a newer one. The
    unscreened kind speaks the engine's own could-not-be-screened wording;
    the hit kind names the allergen. A mapping that is not a flag is a
    programming error, not a display case, and raises like any other
    malformed input.
    """
    allergen = flag["allergen"]
    version = flag["ruleset_version"]
    if flag["kind"] == "unscreened":
        return f"allergen warning: could not be screened for {allergen} ({version})"
    return f"allergen warning: {allergen} ({version})"
