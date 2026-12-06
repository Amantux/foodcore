"""The diary store: the JSON read path, the daily total, and the write surface."""
import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

import foodcore.store as store
from foodcore.provenance import Provenance, Resolved, Unresolved
from foodcore.store import (
    DAILY_NUTRIENTS,
    Entry,
    add_entry,
    add_imported,
    daily_total,
    entries_for,
    get_entries,
    init_db,
)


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


def _entry(day: str, meal: str, *, food: str | None = None, amounts: dict | None = None,
           unresolved: Unresolved | None = None) -> Entry:
    return Entry(date=day, meal=meal, food=food, amounts=amounts or {}, unresolved=unresolved)


def _write(path: Path, entries: list[Entry]) -> Path:
    path.write_text(json.dumps([entry.to_dict() for entry in entries]), encoding="utf-8")
    return path


def test_a_day_with_no_entries_is_empty(tmp_path):
    assert entries_for("2026-12-03", path=tmp_path / "diary.json") == []


def test_a_day_without_entries_in_the_diary_is_empty(tmp_path):
    diary = _write(tmp_path / "diary.json", [_entry("2026-12-02", "lunch", amounts={"calories": _resolved(350.0)})])

    assert entries_for("2026-12-03", path=diary) == []


def test_entries_for_a_day_returns_only_that_days_entries(tmp_path):
    diary = _write(
        tmp_path / "diary.json",
        [
            _entry("2026-12-02", "breakfast", food="usda:169098",
                   amounts={"calories": _resolved(300.0, "kcal", source_id="169098")}),
            _entry("2026-12-02", "lunch", food="usda:168893",
                   amounts={"calories": _resolved(350.0, "kcal", source_id="168893")}),
            _entry("2026-12-03", "dinner", food="usda:169098",
                   amounts={"calories": _resolved(500.0, "kcal", source_id="169098")}),
        ],
    )

    assert [entry.meal for entry in entries_for("2026-12-02", path=diary)] == ["breakfast", "lunch"]
    assert [entry.meal for entry in entries_for("2026-12-03", path=diary)] == ["dinner"]


def test_unknown_entries_are_carried_through_with_the_unknown_flag(tmp_path):
    diary = _write(
        tmp_path / "diary.json",
        [
            _entry(
                "2026-12-03",
                "lunch",
                food="usda:168893",
                unresolved=Unresolved(
                    reason="nutrient_not_reported",
                    detail="No composition for that food; give a food or a recipe.",
                ),
            ),
            _entry(
                "2026-12-03",
                "dinner",
                food="usda:169098",
                amounts={"calories": _resolved(500.0, "kcal", source_id="169098")},
            ),
        ],
    )

    got = entries_for("2026-12-03", path=diary)

    assert [entry.meal for entry in got] == ["lunch", "dinner"]
    assert got[0].unknown is True
    assert got[0].resolved is False
    assert got[1].unknown is False
    assert got[1].resolved is True


def test_entries_for_defaults_to_today(tmp_path):
    today = date.today().isoformat()
    diary = _write(tmp_path / "diary.json", [_entry(today, "lunch", amounts={"calories": _resolved(400.0)})])

    assert [entry.meal for entry in entries_for(path=diary)] == ["lunch"]
    assert entries_for("2020-01-01", path=diary) == []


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


def test_the_daily_total_of_an_empty_day_is_an_explicit_unknown():
    total = daily_total("2026-12-03", [])

    assert total.date == "2026-12-03"
    assert total.entry_count == 0
    assert total.unresolved_count == 0
    assert total.meals == {}
    for nutrient in DAILY_NUTRIENTS:
        day_total = total.totals[nutrient]
        assert isinstance(day_total.outcome, Unresolved)
        assert day_total.value is None
        assert day_total.outcome.reason == "no_entries"
        assert day_total.partial_value is None


def test_the_daily_total_computes_over_the_diary_read_path(tmp_path):
    diary = _write(
        tmp_path / "diary.json",
        [
            _macro_entry("2026-12-03", "breakfast", "usda:169098", calories=300.0, protein=18.0, carbs=30.0, fat=10.0),
            _macro_entry("2026-12-03", "lunch", "usda:168893", calories=500.0, protein=30.0, carbs=50.0, fat=15.0),
        ],
    )

    total = daily_total("2026-12-03", entries_for("2026-12-03", path=diary))

    assert total.entry_count == 2
    assert total.unresolved_count == 0
    assert total.totals["calories"].value == pytest.approx(800.0)
    assert total.totals["protein"].value == pytest.approx(48.0)
    assert total.totals["carbs"].value == pytest.approx(80.0)
    assert total.totals["fat"].value == pytest.approx(25.0)


