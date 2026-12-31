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
"""
from __future__ import annotations

from collections.abc import Mapping

from .nutrition import NutrientTotal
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


def _goal_lines(total: DailyTotal, goal: int) -> list[str]:
    """The goal block: the stored goal and the day's standing against it.

    The standing line is shown only when the day's calories can be read: a day
    at or under the goal shows what is left, a day over it shows how far over,
    and an empty day shows the whole goal as remaining. A day the total could
    not resolve -- entries present but calories unresolvable -- gets only the
    ``goal:`` line: the card never invents a figure it cannot compute.
    """
    lines = [f"goal: {goal}"]
    eaten = total.totals["calories"].value
    if eaten is None:
        if total.entry_count == 0:
            lines.append(f"remaining: {goal:g}")
        return lines
    if eaten <= goal:
        lines.append(f"remaining: {goal - eaten:g}")
    else:
        lines.append(f"over by {eaten - goal:g}")
    return lines


def render_summary_card(total: DailyTotal, goal: int | None = None) -> str:
    """Render one day's :class:`DailyTotal` into the summary card block.

    Pure: ``total`` is the daily total the diary read path produced for the day
    (see :func:`foodcore.store.daily_total`), and the card is its printed shape.
    A day the total could not resolve -- an empty day, or one holding an unknown
    entry -- renders the key nutrients as ``unknown`` rather than a number.

    ``goal`` is the host's stored daily calorie goal, when one is supplied. The
    card then shows the goal and the day's standing against it between the
    ``unresolved:`` line and the nutrients; without a goal the card is exactly
    the shape it has always been.
    """
    lines = [
        f"summary: {total.date}",
        f"entries: {total.entry_count}",
        f"unresolved: {total.unresolved_count}",
    ]
    if goal is not None:
        lines.extend(_goal_lines(total, goal))
    lines.append("")
    lines.extend(_nutrient_lines(total.totals))
    if total.meals:
        lines.append("")
        lines.append("per meal:")
        lines.extend(_meal_line(meal, total.meals[meal]) for meal in sorted(total.meals))
    return "\n".join(lines)
