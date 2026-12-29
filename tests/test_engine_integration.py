"""The engines joined end to end: a real ``Dataset`` → ``Composition`` →
``evaluate_line`` / ``compute_recipe``.

Every other test file exercises one engine with hand-built inputs for the
next. That leaves the join itself — what a host app actually does — covered
by nothing: a weight from ``Dataset.portion_grams`` or ``convert``, nutrient
rows from ``Dataset.nutrient_per_100g``, both fed to the nutrition engine.
These four go through the built SQLite file the way a host does, and pin the
properties the join must keep: it multiplies rather than copies, a confident
name behaves like a key, a mass needs no portion row, and a nutrient the
source does not report is unknown — never zero.

The ``Composition`` is assembled here, in the test, on purpose: FoodCore does
not ship a public "composition from a dataset" function, and each host builds
its own. This file is not that function.
"""

import pytest

from foodcore import SourceRecord, build_dataset, load_dataset, rule_version
from foodcore.convert import convert
from foodcore.nutrition import (
    BASIS_UNSPECIFIED,
    Composition,
    NutrientAmount,
    RecipeInput,
    RecipeLine,
    compute_recipe,
    evaluate_line,
)
from foodcore.provenance import Provenance, Resolved, Unresolved

CONVERT = rule_version("convert")
NUTRITION = rule_version("nutrition")

#: The four a food label leads with. Asked for explicitly, so a nutrient the
#: source is silent on has to come back as something.
NUTRIENTS = ("calories", "protein", "carbs", "fat")

#: Lemon juice, raw — an unqualified cup of 244 g, 22 kcal per 100 g, and all
#: four nutrients reported.
LEMON_JUICE = "usda:167747"

#: Built below: reports calories and protein and says NOTHING about carbs or fat.
PARTIAL = "usda:1"


def composition_from(dataset, record):
    """The food's published nutrients, one ``nutrient_per_100g`` row at a time.

    A nutrient the dataset does not report is left OUT of ``per_100g`` — that
    absence is what the nutrition engine turns into ``nutrient_not_reported``.
    The composition cites the weakest of the rows it was built from.
    """
    per_100g, provs = {}, []
    for nid in NUTRIENTS:
        outcome = dataset.nutrient_per_100g(record.key, nid, version=NUTRITION)
        if outcome.resolved:
            per_100g[nid] = NutrientAmount(outcome.value, outcome.unit)
            provs.append(outcome.provenance)
    return Composition(
        food_id=record.key,
        description=record.description,
        basis=BASIS_UNSPECIFIED,
        per_100g=per_100g,
        provenance=min(provs, key=lambda p: p.confidence),
    )


def one_line(dataset, record, grams):
    return RecipeLine(record.description, grams, composition_from(dataset, record))


def test_a_cup_weighed_by_the_dataset_times_its_nutrient_rows(dataset):
    """Via the food key — the dataset's own primary key, never a guess."""
    record = dataset.food_record(LEMON_JUICE)
    cup = dataset.portion_grams(LEMON_JUICE, "cup", version=CONVERT)
    assert isinstance(cup, Resolved) and cup.value == 244.0

    line = evaluate_line(one_line(dataset, record, cup), nutrients=NUTRIENTS)

    assert line.blocked is None and line.unresolved == {}
    assert set(line.values) == set(NUTRIENTS)
    for value in line.values.values():
        assert isinstance(value, Resolved)
        assert isinstance(value.provenance, Provenance)
        assert value.value > 0
    # 1 cup = 244 g; 22 kcal per 100 g. The join multiplies, it does not copy.
    assert line.values["calories"].value == pytest.approx(244 * 22 / 100)
    # And the answer still says where both halves came from.
    assert line.values["calories"].provenance.source == "usda"
    assert line.values["calories"].provenance.license == "CC0-1.0"

    # The same line as a one-ingredient recipe totals to the same number.
    recipe = compute_recipe(
        RecipeInput("lemon juice", 2, [one_line(dataset, record, cup)]),
        nutrients=NUTRIENTS,
    )
    total = recipe.per_recipe["calories"]
    assert isinstance(total.outcome, Resolved)
    assert total.outcome.value == pytest.approx(244 * 22 / 100)
    assert total.completeness == 1.0
    assert recipe.per_serving["calories"].outcome.value == pytest.approx(
        244 * 22 / 100 / 2)


