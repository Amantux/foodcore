"""Dataset loading behaviour, exercised through the public surface a host app
and the engines use: ``load_dataset`` / ``Dataset`` / ``build_dataset``."""
import os
import re

import pytest

from foodcore import (ReaskOption, SourceRecord, build_dataset, check_dataset,
                      load_dataset, rule_version)
from foodcore.datasets import DATASET_ENV_VAR, DatasetError, bundled_dataset

VERSION = rule_version("convert")


def write_dataset(path, *, provider="usda", license="CC0-1.0"):
    """A small real dataset file, built through the public writer."""
    record = SourceRecord(
        provider=provider,
        dataset_version="April 2025",
        retrieved_at="2025-04-01",
        license=license,
        record_count=1,
    )
    build_dataset(
        path,
        sources=[record],
        foods=[{"key": f"{provider}:1", "name": "Flour, wheat, white",
                "provider": provider, "source_id": "1"}],
        portions=[{"food_key": f"{provider}:1", "measure": "Cup", "grams": 125.0,
                   "method": "measured", "confidence": 0.95, "source_id": "1"}],
        nutrients=[{"food_key": f"{provider}:1", "nutrient": "Calories",
                    "per_100g": 364.0, "unit": "kcal", "method": "measured",
                    "confidence": 0.95, "source_id": "1"}],
        builder="test",
    )
    return path


# --- resolution order ---------------------------------------------------

def test_explicit_path_is_used_when_given(tmp_path):
    path = write_dataset(str(tmp_path / "fc.sqlite"))

    dataset = load_dataset(path)

    assert dataset.path == path
    assert dataset.is_minimal is False


def test_env_var_is_used_when_no_path_is_passed(tmp_path, monkeypatch):
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    monkeypatch.setenv(DATASET_ENV_VAR, path)

    dataset = load_dataset()

    assert dataset.path == path


def test_explicit_path_beats_the_env_var(tmp_path, monkeypatch):
    explicit = write_dataset(str(tmp_path / "explicit.sqlite"))
    monkeypatch.setenv(DATASET_ENV_VAR, str(tmp_path / "from-env.sqlite"))

    assert load_dataset(explicit).path == explicit


def test_no_configuration_falls_back_to_the_bundled_minimal_dataset(monkeypatch):
    monkeypatch.delenv(DATASET_ENV_VAR, raising=False)

    dataset = load_dataset()

    # So that `import foodcore` works out of the box, and a host app can tell
    # the user their real reference data has not been imported yet.
    assert dataset.is_minimal is True


def test_allow_minimal_false_refuses_the_fallback(monkeypatch):
    monkeypatch.delenv(DATASET_ENV_VAR, raising=False)

    with pytest.raises(DatasetError):
        load_dataset(allow_minimal=False)


def test_missing_file_names_the_path_and_the_fix(tmp_path):
    with pytest.raises(DatasetError) as exc:
        load_dataset(str(tmp_path / "absent.sqlite"))

    message = str(exc.value)
    assert "absent.sqlite" in message
    assert "build-usda" in message


def test_library_never_guesses_a_default_location(monkeypatch, tmp_path):
    # A library that guesses at /data is how two host apps end up fighting over
    # one file. With nothing configured we get the bundled dataset, never a
    # filesystem probe.
    monkeypatch.delenv(DATASET_ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)

    assert load_dataset().path is None


# --- lookups return Resolved | Unresolved -------------------------------

