"""The CLI, driven the way an operator drives it: build/inspect a dataset, then run the diary.

The USDA fixtures below are shaped like a FoodData Central CSV export but hold
invented ids and weights — they exercise the importer's structure, not USDA's
numbers, and nothing from them is ever shipped. (The REAL rows live in
`tests/fixtures/usda_fdc_sample` and are asserted in `test_usda.py`.)
"""
import json
import os
import re
from datetime import date, timedelta

import pytest

from foodcore import load_dataset, rule_version
from foodcore.cli import main
from foodcore.diary import db as diary_store
from foodcore.provenance import Provenance, Resolved, Unresolved
from foodcore.sources.usda import UsdaImportError, load_fdc_csv
from foodcore.store import Entry

VERSION = rule_version("convert")


def write_fdc_export(dirpath):
    dirpath.mkdir(parents=True, exist_ok=True)
    (dirpath / "food.csv").write_text(
        "fdc_id,data_type,description\n"
        "1001,foundation_food,\"Flour, wheat, white\"\n"
        "1002,branded_food,\"Tomatoes, canned\"\n"
    )
    (dirpath / "measure_unit.csv").write_text("id,name\n9,cups\n10,undetermined\n")
    (dirpath / "food_portion.csv").write_text(
        "id,fdc_id,amount,measure_unit_id,portion_description,modifier,gram_weight\n"
        "1,1001,1,9,,,125\n"
        "2,1001,2,9,,,250\n"            # 2 cups = 250 g -> 125 g per cup
        "3,1002,1,10,,,400\n"           # unnameable measure -> skipped
    )
    (dirpath / "nutrient.csv").write_text(
        "id,name,unit_name\n"
        "1008,Energy,KCAL\n"
        "1003,Protein,G\n"
        "9999,Fluoride,UG\n"          # unmapped -> reported, not dropped silently
    )
    (dirpath / "food_nutrient.csv").write_text(
        "fdc_id,nutrient_id,amount\n"
        "1001,1008,364\n"
        "1001,1003,10.3\n"
        "1001,9999,1.1\n"
        "1002,1008,\n"                # no amount -> omitted, so lookups say unknown
    )
    return dirpath


def rows(dirpath, **kwargs):
    export = load_fdc_csv(str(dirpath), version="April 2025",
                          retrieved="2025-04-01", **kwargs)
    foods, portions, nutrients = export.rows()
    return foods, portions, nutrients, export.stats


# --- the importer -------------------------------------------------------

def test_the_parser_reads_foods_portions_and_mapped_nutrients(tmp_path):
    foods, portions, nutrients, stats = rows(write_fdc_export(tmp_path))

    assert {f["key"] for f in foods} == {"usda:1001", "usda:1002"}
    assert {(p["measure"], p["grams"], p["amount"]) for p in portions} == {
        ("cup", 125.0, 1.0), ("cup", 250.0, 2.0)
    }
    assert {(n["nutrient"], n["per_100g"]) for n in nutrients} == {
        ("calories", 364.0), ("protein", 10.3)
    }
    assert stats.skipped_portions == 1


def test_a_portion_row_keeps_both_the_published_amount_and_its_weight(tmp_path):
    _, portions, _, _ = rows(write_fdc_export(tmp_path))

    # "2 cups = 250 g" is stored as published, not pre-divided: a reader must
    # be able to see what upstream said. `grams_per_unit` does the division, so
    # both source rows describe the same 125 g cup.
    dataset_rows = {(p["amount"], p["grams"]) for p in portions}
    assert dataset_rows == {(1.0, 125.0), (2.0, 250.0)}
    assert {p["grams"] / p["amount"] for p in portions} == {125.0}


def test_branded_values_are_declared_not_measured(tmp_path):
    write_fdc_export(tmp_path)
    (tmp_path / "food_portion.csv").write_text(
        "id,fdc_id,amount,measure_unit_id,portion_description,modifier,gram_weight\n"
        "1,1002,1,9,,,400\n"
    )

    _, portions, _, _ = rows(tmp_path)

    # A manufacturer's label is a weaker kind of evidence than a lab analysis,
    # and recording it as "measured" would erase that difference forever.
    assert [p["method"] for p in portions] == ["declared"]


def test_unmapped_nutrients_are_reported_not_silently_dropped(tmp_path):
    _, _, _, stats = rows(write_fdc_export(tmp_path))

    assert "Fluoride" in stats.unmapped_nutrients
    assert "Fluoride" in stats.report()


