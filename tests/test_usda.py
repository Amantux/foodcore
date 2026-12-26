"""The adapter's job: turn the published CSV schema into usable portion weights.

Every expected number here was read out of the real USDA export, not invented.

Two fixtures, two concerns. `export` is the PARSE result and is what the tests
about reading USDA's schema assert against. `dataset` is a real built dataset
file, and is what the tests about *resolution policy* use — that policy moved
into the one `Dataset` when the two Dataset classes were collapsed, and it is
only honest to test it where it now lives.
"""
import csv
import os

import pytest

from foodcore.nutrition import NUTRIENTS, commensurable
from foodcore.sources.usda import (
    NUTRIENT_NAME_UNIT_EXCLUSIONS,
    NUTRIENT_NAMES,
    UsdaImportError,
    load_fdc_csv,
    parse_portion_text,
)
from foodcore.units import normalise_unit, singularise, unit_kind

from .conftest import FIXTURE_DIR, FIXTURE_RETRIEVED, FIXTURE_VERSION

FLOUR = "168894"        # Wheat flour, white, all-purpose, enriched, bleached
ONION = "170000"        # Onions, raw
RICE_RAW = "168877"     # Rice, white, long-grain, regular, raw, enriched
RICE_COOKED = "168878"  # Rice, white, long-grain, regular, enriched, cooked
GARLIC = "169230"       # Garlic, raw
EGG_WHITE = "172183"    # Egg, white, raw, fresh
TOMATO_CAN = "170051"   # Tomatoes, red, ripe, canned, packed in tomato juice


# --- loading ----------------------------------------------------------------

def test_fixture_is_small_enough_to_commit():
    total = sum(
        os.path.getsize(os.path.join(FIXTURE_DIR, f))
        for f in os.listdir(FIXTURE_DIR)
    )
    assert total < 256 * 1024, "the bulk USDA export must never be committed"


def test_loads_foods_and_portions(export):
    assert len(export.foods) >= 30
    assert export.source == "usda"  # provenance.SOURCES member, not an edition
    assert export.license == "CC0-1.0"
    assert export.version == FIXTURE_VERSION
    assert export.retrieved == FIXTURE_RETRIEVED
    assert export.food(FLOUR).description.startswith("Wheat flour, white, all-purpose")


def test_a_food_key_namespaces_the_provider(export):
    # Two providers may both number a food "1"; the dataset key must not.
    assert export.food(FLOUR).key == f"usda:{FLOUR}"
    assert export.food(FLOUR).provider == "usda"


def test_retrieved_defaults_to_the_datasets_own_publication_date():
    """Not the clock: loading the same export twice must give the same provenance."""
    d1 = load_fdc_csv(FIXTURE_DIR)
    d2 = load_fdc_csv(FIXTURE_DIR)
    assert d1.retrieved == d2.retrieved
    assert d1.retrieved.startswith("20")


def test_version_inferred_from_an_upstream_directory_name():
    from foodcore.sources.usda import infer_version
    assert infer_version(
        "/data/FoodData_Central_sr_legacy_food_csv_2018-04"
    ) == "sr_legacy_food/2018-04"
    assert infer_version("/data/whatever") == "unknown"


def test_a_missing_directory_is_a_typed_error():
    with pytest.raises(UsdaImportError):
        load_fdc_csv("/nonexistent/fdc")


def test_a_directory_that_is_not_an_export_is_a_typed_error(tmp_path):
    with pytest.raises(UsdaImportError) as exc:
        load_fdc_csv(str(tmp_path))

    assert "food.csv" in str(exc.value)


# --- schema trap 1: the unit hides in `modifier` ----------------------------

def test_sr_legacy_unit_is_read_out_of_the_modifier_text():
    """measure_unit_id 9999 is 'undetermined'; the unit is free text."""
    unit, size, qual = parse_portion_text("undetermined", "cup, chopped", "")
    assert (unit, size) == ("cup", None)
    assert qual == "chopped"


def test_foundation_food_unit_is_read_out_of_measure_unit():
    unit, size, qual = parse_portion_text("tablespoon", "", "")
    assert (unit, size, qual) == ("tbsp", None, "")


