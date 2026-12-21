"""The diary store: the JSON day read path, the CHECK-constrained source, and
the single writer path."""
import json
import sqlite3
from datetime import date, timedelta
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
    get_top_used,
    init_db,
    record_use,
    week_total,
)

# --- the read path: one ISO-8601 day of entries, and the honest daily total ---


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


# --- the weekly digest: seven days composed from the daily card primitives ---

#: The seven days ending at 2026-12-03 (inclusive) — the window
#: ``week_total(entries, end_day="2026-12-03")`` totals.
WEEK_DAYS = (
    "2026-11-27",
    "2026-11-28",
    "2026-11-29",
    "2026-11-30",
    "2026-12-01",
    "2026-12-02",
    "2026-12-03",
)


def _week_entries(calories=400.0):
    """One fully-known macro entry for each of the seven days."""
    return [
        _macro_entry(
            day, "lunch", "usda:168893",
            calories=calories, protein=20.0, carbs=50.0, fat=10.0,
        )
        for day in WEEK_DAYS
    ]


def test_a_fully_known_week_sums_each_nutrient_across_the_seven_days():
    entries = [
        _macro_entry(
            day, "lunch", "usda:168893",
            calories=300.0 + 100.0 * index, protein=20.0, carbs=50.0, fat=10.0,
        )
        for index, day in enumerate(WEEK_DAYS)
    ]

    week = week_total(entries, end_day="2026-12-03")

    assert week.start == "2026-11-27"
    assert week.end == "2026-12-03"
    # Exactly seven days, oldest first.
    assert len(week.days) == 7
    assert [day.date for day in week.days] == list(WEEK_DAYS)

    # The week aggregate is a DailyTotal over the range, with no meal breakdown.
    assert week.total.date == "2026-11-27..2026-12-03"
    assert week.total.meals == {}
    assert week.total.entry_count == 7
    assert week.total.unresolved_count == 0

    # 300+400+...+900 = 4200 kcal; the macros are 20/50/10 every day.
    calories = week.total.totals["calories"]
    assert isinstance(calories.outcome, Resolved)
    assert calories.value == pytest.approx(4200.0)
    assert calories.completeness == pytest.approx(1.0)
    assert calories.contributors == WEEK_DAYS
    assert calories.missing == ()
    # The week sum's provenance is derived from the day totals' the same way a
    # daily sum's is derived from its entries': internal, calc(...) composite,
    # calculated method, mean confidence.
    assert calories.outcome.provenance.source == "internal"
    assert calories.outcome.provenance.source_id == "calc(internal:calc(usda:168893))"
    assert calories.outcome.provenance.method == "calculated"

    assert week.total.totals["protein"].value == pytest.approx(140.0)
    assert week.total.totals["carbs"].value == pytest.approx(350.0)
    assert week.total.totals["fat"].value == pytest.approx(70.0)


def test_a_week_with_one_unknown_day_is_never_summed_as_if_complete():
    entries = _week_entries()
    # One day carries an unknown entry on top of a known one: that day is only
    # 50% covered — below the daily threshold — so the day itself is unknown.
    entries.append(
        _entry(
            "2026-12-01",
            "dinner",
            food="usda:169098",
            unresolved=Unresolved(
                reason="nutrient_not_reported",
                detail="No composition for that food; give a food or a recipe.",
            ),
        )
    )

    week = week_total(entries, end_day="2026-12-03")

    # The six clean days still total cleanly...
    clean = [day for day in week.days if day.date != "2026-12-01"]
    assert len(clean) == 6
    assert all(day.totals["calories"].value == pytest.approx(400.0) for day in clean)
    # ...the mixed day is unknown for every nutrient...
    mixed = week.days[WEEK_DAYS.index("2026-12-01")]
    assert mixed.unresolved_count == 1
    assert all(mixed.totals[nutrient].value is None for nutrient in DAILY_NUTRIENTS)
    # ...and so is the week: the known days are never summed as if complete.
    for nutrient in DAILY_NUTRIENTS:
        total = week.total.totals[nutrient]
        assert isinstance(total.outcome, Unresolved), nutrient
        assert total.value is None, "a week with an unknown day must not present a number"
        assert total.outcome.reason == "incomplete"
        assert "2026-12-01" in total.outcome.detail
    assert week.total.totals["calories"].completeness == pytest.approx(6 / 7)
    # The known days' sum is carried as the biased-low diagnostic, not as the value.
    assert week.total.totals["calories"].partial_value == pytest.approx(2400.0)
    assert week.total.entry_count == 8
    assert week.total.unresolved_count == 1