def test_a_nutrient_with_no_amount_is_omitted_so_lookups_say_unknown(tmp_path):
    _, _, nutrients, _ = rows(write_fdc_export(tmp_path))

    # Writing 0 here is the exact defect this package exists to prevent.
    assert not [n for n in nutrients if n["food_key"] == "usda:1002"]


def test_data_type_filter_limits_the_build(tmp_path):
    foods, _, _, _ = rows(write_fdc_export(tmp_path),
                          data_types=("foundation_food",))

    assert [f["key"] for f in foods] == ["usda:1001"]


def test_limit_stops_after_n_foods(tmp_path):
    foods, _, _, _ = rows(write_fdc_export(tmp_path), limit=1)

    assert len(foods) == 1


def test_a_directory_that_is_not_an_export_is_a_typed_error(tmp_path):
    with pytest.raises(UsdaImportError) as exc:
        load_fdc_csv(str(tmp_path))

    assert "food.csv" in str(exc.value)


# --- the CLI -----------------------------------------------------------

def test_build_usda_writes_a_loadable_dataset(tmp_path, capsys):
    export = write_fdc_export(tmp_path / "export")
    out = tmp_path / "fc.sqlite"

    code = main(["build-usda", "--fdc-dir", str(export), "--out", str(out),
                 "--dataset-version", "April 2025", "--retrieved", "2025-04-01"])

    assert code == 0
    assert "foods" in capsys.readouterr().out
    dataset = load_dataset(str(out))
    outcome = dataset.portion_grams("usda:1001", "cup", version=VERSION)
    assert outcome.value == 125.0
    assert outcome.provenance.license == "CC0-1.0"
    assert outcome.provenance.retrieved == "2025-04-01"


def test_build_usda_records_the_snapshot_in_the_registry(tmp_path):
    export = write_fdc_export(tmp_path / "export")
    out = tmp_path / "fc.sqlite"
    main(["build-usda", "--fdc-dir", str(export), "--out", str(out),
          "--dataset-version", "April 2025"])

    record = load_dataset(str(out)).sources[0]

    assert (record.provider, record.dataset_version) == ("usda", "April 2025")
    assert record.license == "CC0-1.0"
    # The skip/unmapped report is kept with the snapshot, so months later a
    # host can see what this dataset does NOT contain.
    assert "Fluoride" in record.notes


def test_build_usda_on_a_bad_directory_exits_nonzero_with_a_message(tmp_path, capsys):
    code = main(["build-usda", "--fdc-dir", str(tmp_path), "--out",
                 str(tmp_path / "x.sqlite"), "--dataset-version", "v1"])

    assert code == 1
    assert "foodcore:" in capsys.readouterr().err


def test_build_usda_on_a_bad_directory_writes_no_dataset(tmp_path):
    out = tmp_path / "x.sqlite"

    main(["build-usda", "--fdc-dir", str(tmp_path), "--out", str(out),
          "--dataset-version", "v1"])

    assert not out.exists()
    assert list(tmp_path.iterdir()) == []


def test_an_unwritable_out_path_is_a_curated_message_not_a_traceback(
    tmp_path, capsys
):
    """MUTATION GUARD for the CLI's error boundary.

    The parse half was inside a `try` and the STORAGE half was not, so a
    `--out` under a non-existent directory printed a raw
    `sqlite3.OperationalError` traceback — in a function whose own comment
    promises "not a raw traceback". A malformed row escaped the same way,
    printing the whole row.
    """
    export = write_fdc_export(tmp_path / "export")

    code = main(["build-usda", "--fdc-dir", str(export),
                 "--out", str(tmp_path / "no_such_dir" / "fc.sqlite"),
                 "--dataset-version", "v1"])

    err = capsys.readouterr().err
    assert code == 1
    assert err.startswith("foodcore:")
    assert "Traceback" not in err
    assert "sqlite3" not in err.lower()


def test_the_build_says_so_when_rows_collapse_on_a_primary_key(tmp_path, capsys):
    """Two portion rows sharing every key column but `grams`.

    The writer counts what landed, so the operator is told the parsed count and
    the stored count differ. Printing two numbers and hoping somebody compares
    them is how 8 missing portion weights go unnoticed.
    """
    export = write_fdc_export(tmp_path / "export")
    (export / "food_portion.csv").write_text(
        "id,fdc_id,amount,measure_unit_id,portion_description,modifier,gram_weight\n"
        "dup,1001,1,9,,,125\n"
        "dup,1001,1,9,,,160\n"
    )

    code = main(["build-usda", "--fdc-dir", str(export),
                 "--out", str(tmp_path / "fc.sqlite"),
                 "--dataset-version", "v1"])

    assert code == 0
    assert "collapsed on a primary key" in capsys.readouterr().err