@pytest.mark.parametrize(("modifier", "unit", "size"), [
    ("medium (2-1/2\" dia)", "piece", "medium"),      # 1 medium onion
    ("large", "piece", "large"),                      # 1 large egg
    ("extra large", "piece", "extra large"),
    ("fruit (2-5/8\" dia)", "piece", None),           # 1 orange
    ("slice, large (1/4\" thick)", "slice", "large"),
    ("stalk, medium (7-1/2\" - 8\" long)", "stalk", "medium"),
    ("cloves", "clove", None),
    ("can (303 x 406)", "can", None),
    ("package (10 oz)", "package", None),
    ("cup (4.86 large eggs)", "cup", None),
    ("tsp unpacked", "tsp", None),
    ("NLEA serving", "serving", None),
    ("bunch", "bunch", None),
])
def test_real_modifier_strings_from_the_export(modifier, unit, size):
    got_unit, got_size, _ = parse_portion_text("undetermined", modifier, "")
    assert (got_unit, got_size) == (unit, size)


def test_unparseable_modifiers_are_kept_but_not_guessed():
    """'lemon yields' means 'the juice of one lemon'. Inventing a unit for it
    would be exactly the fabrication this module refuses."""
    unit, size, _ = parse_portion_text("undetermined", "lemon yields", "")
    assert unit is None and size is None


def test_an_unnameable_portion_is_counted_not_guessed_at(export):
    """The 'lemon yields' rows above reach the loader too. They are skipped —
    and the skip is REPORTED, because a silent drop is indistinguishable from
    an export that never had the row."""
    assert export.stats.skipped_portions > 0
    assert "skipped" in export.stats.report()


# --- schema trap 2: `amount` is not always 1 --------------------------------

def test_grams_per_unit_divides_by_amount(export):
    """'3 cloves = 9 g' is 3 g per clove, not 9."""
    garlic = export.food(GARLIC)
    rows = [p for p in garlic.portions if p.measure == "clove"]
    assert {round(p.grams_per_unit, 3) for p in rows} == {3.0}
    assert any(p.amount == 3 and p.gram_weight == 9 for p in rows)


def test_the_upstream_amount_survives_into_the_dataset_file(dataset):
    """MUTATION GUARD for the storage layer.

    `amount` is not a parse-time curiosity to be divided away on the way in:
    a reader must be able to see that upstream published "3 cloves = 9 g". The
    importer that was deleted stored only `grams/amount` and lost it, which
    also meant nothing downstream could tell a per-unit figure from a published
    one. If this goes red, the column was dropped.
    """
    garlic = dataset.food_record(f"usda:{GARLIC}")
    rows = [p for p in garlic.portions if p.measure == "clove"]

    assert any(p.amount == 3 and p.gram_weight == 9 for p in rows)
    assert {round(p.grams_per_unit, 3) for p in rows} == {3.0}


# --- portion selection -------------------------------------------------------

def test_portion_prefers_the_unqualified_row(export):
    """Onions publish 'cup, chopped' 160 g and 'cup, sliced' 115 g; neither is
    the plain cup, so a bare 'cup' must not silently pick one."""
    onion = export.food(ONION)
    assert onion.portion("cup") is None
    flour = export.food(FLOUR)
    assert flour.portion("cup").grams_per_unit == 125.0


def test_size_words_are_first_class(export):
    onion = export.food(ONION)
    assert onion.portion("piece", "small").grams_per_unit == 70.0
    assert onion.portion("piece", "medium").grams_per_unit == 110.0
    assert onion.portion("piece", "large").grams_per_unit == 150.0


def test_portion_selection_is_stable_across_loads():
    a = load_fdc_csv(FIXTURE_DIR)
    b = load_fdc_csv(FIXTURE_DIR)
    for rec in a.foods:
        other = b.food(rec.source_id)
        for measure in ("cup", "tbsp", "piece", "slice"):
            pa, pb = rec.portion(measure), other.portion(measure)
            assert (pa.source_id if pa else None) == (pb.source_id if pb else None)


def test_the_dataset_file_picks_the_same_portion_as_the_parse(export, dataset):
    """The stability claim has to hold where it now lives.

    `portion()` ties-break on seq_num then source_id, and after the collapse
    the rows reach it via `ORDER BY measure, size, qualifier, source_id` out of
    SQLite rather than in CSV order. Comparing the two paths is what proves the
    round trip did not change which row wins — the test above only ever
    compared the parser against itself.
    """
    for rec in export.foods:
        stored = dataset.food_record(rec.key)
        assert stored is not None, rec.key
        for measure in ("cup", "tbsp", "piece", "slice", "clove"):
            parsed = rec.portion(measure)
            from_file = stored.portion(measure)
            assert (parsed.source_id if parsed else None) == (
                from_file.source_id if from_file else None
            ), f"{rec.description} / {measure}"