def test_portion_lookup_resolves_with_provenance_from_the_snapshot(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    outcome = dataset.portion_grams("usda:1", "cup", version=VERSION)

    assert outcome.resolved is True
    assert outcome.value == 125.0
    assert outcome.unit == "g"
    assert outcome.provenance.source == "usda"
    assert outcome.provenance.license == "CC0-1.0"
    assert outcome.provenance.retrieved == "2025-04-01"
    assert outcome.provenance.version == VERSION


def test_measure_lookup_is_case_insensitive(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    assert dataset.portion_grams("usda:1", "CUP", version=VERSION).resolved is True


def test_unknown_portion_is_unresolved_not_zero(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    outcome = dataset.portion_grams("usda:1", "can", version=VERSION)

    assert outcome.resolved is False
    assert outcome.reason == "no_portion_data"
    assert outcome.detail  # says what would fix it
    assert not hasattr(outcome, "value")


def test_nutrient_lookup_resolves_with_its_unit(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    outcome = dataset.nutrient_per_100g("usda:1", "calories", version=VERSION)

    assert (outcome.value, outcome.unit) == (364.0, "kcal")


def test_absent_nutrient_is_unresolved_not_zero(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    outcome = dataset.nutrient_per_100g("usda:1", "protein", version=VERSION)

    # "Contains no protein" and "this dataset does not record protein" are
    # different facts; a panel that returns 0 for the second one lies.
    assert outcome.resolved is False
    assert outcome.reason == "no_nutrient_data"


def test_provenance_license_follows_the_snapshot_not_the_caller(tmp_path):
    path = write_dataset(str(tmp_path / "off.sqlite"), provider="off",
                         license="ODbL-1.0")

    outcome = load_dataset(path).portion_grams("off:1", "cup", version=VERSION)

    # Attribution duties differ by source, so the licence must travel with the
    # value rather than being assumed CC0 by whoever reads it.
    assert outcome.provenance.license == "ODbL-1.0"
    assert outcome.provenance.source == "off"


# --- candidates, sources, schema ---------------------------------------

def test_search_returns_candidates_without_deciding(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    rows = dataset.search_foods("flour")

    assert [row.key for row in rows] == ["usda:1"]


def test_search_with_empty_text_returns_nothing(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    assert dataset.search_foods("   ") == []


def test_sources_are_plain_records_the_host_may_persist(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    assert [s.to_dict()["datasetVersion"] for s in dataset.sources] == ["April 2025"]


def test_a_future_schema_version_is_refused(tmp_path):
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    import sqlite3

    conn = sqlite3.connect(path)
    conn.execute("UPDATE meta SET value = '99' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()

    # Refusing beats mis-reading a layout we do not understand.
    with pytest.raises(DatasetError) as exc:
        load_dataset(path)
    assert "99" in str(exc.value)


def test_the_dataset_schema_version_has_one_declaration(tmp_path):
    import foodcore

    # The constant hosts pin must equal the one the loader enforces. This is
    # the ledger test: it fails the moment a future bump touches only one side
    # of the derivation, and the round-trip proves stamped == enforced ==
    # public end to end.
    assert foodcore.DATASET_SCHEMA_VERSION == foodcore.datasets.SCHEMA_VERSION
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))
    assert dataset.schema_version == foodcore.DATASET_SCHEMA_VERSION


def test_a_corrupt_file_raises_a_curated_error_not_driver_text(tmp_path):
    path = tmp_path / "corrupt.sqlite"
    path.write_bytes(b"this is not a database")

    with pytest.raises(DatasetError) as exc:
        load_dataset(str(path))
    message = str(exc.value)
    assert "corrupt.sqlite" in message
    # MUTATION-CHECKED 2026-10-16. The previous assertion was
    #     assert "sqlite3" not in message.lower() or "build-usda" in message
    # whose right-hand side is ALWAYS true (every curated message ends with
    # "Rebuild it with `python3 -m foodcore.cli build-usda`"), so the left-hand
    # side never evaluated. Interpolating the driver's own text into _query's
    # message left it passing. These assertions fail when that happens.
    assert "not a database" not in message        # sqlite3's own message text
    assert "build-usda" in message                # ...but the fix IS named
    # The exception CLASS name is deliberate and carries no data — it is how an
    # operator tells a corrupt file from a permissions problem. The driver's
    # message is what must never appear, because that is where a DSN or a data
    # row would ride along.


def test_an_interrupted_build_leaves_no_half_written_dataset(tmp_path):
    """MUTATION-CHECKED 2026-10-16.

    The previous version asserted `not (...).exists() or True`, which is
    unconditionally true, and `not path.exists()`, which passes with no cleanup
    code at all because `os.replace` is never reached on the failure path.
    Deleting the whole `except BaseException` block left both passing.

    What actually has to hold is that NO file is left in the directory — the
    temporary name is now unique, so naming it in the test would be guessing.
    """
    path = tmp_path / "fc.sqlite"
    with pytest.raises(ValueError):
        build_dataset(
            path,
            sources=[],
            foods=[{"key": "usda:1"}],  # missing columns -> raises mid-build
            portions=[],
            nutrients=[],
        )

    assert not path.exists()
    assert list(tmp_path.iterdir()) == [], "a partial dataset was left behind"


def test_an_unwritable_destination_is_a_typed_error(tmp_path):
    # The CLI prints whatever escapes build_dataset. A raw
    # sqlite3.OperationalError traceback is useless to an operator and is a
    # place for a path or a data row to leak.
    with pytest.raises(DatasetError) as exc:
        build_dataset(
            tmp_path / "no_such_dir" / "fc.sqlite",
            sources=[], foods=[], portions=[], nutrients=[],
        )

    message = str(exc.value)
    assert "sqlite3" not in message.lower()
    assert "unable to open" not in message.lower()
    assert "writable" in message or "exists" in message


def test_build_reports_what_it_wrote(tmp_path):
    counts = build_dataset(
        tmp_path / "fc.sqlite",
        sources=[SourceRecord("internal", "v1", "2026-01-01", "internal")],
        foods=[{"key": "internal:x", "name": "x", "provider": "internal",
                "source_id": "x"}],
        portions=[],
        nutrients=[],
    )

    assert counts == {"sources": 1, "foods": 1, "portions": 0, "nutrients": 0}


# --- the bundled fallback ----------------------------------------------

def test_bundled_dataset_resolves_a_definitional_volume():
    outcome = bundled_dataset().portion_grams("internal:water", "cup", version=VERSION)

    assert outcome.resolved is True
    assert round(outcome.value, 3) == 236.588


def test_bundled_dataset_claims_no_third_party_licence():
    # It ships definitional facts only. Labelling a remembered number as
    # USDA/CC0 would be fabricated provenance.
    dataset = bundled_dataset()

    assert [s.provider for s in dataset.sources] == ["internal"]
    assert [s.license for s in dataset.sources] == ["internal"]
    outcome = dataset.portion_grams("internal:water", "cup", version=VERSION)
    assert outcome.provenance.method == "inferred"
    assert outcome.provenance.license == "internal"


def test_bundled_dataset_says_so_when_it_cannot_help():
    outcome = bundled_dataset().portion_grams("usda:1", "cup", version=VERSION)

    assert outcome.resolved is False
    assert "minimal" in outcome.detail


def test_bundled_dataset_is_usable_from_several_threads():
    # A host app serves requests on gunicorn threads, and sqlite3 connections
    # must not be shared across them.
    import threading

    dataset = bundled_dataset()
    results = []

    def lookup():
        results.append(dataset.portion_grams("internal:water", "liter",
                                             version=VERSION).value)

    threads = [threading.Thread(target=lookup) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results == [1000.0] * 4


def test_the_bulk_dataset_is_not_committed():
    # The bundled JSON is tiny on purpose; a committed USDA export would be
    # tens of megabytes of third-party data in the host app's repository.
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bundled = os.path.join(here, "foodcore", "data", "bundled.json")

    assert os.path.getsize(bundled) < 16 * 1024


# --- the storage layer must not flatten what the parser worked out ------

def write_onion(path):
    """The real trap, at dataset-file scale.

    USDA 170000 publishes 'cup, chopped' 160 g and 'cup, sliced' 115 g and no
    plain cup. Both rows name the measure 'cup', so a `portion` table keyed on
    (food_key, measure) alone keeps whichever was written last and answers
    115 g or 160 g to "1 cup onion" — a 39% silent error either way.
    """
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:170000", "name": "Onions, raw", "provider": "usda",
                "source_id": "170000"}],
        portions=[
            {"food_key": "usda:170000", "measure": "cup", "qualifier": "chopped",
             "grams": 160.0, "method": "measured", "confidence": 0.95,
             "source_id": "p1"},
            {"food_key": "usda:170000", "measure": "cup", "qualifier": "sliced",
             "grams": 115.0, "method": "measured", "confidence": 0.95,
             "source_id": "p2"},
            {"food_key": "usda:170000", "measure": "piece", "size": "medium",
             "grams": 110.0, "method": "measured", "confidence": 0.95,
             "source_id": "p3"},
        ],
        nutrients=[],
    )
    return path


def test_two_preparations_of_one_measure_both_survive_the_write(tmp_path):
    dataset = load_dataset(write_onion(str(tmp_path / "fc.sqlite")))

    record = dataset.food_record("usda:170000")

    grams = sorted(p.gram_weight for p in record.qualified_portions("cup"))
    assert grams == [115.0, 160.0], "a qualifier must be part of the portion key"


def test_a_bare_measure_is_refused_when_only_prepared_rows_exist(tmp_path):
    dataset = load_dataset(write_onion(str(tmp_path / "fc.sqlite")))

    outcome = dataset.portion_grams("usda:170000", "cup", version=VERSION)

    assert outcome.resolved is False
    assert outcome.reason == "qualifier_required"
    assert "chopped" in outcome.detail and "sliced" in outcome.detail
    # The choices are data, not just prose: each value is the exact argument
    # that re-asks through portion_grams.
    assert outcome.options == (
        ReaskOption("qualifier", "chopped", "chopped"),
        ReaskOption("qualifier", "sliced", "sliced"),
    )


def test_naming_the_qualifier_resolves_through_portion_grams(tmp_path):
    dataset = load_dataset(write_onion(str(tmp_path / "fc.sqlite")))

    chopped = dataset.portion_grams("usda:170000", "cup", version=VERSION,
                                    qualifier="chopped")

    assert chopped.resolved is True
    assert chopped.value == 160.0
    assert chopped.unit == "g"
    # Provenance is stamped from the row the caller's choice selected — the
    # re-ask loses nothing a direct portion_grams answer would carry.
    assert chopped.provenance.source == "usda"
    assert chopped.provenance.source_id == "170000#p1"
    assert chopped.provenance.method == "measured"
    assert chopped.provenance.license == "CC0-1.0"
    assert chopped.provenance.retrieved == "2025-04-01"
    assert chopped.provenance.version == VERSION

    sliced = dataset.portion_grams("usda:170000", "cup", version=VERSION,
                                   qualifier="sliced")
    assert sliced.resolved is True
    assert sliced.value == 115.0


def test_an_unknown_qualifier_still_refuses_with_the_same_options(tmp_path):
    dataset = load_dataset(write_onion(str(tmp_path / "fc.sqlite")))

    outcome = dataset.portion_grams("usda:170000", "cup", version=VERSION,
                                    qualifier="diced")

    # No guessing, no crash: a choice the dataset does not publish changes
    # nothing about the refusal.
    assert outcome.resolved is False
    assert outcome.reason == "qualifier_required"
    assert outcome.options == (
        ReaskOption("qualifier", "chopped", "chopped"),
        ReaskOption("qualifier", "sliced", "sliced"),
    )


def test_a_bare_measure_is_refused_when_only_sized_rows_exist(tmp_path):
    dataset = load_dataset(write_onion(str(tmp_path / "fc.sqlite")))

    outcome = dataset.portion_grams("usda:170000", "piece", version=VERSION)

    # "1 onion" is under-specified in the same way "1 cup onion" is: the dataset
    # knows medium, and standing it in without saying so is the fabrication.
    assert outcome.reason == "size_required"
    assert "medium" in outcome.detail
    assert outcome.options == (ReaskOption("size", "medium", "medium"),)


def test_naming_the_size_resolves_through_portion_grams(tmp_path):
    dataset = load_dataset(write_onion(str(tmp_path / "fc.sqlite")))

    outcome = dataset.portion_grams("usda:170000", "piece", version=VERSION,
                                    size="medium")

    assert outcome.resolved is True
    assert outcome.value == 110.0
    assert outcome.provenance.source_id == "170000#p3"
    assert outcome.provenance.version == VERSION


def test_an_unknown_measure_is_still_no_portion_data(tmp_path):
    dataset = load_dataset(write_onion(str(tmp_path / "fc.sqlite")))

    outcome = dataset.portion_grams("usda:170000", "fillet", version=VERSION)

    assert outcome.reason == "no_portion_data"


# --- nutrient_for_portion: the composed lookup ---------------------------

def write_wheat(path):
    """Flour with one portion row and one nutrient row that deliberately
    disagree on method and confidence, so the chain has something to prove:
    the composed answer must cite BOTH rows and inherit the weaker link."""
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:1", "name": "Flour, wheat, white",
                "provider": "usda", "source_id": "1"}],
        portions=[{"food_key": "usda:1", "measure": "Cup", "grams": 125.0,
                   "method": "measured", "confidence": 0.95,
                   "source_id": "p1"}],
        nutrients=[{"food_key": "usda:1", "nutrient": "Calories",
                    "per_100g": 364.0, "unit": "kcal", "method": "declared",
                    "confidence": 0.7, "source_id": "n1"}],
    )
    return path


def write_onion_with_nutrients(path):
    """The qualifier trap plus a nutrient row: a bare "cup" must still
    refuse through the composed lookup — the nutrient row cannot paper over
    an under-specified measure."""
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:170000", "name": "Onions, raw", "provider": "usda",
                "source_id": "170000"}],
        portions=[
            {"food_key": "usda:170000", "measure": "cup", "qualifier": "chopped",
             "grams": 160.0, "method": "measured", "confidence": 0.95,
             "source_id": "p1"},
            {"food_key": "usda:170000", "measure": "cup", "qualifier": "sliced",
             "grams": 115.0, "method": "measured", "confidence": 0.95,
             "source_id": "p2"},
            {"food_key": "usda:170000", "measure": "piece", "size": "medium",
             "grams": 110.0, "method": "measured", "confidence": 0.95,
             "source_id": "p3"},
        ],
        nutrients=[{"food_key": "usda:170000", "nutrient": "Calories",
                    "per_100g": 40.0, "unit": "kcal", "method": "measured",
                    "confidence": 0.9, "source_id": "n1"}],
    )
    return path