def test_info_describes_the_bundled_fallback_as_minimal(monkeypatch, capsys):
    from foodcore.datasets import DATASET_ENV_VAR

    monkeypatch.delenv(DATASET_ENV_VAR, raising=False)

    assert main(["info"]) == 0
    out = capsys.readouterr().out
    assert "bundled minimal dataset" in out
    assert "NOTE:" in out


def test_info_on_a_built_dataset_lists_its_sources(tmp_path, capsys):
    export = write_fdc_export(tmp_path / "export")
    out = tmp_path / "fc.sqlite"
    main(["build-usda", "--fdc-dir", str(export), "--out", str(out),
          "--dataset-version", "April 2025"])

    main(["info", "--dataset", str(out)])

    printed = capsys.readouterr().out
    assert "usda April 2025" in printed
    assert "CC0-1.0" in printed


def test_info_on_a_missing_dataset_exits_nonzero(tmp_path, capsys):
    code = main(["info", "--dataset", str(tmp_path / "absent.sqlite")])

    assert code == 1
    assert "absent.sqlite" in capsys.readouterr().err


# --- the diary CLI --------------------------------------------------------

DIARY_FIXTURE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "fixtures", "sample.csv"
)


def diary_db(tmp_path) -> str:
    """A throwaway diary store file, so the CLI is driven like an operator."""
    return str(tmp_path / "diary.db")


def test_diary_list_groups_by_day_and_sums_the_kcal_total(tmp_path, capsys):
    db = diary_db(tmp_path)
    assert main(["diary", "add", "Breakfast", "--kcal", "300", "--when", "2026-11-25T08:30:00", "--db", db]) == 0
    assert main(["diary", "add", "Dinner", "--kcal", "600", "--when", "2026-11-25T19:00:00", "--db", db]) == 0

    capsys.readouterr()  # the add commands reported their entry ids
    assert main(["diary", "list", "--db", db]) == 0
    out = capsys.readouterr().out
    # Grouped under the day, entries newest-first within it, one total per day.
    assert out.splitlines()[0] == "2026-11-25"
    assert "Breakfast" in out
    assert "Dinner" in out
    assert "total: 900" in out


def test_diary_list_is_newest_first_and_groups_by_day(tmp_path, capsys):
    db = diary_db(tmp_path)
    main(["diary", "add", "Lunch", "--kcal", "500", "--when", "2026-11-24T12:00:00", "--db", db])
    main(["diary", "add", "Dinner", "--kcal", "700", "--when", "2026-11-25T19:00:00", "--db", db])

    assert main(["diary", "list", "--db", db]) == 0
    out = capsys.readouterr().out
    assert out.index("2026-11-25") < out.index("2026-11-24")
    assert out.index("Dinner") < out.index("Lunch")


def test_diary_add_edit_delete_cycle_on_a_temp_db(tmp_path, capsys):
    db = diary_db(tmp_path)
    assert main(["diary", "add", "Dinner", "--kcal", "600", "--db", db]) == 0

    entry = diary_store.get_entry(1, db=db)
    assert entry is not None
    assert entry["kind"] == "food"
    assert entry["when"]

    assert main(["diary", "edit", "1", "--kcal", "650", "--db", db]) == 0
    assert diary_store.get_entry(1, db=db)["kcal"] == 650.0

    assert main(["diary", "list", "--db", db]) == 0
    assert "650" in capsys.readouterr().out

    assert main(["diary", "delete", "1", "--db", db]) == 0
    capsys.readouterr()  # the delete reported on stdout
    assert main(["diary", "list", "--db", db]) == 0
    assert capsys.readouterr().out == ""


def test_diary_import_then_list_uses_the_committed_fixture(tmp_path, capsys):
    db = diary_db(tmp_path)
    assert main(["diary", "import", DIARY_FIXTURE, "--db", db]) == 0
    assert main(["diary", "list", "--db", db]) == 0
    out = capsys.readouterr().out
    # Newest day first, and the all-NULL kcal day computes a total of 0.
    assert "2026-11-27" in out
    assert "Herbal tea" in out
    assert "total: 0" in out


# --- the diary week CLI ----------------------------------------------------
#
# `diary week` reads the card-stack JSON day diary (foodcore.store's read
# path), NOT the SQLite log the other diary subcommands use, so these tests
# seed the JSON file the way tests/test_store.py's read-path tests seed
# entries_for/load_entries.

#: One rendered day line: "2026-12-03: 1 entry, 400 kcal".
DAY_LINE = re.compile(r"^\d{4}-\d{2}-\d{2}: ")


