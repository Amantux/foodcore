"""The diary store: the JSON day read path, the CHECK-constrained source, and
the single writer path."""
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
    get_top_used,
    init_db,
    pin_entry,
    record_use,
    unpin_entry,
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


# --- the pin ops: pinned_at on the last_used roll ---------------------------


def _pinned_at(conn, user_id: str, entry: str):
    """The ``pinned_at`` of one user's roll row for ``entry`` (tests use
    entries unique per user, so the meal slot need not be named)."""
    row = conn.execute(
        "SELECT pinned_at FROM last_used WHERE user_id = ? AND entry = ?",
        (user_id, entry),
    ).fetchone()
    assert row is not None
    return row["pinned_at"]


def test_init_db_migrates_a_pre_migration_last_used_and_is_idempotent(tmp_path):
    """A database written before ``pinned_at`` existed migrates in place: the
    column arrives, the old rows survive untouched, and a second open of the
    same file changes nothing."""
    path = str(tmp_path / "diary.sqlite")
    # A last_used table exactly as the pre-pinned_at schema declared it,
    # with one row of data a migration must not lose.
    legacy = sqlite3.connect(path)
    legacy.execute(
        "CREATE TABLE last_used ("
        "user_id TEXT NOT NULL, entry TEXT NOT NULL, meal TEXT NOT NULL, "
        "kcal REAL NOT NULL, last_used_at TEXT NOT NULL, use_count INTEGER NOT NULL, "
        "PRIMARY KEY (user_id, entry, meal));"
    )
    legacy.execute(
        "INSERT INTO last_used (user_id, entry, meal, kcal, last_used_at, use_count) "
        "VALUES ('user-a', 'oats', 'breakfast', 300.0, '2025-12-31T07:00:00', 4)"
    )
    legacy.commit()
    legacy.close()

    conn = init_db(path)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(last_used)")}
    assert "pinned_at" in columns
    rows = conn.execute(
        "SELECT entry, kcal, last_used_at, use_count, pinned_at FROM last_used"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["entry"] == "oats"
    assert rows[0]["kcal"] == 300.0
    assert rows[0]["last_used_at"] == "2025-12-31T07:00:00"
    assert rows[0]["use_count"] == 4
    assert rows[0]["pinned_at"] is None  # the migrated column starts NULL
    # The migrated database is a fully working one, entries table included.
    add_entry(conn, "user-a", "2026-01-01", "lunch", "soup", 200, "leftover")
    assert len(get_entries(conn, "user-a", date="2026-01-01")) == 1
    conn.close()

    # Second open of the same file: the guard skips the ALTER, data stands.
    conn = init_db(path)
    rows = conn.execute("SELECT entry, use_count, pinned_at FROM last_used").fetchall()
    assert len(rows) == 1
    assert rows[0]["use_count"] == 4
    assert rows[0]["pinned_at"] is None
    assert len(get_entries(conn, "user-a", date="2026-01-01")) == 1


def test_pin_entry_stamps_pinned_at_and_unpin_entry_clears_it(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:00:00")

    pin_entry(conn, "user-a", "oats", "breakfast", at="2026-01-02T09:00:00")
    assert _pinned_at(conn, "user-a", "oats") == "2026-01-02T09:00:00"

    unpin_entry(conn, "user-a", "oats", "breakfast")
    assert _pinned_at(conn, "user-a", "oats") is None

    # With no injectable moment, the pin stamps the wall clock like record_use.
    pin_entry(conn, "user-a", "oats", "breakfast")
    assert _pinned_at(conn, "user-a", "oats")


# Mutation-checked 2026-12-22: ledger row #39 (idea 349) — make pin_entry
# insert a row instead of raising on an unknown slot and the refusal vanishes;
# this goes red.
def test_pin_entry_rejects_an_entry_that_was_never_used(tmp_path):
    """A pin marks past use: an entry (or meal slot) with no roll row is
    refused with a ValueError, and the refusal creates nothing."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:00:00")

    with pytest.raises(ValueError):
        pin_entry(conn, "user-a", "soup", "dinner")
    # The right entry under the wrong meal is a different slot — also refused.
    with pytest.raises(ValueError):
        pin_entry(conn, "user-a", "oats", "lunch")

    rows = conn.execute("SELECT entry FROM last_used").fetchall()
    assert [row["entry"] for row in rows] == ["oats"]


def test_re_pinning_moves_the_stamp(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:00:00")

    pin_entry(conn, "user-a", "oats", "breakfast", at="2026-01-02T09:00:00")
    pin_entry(conn, "user-a", "oats", "breakfast", at="2026-01-03T09:00:00")

    assert _pinned_at(conn, "user-a", "oats") == "2026-01-03T09:00:00"
    assert conn.execute("SELECT COUNT(*) AS n FROM last_used").fetchone()["n"] == 1


# Mutation-checked 2026-12-22: ledger row #39 (idea 349) — widen pin_entry's
# WHERE clause past user_id and another user's row for the same entry gets
# stamped; this goes red.
def test_pin_and_unpin_never_touch_another_users_rows(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "eggs", "breakfast", 150, at="2026-01-01T07:00:00")
    record_use(conn, "user-b", "eggs", "breakfast", 150, at="2026-01-01T07:00:00")

    pin_entry(conn, "user-a", "eggs", "breakfast", at="2026-01-02T09:00:00")
    assert _pinned_at(conn, "user-a", "eggs") == "2026-01-02T09:00:00"
    assert _pinned_at(conn, "user-b", "eggs") is None

    unpin_entry(conn, "user-a", "eggs", "breakfast")
    assert _pinned_at(conn, "user-a", "eggs") is None
    assert _pinned_at(conn, "user-b", "eggs") is None

    # The refusal is scoped too: user-c never used eggs even though the other
    # two users did.
    with pytest.raises(ValueError):
        pin_entry(conn, "user-c", "eggs", "breakfast")


def test_unpin_entry_is_a_no_op_on_unpinned_or_missing_rows(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:00:00")

    unpin_entry(conn, "user-a", "oats", "breakfast")  # never pinned
    unpin_entry(conn, "user-a", "soup", "dinner")  # never used
    unpin_entry(conn, "user-a", "oats", "breakfast")  # still not pinned

    rows = conn.execute("SELECT entry, pinned_at FROM last_used").fetchall()
    assert [(row["entry"], row["pinned_at"]) for row in rows] == [("oats", None)]


# --- pins in the ranking: get_top_used honours pinned_at -------------------


# Mutation-checked 2026-12-22: ledger row #39 (idea 349) — drop the
# ``(pinned_at IS NULL)`` term from get_top_used's ORDER BY and the pinned
# entry sinks back to its recency rank; this goes red.
def test_a_pinned_entry_leads_the_top_used_regardless_of_recency(tmp_path):
    """The pin lifts an older entry over the more recently used ones: on
    recency alone the order would be eggs, soup, oats."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:00:00")
    record_use(conn, "user-a", "soup", "dinner", 200, at="2026-01-02T18:00:00")
    record_use(conn, "user-a", "eggs", "lunch", 150, at="2026-01-03T12:00:00")

    assert [row["entry"] for row in get_top_used(conn, "user-a")] == [
        "eggs", "soup", "oats",
    ]

    pin_entry(conn, "user-a", "oats", "breakfast", at="2026-01-04T08:00:00")

    assert [row["entry"] for row in get_top_used(conn, "user-a")] == [
        "oats", "eggs", "soup",
    ]


def test_the_most_recently_pinned_entry_leads_the_pinned_group(tmp_path):
    """Two pins order by their stamps, not by recency of use: soup was the
    more recently used entry, but oats carries the newer pin."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "soup", "dinner", 200, at="2026-01-02T18:00:00")
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:00:00")

    pin_entry(conn, "user-a", "soup", "dinner", at="2026-01-03T09:00:00")
    pin_entry(conn, "user-a", "oats", "breakfast", at="2026-01-04T09:00:00")

    assert [row["entry"] for row in get_top_used(conn, "user-a")] == ["oats", "soup"]


def test_unpinning_restores_the_pure_recency_order(tmp_path):
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, "user-a", "oats", "breakfast", 300, at="2026-01-01T07:00:00")
    record_use(conn, "user-a", "eggs", "lunch", 150, at="2026-01-03T12:00:00")

    pin_entry(conn, "user-a", "oats", "breakfast", at="2026-01-04T08:00:00")
    assert [row["entry"] for row in get_top_used(conn, "user-a")] == ["oats", "eggs"]

    unpin_entry(conn, "user-a", "oats", "breakfast")

    assert [row["entry"] for row in get_top_used(conn, "user-a")] == ["eggs", "oats"]


def test_pinned_rows_consume_the_limit_slots(tmp_path):
    """Pins share the window: a pinned row takes a slot like any other, and
    the entry recency would have dropped is what falls off the end."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    for index, entry in enumerate(
        ["eggs", "oats", "toast", "fruit", "coffee", "soup"], start=1
    ):
        record_use(conn, "user-a", entry, "meal", 100, at=f"2026-01-0{index}T08:00:00")

    # Recency alone: soup, coffee, fruit, toast, oats — eggs falls off.
    assert [row["entry"] for row in get_top_used(conn, "user-a")] == [
        "soup", "coffee", "fruit", "toast", "oats",
    ]

    pin_entry(conn, "user-a", "eggs", "meal", at="2026-01-07T08:00:00")

    top = get_top_used(conn, "user-a")
    assert len(top) == 5
    assert [row["entry"] for row in top] == [
        "eggs", "soup", "coffee", "fruit", "toast",
    ]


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
