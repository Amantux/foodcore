"""The diary store — the day's entries, the read path that returns them, and
the single write surface that admits them.

foodcore is a library, not a service, and the deal is simple: the host owns the
data files. This module is the diary's data layer, and it has two surfaces.

The read path reads the host's JSON diary file. A food log is small enough to
live in a plain JSON file owned by the host app: rows are written rarely, read
back one ISO-8601 day at a time, and the nutrition they carry was resolved
upstream (a USDA portion weight, a per-100 g composition) or carried as an
explicit unknown — never a guessed zero. :class:`Entry` is one eating occasion —
the day, the meal slot, the food or recipe it came from, and the nutrition
amount(s) with their provenance, or an explicit unknown — and :func:`entries_for`
is the read path that returns the entries of one day, default today. The host
owns the file (``data/diary.json`` unless it passes its own path), the same deal
as the reference dataset; this half only ever reads it back. On top of the read
path, :func:`daily_total` turns one day's entries into the honest daily total —
calories and the key macronutrients, per meal and per day, with unknowns carried
rather than dropped. :func:`week_total` composes seven of those days into the
honest weekly digest under the same rule: a nutrient is only known for the week
when every one of the seven days knows it — known days are never summed as if
the week were complete while a day is unknown.

The write surface is the one place an entry may be written, so that every row in
the diary's table can later answer "where did this number come from" with a
source the schema itself will defend. Two rules make that real:

1. **Closed provenance vocabulary.** ``source`` is ``manual`` or ``imported``
   and nothing else. The ``CHECK`` constraint is the hard boundary — a raw
   connection that tries to insert ``'recommender'`` or ``'planned'`` gets a
   ``sqlite3.IntegrityError`` — and :func:`add_entry` re-checks in Python before
   any SQL runs, so a caller hears a plain ``ValueError`` at the API edge instead
   of a constraint error surfacing from deep inside a write.

2. **One writer path.** :func:`add_entry` is the only function that writes;
   :func:`add_imported` is a thin wrapper that stamps ``source="imported"`` so an
   importer never negotiates provenance. The module exports no connection helper,
   no cursor and no ``exec`` passthrough: callers pass in the connection they got
   from :func:`init_db` and nothing else.

The table's natural key is the log slot — ``(user_id, date, meal, entry)`` — and
writes are upserts: the first write to a slot creates its row and a later write
to the same slot replaces it, so re-logging a meal replaces the prior row instead
of duplicating it. A different meal-time or a different entry is a different
slot, and therefore its own row.

Alongside it the diary keeps a per-user ``last_used`` roll — the last-used
tracking that answers "what did this user most recently log?" — written and read
through this module too, so the diary keeps a single data layer.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
# The read path needs the dataclasses ``replace`` helper, but the write surface
# below forbids this module from exposing a generic ``replace`` name (it is one
# of the write-helper names tests/test_store.py refuses to see on foodcore.store),
# so it rides in under a private alias.
from dataclasses import replace as _replace
from datetime import date, datetime, timedelta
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
    "WeekTotal",
    "add_entry",
    "add_imported",
    "daily_total",
    "entries_for",
    "get_top_used",
    "init_db",
    "load_entries",
    "record_use",
    "week_total",
]

# --- the read path: a day of entries, the honest daily total, the honest week ---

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


def _derive_sum(value: float, unit: str, provs: Sequence[Provenance]) -> Resolved:
    """The provenance of a summed total, derived the way a recipe total's is.

    Both rollups in this module sum values that already carry provenance — a
    day's contributing entries, a week's contributing days — and both derive
    the sum the same way: ``internal`` as the source, a ``calc(...)`` composite
    of the contributors, the weakest method capped at ``calculated``, and the
    mean contributor confidence.
    """
    source_id = "calc(" + ",".join(sorted({f"{p.source}:{p.source_id}" for p in provs})) + ")"
    resolved = _derive(
        value,
        unit,
        METHOD_CALCULATED,
        provs,
        source="internal",
        source_id=source_id,
    )
    mean_confidence = sum(float(p.confidence) for p in provs) / len(provs)
    return _replace(
        resolved,
        provenance=_replace(resolved.provenance, confidence=round(mean_confidence, 9)),
    )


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
    resolved = _derive_sum(
        sum(c.value for c in contributors),
        unit,
        provs,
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


@dataclass(frozen=True)
class WeekTotal:
    """The honest weekly digest: seven daily totals and the week's own total.

    ``days`` holds exactly seven :class:`DailyTotal` values, oldest first — the
    seven days ending at ``end`` (inclusive). ``total`` is the week aggregate:
    a :class:`DailyTotal` over the same reporting nutrients whose ``date`` names
    the range as ``"<start>..<end>"`` and whose ``meals`` is empty (no per-meal
    week breakdown).

    The week keeps the daily honesty rule widened over the window: a nutrient
    is ``Resolved`` for the week only when every one of the seven days resolved
    it. A week with an unknown day is unknown for that nutrient — the known
    days are never summed as if the week were complete.
    """

    start: str
    end: str
    days: tuple[DailyTotal, ...]
    total: DailyTotal


def _week_nutrient_total(nutrient: str, days: Sequence[DailyTotal]) -> NutrientTotal:
    """One nutrient's honest week total: resolved only when all seven days are.

    :func:`_nutrient_total` one level up. The contributing unit here is the
    day, so coverage — and ``contributors``/``missing`` — is counted over the
    seven days rather than over entries: ``completeness`` is the fraction of
    days that resolved the nutrient, and a single unknown day makes the week
    unknown for it (``partial_value`` then carries the sum of the known days,
    biased low the same way a daily partial is).
    """
    unit = NUTRIENTS[nutrient].unit if nutrient in NUTRIENTS else "kcal"
    day_totals = [day.totals[nutrient] for day in days]
    resolved = [t for t in day_totals if t.resolved]
    unresolved = [day for day, t in zip(days, day_totals) if isinstance(t.outcome, Unresolved)]

    weighable_grams = float(len(days))
    covered_grams = float(len(resolved))
    completeness = covered_grams / weighable_grams if weighable_grams > 0 else 0.0
    partial_value = round(sum(t.outcome.value for t in resolved), 9) if resolved else None

    if unresolved:
        if not sum(day.entry_count for day in days):
            # Nothing was logged in the whole week — the empty-group answer,
            # the week-level analogue of an empty day.
            return NutrientTotal(
                nutrient=nutrient,
                unit=unit,
                outcome=Unresolved(
                    reason="no_entries",
                    detail=(
                        "no diary entries were logged for any day of the week, "
                        f"so {nutrient} has no value"
                    ),
                ),
                completeness=0.0,
                covered_grams=0.0,
                weighable_grams=weighable_grams,
                contributors=(),
                missing=tuple(day.date for day in days),
            )
        named = ", ".join(
            f"{day.date} ({day.totals[nutrient].outcome.reason})" for day in unresolved
        )
        return NutrientTotal(
            nutrient=nutrient,
            unit=unit,
            outcome=Unresolved(
                reason="incomplete",
                detail=(
                    f"{nutrient}: only {completeness * 100:.1f}% of the week's days "
                    f"have a value; unresolved: {named}"
                ),
            ),
            completeness=completeness,
            covered_grams=covered_grams,
            weighable_grams=weighable_grams,
            contributors=tuple(day.date for day, t in zip(days, day_totals) if t.resolved),
            missing=tuple(day.date for day in unresolved),
            partial_value=partial_value,
        )

    resolved_total = _derive_sum(
        sum(t.outcome.value for t in resolved),
        unit,
        [t.outcome.provenance for t in resolved],
    )
    return NutrientTotal(
        nutrient=nutrient,
        unit=unit,
        outcome=resolved_total,
        completeness=completeness,
        covered_grams=covered_grams,
        weighable_grams=weighable_grams,
        contributors=tuple(day.date for day in days),
        missing=(),
        partial_value=partial_value,
    )


def week_total(entries: Sequence[Entry], end_day: str | None = None) -> WeekTotal:
    """Total the seven diary days ending at ``end_day`` (inclusive) — the weekly digest.

    Pure, like :func:`daily_total`: the entries are passed in — the ones the
    diary read path returned — and entries outside the window are ignored.
    ``end_day`` defaults to today, so the window is ``end_day - 6 .. end_day``.
    Each day is totalled with :func:`daily_total`, so an empty day is the
    existing all-``no_entries`` day rather than a special case, and the week
    rollup keeps the daily honesty rule over the window: for each nutrient, if
    ANY of the seven days is ``Unresolved`` the week is ``Unresolved`` for it
    too — known days are never summed as if the week were complete.
    """
    end_date = date.fromisoformat(end_day) if end_day is not None else date.today()
    start_date = end_date - timedelta(days=6)
    start = start_date.isoformat()
    end = end_date.isoformat()
    days = tuple(
        daily_total((start_date + timedelta(days=offset)).isoformat(), entries)
        for offset in range(7)
    )
    total = DailyTotal(
        date=f"{start}..{end}",
        entry_count=sum(day.entry_count for day in days),
        unresolved_count=sum(day.unresolved_count for day in days),
        totals={nid: _week_nutrient_total(nid, days) for nid in DAILY_NUTRIENTS},
        meals={},
    )
    return WeekTotal(start=start, end=end, days=days, total=total)


# --- the write surface: the diary's SQLite tables and their one writer path ---

#: The closed set of entry sources: a human-entered diary entry (``manual``) or
#: a value that arrived through an importer (``imported``). The point of the
#: CHECK constraint is that no third kind of source exists — not yet, and not by
#: accident of a typo'd write.
_VALID_SOURCES = frozenset({"manual", "imported"})

_CREATE_ENTRIES = (
    "CREATE TABLE IF NOT EXISTS entries ("
    "user_id TEXT NOT NULL, "
    "date TEXT NOT NULL, "
    "meal TEXT NOT NULL, "
    "entry TEXT NOT NULL, "
    "kcal REAL NOT NULL, "
    "note TEXT, "
    "source TEXT NOT NULL CHECK (source IN ('manual','imported')), "
    "created_at TEXT NOT NULL, "
    "PRIMARY KEY (user_id, date, meal, entry));"
)

_CREATE_LAST_USED = (
    "CREATE TABLE IF NOT EXISTS last_used ("
    "user_id TEXT NOT NULL, entry TEXT NOT NULL, meal TEXT NOT NULL, "
    "kcal REAL NOT NULL, last_used_at TEXT NOT NULL, use_count INTEGER NOT NULL, "
    "PRIMARY KEY (user_id, entry, meal));"
)


def init_db(path: str) -> sqlite3.Connection:
    """Create the diary's tables on ``path`` and return its connection.

    ``IF NOT EXISTS`` keeps each of them idempotent. The caller owns the
    returned connection from here on — the module never opens one behind your
    back.
    """
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(_CREATE_ENTRIES)
    conn.execute(_CREATE_LAST_USED)
    conn.commit()
    return conn


def add_entry(
    conn: sqlite3.Connection,
    user_id: str,
    date: str,
    meal: str,
    entry: str,
    kcal: float,
    note: str,
    source: str = "manual",
) -> None:
    """Write one diary entry through the single writer path.

    The write **upserts** on the log slot — ``(user_id, date, meal, entry)``: the
    first write to a slot creates its row and a later write to the same slot
    replaces it. Re-logging a meal therefore replaces the prior row instead of
    duplicating it, while a different meal-time or a different entry names a
    different slot and gets its own row.
    """
    if source not in _VALID_SOURCES:
        raise ValueError(
            f"source={source!r} is not one of: {', '.join(sorted(_VALID_SOURCES))}"
        )
    conn.execute(
        "INSERT INTO entries "
        "(user_id, date, meal, entry, kcal, note, source, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (user_id, date, meal, entry) DO UPDATE SET "
        "kcal = excluded.kcal, note = excluded.note, "
        "source = excluded.source, created_at = excluded.created_at",
        (
            user_id,
            date,
            meal,
            entry,
            kcal,
            note,
            source,
            datetime.utcnow().isoformat(),
        ),
    )
    conn.commit()


def add_imported(
    conn: sqlite3.Connection,
    user_id: str,
    date: str,
    meal: str,
    entry: str,
    kcal: float,
    note: str,
) -> None:
    """Write one entry stamped as ``imported`` — the importer's only door."""
    add_entry(conn, user_id, date, meal, entry, kcal, note, source="imported")