def test_nutrient_for_portion_composes_the_two_lookups(tmp_path):
    """MUTATION GUARD for idea 409: the composed answer is
    ``portion_grams`` × ``nutrient_per_100g`` ÷ 100 — compute_recipe's own
    ``(edible_grams / 100) × nutrient_per_100g`` arithmetic — in the nutrient
    row's unit, cited to BOTH rows.

    Drop the /100 and the value reads 36400.0; return the rate alone and it
    reads 364.0; cite only the portion row and source_id loses "#n1"; take
    the max confidence and 0.7 becomes 0.95; take the portion row's method
    and "declared" becomes "measured". Every revert turns this red.
    """
    dataset = load_dataset(write_wheat(str(tmp_path / "fc.sqlite")))

    outcome = dataset.nutrient_for_portion("usda:1", "cup", "calories",
                                           version=VERSION)

    assert outcome.resolved is True
    assert outcome.value == (125.0 / 100.0) * 364.0
    assert outcome.unit == "kcal"
    prov = outcome.provenance
    assert prov.source == "usda"
    # The compound-id precedent of portion_grams, chained once more: the
    # portion citation already carries "food#portion"; the nutrient row's id
    # joins it, so the answer names every row it was derived from.
    assert prov.source_id == "1#p1#n1"
    assert prov.method == "declared"          # the nutrient row's method
    assert prov.confidence == 0.7             # the weaker link governs
    assert prov.version == VERSION
    assert prov.license == "CC0-1.0"
    assert prov.retrieved == "2025-04-01"

    # The same arithmetic through compute_recipe itself, so this composition
    # cannot drift from the engine it claims to reuse.
    from foodcore.nutrition import (BASIS_UNSPECIFIED, Composition,
                                    NutrientAmount, RecipeInput, RecipeLine,
                                    compute_recipe)
    from foodcore.provenance import Provenance, Resolved

    engine = Provenance("usda", "1", "2025-04-01", "measured", VERSION, 1.0,
                        "CC0-1.0")
    recipe = RecipeInput(
        label="one cup of flour",
        servings=1,
        lines=[RecipeLine(
            label="flour, white",
            edible_grams=Resolved(125.0, "g", engine),
            composition=Composition(
                food_id="1", description="Flour, wheat, white",
                basis=BASIS_UNSPECIFIED,
                per_100g={"calories": NutrientAmount(364.0, "kcal")},
                provenance=engine,
            ),
            used_as=BASIS_UNSPECIFIED,
        )],
    )
    total = compute_recipe(recipe, nutrients=["calories"]).per_recipe["calories"]

    assert total.outcome.resolved is True
    assert total.outcome.value == pytest.approx(outcome.value)
    assert total.outcome.unit == outcome.unit


@pytest.mark.parametrize("measure,expected", [
    ("cup", "qualifier_required"),    # chopped vs sliced: nothing plain exists
    ("piece", "size_required"),       # only medium is published
    ("fillet", "no_portion_data"),    # a measure the dataset never heard of
])
def test_nutrient_for_portion_propagates_portion_refusals_unchanged(
        tmp_path, measure, expected):
    """MUTATION GUARD for idea 409: a refusal from ``portion_grams`` comes
    back through the composed lookup UNCHANGED — same reason, same detail,
    same ReaskOption list — so the host's existing re-ask loop keeps working
    and no new refusal reason exists.

    Swallow the refusal and answer with the nutrient rate (or wrap it in a
    new reason code) and this goes red on every scenario.
    """
    dataset = load_dataset(write_onion_with_nutrients(str(tmp_path / "fc.sqlite")))

    composed = dataset.nutrient_for_portion("usda:170000", measure, "calories",
                                            version=VERSION)
    direct = dataset.portion_grams("usda:170000", measure, version=VERSION)

    assert composed.resolved is False
    assert composed.reason == expected
    assert composed.reason == direct.reason
    assert composed.detail == direct.detail
    assert composed.options == direct.options