def test_a_confident_name_joins_exactly_like_its_key(dataset):
    match = dataset.resolve_food("lemon juice")
    assert match.confident
    record = match.food
    assert record.key == LEMON_JUICE

    cup = dataset.portion_grams(record.key, "cup", version=CONVERT)
    line = evaluate_line(one_line(dataset, record, cup), nutrients=NUTRIENTS)

    assert line.blocked is None and line.unresolved == {}
    assert set(line.values) == set(NUTRIENTS)
    assert line.values["calories"].value == pytest.approx(244 * 22 / 100)


def test_a_mass_needs_no_portion_row(dataset):
    """"150 g" is definitional — the unit table already knows it, and no
    dataset is consulted to weigh it."""
    grams = convert(150, "g", "g")
    assert isinstance(grams, Resolved) and grams.value == 150
    assert grams.provenance.source == "internal"

    record = dataset.food_record(LEMON_JUICE)
    line = evaluate_line(one_line(dataset, record, grams), nutrients=NUTRIENTS)

    assert line.blocked is None and line.unresolved == {}
    assert line.values["calories"].value == pytest.approx(150 * 22 / 100)


def partial_report_dataset(tmp_path):
    """A one-food dataset built through the public writer: it reports calories
    and protein and says NOTHING about carbs or fat."""
    path = str(tmp_path / "partial.sqlite")
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0")],
        foods=[{"key": PARTIAL, "name": "Partial, reported food",
                "provider": "usda", "source_id": "1"}],
        portions=[{"food_key": PARTIAL, "measure": "Cup", "grams": 100.0,
                   "method": "measured", "confidence": 0.95, "source_id": "1"}],
        nutrients=[
            {"food_key": PARTIAL, "nutrient": "calories", "per_100g": 50.0,
             "unit": "kcal", "method": "measured", "confidence": 0.95,
             "source_id": "1"},
            {"food_key": PARTIAL, "nutrient": "protein", "per_100g": 10.0,
             "unit": "g", "method": "measured", "confidence": 0.95,
             "source_id": "1"},
        ],
        builder="test",
    )
    return load_dataset(path)


# Mutation-checked 2026-12-25: make evaluate_line answer 0.0 for a nutrient
# missing from the composition, or make Dataset.nutrient_per_100g answer 0 for
# an absent row, and this goes red. (Copying per-100 g instead of multiplying,
# or ignoring the dataset's portion weight, turns the three tests above red.)
def test_a_nutrient_the_source_does_not_report_is_unknown_never_zero(tmp_path):
    dataset = partial_report_dataset(tmp_path)
    record = dataset.food_record(PARTIAL)
    grams = convert(100, "g", "g")

    line = evaluate_line(one_line(dataset, record, grams), nutrients=NUTRIENTS)

    # The reported nutrients resolve from the dataset's own rows...
    assert line.values["calories"].value == pytest.approx(50.0)
    assert line.values["protein"].value == pytest.approx(10.0)
    # ...and the unreported ones are explicit refusals naming the nutrient —
    # never 0, and never missing from the answer.
    assert set(line.values) == {"calories", "protein"}
    assert set(line.unresolved) == {"carbs", "fat"}
    assert {u.reason for u in line.unresolved.values()} == {"nutrient_not_reported"}
    for nid in ("carbs", "fat"):
        assert nid in line.unresolved[nid].detail

    # A recipe made of that one food says the same thing in its totals.
    recipe = compute_recipe(
        RecipeInput("partial", 1, [one_line(dataset, record, grams)]),
        nutrients=NUTRIENTS,
    )
    assert recipe.per_recipe["calories"].outcome.value == pytest.approx(50.0)
    for nid in ("carbs", "fat"):
        assert isinstance(recipe.per_recipe[nid].outcome, Unresolved)
        assert recipe.per_recipe[nid].missing == ("Partial, reported food",)
