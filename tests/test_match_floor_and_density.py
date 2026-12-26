"""Confident matches, and the weights derived from them, on the REAL dataset.

A 37-food fixture cannot show any of this: being the only row that contains a
word is a property of the whole catalogue.
"""
import pytest

import foodcore
from foodcore import FoodRecord, Portion, SourceRecord
from foodcore.convert import CONVERT_VERSION, PackageSize, convert, convert_text
from foodcore.rules.household_v1 import (
    AS_IS,
    HOUSEHOLD_FOODS,
    REFUSED_NAMES,
    household_source_id,
    picks_a_state,
)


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


def test_a_cup_of_raw_peppers_asks_which_way_they_were_cut_both_ways(shipped_dataset):
    peppers = shipped_dataset.food_by_source_id("170108")
    for args in ((1, "cup", "g"), (149, "g", "cup")):
        got = convert(*args, food=peppers, dataset=shipped_dataset)
        assert got.reason == "qualifier_required"
        assert [o.value for o in got.options] == ["chopped", "sliced"]
    # Every option answers through the entry point that asked, both ways.
    assert convert(1, "cup", "g", food=peppers, dataset=shipped_dataset,
                   qualifier="chopped").value == 149.0
    assert convert(149, "g", "cup", food=peppers, dataset=shipped_dataset,
                   qualifier="chopped").value == 1.0


@pytest.mark.parametrize("fdc_id, as_is, grams, other, other_grams", [
    ("169656", "unsifted", 120.0, "sifted", 100.0),   # powdered sugar
    ("170859", "fluid", 238.0, "whipped", 120.0),     # heavy cream
    ("170858", "fluid", 239.0, "whipped", 120.0),     # light whipping cream
])
def test_a_plain_name_takes_the_as_is_state_and_says_so(
        shipped_dataset, fdc_id, as_is, grams, other, other_grams):
    """Mutation-checked: emptying AS_IS refuses; claiming "calculated" or 0.9
    for the assumption, or dropping "?assumed=", fails too."""
    ds, food = shipped_dataset, shipped_dataset.food_by_source_id(fdc_id)
    there = convert(1, "cup", "g", food=food, dataset=ds)
    looked_up = ds.portion_grams(food.key, "cup", version=CONVERT_VERSION)
    back = convert(grams, "g", "cup", food=food, dataset=ds)
    box = convert(1, "box", "cup", food=food, dataset=ds,
                  package=PackageSize(net_g=grams, source_id="pkg:box"))
    assert (there.value, looked_up.value, back.value, box.value) == (grams, grams, 1.0, 1.0)
    for got in (there, looked_up, back, box):
        assert got.provenance.method == "inferred"
        assert got.provenance.confidence == 0.6
        assert got.provenance.source_id.endswith(f"?assumed={as_is}")
    said = convert(1, "cup", "g", food=food, dataset=ds, qualifier=other)
    assert (said.value, said.provenance.method) == (other_grams, "calculated")
    assert "assumed" not in said.provenance.source_id


@pytest.mark.parametrize("text, grams", [
    ("1 cup heavy cream", 238.0), ("1 cup whipped heavy cream", 120.0),
    ("1 cup powdered sugar", 120.0), ("1 cup sifted powdered sugar", 100.0),
    ("1 cup sifted icing sugar", 100.0),
])
def test_a_written_state_gets_its_own_weight(shipped_dataset, text, grams):
    """Mutation-checked: dropping `_said_state` refuses the written states."""
    assert convert_text(text, "g", dataset=shipped_dataset).value == grams


def test_an_instruction_after_the_name_is_not_read_as_a_measured_state(shipped_dataset):
    """"1 cup heavy cream, whipped" is a cup of liquid, whipped afterwards:
    238 g, not 120. It is not answered with either."""
    got = convert_text("1 cup heavy cream, whipped", "g", dataset=shipped_dataset)
    assert not got.resolved


