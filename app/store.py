"""The diary store — today's entries, and the one read path that returns them.

A food log is small enough to live in a plain JSON file owned by the host app:
rows are written rarely, read back one ISO-8601 day at a time, and the nutrition
they carry was resolved upstream (a USDA portion weight, a per-100 g composition)
or carried as an explicit unknown — never a guessed zero.

This module owns today's entries. :class:`Entry` is one eating occasion — the
day, the meal slot, the food or recipe it came from, and the nutrition amount(s)
with their provenance, or an explicit unknown — and :func:`entries_for` is the
read path that returns the entries of one day, default today.

The host owns the file (``data/diary.json`` unless it passes its own path), the
same deal as the reference dataset; this module only ever reads it back.

On top of the read path, :func:`daily_total` turns one day's entries into the
honest daily total — calories and the key macronutrients, per meal and per day,
with unknowns carried rather than dropped.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Sequence

from .nutrition import (
    DEFAULT_MIN_COMPLETENESS,
    METHOD_CALCULATED,
    NUTRIENTS,
    NutrientTotal,
    _derive,
)
from .provenance import Provenance, Resolved, Unresolved

__all__ = [
    "DAILY_NUTRIENTS",
    "DEFAULT_ENTRIES_PATH",
    "DailyTotal",
    "Entry",
    "MealTotal",
    "daily_total",
    "entries_for",
    "load_entries",
]

#: The diary file when the host owns persistence but passes no path of its own:
#: the checkout's ``data/`` directory, next to the reference dataset file.
DEFAULT_ENTRIES_PATH = Path(__file__).resolve().parent.parent / "data" / "diary.json"

#: The nutrients a daily diary total reports: energy plus the key macronutrients.
#: Anything else a host wants in the summary card is still available per nutrient
#: through :data:`foodcore.nutrition.NUTRIENTS`; this is the reporting set.
DAILY_NUTRIENTS: tuple[str, ...] = ("calories", "protein", "carbs", "fat")


@dataclass(frozen=True)
class Entry:
    """One diary entry: the day, the meal slot, what was eaten, and how much it was worth.

    Plain frozen dataclass, in the style of every other foodcore record. The
    nutrition it carries is the ``Resolved | Unresolved`` outcome: ``amounts``
    maps a nutrient id to the :class:`Resolved`` that value produced — each
    carrying its own :class:`Provenance` — and an entry that cannot fully resolve
    its nutrition carries an explicit :class:`Unresolved`` rather than dropping the
    nutrient or substituting a zero for it. Whether that happened is the entry's
    unresolved/unknown flag.
    """

    date: str
    meal: str
    food: str | None = None
    amounts: Mapping[str, Resolved] = field(default_factory=dict)
    unresolved: Unresolved | None = None

    def __post_init__(self) -> None:
        try:
            date.fromisoformat(self.date)
        except (TypeError, ValueError):
            raise ValueError(f"entry date must be an ISO-8601 date, got {self.date!r}") from None
        if not isinstance(self.meal, str) or not self.meal.strip():
            raise ValueError(f"entry meal must be a non-empty label, got {self.meal!r}")
        object.__setattr__(self, "amounts", dict(self.amounts))
        for nutrient, amount in self.amounts.items():
            if not isinstance(amount, Resolved):
                raise TypeError(f"amounts[{nutrient!r}] must be a Resolved, got {amount!r}")

    @property
    def resolved(self) -> bool:
        """Whether the entry's nutrition is fully known."""
        return self.unresolved is None

    @property
    def unknown(self) -> bool:
        """The unresolved/unknown flag: True when the entry's nutrition is not fully known."""
        return self.unresolved is not None

    def to_dict(self) -> dict[str, Any]:
        """The JSON-safe shape of this entry, for the host to persist."""
        return {
            "date": self.date,
            "meal": self.meal,
            "food": self.food,
            "amounts": {k: v.to_dict() for k, v in sorted(self.amounts.items())},
            "unresolved": self.unresolved.to_dict() if self.unresolved is not None else None,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Entry":
        """Build an entry from its JSON-safe :meth:`to_dict` shape."""
        unresolved_data = data.get("unresolved") or {}
        unresolved = (
            Unresolved(reason=str(unresolved_data["reason"]), detail=str(unresolved_data["detail"]))
            if unresolved_data
            else None
        )
        amounts: dict[str, Resolved] = {}
        for nutrient, value in (data.get("amounts") or {}).items():
            provenance_data = value["provenance"]
            amounts[nutrient] = Resolved(
                value=float(value["value"]),
                unit=str(value["unit"]),
                provenance=Provenance(
                    source=str(provenance_data["source"]),
                    source_id=str(provenance_data.get("sourceId") or provenance_data.get("source_id") or ""),
                    retrieved=str(provenance_data["retrieved"]),
                    method=str(provenance_data["method"]),
                    version=str(provenance_data["version"]),
                    confidence=float(provenance_data["confidence"]),
                    license=str(provenance_data["license"]),
                ),
            )
        return cls(
            date=str(data["date"]),
            meal=str(data["meal"]),
            food=data.get("food"),
            amounts=amounts,
            unresolved=unresolved,
        )


def load_entries(path: str | Path | None = None) -> list[Entry]:
    """Read the diary file and return its entries in stored order.

    A diary file that does not exist yet is an empty diary rather than an error:
    today's entries are none until something has been logged.
    """
    target = Path(path) if path is not None else DEFAULT_ENTRIES_PATH
    if not target.exists():
        return []
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(
            f"the diary file {target} must hold a JSON list of entries, got {type(data).__name__}"
        )
    return [Entry.from_dict(item) for item in data]


def entries_for(day: str | None = None, *, path: str | Path | None = None) -> list[Entry]:
    """Return the entries logged on ``day`` — the default is today.

    The one read path the diary is built on: it hands back one day's entries in
    the order they were stored, and carries unknowns through untouched rather
    than filtering them out.
    """
    target = day if day is not None else date.today().isoformat()
    return [entry for entry in load_entries(path) if entry.date == target]


@dataclass(frozen=True)
class MealTotal:
    """The honest nutrition breakdown for one meal slot of one day."""

    meal: str
    entry_count: int
    unresolved_count: int
    totals: Mapping[str, NutrientTotal]


@dataclass(frozen=True)
class DailyTotal:
    """The honest daily total for one day, with its per-meal breakdown.

    ``totals`` maps each nutrient in :data:`DAILY_NUTRIENTS` to that nutrient's
    honest total for the day — a :class:`NutrientTotal` whose outcome is either a
    ``Resolved`` carrying the derived provenance or an ``Unresolved`` saying why
    the day could not be totalled. ``meals`` breaks the same numbers down per meal
    slot. ``entry_count`` and ``unresolved_count`` are the day's diary counts.
    """

    date: str
    entry_count: int
    unresolved_count: int
    totals: Mapping[str, NutrientTotal]
    meals: Mapping[str, MealTotal]


def _entry_label(entry: Entry) -> str:
    """A short, human-readable contributor/missing label for one diary entry."""
    return f"{entry.meal}:{entry.food}" if entry.food else entry.meal


def _nutrient_total(nutrient: str, entries: Sequence[Entry]) -> NutrientTotal:
    """The honest total of one nutrient over one group of diary entries.

    The diary analogue of ``nutrition._total``: sum the contributing entries'
    values, and refuse — with an ``Unresolved`` — rather than return a partial sum
    while any entry is unknown, so an unknown is never silently dropped or summed
    as a zero. The summed value's provenance is derived the way a recipe total's is:
    ``internal`` as the source, a ``calc(...)`` composite of the contributors, the
    weakest method capped at ``calculated``, and the mean contributor confidence.
    """
    unit = NUTRIENTS[nutrient].unit if nutrient in NUTRIENTS else "kcal"
    if not entries:
        return NutrientTotal(
            nutrient=nutrient,
            unit=unit,
            outcome=Unresolved(
                reason="no_entries",
                detail=f"no diary entries were logged for that day, so {nutrient} has no value",
            ),
            completeness=0.0,
            covered_grams=0.0,
            weighable_grams=0.0,
            contributors=(),
            missing=(),
        )

    contributors: list[Resolved] = []
    contributor_keys: list[Entry] = []
    missing: list[Entry] = []
    for entry in entries:
        amount = None if entry.unknown else entry.amounts.get(nutrient)
        if isinstance(amount, Resolved):
            contributors.append(amount)
            contributor_keys.append(entry)
        else:
            missing.append(entry)

    # Diary entries carry no weighable mass of their own, so coverage is counted
    # over eating occasions (the entries) rather than grams.
    weighable_grams = float(len(entries))
    covered_grams = float(len(contributors))
    completeness = covered_grams / weighable_grams if weighable_grams > 0 else 0.0
    partial_value = round(sum(c.value for c in contributors), 9) if contributors else None

    if not contributors or completeness < DEFAULT_MIN_COMPLETENESS:
        detail = (
            f"{nutrient}: only {completeness * 100:.1f}% of the day's entries have a value "
            f"(threshold {DEFAULT_MIN_COMPLETENESS * 100:.0f}%)"
        )
        return NutrientTotal(
            nutrient=nutrient,
            unit=unit,
            outcome=Unresolved(reason="incomplete", detail=detail),
            completeness=completeness,
            covered_grams=covered_grams,
            weighable_grams=weighable_grams,
            contributors=tuple(_entry_label(e) for e in contributor_keys),
            missing=tuple(_entry_label(e) for e in missing),
            partial_value=partial_value,
        )

    provs = [c.provenance for c in contributors]
    source_id = "calc(" + ",".join(sorted({f"{p.source}:{p.source_id}" for p in provs})) + ")"
    resolved = _derive(
        sum(c.value for c in contributors),
        unit,
        METHOD_CALCULATED,
        provs,
        source="internal",
        source_id=source_id,
    )
    mean_confidence = sum(float(p.confidence) for p in provs) / len(provs)
    resolved = replace(
        resolved,
        provenance=replace(resolved.provenance, confidence=round(mean_confidence, 9)),
    )
    return NutrientTotal(
        nutrient=nutrient,
        unit=unit,
        outcome=resolved,
        completeness=completeness,
        covered_grams=covered_grams,
        weighable_grams=weighable_grams,
        contributors=tuple(_entry_label(e) for e in contributor_keys),
        missing=tuple(_entry_label(e) for e in missing),
        partial_value=partial_value,
    )


def daily_total(day: str, entries: Sequence[Entry]) -> DailyTotal:
    """Sum one day's diary entries into the honest daily total.

    Pure: the day's entries are the ones the diary read path returned for it
    (see :func:`entries_for`); this function only aggregates them. Calories and the
    key macronutrients are totalled per :data:`DAILY_NUTRIENTS`, per meal and per day,
    and an entry that cannot resolve its nutrition is counted as unresolved and
    forces that nutrient's total to be ``Unresolved`` rather than being summed.
    """
    day_entries = [entry for entry in entries if entry.date == day]
    grouped: dict[str, list[Entry]] = {}
    for entry in day_entries:
        grouped.setdefault(entry.meal, []).append(entry)

    meals: dict[str, MealTotal] = {}
    for meal, group in grouped.items():
        meals[meal] = MealTotal(
            meal=meal,
            entry_count=len(group),
            unresolved_count=sum(1 for e in group if e.unknown),
            totals={nid: _nutrient_total(nid, group) for nid in DAILY_NUTRIENTS},
        )

    return DailyTotal(
        date=day,
        entry_count=len(day_entries),
        unresolved_count=sum(1 for e in day_entries if e.unknown),
        totals={nid: _nutrient_total(nid, day_entries) for nid in DAILY_NUTRIENTS},
        meals=meals,
    )
