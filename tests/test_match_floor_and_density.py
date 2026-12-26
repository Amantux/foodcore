"""Confident matches, and the weights derived from them, on the REAL dataset.

A 37-food fixture cannot show any of this: being the only row that contains a
word is a property of the whole catalogue.
"""
import pytest

import foodcore
from foodcore import FoodRecord, Portion
from foodcore.convert import CONVERT_VERSION, PackageSize, convert, convert_text


@pytest.mark.parametrize("name", [
    "dried onions",       # potato chips, sour-cream and onion-flavor
    "whole oats",         # QUAKER WHOLE HEARTS, 37 g a cup
    "raw flour",          # soy flour
    "diced tomatoes",     # a Spanish rice mix
    "canned lentils",     # lentil soup with ham
    "sweetened almonds",  # almond milk
    "napa cabbage",       # only published cooked
    "fresh cabbage",      # pickled, japanese style
    "sliced apples",      # canned, sweetened, heated
    "cooked honey",       # a honey ham
    "canned ginger root", # pickled, with artificial sweetener
])
def test_a_lone_candidate_still_needs_evidence(shipped_dataset, name):
    """Mutation-checked: restoring the lone-candidate shortcut turns every row
    red, and dropping the `_TRANSFORMED` or `_CATEGORIES` test turns red the
    rows that depend on it."""
    match = shipped_dataset.resolve_food(name)
    assert match.candidates, "the row is still offered as a choice"
    assert not match.confident


@pytest.mark.parametrize("name, fdc_id", [
    ("paprika", "171329"), ("sesame oil", "171016"),
    ("light corn syrup", "168837"), ("feta", "173420"),
    ("cayenne pepper", "170932"), ("romaine lettuce", "169247"),
    ("cooked millet", "168871"), ("red lentils", "174284"),
    ("fresh thyme", "173470"), ("hard boiled egg", "173424"),
])
def test_whole_name_segments_are_evidence(shipped_dataset, name, fdc_id):
    """The floor must not cost the matches that were right: USDA files these
    under a category, so their own name is never the head noun."""
    match = shipped_dataset.resolve_food(name)
    assert match.confident
    assert match.food.source_id == fdc_id


def test_a_loose_lone_match_is_offered_not_announced_as_several(shipped_dataset):
    got = convert_text("1 cup whole oats", "g", dataset=shipped_dataset)
    assert got.reason == "ambiguous_food"
    assert len(got.options) == 1
    assert "several" not in got.detail


UNITS = ("cup", "tbsp", "tsp", "fl oz", "pint")


def test_convert_and_portion_grams_agree_on_every_food(shipped_dataset):
    """Mutation-checked: asking for a density before the qualified rows makes
    `convert` answer 39 measures that `portion_grams` refuses."""
    disagree = []
    for row in shipped_dataset._query(
            "SELECT DISTINCT food_key FROM portion WHERE qualifier <> ''"):
        food = shipped_dataset.food_record(row["food_key"])
        for unit in UNITS:
            asked = shipped_dataset.portion_grams(food.key, unit, version="convert/2")
            to_g = convert(1, unit, "g", food=food, dataset=shipped_dataset)
            from_g = convert(1, "g", unit, food=food, dataset=shipped_dataset)
            refusals = {getattr(o, "reason", "") == "qualifier_required"
                        for o in (asked, to_g, from_g)}
            if len(refusals) > 1:
                disagree.append((food.description, unit))
    assert disagree == []


def test_powdered_sugar_asks_sifted_or_unsifted_both_ways(shipped_dataset):
    sugar = shipped_dataset.food_by_source_id("169656")
    for args in ((1, "cup", "g"), (100, "g", "cup")):
        got = convert(*args, food=sugar, dataset=shipped_dataset)
        assert got.reason == "qualifier_required"
        assert [o.value for o in got.options] == ["sifted", "unsifted"]
    # Every option answers through the entry point that asked, both ways.
    assert convert(1, "cup", "g", food=sugar, dataset=shipped_dataset,
                   qualifier="sifted").value == 100.0
    assert convert(100, "g", "cup", food=sugar, dataset=shipped_dataset,
                   qualifier="sifted").value == 1.0