def test_nutrient_for_portion_never_fabricates_zero_for_a_missing_nutrient(tmp_path):
    """MUTATION GUARD for idea 409: "missing is never zero" holds through the
    composition — a nutrient the dataset does not record refuses with the
    SAME ``no_nutrient_data`` the nutrient lookup gives, never a computed 0.

    Default the missing rate to 0.0 and the answer becomes a Resolved 0.0
    kcal — a fabricated nutrition panel a screen would happily display.
    """
    dataset = load_dataset(write_wheat(str(tmp_path / "fc.sqlite")))

    composed = dataset.nutrient_for_portion("usda:1", "cup", "protein",
                                            version=VERSION)
    direct = dataset.nutrient_per_100g("usda:1", "protein", version=VERSION)

    assert composed.resolved is False
    assert composed.reason == "no_nutrient_data"
    assert composed.reason == direct.reason
    assert composed.detail == direct.detail
    assert not hasattr(composed, "value")


@pytest.mark.parametrize("food_key,measure", [
    ("usda:999", "cup"),   # a food the dataset has never heard of
    ("usda:1", "can"),     # a measure the food does not publish
])
def test_nutrient_for_portion_refuses_unknown_food_and_measure_as_today(
        tmp_path, food_key, measure):
    """MUTATION GUARD for idea 409: an unknown food or measure refuses
    through the composition exactly as ``portion_grams`` refuses it today —
    the same ``no_portion_data``, no crash, no exception leakage — and the
    nutrient rate is never invented for a food that never resolved.

    A ``try/except`` that turned these refusals into exceptions, or a
    rate default of ``0.0``, would take this red.
    """
    dataset = load_dataset(write_wheat(str(tmp_path / "fc.sqlite")))

    composed = dataset.nutrient_for_portion(food_key, measure, "calories",
                                            version=VERSION)
    direct = dataset.portion_grams(food_key, measure, version=VERSION)

    assert composed.resolved is False
    assert composed.reason == "no_portion_data"
    assert composed.reason == direct.reason
    assert composed.detail == direct.detail


def test_the_reask_answer_resolves_through_the_composed_lookup(tmp_path):
    """The options a refusal publishes are the exact arguments that resolve
    the composed call — the host's re-ask loop works end to end."""
    dataset = load_dataset(write_onion_with_nutrients(str(tmp_path / "fc.sqlite")))

    chopped = dataset.nutrient_for_portion("usda:170000", "cup", "calories",
                                           version=VERSION, qualifier="chopped")

    assert chopped.resolved is True
    assert chopped.value == (160.0 / 100.0) * 40.0
    assert chopped.provenance.source_id == "170000#p1#n1"
    assert chopped.provenance.version == VERSION


def test_the_bundled_fallback_distinguishes_a_recorded_zero_from_a_missing_row():
    dataset = bundled_dataset()

    water = dataset.nutrient_for_portion("internal:water", "cup", "calories",
                                         version=VERSION)
    protein = dataset.nutrient_for_portion("internal:water", "cup", "protein",
                                           version=VERSION)

    # The bundled row RECORDS water as 0 kcal per 100 g — a real zero, so
    # the composition resolves. Protein is simply not recorded, and stays a
    # refusal: missing is never zero, even in the fallback.
    assert water.resolved is True
    assert water.value == 0.0
    assert protein.resolved is False
    assert protein.reason == "no_nutrient_data"


def test_the_published_amount_survives_the_write(tmp_path):
    path = tmp_path / "fc.sqlite"
    build_dataset(
        path,
        sources=[SourceRecord("usda", "v1", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:1", "name": "Garlic, raw", "provider": "usda",
                "source_id": "1"}],
        portions=[{"food_key": "usda:1", "measure": "clove", "amount": 3.0,
                   "grams": 9.0, "method": "measured", "confidence": 0.95,
                   "source_id": "p1"}],
        nutrients=[],
    )

    outcome = load_dataset(str(path)).portion_grams("usda:1", "clove",
                                                    version=VERSION)

    # "3 cloves = 9 g" is 3 g per clove. Returning 9 is wrong by 3x.
    assert outcome.value == 3.0


@pytest.mark.parametrize("spelling", ["liter", "Litres", "l", "LITER"])
def test_measure_spellings_land_on_one_row(spelling):
    # The bundled file spells it "liter"; a host app may ask for "l". One
    # vocabulary (units.measure_key) is applied on the way in AND on the way
    # out, so these are the same row rather than four.
    outcome = bundled_dataset().portion_grams("internal:water", spelling,
                                              version=VERSION)

    assert outcome.resolved is True
    assert outcome.value == 1000.0


def test_search_treats_like_wildcards_as_literal_text(tmp_path):
    dataset = load_dataset(write_dataset(str(tmp_path / "fc.sqlite")))

    # Unescaped, '_' matches any character and '%' matches everything, so a
    # query containing one would silently return unrelated foods.
    assert dataset.search_foods("flou_") == []
    assert dataset.search_foods("%") == []


# --- idempotence and versioning, at the layer that now owns them --------

def build_fixture(path, *, version="v1", retrieved="2026-01-01"):
    from foodcore.sources.usda import load_fdc_csv

    from .conftest import FIXTURE_DIR

    export = load_fdc_csv(FIXTURE_DIR, version=version, retrieved=retrieved)
    foods, portions, nutrients = export.rows()
    build_dataset(path, sources=[export.source_record()], foods=foods,
                  portions=portions, nutrients=nutrients, builder="test")
    return path


def test_rebuilding_the_same_export_yields_an_identical_file(tmp_path):
    """Spec §14's idempotent import, stated at the layer that now stores data.

    The in-memory `ReferenceStore` this replaces asserted idempotence by
    counting dict inserts, which can only ever prove that a dict does not grow.
    The deployable claim is that re-running a build leaves the host with the
    same dataset, and byte equality is the strongest available form of it.
    """
    first = build_fixture(str(tmp_path / "a.sqlite"))
    second = build_fixture(str(tmp_path / "b.sqlite"))

    with open(first, "rb") as a, open(second, "rb") as b:
        assert a.read() == b.read()


def test_rebuilding_in_place_does_not_accumulate_rows(tmp_path):
    """Keyed on the DATA, not on the import run: the primary keys are
    `provider:source_id` and (food_key, measure, size, qualifier, source_id),
    so a second write of a row replaces the first rather than adding one."""
    path = str(tmp_path / "fc.sqlite")
    build_fixture(path)
    before = load_dataset(path)
    counts = (len(before.food_record("usda:170000").portions),
              len(before.search_foods("onion", limit=100)))

    build_fixture(path)
    after = load_dataset(path)

    assert (len(after.food_record("usda:170000").portions),
            len(after.search_foods("onion", limit=100))) == counts