def test_nutrients_are_loaded_but_not_interpreted(export):
    """Nutrition arithmetic belongs to a sibling module; the adapter only
    carries the per-100 g rows through."""
    flour = export.food(FLOUR)
    assert flour.nutrients, "expected per-100g nutrient rows on the fixture"
    amount, unit = next(iter(flour.nutrients.values()))
    assert isinstance(amount, float) and isinstance(unit, str)


def test_nutrients_are_keyed_by_foodcores_own_vocabulary(export):
    """Not by USDA's numeric id. An engine must be able to ask for "protein"
    without knowing that FDC calls it 1003, and the dataset file stores the
    same key, so the parse and the read agree."""
    flour = export.food(FLOUR)

    assert set(flour.nutrients) <= set(NUTRIENT_NAMES.values())
    assert "protein" in flour.nutrients


# --- ONE vocabulary: the registry is the contract --------------------------
#
# These three are the guard on the defect this module and `nutrition.py` spent
# a release disagreeing about. The importer mapped 11 ids of its own invention
# (`energy`, `carbohydrate`, `fat_total`, `fat_saturated`, `sugars`) while the
# registry declared 26 (`calories`, `carbs`, `fat`, `saturated_fat`, `sugar`,
# …); only 5 ids were common to both. Nothing failed, because an undeclared id
# is still stored and still totalled — so the importer looked like it had
# imported and every consumer saw "this food has no data" for 21 of the 26
# nutrients it was told it could ask for.

def _published_nutrient_units() -> dict[str, set[str]]:
    """Lower-cased FDC nutrient name -> every unit USDA publishes it in.

    From `fixtures/fdc_nutrient_units.csv`, which is derived from the real
    exports (SR Legacy 2018-04 and Foundation 2025-04-24) and lists only rows
    that actually carry data in at least one of them. Re-derive it, don't
    hand-edit it, if a newer export is adopted.
    """
    path = os.path.join(os.path.dirname(FIXTURE_DIR), "fdc_nutrient_units.csv")
    published: dict[str, set[str]] = {}
    with open(path, newline="") as handle:
        for row in csv.DictReader(handle):
            published.setdefault(row["name"].strip().lower(), set()).add(
                row["unit_name"].strip().lower()
            )
    return published


def test_importer_targets_are_a_subset_of_the_declared_registry():
    """THE guard. Every id this module can emit must be declared in
    `nutrition.NUTRIENTS`.

    A mapping to an undeclared id must fail HERE, loudly, at the moment it is
    written — not years later in a host app as a nutrient that is silently
    always absent. The subset direction is the load-bearing one: the registry
    is allowed to declare more than this export happens to contain (vitamin
    A/D/E/K are not on every food), but the importer is never allowed to invent
    a name the public surface has not declared.
    """
    targets = set(NUTRIENT_NAMES.values())
    undeclared = sorted(targets - set(NUTRIENTS))

    assert not undeclared, (
        "usda.NUTRIENT_NAMES maps onto nutrient ids that nutrition.NUTRIENTS "
        f"does not declare: {undeclared}. Rows stored under these keys are "
        "unreadable by every consumer — declare them with `_n(...)` in the "
        "registry, or map to the declared id instead of inventing one."
    )


def test_every_mapped_name_is_really_published_in_a_convertible_unit():
    """The subset test's other half, checked against the REAL published units.

    Agreeing on the *name* and disagreeing on the *unit* is the same bug one
    level down: the name map fixes which KEY a row lands on and says nothing
    about whether the value can be read in that key's declared unit. Mapping
    "Vitamin A, IU" instead of "Vitamin A, RAE" is a one-character slip that
    stores IU under a µg-declared key, and every reader then scales it as
    micrograms.

    This reads `fixtures/fdc_nutrient_units.csv` — the real `(name, unit_name)`
    pairs USDA publishes, extracted from both the SR Legacy 2018-04 and
    Foundation 2025-04-24 exports. Asserting against the export rather than
    against our own dict is the point: an earlier version of this test only
    checked that `NUTRIENTS[key].unit` was a unit `nutrition.py` knows, which
    is a tautology about a hand-written literal and stayed green when vitamin A
    was deliberately mapped to the IU row.
    """
    published = _published_nutrient_units()

    for name, key in sorted(NUTRIENT_NAMES.items()):
        units = published.get(name)
        assert units, (
            f"NUTRIENT_NAMES maps {name!r} -> {key!r}, but USDA publishes no "
            "nutrient by that name in either export. The mapping is dead: it "
            "can never match a row. Check the exact published spelling in "
            "fixtures/fdc_nutrient_units.csv."
        )
        declared = NUTRIENTS[key]
        usable = [u for u in units
                  if (name, u) not in NUTRIENT_NAME_UNIT_EXCLUSIONS
                  and commensurable(u, declared.unit)]
        assert usable, (
            f"{name!r} -> {key!r}: USDA publishes it in {sorted(units)}, none "
            f"of which converts to {declared.unit!r} as declared for {key!r}. "
            "IU is the usual culprit — it is compound-specific, so there is no "
            "factor. Map the µg/mg row instead."
        )