def test_the_daily_total_sums_the_key_macros_of_known_entries():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=300.0, protein=18.0, carbs=30.0, fat=10.0),
        _macro_entry(day, "lunch", "usda:168893", calories=500.0, protein=30.0, carbs=50.0, fat=15.0),
    ]

    total = daily_total(day, entries)

    assert total.entry_count == 2
    assert total.unresolved_count == 0
    assert list(total.meals) == ["breakfast", "lunch"]

    calories = total.totals["calories"]
    assert isinstance(calories.outcome, Resolved)
    assert calories.value == pytest.approx(800.0)
    assert calories.completeness == pytest.approx(1.0)
    assert calories.outcome.provenance.source == "internal"
    assert calories.outcome.provenance.source_id == "calc(usda:168893,usda:169098)"
    assert calories.outcome.provenance.method == "calculated"

    assert total.totals["protein"].value == pytest.approx(48.0)
    assert total.totals["carbs"].value == pytest.approx(80.0)
    assert total.totals["fat"].value == pytest.approx(25.0)


def test_the_daily_total_never_sums_an_unknown_entry_as_zero():
    day = "2026-12-03"
    entries = [
        _entry(
            day,
            "lunch",
            food="usda:168893",
            unresolved=Unresolved(
                reason="nutrient_not_reported",
                detail="No composition for that food; give a food or a recipe.",
            ),
        ),
        _entry(
            day,
            "dinner",
            food="usda:169098",
            amounts={"calories": _resolved(500.0, "kcal", source_id="169098")},
        ),
    ]

    total = daily_total(day, entries)

    assert total.entry_count == 2
    assert total.unresolved_count == 1
    assert list(total.meals) == ["lunch", "dinner"]
    assert total.meals["lunch"].unresolved_count == 1
    assert total.meals["dinner"].unresolved_count == 0

    calories = total.totals["calories"]
    assert isinstance(calories.outcome, Unresolved)
    assert calories.value is None, "an unknown day must not present a (biased-low) number"
    assert calories.outcome.reason == "incomplete"
    assert calories.partial_value == pytest.approx(500.0)
    assert calories.missing == ("lunch:usda:168893",)


def test_the_per_meal_breakdown_sums_to_the_day_total():
    day = "2026-12-03"
    entries = [
        _macro_entry(day, "breakfast", "usda:169098", calories=300.0, protein=18.0, carbs=30.0, fat=10.0),
        _macro_entry(day, "lunch", "usda:168893", calories=500.0, protein=30.0, carbs=50.0, fat=15.0),
    ]

    total = daily_total(day, entries)

    assert set(total.meals) == {"breakfast", "lunch"}
    breakdown = {meal: meal_total for meal, meal_total in total.meals.items()}
    assert sum(meal_total.totals["calories"].value for meal_total in breakdown.values()) == pytest.approx(
        total.totals["calories"].value
    )
    for meal_total in breakdown.values():
        assert isinstance(meal_total.totals["calories"].outcome, Resolved)
        assert meal_total.unresolved_count == 0


def test_the_daily_total_only_totals_the_day_it_is_given():
    entries = [
        _macro_entry("2026-12-02", "dinner", "usda:169098", calories=999.0, protein=5.0, carbs=6.0, fat=3.0),
        _macro_entry("2026-12-03", "lunch", "usda:168893", calories=400.0, protein=20.0, carbs=40.0, fat=12.0),
    ]

    total = daily_total("2026-12-03", entries)

    assert total.entry_count == 1
    assert total.totals["calories"].value == pytest.approx(400.0)


# ---------------------------------------------------------------------------
# The write surface: CHECK-constrained source and the single writer path.
# ---------------------------------------------------------------------------

#: Sources that exist in no host's vocabulary — yet must be refused loudly.
BAD_SOURCES = ("recommender", "planned")


def test_check_constraint_rejects_sources_outside_the_vocabulary(tmp_path):
    """A raw connection (bypassing the module) cannot write a bad source."""
    path = str(tmp_path / "diary.sqlite")
    conn = init_db(path)
    conn.close()

    raw = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO entries VALUES "
                "('2026-01-01','lunch',300,'x','recommender','2026-01-01T00:00:00')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO entries VALUES "
                "('2026-01-01','lunch',300,'x','planned','2026-01-01T00:00:00')"
            )
    finally:
        raw.close()


def test_add_entry_rejects_source_outside_the_vocabulary_before_sql(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    for bad in BAD_SOURCES:
        with pytest.raises(ValueError):
            add_entry(conn, "2026-01-01", "lunch", 300, "x", source=bad)
    # The refusal must happen before any SQL runs, so nothing was written.
    assert get_entries(conn) == []


def test_add_entry_defaults_to_manual_and_stamps_created_at(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, "2026-01-01", "lunch", 300, "mom cooked")
    rows = get_entries(conn, date="2026-01-01", meal="lunch")
    assert len(rows) == 1
    assert rows[0]["source"] == "manual"
    assert rows[0]["created_at"]


def test_add_imported_stamps_the_imported_source(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_imported(conn, "2026-01-01", "lunch", 300, "recipe: 300 kcal")
    rows = get_entries(conn, date="2026-01-01", meal="lunch")
    assert len(rows) == 1
    assert rows[0]["source"] == "imported"
    assert rows[0]["created_at"]


def test_module_exposes_no_generic_write_helpers():
    for name in ("add_entry", "add_imported", "init_db"):
        assert name in store.__all__
    generic = ("insert", "update", "exec", "execute", "executemany", "replace", "upsert", "delete")
    assert not (set(store.__all__) & set(generic))
    for name in generic:
        assert not hasattr(store, name), f"foodcore.store must not expose {name!r}"