def get_entries(
    conn: sqlite3.Connection,
    user_id: str,
    date: str | None = None,
    meal: str | None = None,
) -> list[sqlite3.Row]:
    """Read one user's entries back, optionally filtered by date and/or meal."""
    sql = (
        "SELECT user_id, date, meal, entry, kcal, note, source, created_at "
        "FROM entries"
    )
    clauses: list[str] = ["user_id = ?"]
    params: list = [user_id]
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    if meal is not None:
        clauses.append("meal = ?")
        params.append(meal)
    sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY date, meal, entry"
    return conn.execute(sql, params).fetchall()


def record_use(
    conn: sqlite3.Connection,
    user_id: str,
    entry: str,
    meal: str,
    kcal: float,
    at: str | None = None,
) -> None:
    """Record that ``user_id`` used ``entry`` — the per-user last-used write.

    Each use bumps the entry's use count and stamps the moment of use, so the
    diary can later rank what a user relied on. ``at`` is injectable for tests
    and defaults to the wall clock.
    """
    moment = at if at is not None else datetime.utcnow().isoformat()
    conn.execute(
        "INSERT INTO last_used (user_id, entry, meal, kcal, last_used_at, use_count) "
        "VALUES (?, ?, ?, ?, ?, 1) "
        "ON CONFLICT (user_id, entry, meal) DO UPDATE SET "
        "use_count = use_count + 1, last_used_at = excluded.last_used_at, "
        "meal = excluded.meal, kcal = excluded.kcal",
        (user_id, entry, meal, kcal, moment),
    )
    conn.commit()


def get_top_used(
    conn: sqlite3.Connection,
    user_id: str,
    limit: int = 5,
) -> list[sqlite3.Row]:
    """Return the entries ``user_id`` used most — best first, at most ``limit``.

    The ranking is most-recently-used first, with the use count and then the
    entry name breaking the remaining ties, so the top set comes back
    deterministic. ``limit`` defaults to 5 — the "Log again" window — and yields
    fewer rows when the user has used less than that.
    """
    return conn.execute(
        "SELECT user_id, entry, meal, kcal, last_used_at, use_count "
        "FROM last_used WHERE user_id = ? "
        "ORDER BY last_used_at DESC, use_count DESC, entry "
        "LIMIT ?",
        (user_id, limit),
    ).fetchall()