def test_a_build_replaces_the_dataset_atomically(tmp_path):
    """A new snapshot is a new FILE, and the swap is a rename. A host that
    wants to keep the old snapshot keeps the old file; what must never happen
    is a half-written dataset that opens fine and answers wrongly."""
    path = str(tmp_path / "fc.sqlite")
    build_fixture(path, version="v1", retrieved="2026-01-01")
    build_fixture(path, version="v2", retrieved="2026-06-01")

    dataset = load_dataset(path)

    assert [s.dataset_version for s in dataset.sources] == ["v2"]
    assert not os.path.exists(path + ".partial")


def test_several_provider_snapshots_coexist_in_one_file(tmp_path):
    path = tmp_path / "fc.sqlite"
    build_dataset(
        path,
        sources=[
            SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0"),
            SourceRecord("off", "2026-01", "2026-01-15", "ODbL-1.0"),
        ],
        foods=[{"key": "usda:1", "name": "Flour", "provider": "usda",
                "source_id": "1"},
               {"key": "off:1", "name": "Branded flour", "provider": "off",
                "source_id": "1"}],
        portions=[{"food_key": "off:1", "measure": "cup", "grams": 120.0,
                   "method": "declared", "confidence": 0.7, "source_id": "x"}],
        nutrients=[],
    )

    outcome = load_dataset(str(path)).portion_grams("off:1", "cup",
                                                    version=VERSION)

    # The licence travels with the value: an ODbL row in a file that also holds
    # CC0 rows must not inherit CC0.
    assert outcome.provenance.license == "ODbL-1.0"
    assert outcome.provenance.source == "off"


def test_an_id_two_providers_both_use_is_not_an_identifier(tmp_path):
    path = tmp_path / "fc.sqlite"
    build_dataset(
        path,
        sources=[SourceRecord("usda", "v1", "2025-04-01", "CC0-1.0"),
                 SourceRecord("off", "v1", "2026-01-15", "ODbL-1.0")],
        foods=[{"key": "usda:1", "name": "Flour, wheat", "provider": "usda",
                "source_id": "1"},
               {"key": "off:1", "name": "Flour, branded", "provider": "off",
                "source_id": "1"}],
        portions=[], nutrients=[],
    )

    match = load_dataset(str(path)).resolve_food("1")

    # Resolving "1" to whichever row came first would attribute an answer to a
    # provider at random. Ambiguity falls through to scoring, which refuses.
    assert match.food is None


def test_reference_data_has_no_tenant_column(tmp_path):
    """A tenant key in reference data would be a modelling error: a gram of
    flour is the same gram in every household."""
    import sqlite3

    path = build_fixture(str(tmp_path / "fc.sqlite"))
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")]
        columns = {c[1] for t in tables
                   for c in conn.execute(f"PRAGMA table_info({t})")}
    finally:
        conn.close()

    assert not {"group_id", "owner_id", "household_id", "user_id"} & columns


def test_a_dataset_from_an_older_schema_is_refused(tmp_path):
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    import sqlite3

    conn = sqlite3.connect(path)
    conn.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()

    # Schema 1 flattened size and qualifier into the measure name. Reading one
    # as if it were schema 2 would answer with whichever prepared row survived
    # the old primary key — a plausible wrong number, which is worse than a
    # refusal that says "rebuild".
    with pytest.raises(DatasetError) as exc:
        load_dataset(path)
    assert "rebuild" in str(exc.value).lower()


def test_a_dataset_built_with_the_old_nutrient_vocabulary_is_refused(tmp_path):
    """The schema bump that makes the nutrient rename detectable.

    This is the one schema break where the table LAYOUT is identical, so
    nothing about opening or querying a v2 file goes wrong. It reads
    perfectly — and reports `no_nutrient_data` for all 31 nutrients, with a
    curated message telling the operator to import a different dataset or pick
    a closer match. A plausible wrong answer ("this food has no data") is worse
    than a refusal that says "rebuild", which is the same reasoning as the test
    above; the vocabulary is part of the contract even though it is not part of
    the DDL.

    Both host apps build their own file from an FDC export and pin foodcore by
    SHA, so moving the SHA without rebuilding is the ordinary way to hit this.
    """
    import sqlite3

    path = write_dataset(str(tmp_path / "fc.sqlite"))
    conn = sqlite3.connect(path)
    # Exactly what a 0.1.0 build produced: schema 2, old key spelling.
    conn.execute("UPDATE meta SET value = '2' WHERE key = 'schema_version'")
    conn.execute("UPDATE nutrient SET nutrient = 'energy' WHERE nutrient = 'calories'")
    conn.commit()
    conn.close()

    with pytest.raises(DatasetError) as exc:
        load_dataset(path)
    assert "rebuild" in str(exc.value).lower()


def test_a_drifted_layout_yields_one_finding_per_discrepancy(tmp_path):
    """The ledger for the 'structure' rule.

    A renamed column and a dropped table are THREE discrepancies — food lost
    `tokens`, food gained `tokens_x`, portion is gone — and each is ONE
    Finding with the exact rule id 'structure' and a detail of one
    host-readable line naming the table or column and the direction. The
    same file before the mutation produces no findings at all.
    """
    import sqlite3

    from foodcore.datasets import _structure_findings

    clean_path = write_dataset(str(tmp_path / "clean.sqlite"))
    clean = sqlite3.connect(clean_path)
    assert _structure_findings(clean) == []
    clean.close()

    path = write_dataset(str(tmp_path / "fc.sqlite"))
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE food RENAME COLUMN tokens TO tokens_x")
    conn.execute("DROP TABLE portion")
    conn.commit()

    findings = _structure_findings(conn)
    conn.close()

    assert len(findings) == 3, findings
    assert all(f.rule_id == "structure" for f in findings)
    assert all("\n" not in f.detail for f in findings)  # one line each
    details = " ".join(f.detail for f in findings)
    assert "tokens" in details       # the column food lost ...
    assert "tokens_x" in details     # ...and the column it gained
    assert "portion" in details      # the table that is gone


def test_a_dataset_with_the_right_version_but_a_drifted_layout_is_refused_at_construction(tmp_path):
    """The acceptance scenario: schema_version is correct, the layout is not.

    The refusal must land at CONSTRUCTION — ``load_dataset`` itself raises,
    naming the missing column and the rebuild advice — not hours later at
    the first lookup as the generic 'unusable'.
    """
    import sqlite3

    path = write_dataset(str(tmp_path / "fc.sqlite"))
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE food RENAME COLUMN tokens TO tokens_x")
    conn.commit()
    conn.close()

    with pytest.raises(DatasetError) as exc:
        load_dataset(path)
    message = str(exc.value)
    assert "fc.sqlite" in message        # names the file
    assert "tokens" in message           # names the missing column
    assert "build-usda" in message       # ...and the fix
    assert "unusable" not in message     # not the generic late refusal

    # Files written from _SCHEMA pass the gate by construction: the bundled
    # dataset still constructs and answers queries.
    outcome = bundled_dataset().portion_grams("internal:water", "cup", version=VERSION)
    assert outcome.resolved is True


def test_a_file_with_no_meta_table_still_fails_through_the_version_read(tmp_path):
    """The construction gate must not pre-empt the version check.

    A file with no meta table has no schema version to read, and keeps
    failing the way it does today — through _meta/_query's curated
    'unusable' — rather than through the structure gate, which only fires
    when the version read succeeded.
    """
    import sqlite3

    path = write_dataset(str(tmp_path / "fc.sqlite"))
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE meta")
    conn.commit()
    conn.close()

    with pytest.raises(DatasetError) as exc:
        load_dataset(path)
    message = str(exc.value)
    assert "unusable" in message
    assert "layout" not in message       # the gate never fired


