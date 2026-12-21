"""The summary cards: rendering the daily total and the weekly digest into printed blocks."""
from foodcore.provenance import Provenance, Resolved, Unresolved
from foodcore.store import Entry, daily_total, week_total
from foodcore.summary import render_summary_card, render_week_card


def _provenance(**overrides) -> Provenance:
    data = {
        "source": "usda",
        "source_id": "168893",
        "retrieved": "2026-01-01",
        "method": "measured",
        "version": "nutrition/1",
        "confidence": 0.95,
        "license": "CC0-1.0",
    }
    data.update(overrides)
    return Provenance(**data)


def _resolved(value: float, unit: str = "kcal", **overrides) -> Resolved:
    return Resolved(value=value, unit=unit, provenance=_provenance(**overrides))


def _macro_entry(
    day: str,
    meal: str,
    food: str,
    *,
    calories: float,
    protein: float,
    carbs: float,
    fat: float,
) -> Entry:
    """One diary entry whose nutrition resolved, for the key macros."""
    source_id = food.rsplit(":", 1)[-1]
    return Entry(
        date=day,
        meal=meal,
        food=food,
        amounts={
            "calories": _resolved(calories, "kcal", source_id=source_id),
            "protein": _resolved(protein, "g", source_id=source_id),
            "carbs": _resolved(carbs, "g", source_id=source_id),
            "fat": _resolved(fat, "g", source_id=source_id),
        },
    )


def test_the_card_renders_a_known_day():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=300.0, protein=18.0, carbs=30.0, fat=10.0),
        _macro_entry(day, "lunch", "usda:168893", calories=500.0, protein=30.0, carbs=50.0, fat=15.0),
    ]

    card = render_summary_card(daily_total(day, entries))

    assert card == "\n".join(
        [
            "summary: 2026-12-03",
            "entries: 2",
            "unresolved: 0",
            "",
            "calories: 800 kcal",
            "protein: 48 g",
            "carbs: 80 g",
            "fat: 25 g",
            "",
            "per meal:",
            "  breakfast: calories 300 kcal; protein 18 g; carbs 30 g; fat 10 g",
            "  lunch: calories 500 kcal; protein 30 g; carbs 50 g; fat 15 g",
        ]
    )


def test_the_card_renders_an_empty_day_as_unknowns():
    card = render_summary_card(daily_total("2026-12-03", []))

    assert card == "\n".join(
        [
            "summary: 2026-12-03",
            "entries: 0",
            "unresolved: 0",
            "",
            "calories: unknown",
            "protein: unknown",
            "carbs: unknown",
            "fat: unknown",
        ]
    )


#: The seven days ending at 2026-12-03 (inclusive) — the week card's window.
WEEK_DAYS = (
    "2026-11-27",
    "2026-11-28",
    "2026-11-29",
    "2026-11-30",
    "2026-12-01",
    "2026-12-02",
    "2026-12-03",
)


def _known_week():
    """Seven days, one fully-known macro entry each, calories 300..900."""
    return [
        _macro_entry(
            day, "lunch", "usda:168893",
            calories=300.0 + 100.0 * index, protein=20.0, carbs=50.0, fat=10.0,
        )
        for index, day in enumerate(WEEK_DAYS)
    ]


def _unknown_entry(day: str, meal: str, food: str) -> Entry:
    """One diary entry whose nutrition is explicitly unknown — the honest case."""
    return Entry(
        date=day,
        meal=meal,
        food=food,
        amounts={},
        unresolved=Unresolved(
            reason="nutrient_not_reported",
            detail="No composition for that food; give a food or a recipe.",
        ),
    )


def test_the_week_card_renders_a_known_week():
    card = render_week_card(week_total(_known_week(), end_day="2026-12-03"))

    assert card == "\n".join(
        [
            "week: 2026-11-27..2026-12-03",
            "2026-11-27: 1 entry, 300 kcal",
            "2026-11-28: 1 entry, 400 kcal",
            "2026-11-29: 1 entry, 500 kcal",
            "2026-11-30: 1 entry, 600 kcal",
            "2026-12-01: 1 entry, 700 kcal",
            "2026-12-02: 1 entry, 800 kcal",
            "2026-12-03: 1 entry, 900 kcal",
            "",
            "calories: 4200 kcal",
            "protein: 140 g",
            "carbs: 350 g",
            "fat: 70 g",
        ]
    )


def test_the_week_card_renders_an_empty_day_as_unknown():
    entries = [entry for entry in _known_week() if entry.date != "2026-11-29"]

    card = render_week_card(week_total(entries, end_day="2026-12-03"))

    assert card == "\n".join(
        [
            "week: 2026-11-27..2026-12-03",
            "2026-11-27: 1 entry, 300 kcal",
            "2026-11-28: 1 entry, 400 kcal",
            "2026-11-29: 0 entries, unknown",
            "2026-11-30: 1 entry, 600 kcal",
            "2026-12-01: 1 entry, 700 kcal",
            "2026-12-02: 1 entry, 800 kcal",
            "2026-12-03: 1 entry, 900 kcal",
            "",
            "calories: unknown",
            "protein: unknown",
            "carbs: unknown",
            "fat: unknown",
        ]
    )


def test_the_week_card_renders_a_day_with_an_unknown_entry_as_unknown():
    entries = _known_week() + [
        _unknown_entry("2026-12-01", "dinner", "usda:169098"),
    ]

    card = render_week_card(week_total(entries, end_day="2026-12-03"))

    assert card == "\n".join(
        [
            "week: 2026-11-27..2026-12-03",
            "2026-11-27: 1 entry, 300 kcal",
            "2026-11-28: 1 entry, 400 kcal",
            "2026-11-29: 1 entry, 500 kcal",
            "2026-11-30: 1 entry, 600 kcal",
            "2026-12-01: 2 entries, unknown",
            "2026-12-02: 1 entry, 800 kcal",
            "2026-12-03: 1 entry, 900 kcal",
            "",
            "calories: unknown",
            "protein: unknown",
            "carbs: unknown",
            "fat: unknown",
        ]
    )