def test_density_comes_from_the_nearest_measure(shipped_dataset):
    """Grated parmesan: 100 g a cup, 5 g a tablespoon. A teaspoon is a third of
    the tablespoon, not a 48th of the cup (2.08 g). Mutation-checked: ignoring
    `near` returns 2.08."""
    parmesan = shipped_dataset.food_by_source_id("171247")
    got = convert(1, "tsp", "g", food=parmesan, dataset=shipped_dataset)
    assert got.value == pytest.approx(5 / 3, rel=1e-4)
    # A metric unit is a scale, not a spoon: it keeps the least-rounded row.
    ml = convert(100, "ml", "g", food=parmesan, dataset=shipped_dataset)
    assert ml.value == pytest.approx(100 * 100 / 236.588)


def test_a_conversion_undoes_itself(shipped_dataset):
    parmesan = shipped_dataset.food_by_source_id("171247")
    for unit in UNITS:
        grams = convert(1, unit, "g", food=parmesan, dataset=shipped_dataset).value
        back = convert(grams, "g", unit, food=parmesan, dataset=shipped_dataset).value
        assert back == pytest.approx(1.0), unit


def test_shredded_cheddar_names_its_own_qualifier(shipped_dataset):
    """Mutation-checked: without the re-ask this is `qualifier_required`."""
    got = convert_text("1 cup shredded cheddar", "g", dataset=shipped_dataset)
    assert got.value == 113.0
    assert got.provenance.method == "inferred"


def test_polenta_is_still_refused(shipped_dataset):
    """No SR Legacy row says polenta, and the cornmeals it could mean weigh
    122 g and 157 g a cup. Refuse rather than pick one."""
    got = convert_text("1 cup polenta", "g", dataset=shipped_dataset)
    assert got.reason == "unknown_food"


def test_the_convert_version_moves_with_the_epoch():
    assert CONVERT_VERSION == foodcore.rule_version("convert")


def test_a_package_question_can_answer_its_own_refusal(shipped_dataset):
    """A 1 lb box of powdered sugar in cups asks the same question, so it must
    accept the same answer. Mutation-checked: dropping the pass-through leaves
    a refusal no caller can satisfy."""
    sugar = shipped_dataset.food_by_source_id("169656")
    box = PackageSize(net_g=480.0, source_id="pkg:box")
    ask = convert(1, "box", "cup", food=sugar, dataset=shipped_dataset, package=box)
    assert ask.reason == "qualifier_required"
    got = convert(1, "box", "cup", food=sugar, dataset=shipped_dataset, package=box,
                  qualifier="unsifted")
    assert got.value == pytest.approx(4.0)


@pytest.mark.parametrize("name", ["sliced tomatoes", "red corn"])
def test_words_inside_a_long_head_do_not_excuse_an_unasked_for_state(
        shipped_dataset, name):
    """"Pasta with Sliced Franks in Tomato Sauce, canned entree" and "Corn with
    red and green peppers, canned". Mutation-checked: scoring the head without
    the `_TRANSFORMED` test turns both red."""
    assert not shipped_dataset.resolve_food(name).confident


def test_a_description_written_in_full_still_names_its_food(shipped_dataset):
    """Mutation-checked: leaving "or" in the query refuses this one."""
    match = shipped_dataset.resolve_food("Oil, sesame, salad or cooking")
    assert match.confident and match.food.source_id == "171016"


def test_a_fluid_ounce_is_read_off_a_jug(shipped_dataset):
    """Sour cream: 230 g a cup, 12 g a (rounded) tablespoon. Mutation-checked:
    treating fl oz as a spoon returns 24.0."""
    sour = shipped_dataset.food_by_source_id("171257")
    got = convert(1, "fl oz", "g", food=sour, dataset=shipped_dataset)
    assert got.value == pytest.approx(28.75, abs=0.01)


def test_a_weightless_row_refuses_rather_than_raises(shipped_dataset):
    """Mutation-checked: `convert` promises never to raise."""
    row = Portion(food_key="x:1", measure="cup", size=None, qualifier="",
                  amount=0.0, gram_weight=100.0)
    food = FoodRecord(key="usda:1", description="Broken", provider="usda",
                      source_id="1", portions=(row,))
    got = convert(1, "g", "cup", food=food, dataset=shipped_dataset)
    assert got.reason == "no_portion_record"