def test_as_is_is_only_for_one_food_before_and_after_a_kitchen_step(shipped_dataset):
    """Both states must be published for the same row, and none may be a cut,
    a packing or a cooked state."""
    for fdc_id, (as_is, why) in AS_IS.items():
        food = shipped_dataset.food_by_source_id(fdc_id)
        states = {p.qualifier for p in food.qualified_portions("cup")}
        assert as_is in states and len(states) == 2 and why, fdc_id
        assert states <= {"fluid", "whipped", "sifted", "unsifted"}, fdc_id


@pytest.mark.parametrize("name", sorted(REFUSED_NAMES))
def test_a_reviewed_trap_is_refused_with_choices(shipped_dataset, name):
    """Mutation-checked: skipping the table makes all but two of these confident again."""
    ids, why = REFUSED_NAMES[name]
    match = shipped_dataset.resolve_food(name)
    assert not match.confident and match.food is None and why
    assert [f.source_id for f, _ in match.candidates[:len(ids)]] == list(ids)
    assert match.candidates
    assert household_source_id(name) is None


def test_a_reviewed_trap_does_not_depend_on_word_order_or_plurals(shipped_dataset):
    for name in ("milk, dried", "Dried  Milk", "mustard seeds", "chicken boiled"):
        assert not shipped_dataset.resolve_food(name).confident, name


@pytest.mark.parametrize("name, fdc_id", [
    ("heavy cream", "170859"), ("cake flour", "169723"), ("dry yeast", "175043"),
    ("condensed milk", "171275"), ("sweetened condensed milk", "171275"),
    ("tomato paste", "170459"), ("crushed tomatoes", "170501"),
    ("dehydrated onions", "170002"), ("scallions", "170005"),
    ("green onions", "170005"), ("fresh dill", "172233"), ("kimchi", "170392"),
    ("ghee", "171314"), ("cumin", "170923"), ("raw cashews", "170162"),
    ("cheddar", "173414"),
    # Confident before, and the wrong product.
    ("vegetable oil", "172370"), ("soy sauce", "174277"),
    ("hazelnuts", "170581"), ("potato chips", "169677"),
])
def test_resolve_food_knows_the_cooking_words(shipped_dataset, name, fdc_id):
    """Mutation-checked: not consulting the table, or consulting it only when
    the matcher is unsure, turns rows red."""
    match = shipped_dataset.resolve_food(name)
    assert match.confident and match.food.source_id == fdc_id
    assert match.convention
    assert match.candidates[0][1] >= 70, "hosts hold matches to this floor"
    keys = [f.key for f, _ in match.candidates]
    assert len(keys) == len(set(keys)) <= 10


@pytest.mark.parametrize("word, fdc_id, grams", [
    ("rice", "168877", 185.0), ("oats", "173904", 81.0),
    ("lentils", "172420", 192.0), ("quinoa", "168874", 170.0),
])
def test_a_word_that_could_mean_cooked_is_not_an_identity(
        shipped_dataset, word, fdc_id, grams):
    """A recipe measures it dry, so the text converts; a stored product may be
    either, so the name alone is not confident. Mutation-checked: ignoring the
    flag makes all four confident."""
    match = shipped_dataset.resolve_food(word)
    assert not match.confident and match.food is None and match.convention
    assert match.candidates[0][0].source_id == fdc_id
    got = convert_text(f"1 cup {word}", "g", dataset=shipped_dataset)
    assert got.value == pytest.approx(grams, abs=0.1)
    assert got.provenance.method == "inferred"
    assert "household/" in got.provenance.version


def test_the_words_that_pick_a_state_are_the_reviewed_four(shipped_dataset):
    """All 95 entries were read for this. The others stay confident."""
    flagged = {w for w in HOUSEHOLD_FOODS if picks_a_state(w)}
    assert flagged == {"rice", "oats", "lentils", "quinoa"}
    for word in HOUSEHOLD_FOODS.keys() - flagged:
        assert shipped_dataset.resolve_food(word).confident, word


def test_an_ordinary_match_claims_no_convention(shipped_dataset):
    assert shipped_dataset.resolve_food("paprika").convention == ""
    # Listed, but the matcher reached the same row by its own name.
    assert shipped_dataset.resolve_food("honey").convention == ""


