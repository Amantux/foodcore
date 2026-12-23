"""The daily summary card: rendering the task-1 total into a printed block."""
from foodcore.provenance import Provenance, Resolved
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


def _flagged_row(title: str) -> dict:
    """A household-log row carrying a stored allergen flag, as the store returns it."""
    return {
        "title": title,
        "allergen_flag": {
            "kind": "hit",
            "allergen": "Milk",
            "sentence": f'the ingredient "{title}" contains paneer',
            "ruleset_version": "allergens/2026.10.1",
        },
    }


def test_a_flagged_day_carries_the_warning_marker_and_the_ruleset_version():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=300.0, protein=18.0, carbs=30.0, fat=10.0),
    ]
    rows = [
        _flagged_row("Paneer tikka"),
        {"title": "Chicken and rice"},
    ]

    card = render_summary_card(daily_total(day, entries), entries=rows)

    # The known-day shape is untouched; the flagged day only gains the warning.
    assert card.startswith(
        "\n".join(
            [
                "summary: 2026-12-03",
                "entries: 1",
                "unresolved: 0",
                "",
                "calories: 300 kcal",
                "protein: 18 g",
                "carbs: 30 g",
                "fat: 10 g",
                "",
                "per meal:",
                "  breakfast: calories 300 kcal; protein 18 g; carbs 30 g; fat 10 g",
            ]
        )
    )
    assert card.endswith(
        "\n\nallergen warnings:\n"
        "  Paneer tikka: allergen warning: Milk (allergens/2026.10.1)"
    )


def test_unflagged_entries_render_the_card_exactly_as_they_do_today():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=300.0, protein=18.0, carbs=30.0, fat=10.0),
    ]
    rows = [{"title": "Chicken and rice"}, {"title": "Oats"}]

    with_rows = render_summary_card(daily_total(day, entries), entries=rows)
    without = render_summary_card(daily_total(day, entries))

    assert with_rows == without
