"""The daily summary card: rendering the task-1 total into a printed block."""
from foodcore.provenance import Provenance, Resolved, Unresolved
from foodcore.store import Entry, daily_total
from foodcore.summary import render_summary_card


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


def _unknown_entry(day: str, meal: str, food: str) -> Entry:
    """One diary entry whose nutrition could not be resolved."""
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


def test_the_card_shows_the_goal_and_what_is_left_under_it():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=800.0, protein=20.0, carbs=60.0, fat=25.0),
    ]

    card = render_summary_card(daily_total(day, entries), goal=2000)

    assert card == "\n".join(
        [
            "summary: 2026-12-03",
            "entries: 1",
            "unresolved: 0",
            "goal: 2000",
            "remaining: 1200",
            "",
            "calories: 800 kcal",
            "protein: 20 g",
            "carbs: 60 g",
            "fat: 25 g",
            "",
            "per meal:",
            "  breakfast: calories 800 kcal; protein 20 g; carbs 60 g; fat 25 g",
        ]
    )


def test_the_card_renders_remaining_zero_when_the_day_meets_the_goal_exactly():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=2000.0, protein=25.0, carbs=70.0, fat=20.0),
    ]

    card = render_summary_card(daily_total(day, entries), goal=2000)

    assert card == "\n".join(
        [
            "summary: 2026-12-03",
            "entries: 1",
            "unresolved: 0",
            "goal: 2000",
            "remaining: 0",
            "",
            "calories: 2000 kcal",
            "protein: 25 g",
            "carbs: 70 g",
            "fat: 20 g",
            "",
            "per meal:",
            "  breakfast: calories 2000 kcal; protein 25 g; carbs 70 g; fat 20 g",
        ]
    )


def test_the_card_shows_how_far_over_the_goal_a_day_that_exceeds_it_is():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=2150.0, protein=30.0, carbs=80.0, fat=25.0),
    ]

    card = render_summary_card(daily_total(day, entries), goal=2000)

    assert card == "\n".join(
        [
            "summary: 2026-12-03",
            "entries: 1",
            "unresolved: 0",
            "goal: 2000",
            "over by 150",
            "",
            "calories: 2150 kcal",
            "protein: 30 g",
            "carbs: 80 g",
            "fat: 25 g",
            "",
            "per meal:",
            "  breakfast: calories 2150 kcal; protein 30 g; carbs 80 g; fat 25 g",
        ]
    )


def test_the_card_shows_the_whole_goal_remaining_on_an_empty_day():
    card = render_summary_card(daily_total("2026-12-03", []), goal=2000)

    assert card == "\n".join(
        [
            "summary: 2026-12-03",
            "entries: 0",
            "unresolved: 0",
            "goal: 2000",
            "remaining: 2000",
            "",
            "calories: unknown",
            "protein: unknown",
            "carbs: unknown",
            "fat: unknown",
        ]
    )


def test_the_card_shows_only_the_goal_when_the_days_calories_cannot_be_resolved():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=300.0, protein=18.0, carbs=30.0, fat=10.0),
        _unknown_entry(day, "lunch", "usda:168893"),
    ]

    card = render_summary_card(daily_total(day, entries), goal=2000)

    assert card == "\n".join(
        [
            "summary: 2026-12-03",
            "entries: 2",
            "unresolved: 1",
            "goal: 2000",
            "",
            "calories: unknown",
            "protein: unknown",
            "carbs: unknown",
            "fat: unknown",
            "",
            "per meal:",
            "  breakfast: calories 300 kcal; protein 18 g; carbs 30 g; fat 10 g",
            "  lunch: calories unknown; protein unknown; carbs unknown; fat unknown",
        ]
    )