def test_one_choice_is_not_called_a_difference(shipped_dataset):
    """Mutation-checked: one fixed sentence turns this red."""
    for fdc_id, measure, differ in (("170416", "cup", False), ("170108", "cup", True)):
        food = shipped_dataset.food_by_source_id(fdc_id)
        for got in (convert(1, measure, "g", food=food, dataset=shipped_dataset),
                    shipped_dataset.portion_grams(food.key, measure, version="x/1")):
            assert got.reason == "qualifier_required"
            assert ("differ materially" in got.detail) is differ
            assert ("confirm" in got.detail) is not differ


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
    """A box of diced peppers in cups asks the same question, so it must
    accept the same answer. Mutation-checked: dropping the pass-through leaves
    a refusal no caller can satisfy."""
    peppers = shipped_dataset.food_by_source_id("170108")
    box = PackageSize(net_g=596.0, source_id="pkg:box")
    ask = convert(1, "box", "cup", food=peppers, dataset=shipped_dataset, package=box)
    assert ask.reason == "qualifier_required"
    got = convert(1, "box", "cup", food=peppers, dataset=shipped_dataset, package=box,
                  qualifier="chopped")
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


@pytest.mark.parametrize("text, key, grams", [
    ("1 cup sifted powdered sugar", "usda:169656", 100.0),
    ("1 cup whipped heavy cream", "usda:170859", 120.0),
])
def test_a_written_state_survives_a_tapped_food(shipped_dataset, text, key, grams):
    """Mutation-checked: `food_key` alone used to answer the as-is weight, and
    call it an assumption, against the words in the text."""
    got = convert_text(text, "g", dataset=shipped_dataset, food_key=key)
    assert got.value == grams and "assumed" not in got.provenance.source_id


def test_whipped_cream_is_still_a_choice(shipped_dataset):
    """It names products of its own, so it is not read as cream plus a state.
    Mutation-checked: dropping the no-candidates condition answers 120."""
    got = convert_text("1 cup whipped cream", "g", dataset=shipped_dataset)
    assert got.reason == "ambiguous_food"


def test_a_state_the_measure_lacks_is_refused_truthfully(shipped_dataset):
    got = convert_text("1 tsp sifted powdered sugar", "g", dataset=shipped_dataset)
    assert got.reason == "no_portion_record"
    assert 'publishes no "tsp" as sifted' in got.detail


def test_the_reviewed_tables_are_about_usda_rows(tmp_path):
    """Another provider may number a food the same or sell one by that name.
    Mutation-checked: ignoring the provider answers rice with dog biscuits, and
    applying a trap to an exact name refuses these peaches."""
    source = SourceRecord("off", "t", "2026-01-01", "ODbL-1.0")
    path = tmp_path / "off.sqlite"
    foodcore.build_dataset(path, sources=[source], portions=[], nutrients=[], foods=[
        {"key": f"off:{i}", "name": name, "provider": "off", "source_id": i}
        for i, name in (("168877", "Dog biscuits"), ("1", "Rice"), ("2", "Frozen peaches"))])
    ds = foodcore.load_dataset(path)
    assert ds.resolve_food("rice").food.description == "Rice"
    assert ds.resolve_food("frozen peaches").food.description == "Frozen peaches"


def test_candidates_stay_in_score_order(shipped_dataset):
    """A host that takes the best score must land on the chosen food."""
    for word in HOUSEHOLD_FOODS:
        scores = [s for _, s in shipped_dataset.resolve_food(word).candidates]
        assert scores == sorted(scores, reverse=True), word


def test_a_long_package_id_does_not_hide_the_assumption(shipped_dataset):
    sugar = shipped_dataset.food_by_source_id("169656")
    got = convert(1, "box", "cup", food=sugar, dataset=shipped_dataset,
                  package=PackageSize(net_g=120.0, source_id="x" * 119))
    assert got.provenance.source_id.endswith("?assumed=unsifted")
