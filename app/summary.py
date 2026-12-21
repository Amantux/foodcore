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

:func:`render_week_card` does the same for the weekly digest's
:class:`~foodcore.store.WeekTotal`: one line per day, then the week-total block
over the same reporting nutrients, so a week with an unknown day stays unknown
for it instead of summing the known days.
"""
from __future__ import annotations

from collections.abc import Mapping

from .nutrition import NutrientTotal
from .store import DAILY_NUTRIENTS, DailyTotal, MealTotal, WeekTotal

__all__ = ["render_summary_card", "render_week_card"]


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


def render_summary_card(total: DailyTotal) -> str:
    """Render one day's :class:`DailyTotal` into the summary card block.

    Pure: ``total`` is the daily total the diary read path produced for the day
    (see :func:`foodcore.store.daily_total`), and the card is its printed shape.
    A day the total could not resolve -- an empty day, or one holding an unknown
    entry -- renders the key nutrients as ``unknown`` rather than a number.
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
    return "\n".join(lines)


def render_week_card(week: WeekTotal) -> str:
    """Render a :class:`~foodcore.store.WeekTotal` into the weekly digest card.

    Pure, like :func:`render_summary_card`: the numbers come off ``week`` and
    nothing is derived here. One line per day -- the date, the day's entry
    count, and the day's energy value, ``unknown`` for a day the total could
    not resolve exactly as the daily card renders it -- then the week-total
    block over :data:`~foodcore.store.DAILY_NUTRIENTS`, so every nutrient
    renders as it does on the daily card. A week with an unknown day is unknown
    for that nutrient, never a sum of the known days.
    """
    lines = [f"week: {week.start}..{week.end}"]
    for day in week.days:
        # The day's energy value is the one number a day line carries; the
        # week-total block below renders every reporting nutrient.
        energy = _nutrient_value(day.totals["calories"])
        count = day.entry_count
        lines.append(f"{day.date}: {count} {'entry' if count == 1 else 'entries'}, {energy}")
    lines.append("")
    lines.extend(_nutrient_lines(week.total.totals))
    return "\n".join(lines)
