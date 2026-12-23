"""The daily summary card: the compact printed block over one day's diary.

Task-2 of the diary chain renders the :class:`~foodcore.store.DailyTotal` the
daily-total task produced into the block a host prints for a day -- the first
block of the day view, above the entry list.

It is a **pure rendering** of that output: the numbers come off ``total`` and
nothing is derived here, so the card cannot disagree with the total it was built
from, and no second source of truth is created. The host owns the printing; this
module owns the shape.

The honest-by-construction part lives in what the card does *not* do: a day the
total could not resolve -- an empty day, or one holding an unknown entry --
renders ``unknown`` for the key nutrients instead of a partial sum or a zero
standing in for the gap, the same "missing is not zero" rule the arithmetic
enforces upstream.

When the host hands the card the day's entries, entries carrying a stored
``allergen_flag`` get a plain-language warning line next to them -- the marker
renders the stored flag alone and never re-screens, so a day keeps the wording
and the ruleset version it was logged with even after the ruleset moves on.
Entries without a flag change nothing: the card renders exactly as it does today.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .nutrition import NutrientTotal
from .outcome import flag_marker
from .store import DAILY_NUTRIENTS, DailyTotal, MealTotal

__all__ = ["render_summary_card"]


def _nutrient_value(total: NutrientTotal) -> str:
    """One nutrient's honest display: ``"<value> <unit>"``, or ``unknown``."""
    value = total.value
    if value is None:
        return "unknown"
    return f"{value:g} {total.unit}"


def _nutrient_lines(totals: Mapping[str, NutrientTotal]) -> list[str]:
    """The day's key-nutrient lines, in the reporting order."""
    return [f"{nutrient}: {_nutrient_value(totals[nutrient])}" for nutrient in DAILY_NUTRIENTS]


def _meal_line(meal: str, meal_total: MealTotal) -> str:
    """One meal's breakdown, in the same ``<nutrient> <value>`` shape as the day's."""
    parts = [
        f"{nutrient} {_nutrient_value(meal_total.totals[nutrient])}"
        for nutrient in DAILY_NUTRIENTS
    ]
    return f"  {meal}: " + "; ".join(parts)


def render_summary_card(
    total: DailyTotal, *, entries: Sequence[Mapping[str, Any]] | None = None
) -> str:
    """Render one day's :class:`DailyTotal` into the summary card block.

    Pure: ``total`` is the daily total the diary read path produced for the day
    (see :func:`foodcore.store.daily_total`), and the card is its printed shape.
    A day the total could not resolve -- an empty day, or one holding an unknown
    entry -- renders the key nutrients as ``unknown`` rather than a number.

    ``entries`` is the day's entries as the store returned them -- the rows that
    may carry a stored ``allergen_flag``. An entry carrying one gets a
    plain-language warning line under ``allergen warnings:``; the marker renders
    the stored flag alone and never re-screens, so the day keeps the wording and
    the ruleset version it was logged with. Entries without a flag render
    exactly as they do today, and a day handed no entries renders the card it
    always did.
    """
    lines = [
        f"summary: {total.date}",
        f"entries: {total.entry_count}",
        f"unresolved: {total.unresolved_count}",
        "",
        *_nutrient_lines(total.totals),
    ]
    if total.meals:
        lines.append("")
        lines.append("per meal:")
        lines.extend(_meal_line(meal, total.meals[meal]) for meal in sorted(total.meals))
    flagged = [
        (entry, entry["allergen_flag"])
        for entry in (entries or ())
        if entry.get("allergen_flag")
    ]
    if flagged:
        lines.append("")
        lines.append("allergen warnings:")
        lines.extend(
            f"  {entry['title']}: {flag_marker(flag)}" for entry, flag in flagged
        )
    return "\n".join(lines)