def test_a_row_in_an_unconvertible_unit_is_refused_by_the_loader(tmp_path):
    """MUTATION GUARD for the unit check inside `load_fdc_csv`.

    The tests either side of this one police the MAP. Neither notices if the
    LOADER stops checking, because the map it reads is correct — so this drives
    the real parse with rows whose unit the engine cannot convert and asserts
    they never land in the dataset.

    Both inputs are real units FDC publishes (IU for vitamin A, MG_ATE for a
    vitamin E entry). A future export renaming a row we already map is the
    realistic way an unconvertible unit arrives under a mapped name, and then
    only this check stands between it and a number every reader mis-scales.
    """
    tmp_path.joinpath("food.csv").write_text(
        "fdc_id,data_type,description\n1,sr_legacy_food,Carrots\n"
    )
    # The same NAMES foodcore maps, but published in units it cannot convert.
    tmp_path.joinpath("nutrient.csv").write_text(
        "id,name,unit_name\n"
        '1106,"Vitamin A, RAE",IU\n'
        '1109,"Vitamin E (alpha-tocopherol)",MG_ATE\n'
        '1162,"Vitamin C, total ascorbic acid",MG\n'
        '1092,"Potassium, K",\n'
    )
    tmp_path.joinpath("food_nutrient.csv").write_text(
        "fdc_id,nutrient_id,amount\n"
        "1,1106,500.0\n"
        "1,1109,2.0\n"
        "1,1162,5.9\n"
        "1,1092,320.0\n"
    )

    export = load_fdc_csv(str(tmp_path), version="v1", retrieved="2026-01-01")
    stored = export.food("1").nutrients

    assert "vitamin_a_rae" not in stored, (
        f"IU stored under a µg-declared key: {stored.get('vitamin_a_rae')}"
    )
    assert "vitamin_e" not in stored
    # A BLANK unit is refused too, rather than defaulted to grams. The loader
    # used to do `or "g"`, which for a mg-declared mineral is a silent
    # factor-of-1000 and for an energy row is a mass unit on an energy key.
    assert "potassium" not in stored, (
        f"a blank unit_name was assumed to be grams: {stored.get('potassium')}"
    )
    # The convertible row on the same food still imports: the guard rejects
    # rows, not foods.
    assert stored["vitamin_c"] == (5.9, "mg")
    # Refused, and SAID so — naming the unit and the declared target.
    report = export.stats.report()
    assert "not convertible" in report and "vitamin_a_rae" in report


def test_the_units_the_engine_cannot_convert_are_left_unmapped():
    """The named half of the map tests: the specific rows we must NOT take.

    These are real, high-coverage rows that look tempting — Vitamin A, IU is on
    MORE foods (7,356) than the RAE row (6,918) — and taking any of them would
    put an unconvertible unit under a declared key.
    """
    published = _published_nutrient_units()

    for name, unit in [("vitamin a, iu", "iu"),
                       ("vitamin d (d2 + d3), international units", "iu")]:
        assert unit in published.get(name, ()), (
            f"fixture no longer lists {name!r} in {unit!r} — if USDA changed "
            "the export, re-derive the fixture before trusting this test."
        )
        assert name not in NUTRIENT_NAMES, (
            f"{name!r} is published only in {unit!r}, which nutrition.py "
            "cannot convert. Mapping it stores a number no reader can scale."
        )