# --- the writer must not claim more than it stored ----------------------

def test_build_counts_come_from_the_file_not_the_input(tmp_path):
    """MUTATION GUARD for the `build_dataset` return contract.

    `INSERT OR REPLACE` collapses rows sharing a primary key. Returning
    `len(portions)` reports what the caller HANDED IN, which is a different
    fact from what the host now has — and the difference is silently-lost
    portion weights. Two rows below differ only in `grams`, which is NOT part
    of the key, so exactly one survives and the count must say 1.
    """
    counts = build_dataset(
        tmp_path / "fc.sqlite",
        sources=[SourceRecord("usda", "v1", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:1", "name": "Flour", "provider": "usda",
                "source_id": "1"}],
        portions=[
            {"food_key": "usda:1", "measure": "cup", "grams": 125.0,
             "method": "measured", "confidence": 0.95, "source_id": "same"},
            {"food_key": "usda:1", "measure": "cup", "grams": 160.0,
             "method": "measured", "confidence": 0.95, "source_id": "same"},
        ],
        nutrients=[],
    )

    assert counts["portions"] == 1, "the writer reported rows it did not store"


def test_a_portion_with_no_source_id_is_refused(tmp_path):
    """`source_id` is the last column of the portion primary key.

    An FDC export whose `food_portion.csv` lacks its `id` column gives every
    row a blank one, so all of a food's portions collide and only the last
    survives — 8 of 157 measured weights disappeared this way. A portion with
    no identity could not be cited in a Provenance anyway, so refuse it.
    """
    with pytest.raises(ValueError) as exc:
        build_dataset(
            tmp_path / "fc.sqlite",
            sources=[SourceRecord("usda", "v1", "2025-04-01", "CC0-1.0")],
            foods=[{"key": "usda:1", "name": "Flour", "provider": "usda",
                    "source_id": "1"}],
            portions=[{"food_key": "usda:1", "measure": "cup", "grams": 125.0,
                       "method": "measured", "confidence": 0.95,
                       "source_id": "  "}],
            nutrients=[],
        )

    assert "source_id" in str(exc.value)


@pytest.mark.parametrize("amount", [0, 0.0, -1.0])
def test_a_nonpositive_portion_amount_is_refused(tmp_path, amount):
    # `grams` is measured FOR `amount` of the measure, so grams/amount is the
    # per-unit weight. Coercing a 0 to 1.0 fabricates a weight from a row that
    # says nothing — the exact class of defect this package exists to prevent.
    with pytest.raises(ValueError) as exc:
        build_dataset(
            tmp_path / "fc.sqlite",
            sources=[SourceRecord("usda", "v1", "2025-04-01", "CC0-1.0")],
            foods=[{"key": "usda:1", "name": "Flour", "provider": "usda",
                    "source_id": "1"}],
            portions=[{"food_key": "usda:1", "measure": "cup", "grams": 160.0,
                       "amount": amount, "method": "measured",
                       "confidence": 0.95, "source_id": "p1"}],
            nutrients=[],
        )

    assert "amount" in str(exc.value)


# --- a licence must never evaporate -------------------------------------

def test_equally_recent_snapshots_that_disagree_combine_their_licences(tmp_path):
    """MUTATION GUARD for `_source_for`.

    `max(matches, key=retrieved_at)` returns the FIRST maximal element, and
    `_sources` is ordered by `(provider, dataset_version)` — so a date tie
    resolved to the alphabetically-lowest version and could cite CC0-1.0 for
    data from an equally-recent ODbL snapshot, dropping the share-alike duty.
    An obligation must not vanish because a sibling input was more permissive.
    """
    path = tmp_path / "fc.sqlite"
    build_dataset(
        path,
        sources=[
            SourceRecord("off", "2024-a", "2024-01-01", "CC0-1.0"),
            SourceRecord("off", "2024-b", "2024-01-01", "ODbL-1.0"),
        ],
        foods=[{"key": "off:1", "name": "Branded flour", "provider": "off",
                "source_id": "1"}],
        portions=[{"food_key": "off:1", "measure": "cup", "grams": 120.0,
                   "method": "declared", "confidence": 0.7, "source_id": "p1"}],
        nutrients=[],
    )

    outcome = load_dataset(str(path)).portion_grams("off:1", "cup",
                                                    version=VERSION)

    assert outcome.provenance.license == "CC0-1.0 AND ODbL-1.0"


def test_a_newer_snapshot_still_wins_outright(tmp_path):
    # The conjunction above must not become a catch-all that conjoins every
    # snapshot a provider ever had — only the equally-recent ones.
    path = tmp_path / "fc.sqlite"
    build_dataset(
        path,
        sources=[
            SourceRecord("off", "2024-old", "2024-01-01", "CC0-1.0"),
            SourceRecord("off", "2026-new", "2026-01-01", "ODbL-1.0"),
        ],
        foods=[{"key": "off:1", "name": "Branded flour", "provider": "off",
                "source_id": "1"}],
        portions=[{"food_key": "off:1", "measure": "cup", "grams": 120.0,
                   "method": "declared", "confidence": 0.7, "source_id": "p1"}],
        nutrients=[],
    )

    prov = load_dataset(str(path)).portion_grams("off:1", "cup",
                                                 version=VERSION).provenance

    assert prov.license == "ODbL-1.0"
    assert prov.retrieved == "2026-01-01"


# --- every failure path is a DatasetError, not a bare ValueError --------