def _resolved(value: float, unit: str) -> Resolved:
    return Resolved(
        value=value,
        unit=unit,
        provenance=Provenance(
            source="usda",
            source_id="168893",
            retrieved="2026-01-01",
            method="measured",
            version="nutrition/1",
            confidence=0.95,
            license="CC0-1.0",
        ),
    )


def _macro_day(day: str, calories: float) -> Entry:
    """One fully-known entry: calories plus the three macronutrients."""
    return Entry(
        date=day,
        meal="lunch",
        food="usda:168893",
        amounts={
            "calories": _resolved(calories, "kcal"),
            "protein": _resolved(20.0, "g"),
            "carbs": _resolved(50.0, "g"),
            "fat": _resolved(10.0, "g"),
        },
    )


def _unknown_entry(day: str) -> Entry:
    """One entry whose nutrition is explicitly unknown — the honest case."""
    return Entry(
        date=day,
        meal="dinner",
        food="usda:169098",
        amounts={},
        unresolved=Unresolved(
            reason="nutrient_not_reported",
            detail="No composition for that food; give a food or a recipe.",
        ),
    )


def _write_json_diary(path, entries: list[Entry]) -> None:
    path.write_text(json.dumps([entry.to_dict() for entry in entries]), encoding="utf-8")


def _seven_days_ending_today() -> list[str]:
    today = date.today()
    return [(today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]


def test_diary_week_prints_the_seven_day_card_over_a_seeded_json_diary(tmp_path, capsys):
    days = _seven_days_ending_today()
    diary = tmp_path / "diary.json"
    _write_json_diary(diary, [_macro_day(day, 400.0) for day in days])

    assert main(["diary", "week", "--db", str(diary)]) == 0

    out = capsys.readouterr().out
    assert out.splitlines() == [
        f"week: {days[0]}..{days[-1]}",
        *(f"{day}: 1 entry, 400 kcal" for day in days),
        "",
        "calories: 2800 kcal",
        "protein: 140 g",
        "carbs: 350 g",
        "fat: 70 g",
    ]


def test_diary_week_excludes_a_day_eight_days_before_today(tmp_path, capsys):
    days = _seven_days_ending_today()
    outside = (date.today() - timedelta(days=8)).isoformat()
    diary = tmp_path / "diary.json"
    _write_json_diary(
        diary, [_macro_day(day, 400.0) for day in days] + [_macro_day(outside, 9999.0)]
    )

    assert main(["diary", "week", "--db", str(diary)]) == 0

    out = capsys.readouterr().out
    day_lines = [line for line in out.splitlines() if DAY_LINE.match(line)]
    # Exactly the seven day lines of the window — the older day is out.
    assert len(day_lines) == 7
    assert outside not in out
    assert "9999" not in out


def test_diary_week_renders_an_unknown_day_and_never_sums_it(tmp_path, capsys):
    days = _seven_days_ending_today()
    unknown_day = days[3]
    diary = tmp_path / "diary.json"
    _write_json_diary(
        diary, [_macro_day(day, 400.0) for day in days] + [_unknown_entry(unknown_day)]
    )

    assert main(["diary", "week", "--db", str(diary)]) == 0

    lines = capsys.readouterr().out.splitlines()
    # The mixed day is unknown, every clean day still shows its number...
    assert f"{unknown_day}: 2 entries, unknown" in lines
    for day in (days[0], days[1], days[2], days[4], days[5], days[6]):
        assert f"{day}: 1 entry, 400 kcal" in lines
    # ...and the week is unknown for every nutrient, never a sum of the
    # known days standing in for the gap.
    for nutrient in ("calories", "protein", "carbs", "fat"):
        assert f"{nutrient}: unknown" in lines


def test_diary_week_on_a_missing_diary_renders_the_all_unknown_card(tmp_path, capsys):
    missing = tmp_path / "absent.json"

    assert main(["diary", "week", "--db", str(missing)]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("week: ")
    day_lines = [line for line in lines if DAY_LINE.match(line)]
    assert len(day_lines) == 7
    assert all(line.endswith("0 entries, unknown") for line in day_lines)
    for nutrient in ("calories", "protein", "carbs", "fat"):
        assert f"{nutrient}: unknown" in lines

    # An empty list is the same empty diary as a missing file.
    empty = tmp_path / "empty.json"
    empty.write_text("[]", encoding="utf-8")

    assert main(["diary", "week", "--db", str(empty)]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert all(line.endswith("0 entries, unknown") for line in lines if DAY_LINE.match(line))
    assert "calories: unknown" in lines