def test_the_second_energy_row_is_excluded_by_unit_not_by_luck():
    """MUTATION GUARD for NUTRIENT_NAME_UNIT_EXCLUSIONS.

    Both FDC "Energy" rows carry the name `energy`, so the name map alone
    cannot tell them apart and silently stores whichever `food_nutrient.csv`
    reaches first. Remove the exclusion and this test must fail.
    """
    assert ("energy", "kj") in NUTRIENT_NAME_UNIT_EXCLUSIONS
    assert NUTRIENT_NAMES["energy"] == "calories"
    assert NUTRIENTS["calories"].unit == "kcal"


def test_kilojoule_energy_row_is_dropped_by_the_loader(tmp_path):
    """The behavioural half of the test above.

    Asserting the constant's contents passes even if the loader never consults
    it, which is exactly the vacuous-guard shape. This drives the real parse
    with the kJ row FIRST in file order, so first-wins would store kJ.
    """
    tmp_path.joinpath("food.csv").write_text(
        "fdc_id,data_type,description\n1,sr_legacy_food,Flour\n"
    )
    tmp_path.joinpath("nutrient.csv").write_text(
        "id,name,unit_name\n"
        "1062,Energy,kJ\n"
        "1008,Energy,KCAL\n"
    )
    tmp_path.joinpath("food_nutrient.csv").write_text(
        "fdc_id,nutrient_id,amount\n"
        "1,1062,1523.0\n"
        "1,1008,364.0\n"
    )

    export = load_fdc_csv(str(tmp_path), version="v1", retrieved="2026-01-01")

    assert export.food("1").nutrients["calories"] == (364.0, "kcal")
    assert "energy" not in export.food("1").nutrients
    # Dropped, but reported — and the report says why rather than telling the
    # operator to add a name that is already mapped.
    assert "NUTRIENT_NAME_UNIT_EXCLUSIONS" in export.stats.report()


def test_both_published_spellings_of_total_sugars_map_to_one_key():
    # SR Legacy says "Sugars, Total"; Foundation says the NLEA-qualified name.
    # Which id carries which spelling MOVES between exports, so mapping only
    # one drops sugar for whichever export uses the other.
    assert NUTRIENT_NAMES["sugars, total"] == "sugar"
    assert NUTRIENT_NAMES["total sugars"] == "sugar"


def test_two_spellings_disagreeing_is_reported_not_silently_last_wins(tmp_path):
    """MUTATION GUARD for the two-spellings map added alongside it.

    Mapping two upstream names onto one foodcore key means a food publishing
    BOTH rows gets whichever appeared later in `food_nutrient.csv` — a silent
    choice between two different numbers. This module's stated rule is that
    nothing is dropped silently, so the first is kept (file order is stable, so
    the choice is reproducible) and the clash is counted like any other
    unusable row.
    """
    tmp_path.joinpath("food.csv").write_text(
        'fdc_id,data_type,description\n1,sr_legacy_food,"Jam, strawberry"\n'
    )
    tmp_path.joinpath("nutrient.csv").write_text(
        "id,name,unit_name\n"
        "2000,\"Sugars, Total\",G\n"
        "1063,\"Total Sugars\",G\n"
    )
    tmp_path.joinpath("food_nutrient.csv").write_text(
        "fdc_id,nutrient_id,amount\n"
        "1,2000,48.0\n"
        "1,1063,51.5\n"
    )

    export = load_fdc_csv(str(tmp_path), version="v1", retrieved="2026-01-01")

    assert export.food("1").nutrients["sugar"] == (48.0, "g")   # first, not last
    clashes = [k for k in export.stats.unmapped_nutrients if "duplicate" in k]
    assert clashes, export.stats.unmapped_nutrients
    assert "sugar" in export.stats.report()


def test_energy_is_stored_in_kcal_not_upstreams_casing(export):
    amount, unit = export.food(FLOUR).nutrients["calories"]

    assert unit == "kcal"
    assert amount > 0


# --- name resolution: raw vs cooked must not merge (spec FR-01) -------------

def test_raw_and_cooked_rice_are_different_foods(export):
    raw, cooked = export.food(RICE_RAW), export.food(RICE_COOKED)
    assert raw.source_id != cooked.source_id
    assert raw.portion("cup").grams_per_unit == 185.0
    assert cooked.portion("cup").grams_per_unit == 158.0
    assert "raw" in raw.states and "cooked" in cooked.states


def test_bare_rice_is_raw_by_a_convention_that_says_so(dataset):
    """Raw and cooked still never merge. The bare word takes the raw row from
    the reviewed table, says it did, and still offers the cooked one."""
    match = dataset.resolve_food("rice")
    assert match.confident and match.food.source_id == RICE_RAW
    assert "RAW" in match.convention
    ids = {rec.source_id for rec, _ in match.candidates}
    assert {RICE_RAW, RICE_COOKED} <= ids
    # The refusal must carry what settles it for a human.
    assert "raw" in match.describe() and "cooked" in match.describe()