def test_an_unparseable_schema_version_is_a_typed_error(tmp_path):
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    import sqlite3

    conn = sqlite3.connect(path)
    conn.execute("UPDATE meta SET value = 'two' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()

    # `int()` ran before any guard, so this raised a bare ValueError straight
    # past every host app's `except DatasetError`.
    with pytest.raises(DatasetError):
        load_dataset(path)


def test_a_dataset_naming_an_unknown_provider_is_a_typed_error(tmp_path):
    """The forward-compatibility case the schema check cannot catch.

    A structurally valid schema-2 file whose `source` row names a provider this
    foodcore has never heard of. `SourceRecord` enforces the closed vocabulary
    with ValueError, and `_read_sources` was not wrapped — so a host app
    crashed instead of seeing "upgrade foodcore".
    """
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    import sqlite3

    conn = sqlite3.connect(path)
    conn.execute("UPDATE source SET provider = 'fdc_future'")
    conn.commit()
    conn.close()

    with pytest.raises(DatasetError) as exc:
        load_dataset(path)
    assert "upgrade foodcore" in str(exc.value).lower()


# --- the file-time conformance gate: check_dataset ------------------------

def mutate(path, *statements):
    """Apply raw SQL to a dataset file, the way a hand-edit or a foreign
    writer would."""
    import sqlite3

    conn = sqlite3.connect(path)
    try:
        for statement in statements:
            conn.execute(statement)
        conn.commit()
    finally:
        conn.close()


def test_check_dataset_is_silent_on_files_it_considers_good(tmp_path):
    """The all-clear: a file built through the public writer, and a file built
    through the real USDA importer from the FDC sample, both produce zero
    findings."""
    assert check_dataset(write_dataset(str(tmp_path / "fc.sqlite"))) == []
    assert check_dataset(build_fixture(str(tmp_path / "fdc.sqlite"))) == []


def test_check_dataset_resolves_like_load_dataset_and_refuses_a_missing_path(
        tmp_path, monkeypatch):
    monkeypatch.delenv(DATASET_ENV_VAR, raising=False)
    path = write_dataset(str(tmp_path / "fc.sqlite"))

    assert check_dataset(path) == []

    # An explicit, absent path: the same curated error load_dataset raises
    # for it — names the file and the fix.
    with pytest.raises(DatasetError) as exc:
        check_dataset(str(tmp_path / "absent.sqlite"))
    message = str(exc.value)
    assert "absent.sqlite" in message
    assert "build-usda" in message

    # The env var is honoured only when no explicit path is given, and a
    # stale value is refused the same way.
    monkeypatch.setenv(DATASET_ENV_VAR, str(tmp_path / "absent-env.sqlite"))
    with pytest.raises(DatasetError) as exc:
        check_dataset()
    assert "absent-env.sqlite" in str(exc.value)

    monkeypatch.setenv(DATASET_ENV_VAR, path)
    assert check_dataset() == []


def test_check_dataset_unreadable_file_raises_a_curated_error(tmp_path):
    """A file that cannot be read at all is a DatasetError, not a finding:
    curated like _connect — the file is named, the driver's text never
    appears, and the fix is named."""
    path = tmp_path / "corrupt.sqlite"
    path.write_bytes(b"this is not a database")

    with pytest.raises(DatasetError) as exc:
        check_dataset(str(path))
    message = str(exc.value)
    assert "corrupt.sqlite" in message
    assert "not a database" not in message   # sqlite3's own message text
    assert "build-usda" in message           # ...but the fix IS named


def test_check_dataset_flags_an_undeclared_nutrient(tmp_path):
    """The ledger for the 'nutrient_undeclared' rule.

    The meta schema_version is deliberately NOT touched: the existing
    old-vocabulary test also downgrades the version and stays green because
    the version check fires first. Here the file still declares schema 3 and
    opens cleanly — only the content rule can catch it.
    """
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    mutate(path, "UPDATE nutrient SET nutrient = 'energy'")

    findings = check_dataset(path)

    assert [f.rule_id for f in findings] == ["nutrient_undeclared"]
    assert "energy" in findings[0].detail    # names the undeclared id ...
    assert "usda:1" in findings[0].detail    # ...and one example food_key


def test_check_dataset_flags_a_nonpositive_portion_grams(tmp_path):
    """The ledger for the 'portion_grams_nonpositive' rule."""
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    mutate(path, "UPDATE portion SET grams = 0")

    findings = check_dataset(path)

    assert [f.rule_id for f in findings] == ["portion_grams_nonpositive"]
    detail = findings[0].detail
    assert "usda:1" in detail    # names the food_key ...
    assert "cup" in detail       # ...the measure ...
    assert "'1'" in detail       # ...and the source_id


def test_check_dataset_flags_an_empty_portion_method(tmp_path):
    """The ledger for the 'portion_method_empty' rule."""
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    mutate(path, "UPDATE portion SET method = ''")

    findings = check_dataset(path)

    assert [f.rule_id for f in findings] == ["portion_method_empty"]
    assert "usda:1" in findings[0].detail


def test_check_dataset_flags_an_out_of_range_portion_confidence(tmp_path):
    """The ledger for the 'portion_confidence_out_of_range' rule.

    The [0, 1] boundaries are valid — the bundled file ships 1.0 — so the
    boundary values are asserted clean first, then the out-of-range value as
    the finding.
    """
    path = write_dataset(str(tmp_path / "fc.sqlite"))

    mutate(path, "UPDATE portion SET confidence = 1")
    assert check_dataset(path) == []       # the boundary is inside the range
    mutate(path, "UPDATE portion SET confidence = 0")
    assert check_dataset(path) == []       # ...at both ends ...

    mutate(path, "UPDATE portion SET confidence = 1.5")
    findings = check_dataset(path)
    assert [f.rule_id for f in findings] == ["portion_confidence_out_of_range"]
    assert "usda:1" in findings[0].detail


def test_check_dataset_flags_a_malformed_food_key(tmp_path):
    """The ledger for the 'food_key_format' rule."""
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    mutate(path,
           "UPDATE food SET key = 'usda:1x'",
           "UPDATE portion SET food_key = 'usda:1x'")

    findings = check_dataset(path)

    assert [f.rule_id for f in findings] == ["food_key_format"]
    assert "usda:1x" in findings[0].detail


def test_check_dataset_flags_a_duplicate_food_key(tmp_path):
    """The ledger for the 'food_key_duplicate' rule — the safety net.

    The primary key normally prevents this, so the file is rebuilt without
    it, using test-local DDL: the product code keeps _SCHEMA as the only
    declaration of the layout.
    """
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    import sqlite3

    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE food_unkeyed ("
        "  key TEXT NOT NULL, name TEXT NOT NULL, provider TEXT NOT NULL,"
        "  source_id TEXT NOT NULL, data_type TEXT NOT NULL DEFAULT '',"
        "  tokens TEXT NOT NULL DEFAULT '');"
        "INSERT INTO food_unkeyed (key, name, provider, source_id, data_type,"
        " tokens) SELECT key, name, provider, source_id, data_type, tokens"
        " FROM food;"
        "DROP TABLE food;"
        "ALTER TABLE food_unkeyed RENAME TO food;"
    )
    # The duplicate keeps the '<provider>:<source_id>' form, so the duplicate
    # rule is the ONLY thing that can fire.
    conn.execute(
        "INSERT INTO food (key, name, provider, source_id) "
        "VALUES ('usda:1', 'Flour, duplicate', 'usda', '1')"
    )
    conn.commit()
    conn.close()

    findings = check_dataset(path)

    assert [f.rule_id for f in findings] == ["food_key_duplicate"]
    assert "usda:1" in findings[0].detail


def test_check_dataset_flags_missing_source_provenance(tmp_path):
    """The ledger for the 'source_provenance_missing' rule — empty AND
    whitespace-only, for dataset_version and retrieved_at."""
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    mutate(path, "UPDATE source SET dataset_version = ''")

    findings = check_dataset(path)

    assert [f.rule_id for f in findings] == ["source_provenance_missing"]
    assert "dataset_version" in findings[0].detail

    other = write_dataset(str(tmp_path / "other.sqlite"))
    mutate(other, "UPDATE source SET retrieved_at = '   '")

    findings = check_dataset(other)

    assert [f.rule_id for f in findings] == ["source_provenance_missing"]
    assert "retrieved_at" in findings[0].detail


def test_check_dataset_flags_a_record_count_over_promise(tmp_path):
    """The ledger for the 'record_count_mismatch' rule: a single usda source
    claiming 99 records where the file holds one."""
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    mutate(path, "UPDATE source SET record_count = 99")

    findings = check_dataset(path)

    assert [f.rule_id for f in findings] == ["record_count_mismatch"]
    assert "99" in findings[0].detail


def test_check_dataset_takes_a_zero_or_underreported_record_count_as_clean(
        tmp_path):
    """The 'record_count_mismatch' rule's other half.

    record_count = 0 is the default and means "no claim" — the snapshot tests
    and every hand-built file carry it alongside food rows. Under-reporting
    (fewer claimed than present) loses nothing, so it is never flagged either.
    Only an over-promise is a finding.
    """
    path = str(tmp_path / "fc.sqlite")
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:1", "name": "Flour", "provider": "usda",
                "source_id": "1"},
               {"key": "usda:2", "name": "Sugar", "provider": "usda",
                "source_id": "2"}],
        portions=[],
        nutrients=[],
    )

    assert check_dataset(path) == []       # 0 = no claim, never flagged

    mutate(path, "UPDATE source SET record_count = 1")
    assert check_dataset(path) == []       # under-reporting is never flagged