def test_a_week_with_one_empty_day_is_unknown_for_every_nutrient():
    entries = [entry for entry in _week_entries() if entry.date != "2026-11-29"]

    week = week_total(entries, end_day="2026-12-03")

    # The empty day is the existing all-unknown day, reason and all.
    empty = week.days[WEEK_DAYS.index("2026-11-29")]
    assert empty.entry_count == 0
    assert all(
        empty.totals[nutrient].outcome.reason == "no_entries"
        for nutrient in DAILY_NUTRIENTS
    )
    # The week is unknown for every nutrient — never a sum of the six known
    # days as if the week were complete.
    for nutrient in DAILY_NUTRIENTS:
        total = week.total.totals[nutrient]
        assert isinstance(total.outcome, Unresolved), nutrient
        assert total.value is None
        assert total.outcome.reason == "incomplete"
        assert "2026-11-29" in total.outcome.detail
    assert week.total.totals["calories"].partial_value == pytest.approx(2400.0)


def test_an_all_empty_week_is_explicitly_unknown():
    week = week_total([], end_day="2026-12-03")

    assert len(week.days) == 7
    assert all(day.entry_count == 0 for day in week.days)
    # Every day is the existing all-unknown day...
    assert all(
        day.totals[nutrient].outcome.reason == "no_entries"
        for day in week.days
        for nutrient in DAILY_NUTRIENTS
    )
    # ...and the week says so too, nutrient by nutrient — never a zero.
    assert week.total.entry_count == 0
    assert week.total.unresolved_count == 0
    assert week.total.meals == {}
    for nutrient in DAILY_NUTRIENTS:
        total = week.total.totals[nutrient]
        assert isinstance(total.outcome, Unresolved), nutrient
        assert total.value is None
        assert total.outcome.reason == "no_entries"
        assert total.outcome.detail


def test_the_window_is_the_seven_days_ending_at_end_day_inclusive():
    entries = [
        # One day before the window opens and one day after it closes —
        # entries outside the window are ignored.
        _macro_entry("2026-11-26", "lunch", "usda:168893", calories=999.0, protein=5.0, carbs=6.0, fat=3.0),
        _macro_entry("2026-12-04", "lunch", "usda:168893", calories=999.0, protein=5.0, carbs=6.0, fat=3.0),
        # The window itself: 2026-11-27 .. 2026-12-03, both ends included.
        _macro_entry("2026-11-27", "lunch", "usda:168893", calories=300.0, protein=20.0, carbs=50.0, fat=10.0),
        _macro_entry("2026-12-03", "lunch", "usda:168893", calories=500.0, protein=30.0, carbs=40.0, fat=12.0),
    ]

    week = week_total(entries, end_day="2026-12-03")

    assert week.start == "2026-11-27"
    assert week.end == "2026-12-03"
    assert [day.date for day in week.days] == list(WEEK_DAYS)
    # Only the two in-window days are counted; the neighbours are ignored.
    assert week.total.entry_count == 2
    assert week.days[0].totals["calories"].value == pytest.approx(300.0)
    assert week.days[-1].totals["calories"].value == pytest.approx(500.0)
    # The five days with nothing logged are unknown, so the week is too.
    assert not week.total.totals["calories"].resolved


def test_week_total_defaults_to_the_seven_days_ending_today():
    today = date.today()
    entries = [
        _macro_entry(today.isoformat(), "lunch", "usda:168893", calories=400.0, protein=20.0, carbs=50.0, fat=10.0),
    ]

    week = week_total(entries)

    assert week.end == today.isoformat()
    assert week.start == (today - timedelta(days=6)).isoformat()
    assert len(week.days) == 7
    assert week.days[-1].date == today.isoformat()
    assert week.days[-1].totals["calories"].value == pytest.approx(400.0)


# --- the write surface: the CHECK-constrained source and the single writer path ---


#: Sources that exist in no host's vocabulary — yet must be refused loudly.
BAD_SOURCES = ("recommender", "planned")

#: The user the diary tests write under.
USER = "user-a"


def test_check_constraint_rejects_sources_outside_the_vocabulary(tmp_path):
    """A raw connection (bypassing the module) cannot write a bad source."""
    path = str(tmp_path / "diary.sqlite")
    conn = init_db(path)
    conn.close()

    raw = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO entries "
                "(user_id, date, meal, entry, kcal, note, source, created_at) "
                "VALUES ('user-a','2026-01-01','lunch','2 eggs + toast',300,'x',"
                "'recommender','2026-01-01T00:00:00')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO entries "
                "(user_id, date, meal, entry, kcal, note, source, created_at) "
                "VALUES ('user-a','2026-01-01','lunch','2 eggs + toast',300,'x',"
                "'planned','2026-01-01T00:00:00')"
            )
    finally:
        raw.close()


