"""The diary store: the JSON day read path, the CHECK-constrained source, and
the single writer path."""
import json
import sqlite3
from dataclasses import replace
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
    get_goal,
    get_top_used,
    init_db,
    record_use,
    set_goal,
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

# --- the one-tap move (idea 418): the totals recompute across a changed day ---


def _moved(entries: list[Entry], moved: Entry, new_day: str) -> list[Entry]:
    """The diary's entries after ``moved`` has been one-tap-moved to ``new_day``.

    An ``Entry`` is frozen, so a move is a new Entry carrying the new date --
    the pure-layer shape of ``foodcore.diary.db.move_entry``, whose only write
    is the day column. Every aggregation downstream is recomputed from the
    entries, so this is what the read path sees after the move.
    """
    return [replace(entry, date=new_day) if entry is moved else entry
            for entry in entries]


def test_a_moved_entry_removes_from_the_old_day_totals_and_adds_to_the_new():
    old_day, new_day = "2026-12-02", "2026-12-03"
    keep = _macro_entry(old_day, "breakfast", "usda:169098",
                        calories=300.0, protein=18.0, carbs=30.0, fat=10.0)
    gone = _entry(
        old_day, "lunch", food="usda:168893",
        unresolved=Unresolved(
            reason="nutrient_not_reported",
            detail="No composition for that food; give a food or a recipe.",
        ),
    )
    entries = [keep, gone]

    # Before the move, both entries are counted on the day they are on, and
    # the unknown one forces the day's total to Unresolved, not a number.
    before = daily_total(old_day, entries)
    assert before.entry_count == 2
    assert before.unresolved_count == 1
    assert before.totals["calories"].value is None

    moved = _moved(entries, gone, new_day)

    # The day the entry left: entry_count, unresolved_count and the per-meal
    # breakdown all lose exactly the moved entry -- and with the unknown gone,
    # the old day can finally be totalled.
    departed = daily_total(old_day, moved)
    assert departed.entry_count == 1
    assert departed.unresolved_count == 0
    assert set(departed.meals) == {"breakfast"}
    assert departed.totals["calories"].value == pytest.approx(300.0)

    # The day it joined: the same numbers arrive, per meal and per day.
    joined = daily_total(new_day, moved)
    assert joined.entry_count == 1
    assert joined.unresolved_count == 1
    assert set(joined.meals) == {"lunch"}
    assert joined.meals["lunch"].entry_count == 1
    assert joined.meals["lunch"].unresolved_count == 1
    calories = joined.totals["calories"]
    assert isinstance(calories.outcome, Unresolved)
    assert calories.value is None, "the moved unknown still forces Unresolved, not zero"
    assert calories.outcome.reason == "incomplete"


def test_an_unresolved_entry_moves_exactly_like_a_resolved_one():
    old_day, new_day = "2026-12-02", "2026-12-03"
    resolved = _macro_entry(old_day, "lunch", "usda:168893",
                            calories=500.0, protein=30.0, carbs=50.0, fat=15.0)
    unknown = _entry(
        old_day, "lunch", food="usda:168893",
        unresolved=Unresolved(
            reason="nutrient_not_reported",
            detail="No composition for that food; give a food or a recipe.",
        ),
    )

    # The unknown flag follows the entry across the move...
    moved_unknown = _moved([unknown], unknown, new_day)[0]
    assert moved_unknown.unknown is True
    assert moved_unknown.resolved is False
    moved_resolved = _moved([resolved], resolved, new_day)[0]
    assert moved_resolved.unknown is False
    assert moved_resolved.resolved is True

    # ...and the move shifts the two days the same way for either kind: the
    # old day loses the entry and its meal slot, the new day gains both.
    for entry in (resolved, unknown):
        moved = _moved([entry], entry, new_day)
        assert daily_total(old_day, moved).entry_count == 0
        assert daily_total(old_day, moved).meals == {}
        joined = daily_total(new_day, moved)
        assert joined.entry_count == 1
        assert set(joined.meals) == {"lunch"}
        assert joined.meals["lunch"].entry_count == 1

    # What the flag decides is only the joined day's nutrient total: the
    # unknown forces Unresolved rather than a zero standing in for the gap...
    joined_unknown = daily_total(new_day, _moved([unknown], unknown, new_day))
    assert joined_unknown.unresolved_count == 1
    calories = joined_unknown.totals["calories"]
    assert isinstance(calories.outcome, Unresolved)
    assert calories.value is None
    # ...while the resolved entry's move brings its number with it.
    joined_resolved = daily_total(new_day, _moved([resolved], resolved, new_day))
    assert joined_resolved.unresolved_count == 0
    assert joined_resolved.totals["calories"].value == pytest.approx(500.0)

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


# --- the daily goal: one row per user, a setting and not a derived fact ---


def test_a_goal_set_with_set_goal_comes_back_from_get_goal(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    set_goal(conn, USER, 2000)

    assert get_goal(conn, USER) == 2000


def test_get_goal_returns_none_until_a_goal_is_set(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))

    assert get_goal(conn, USER) is None


def test_setting_a_goal_twice_keeps_one_row_with_the_latest_value(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    set_goal(conn, USER, 2000)
    set_goal(conn, USER, 1800)

    assert get_goal(conn, USER) == 1800
    rows = conn.execute(
        "SELECT user_id FROM goals WHERE user_id = ?", (USER,)
    ).fetchall()
    assert len(rows) == 1


def test_the_goal_is_scoped_to_one_user(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    set_goal(conn, "user-a", 2000)
    set_goal(conn, "user-b", 1500)

    assert get_goal(conn, "user-a") == 2000
    assert get_goal(conn, "user-b") == 1500
    assert get_goal(conn, "user-c") is None


def test_the_schema_refuses_a_non_positive_goal(tmp_path):
    """The CHECK constraint is the hard boundary: zero and below are refused."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    for bad in (0, -1):
        with pytest.raises(sqlite3.IntegrityError):
            set_goal(conn, USER, bad)
    # A refused goal is not a half-written one.
    assert get_goal(conn, USER) is None


def test_init_db_creates_an_empty_goals_table_on_a_fresh_database(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))

    assert conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 0


def test_an_existing_database_gains_the_goals_table_with_its_rows_untouched(tmp_path):
    """A diary written before goals existed: the table is added, the rows stay."""
    path = str(tmp_path / "diary.sqlite")
    conn = init_db(path)
    # The shape a database predating the goals table has: entries and last_used
    # with rows, and no goals table.
    conn.execute("DROP TABLE goals")
    conn.commit()
    add_entry(conn, USER, "2026-01-01", "lunch", "2 eggs + toast", 300, "mom cooked")
    record_use(conn, USER, "2 eggs + toast", "breakfast", 350, at="2026-01-01T08:00:00")
    conn.close()

    conn = init_db(path)
    rows = get_entries(conn, USER, date="2026-01-01", meal="lunch")
    assert [row["entry"] for row in rows] == ["2 eggs + toast"]
    top = get_top_used(conn, USER)
    assert [row["entry"] for row in top] == ["2 eggs + toast"]
    assert top[0]["use_count"] == 1

    assert get_goal(conn, USER) is None
    set_goal(conn, USER, 2000)
    assert get_goal(conn, USER) == 2000