def test_check_dataset_skips_a_provider_with_several_snapshots(tmp_path):
    """Food rows carry no dataset_version, so when a file holds two snapshots
    of one provider the food count cannot be attributed to either source row —
    an over-promise there is not checkable and is not flagged."""
    path = str(tmp_path / "fc.sqlite")
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0"),
                 SourceRecord("usda", "July 2025", "2025-07-01", "CC0-1.0")],
        foods=[{"key": "usda:1", "name": "Flour", "provider": "usda",
                "source_id": "1"}],
        portions=[],
        nutrients=[],
    )
    mutate(path,
           "UPDATE source SET record_count = 99 "
           "WHERE dataset_version = 'April 2025'")

    assert check_dataset(path) == []


def test_check_dataset_degrades_a_broken_rule_without_driver_text(tmp_path):
    """A file whose layout drifted away from under a content rule.

    The rule cannot run (a renamed column, a dropped table) and degrades to a
    Finding with the rule's OWN id — never the driver's text, never an
    exception type name, never a traceback.
    """
    path = write_dataset(str(tmp_path / "fc.sqlite"))
    mutate(path,
           "ALTER TABLE food RENAME COLUMN tokens TO tokens_x",
           "DROP TABLE portion")

    findings = check_dataset(path)

    assert any(f.rule_id == "structure" for f in findings)
    degraded = [f for f in findings if f.rule_id != "structure"]
    assert {f.rule_id for f in degraded} == {
        "portion_grams_nonpositive", "portion_method_empty",
        "portion_confidence_out_of_range",
    }
    for finding in findings:
        assert "\n" not in finding.detail
        lowered = finding.detail.lower()
        assert "no such" not in lowered       # sqlite3's own message text
        assert "sqlite3" not in lowered
        for name in ("OperationalError", "DatabaseError", "ProgrammingError",
                     "IntegrityError", "InterfaceError"):
            assert name not in finding.detail  # no exception type names
    for finding in degraded:
        assert finding.detail == (
            "could not be evaluated: the file layout drifted — see the "
            "structure finding(s)"
        )


def test_check_dataset_finds_the_bundled_payloads_record_count_over_promise(
        monkeypatch):
    """The gate's first real bug, found in shipped data.

    foodcore/data/bundled.json declares record_count 10 for its single food row
    (internal:water). The card that introduced this gate said: surface it —
    do not weaken the rule or edit shipped data. Until the payload is fixed
    (record_count 10 -> 1, or ten food rows), this test pins the mismatch;
    when it is fixed, flip it to expect [].
    """
    monkeypatch.delenv(DATASET_ENV_VAR, raising=False)

    findings = check_dataset(None)

    assert [f.rule_id for f in findings] == ["record_count_mismatch"]
    assert "internal" in findings[0].detail


def test_datasets_module_does_not_import_an_engine_at_module_scope():
    """The module-scope import invariant, stated as a ledger.

    foodcore/datasets.py must have NO module-scope import of foodcore.nutrition
    or any other engine: the nutrient rule lazy-imports NUTRIENTS inside its body,
    and a top-level import would drag an engine (and everything it pulls in)
    into every host that only reads reference data. Parsed with ast, because
    a runtime check cannot see an import that was removed again.
    """
    import ast
    import pathlib

    import foodcore

    tree = ast.parse(
        pathlib.Path(foodcore.datasets.__file__).read_text(encoding="utf-8")
    )
    engines = set(foodcore._ENGINES)
    for node in tree.body:                    # TOP-LEVEL statements only
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = ([node.module] if node.module else []) + [
                alias.name for alias in node.names
            ]
        else:
            continue
        for name in names:
            parts = set(name.split("."))
            assert not parts & engines, (
                f"foodcore/datasets.py imports {name!r} at module scope — engines "
                f"({', '.join(sorted(engines))}) may only be imported inside "
                "a rule body"
            )


# --- ids longer than Provenance allows --------------------------------------
# A dataset's ids are whatever its provider issued, and the engine joins two of
# them into ``food#portion``. Neither is a value a caller passed, so neither
# may make a lookup raise. Mutation-checked 2026-12-25: without bounded_ref at
# the two call sites in datasets.py, all four tests below raise ValueError.

def write_long_id_dataset(path, food_id, row_id):
    key = f"off:{food_id}"
    build_dataset(
        path,
        sources=[SourceRecord("off", "x", "2025-04-01", "ODbL-1.0")],
        foods=[{"key": key, "name": "Flour, wheat, white", "provider": "off",
                "source_id": food_id}],
        portions=[{"food_key": key, "measure": "Cup", "grams": 125.0,
                   "method": "measured", "confidence": 0.95, "source_id": row_id}],
        nutrients=[{"food_key": key, "nutrient": "Calories", "per_100g": 364.0,
                    "unit": "kcal", "method": "measured", "confidence": 0.95,
                    "source_id": row_id}],
        builder="test",
    )
    return load_dataset(str(path), allow_minimal=False), key


@pytest.mark.parametrize("food_id, row_id", [
    ("sku-" + "9" * 66, "row-" + "7" * 66),        # two 70-character ids
    ("0123456789012", "portion-" + "a" * 120),     # a barcode and a long row id
    ("0123456789012", "row\t7"),                   # a tab in a row id
])
def test_portion_grams_resolves_when_the_joined_id_would_be_refused(
        tmp_path, food_id, row_id):
    dataset, key = write_long_id_dataset(tmp_path / "fc.sqlite", food_id, row_id)

    got = dataset.portion_grams(key, "cup", version=VERSION)

    assert got.resolved and got.value == 125.0
    assert re.fullmatch(r"row\(2:[0-9a-f]{12}\)", got.provenance.source_id)
    # Everything else about the citation is what the file says.
    assert (got.provenance.source, got.provenance.license) == ("off", "ODbL-1.0")


@pytest.mark.parametrize("row_id", ["n" * 129, "n\t1"])
def test_nutrient_per_100g_resolves_when_the_row_id_would_be_refused(
        tmp_path, row_id):
    dataset, key = write_long_id_dataset(tmp_path / "fc.sqlite", "1", row_id)

    got = dataset.nutrient_per_100g(key, "calories", version=VERSION)

    assert got.resolved and got.value == 364.0
    assert re.fullmatch(r"row\(1:[0-9a-f]{12}\)", got.provenance.source_id)


def test_ids_that_fit_are_cited_verbatim(tmp_path):
    dataset, key = write_long_id_dataset(tmp_path / "fc.sqlite", "168894", "p1")

    assert dataset.portion_grams(
        key, "cup", version=VERSION).provenance.source_id == "168894#p1"
    assert dataset.nutrient_per_100g(
        key, "calories", version=VERSION).provenance.source_id == "p1"