@pytest.mark.parametrize(("query", "fdc_id"), [
    ("cooked rice", RICE_COOKED),
    ("raw rice", RICE_RAW),
])
def test_naming_the_state_resolves_it(dataset, query, fdc_id):
    match = dataset.resolve_food(query)
    assert match.confident and match.food.source_id == fdc_id


def test_dry_and_cooked_oats_also_stay_apart(dataset):
    assert dataset.resolve_food("oats").convention
    assert dataset.resolve_food("dry oats").confident
    # "cooked with water (…)" is a phrase, not a name part, so this is offered
    # rather than assumed — as it always was against the shipped dataset, which
    # has several cooked oats.
    cooked = dataset.resolve_food("cooked oats")
    assert not cooked.confident
    assert "cooked" in cooked.candidates[0][0].states


def test_a_substring_is_not_evidence_of_being_the_same_substance(dataset):
    """myMeal's density table weighed peanut butter as butter because 'butter'
    is a substring. Head-noun scoring is what prevents that."""
    assert dataset.resolve_food("butter").food.description == "Butter, salted"
    pb = dataset.resolve_food("peanut butter")
    assert pb.confident and pb.food.description.startswith("Peanut butter")


def test_a_candidate_must_contain_the_query_as_WHOLE_tokens(dataset):
    """'egg' must never be evidence for 'eggplant'.

    Note on where this is enforced: the SQL prefilter is space-padded
    (`tokens LIKE '% egg %'`) so it narrows on whole tokens, but that is a
    SPEED measure only — the Python re-check below it would reject a substring
    candidate anyway. Mutation-checked 2026-10-16: removing the padding changes
    no result, so this test is deliberately written against the observable
    guarantee rather than pretending to guard the padding.
    """
    for rec, _ in dataset.resolve_food("egg").candidates:
        assert "egg" in rec.tokens, rec.description


def test_unique_full_token_coverage_resolves(dataset):
    assert dataset.resolve_food("egg white").food.source_id == EGG_WHITE
    assert dataset.resolve_food("egg whites").food.source_id == EGG_WHITE


def test_partial_coverage_is_not_a_match(dataset):
    assert dataset.resolve_food("unicorn tenderloin").candidates == ()


def test_sugar_without_a_qualifier_is_granulated_by_convention(dataset):
    match = dataset.resolve_food("sugar")
    assert match.food.source_id == "169655" and match.convention
    assert dataset.resolve_food("brown sugar").confident


def test_resolving_by_fdc_id_is_always_confident(dataset):
    match = dataset.resolve_food(TOMATO_CAN)
    assert match.confident and match.food.source_id == TOMATO_CAN


def test_resolving_by_dataset_key_is_always_confident(dataset):
    match = dataset.resolve_food(f"usda:{TOMATO_CAN}")
    assert match.confident and match.food.source_id == TOMATO_CAN


def test_a_wildcard_in_a_query_is_not_a_wildcard(dataset):
    """`%` and `_` are LIKE metacharacters. Unescaped, '_' would match any
    character and quietly widen every query that contains one."""
    assert dataset.resolve_food("ric_").candidates == ()
    assert dataset.resolve_food("%").candidates == ()


# --- vocabulary --------------------------------------------------------------

@pytest.mark.parametrize(("raw", "canon"), [
    ("Cups", "cup"), ("tablespoons", "tbsp"), ("fl. oz.", "fl oz"),
    ("lbs", "lb"), ("grammes", "g"), ("cloves", "clove"), ("cans", "can"),
    ("fruit", "piece"), ("each", "piece"),
])
def test_unit_spellings_normalise(raw, canon):
    assert normalise_unit(raw) == canon


def test_count_and_package_units_are_not_volumes():
    assert unit_kind("clove") == "count"
    assert unit_kind("can") == "package"
    assert unit_kind("cup") == "volume"
    assert unit_kind("lb") == "mass"
    assert unit_kind("furlong") is None


@pytest.mark.parametrize(("word", "expected"), [
    ("tomatoes", "tomato"), ("onions", "onion"), ("whites", "white"),
    ("berries", "berry"), ("glass", "glass"),
])
def test_singularise(word, expected):
    assert singularise(word) == expected