def test_add_entry_rejects_source_outside_the_vocabulary_before_sql(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    for bad in BAD_SOURCES:
        with pytest.raises(ValueError):
            add_entry(
                conn,
                USER,
                "2026-01-01",
                "lunch",
                "2 eggs + toast",
                300,
                "x",
                source=bad,
            )
    # The refusal must happen before any SQL runs, so nothing was written.
    assert get_entries(conn, USER) == []


def test_add_entry_defaults_to_manual_and_stamps_created_at(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 300, "mom cooked")
    rows = get_entries(conn, USER, date="2026-01-01", meal="lunch")
    assert len(rows) == 1
    assert rows[0]["source"] == "manual"
    assert rows[0]["created_at"]


def test_add_imported_stamps_the_imported_source(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_imported(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 300, "recipe: 300 kcal")
    rows = get_entries(conn, USER, date="2026-01-01", meal="lunch")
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


def test_record_use_counts_uses_and_stamps_the_last_used_at(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "2 eggs + toast", "breakfast", 350, at="2026-01-01T08:00:00")
    record_use(conn, "user-a", "2 eggs + toast", "breakfast", 350, at="2026-01-01T12:30:00")

    top = get_top_used(conn, "user-a")
    assert len(top) == 1
    assert top[0]["use_count"] == 2
    assert top[0]["last_used_at"] == "2026-01-01T12:30:00"
    assert top[0]["meal"] == "breakfast"
    assert top[0]["kcal"] == 350.0


def test_top_used_returns_the_most_recently_used_first(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "dinner", "dinner", 500, at="2026-01-01T18:00:00")
    record_use(conn, "user-a", "lunch", "lunch", 300, at="2026-01-01T12:00:00")

    top = get_top_used(conn, "user-a")
    assert [row["meal"] for row in top] == ["dinner", "lunch"]


def test_top_used_breaks_ties_by_recency(tmp_path):
    """Equal use counts tie — the more recently used entry ranks first."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:30:00")
    record_use(conn, "user-a", "eggs + toast", "breakfast", 150, at="2026-01-01T07:00:00")

    top = get_top_used(conn, "user-a")
    assert [row["entry"] for row in top] == ["oats", "eggs + toast"]


def test_top_used_returns_at_most_five_entries(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    for index, entry in enumerate(["eggs", "oats", "toast", "fruit", "coffee", "soup"], start=1):
        record_use(conn, "user-a", entry, "meal", 100, at=f"2026-01-0{index}T08:00:00")

    top = get_top_used(conn, "user-a")
    assert len(top) == 5
    assert [row["entry"] for row in top] == ["soup", "coffee", "fruit", "toast", "oats"]


def test_top_used_returns_fewer_than_limit_when_the_user_has_few(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "2 eggs + toast", "breakfast", 150, at="2026-01-01T07:00:00")

    top = get_top_used(conn, "user-a", limit=5)
    assert len(top) == 1
    assert top[0]["entry"] == "2 eggs + toast"


def test_top_used_is_scoped_to_one_user(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "eggs", "breakfast", 150, at="2026-01-01T07:00:00")
    record_use(conn, "user-b", "pizza", "dinner", 900, at="2026-01-01T19:00:00")

    assert [row["entry"] for row in get_top_used(conn, "user-a")] == ["eggs"]
    assert [row["entry"] for row in get_top_used(conn, "user-b")] == ["pizza"]


# --- the slot write: upsert on (day, meal-time, entry) --------------------


def test_first_write_to_a_slot_creates_the_row(tmp_path):
    """A write to a slot that has never been written creates it."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 300, "mom cooked")

    rows = get_entries(conn, USER, date="2026-01-01", meal="lunch")
    assert len(rows) == 1
    assert rows[0]["entry"] == "2 eggs + toast"
    assert rows[0]["kcal"] == 300.0
    assert rows[0]["source"] == "manual"
    assert rows[0]["created_at"]


def test_second_write_to_the_same_slot_replaces_the_prior_row(tmp_path):
    """Re-logging the same slot replaces the prior row — no duplicate."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 300, "mom cooked")
    add_entry(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 450, "mom cooked double")

    rows = get_entries(conn, USER, date="2026-01-01", meal="lunch")
    assert len(rows) == 1
    assert rows[0]["kcal"] == 450.0
    assert rows[0]["note"] == "mom cooked double"
    assert rows[0]["source"] == "manual"
    assert rows[0]["created_at"]


def test_a_different_meal_time_is_a_new_slot_and_creates_a_new_row(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 300, "mom cooked")
    add_entry(conn, USER, "2026-01-01", "dinner", "2 eggs + toast", 300, "mom cooked")

    rows = get_entries(conn, USER, date="2026-01-01")
    assert len(rows) == 2


def test_a_different_entry_is_a_new_slot_and_creates_a_new_row(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 300, "mom cooked")
    add_entry(conn, USER, "2026-01-01", "lunch", "oats", 300, "mom cooked")

    rows = get_entries(conn, USER, date="2026-01-01", meal="lunch")
    assert len(rows) == 2


def test_the_slot_write_is_scoped_to_one_user(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, "user-a", "2026-01-01", "lunch", "2 eggs + toast", 300, "mom cooked")
    add_entry(conn, "user-b", "2026-01-01", "lunch", "2 eggs + toast", 500, "dad cooked")

    assert len(get_entries(conn, "user-a", date="2026-01-01", meal="lunch")) == 1
    assert len(get_entries(conn, "user-b", date="2026-01-01", meal="lunch")) == 1
