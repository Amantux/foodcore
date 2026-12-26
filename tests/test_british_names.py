"""British and everyday names, on the REAL dataset.

A name USDA files differently is translated or offered; a word that changes the
food is never dropped on the way.
"""
import pytest

from foodcore import SourceRecord
from foodcore.allergens import SensitivityProfile, screen
from foodcore.convert import convert_text
from foodcore.datasets import build_dataset, load_dataset
from foodcore.dietary import screen_diets
from foodcore.rules import allergens_v1
from foodcore.rules.household_v1 import (
    HOUSEHOLD_FOODS,
    NAME_CHOICES,
    REFUSED_NAMES,
    USDA_WORDS,
    is_other_milk,
    usda_wording,
)


def _names(foods):
    return [getattr(f, "name", None) or f.description for f in foods]


def _offered(ds, text):
    """Everything a host could show for a word: both calls."""
    return (_names(f for f, _ in ds.resolve_food(text).candidates)
            + _names(ds.search_foods(text, 20)))


@pytest.mark.parametrize("said, usda", sorted(USDA_WORDS.items()))
def test_a_translated_word_finds_what_the_usda_word_finds(shipped_dataset, said, usda):
    """Mutation-checked: without the translation most of these find nothing."""
    british, american = (shipped_dataset.resolve_food(t) for t in (said, usda))
    if said not in NAME_CHOICES:
        assert british.confident == american.confident
        # Rows that use the British word themselves come on top of these.
        assert set(_names(f for f, _ in american.candidates)) <= set(
            _names(f for f, _ in british.candidates))
    assert shipped_dataset.search_foods(said) or usda == "ground venison"


@pytest.mark.parametrize("said, usda", [
    ("Unsweetened Soya Milk", "unsweetened soymilk"),
    ("tinned  prawns", "canned  shrimp"),
    ("lean minced beef, raw", "lean ground beef, raw"),
    ("minced garlic", "minced garlic"),      # not ground
    ("soya mince", "soy mince"),             # no animal named
    ("Zucchini", "Zucchini"),
    ("", ""),
])
def test_only_the_british_word_is_replaced(said, usda):
    assert usda_wording(said) == usda


@pytest.mark.parametrize("name, fdc_id", [
    ("semi-skimmed milk", "171267"), ("Semi skimmed milk", "171267"),
    ("skimmed milk", "171269"), ("skim milk", "171269"),
    ("self-raising flour", "168895"), ("self raising flour", "168895"),
    ("strong flour", "168896"), ("wholemeal flour", "168893"),
    ("plain flour", "168894"), ("caster sugar", "169655"), ("icing sugar", "169656"),
    ("single cream", "170857"), ("double cream", "170859"),
    ("bicarbonate of soda", "175040"), ("rocket", "169387"),
    ("spring onions", "170005"), ("soya sauce", "174277"),
    ("potato crisps", "169677"), ("rapeseed oil", "172336"),
])
def test_a_name_for_one_food_is_that_food(shipped_dataset, name, fdc_id):
    match = shipped_dataset.resolve_food(name)
    assert match.confident and match.food.source_id == fdc_id
    if name != "spring onions":        # USDA's own words
        assert match.convention
    assert shipped_dataset.search_foods(name)[0].source_id == fdc_id


@pytest.mark.parametrize("name", sorted(NAME_CHOICES))
def test_a_word_for_several_foods_is_offered_not_chosen(shipped_dataset, name):
    ids, why = NAME_CHOICES[name]
    first = [HOUSEHOLD_FOODS[name].source_id] if name in HOUSEHOLD_FOODS else []
    for text in (name, name.title(), f"{name}s" if name[-1] not in "sh" else name):
        match = shipped_dataset.resolve_food(text)
        assert not match.confident and match.food is None and why, text
        expected = first + list(ids) if text.lower() == name else list(ids)
        found = [f.source_id for f, _ in match.candidates]
        assert found[:len(expected)] == expected, text
    assert [r.source_id for r in shipped_dataset.search_foods(name)][:len(ids)] == (
        first + list(ids))[:len(ids)]
    assert name not in REFUSED_NAMES


def test_cornflour_offers_both_and_a_recipe_still_converts(shipped_dataset):
    match = shipped_dataset.resolve_food("cornflour")
    assert not match.confident
    assert _names(f for f, _ in match.candidates)[:2] == [
        "Cornstarch", "Corn flour, whole-grain, yellow"]
    got = convert_text("1 cup cornflour", "g", dataset=shipped_dataset)
    assert got.value == 128.0 and got.provenance.method == "inferred"


def test_beef_bacon_is_not_a_snack_of_beef_and_bacon(shipped_dataset):
    """Mutation-checked: without the entry this is a confident match."""
    for text in ("beef bacon", "Bacon, beef"):
        match = shipped_dataset.resolve_food(text)
        assert not match.confident
        assert match.candidates[0][0].description.startswith("Beef, cured, breakfast strips")


def _tiny(tmp_path, name):
    path = str(tmp_path / "x.sqlite")
    build_dataset(path, sources=[SourceRecord(
        provider="usda", dataset_version="t", retrieved_at="2025-04-01",
        license="CC0-1.0", record_count=1)],
        foods=[{"key": "usda:1", "name": name, "provider": "usda", "source_id": "1"}],
        portions=[], nutrients=[], builder="test")
    return load_dataset(path)


def test_choices_do_not_apply_to_a_dataset_without_those_foods(tmp_path):
    """The only bread of a small dataset is still bread."""
    assert _tiny(tmp_path, "Bread, rye").resolve_food("bread").confident


def test_a_dataset_that_uses_the_british_word_is_still_found(tmp_path):
    """USDA's newer releases write "Soy milk" as two words."""
    ds = _tiny(tmp_path, "Soy milk, unsweetened")
    assert ds.resolve_food("soy milk").confident
    assert ds.search_foods("soy milk")


# --- a word that changes the food ------------------------------------------

@pytest.mark.parametrize("text", [
    "soya milk", "soy milk", "unsweetened soya milk", "oat milk", "almond milk",
    "rice milk", "coconut milk", "cashew milk", "hemp milk", "soya cream",
    "soya cheese", "soya yogurt", "oat cream", "almond butter", "coconut cream",
])
def test_a_plant_milk_is_never_offered_a_dairy_food(shipped_dataset, text):
    """Mutation-checked: without `is_other_milk`, rice milk offers rice
    puddings made with whole milk, and soy milk a "non-soy" one."""
    plant = usda_wording(text).split()[-2:] if " " in usda_wording(text) else ["soymilk"]
    if plant[0] == "unsweetened":
        plant = ["soymilk"]
    for name in _offered(shipped_dataset, text):
        flat = name.lower().replace("-", " ")
        assert " ".join(plant) in flat or "".join(plant) in flat, name
        assert "whole milk" not in flat and "non soy" not in flat, name


def test_the_plant_milk_rule_reads_the_words_side_by_side():
    assert is_other_milk("rice milk", "Puddings, rice, dry mix, prepared with whole milk")
    assert is_other_milk("almond milk", "Candies, milk chocolate, with almonds")
    assert not is_other_milk("rice milk", "Beverages, rice milk, unsweetened")
    assert not is_other_milk("soy milk", "Soymilk, chocolate, unfortified")
    assert not is_other_milk("rice pudding milk", "Puddings, rice, made with milk")
    assert not is_other_milk("milk", "Milk, whole")
    pudding = "Puddings, coconut cream, dry mix, instant, prepared with whole milk"
    assert is_other_milk("coconut cream", pudding)
    assert not is_other_milk(pudding, pudding)


@pytest.mark.parametrize("text", [
    "gluten free flour", "gluten-free plain flour", "gluten free self raising flour",
    "gluten free bread", "gluten free wholemeal flour",
])
def test_gluten_free_is_never_dropped(shipped_dataset, text):
    match = shipped_dataset.resolve_food(text)
    assert not match.confident
    for name in _offered(shipped_dataset, text):
        flat = name.lower().replace("-", " ").replace("  ", " ")
        assert "gluten free" in flat or "gluten, free" in flat, name


@pytest.mark.parametrize("text", ["vegan mince", "soya mince", "vegan bacon"])
def test_a_meatless_name_is_not_offered_meat(shipped_dataset, text):
    assert _offered(shipped_dataset, text) == []


# --- search ----------------------------------------------------------------

def test_search_finds_words_in_any_order_only_when_it_must(shipped_dataset):
    names = _names(shipped_dataset.search_foods("cooked prawns"))
    assert names[0] == "Crustaceans, shrimp, cooked"
    # Found as written, so nothing is added.
    assert all("jelly" in n.lower() for n in _names(shipped_dataset.search_foods("jelly")))
    # USDA's own wording: only as written.
    assert shipped_dataset.search_foods("bacon,")[0].name.startswith("Bacon,")
    assert shipped_dataset.search_foods("bread, white,")[0].source_id != "172688"
    assert len(shipped_dataset.search_foods("ground beef", 2)) == 2


def test_a_very_long_line_finds_nothing_and_does_not_raise(shipped_dataset):
    """Mutation-checked: one SQL condition a word raised for both calls."""
    line = " ".join(f"w{i}" for i in range(1500))
    assert shipped_dataset.search_foods(line) == []
    assert not shipped_dataset.resolve_food(line).candidates


# --- screening -------------------------------------------------------------

ALL = SensitivityProfile(allergens=tuple(allergens_v1.ALLERGENS))


@pytest.mark.parametrize("text, allergen, state", [
    ("prawns", "crustacean_shellfish", "contains"),
    ("king prawns", "crustacean_shellfish", "contains"),
    ("soya milk", "soybeans", "contains"),
    ("soya mince", "soybeans", "contains"),
    ("semi-skimmed milk", "milk", "contains"),
    ("skimmed milk", "milk", "contains"),
    ("single cream", "milk", "contains"),
    ("self-raising flour", "wheat", "contains"),
    ("strong flour", "wheat", "contains"),
    ("wholemeal flour", "gluten", "contains"),
    ("digestive biscuits", "wheat", "contains"),
    ("porridge oats", "gluten", "may_contain"),
    ("monkey nuts", "peanuts", "contains"),
    # added for this
    ("egg noodles", "wheat", "contains"),
    ("custard creams", "wheat", "contains"),
    ("lemon curd", "egg", "contains"),
    ("salad cream", "egg", "contains"),
    ("salad cream", "milk", "contains"),
    ("fromage frais", "milk", "contains"),
    ("crab sticks", "crustacean_shellfish", "may_contain"),
    ("crabsticks", "fish", "contains"),
    ("scampi", "wheat", "may_contain"),
    ("scones", "wheat", "contains"),
    ("crumpets", "gluten", "contains"),
    ("teacakes", "wheat", "contains"),
    ("hot cross buns", "wheat", "contains"),
    ("malt loaf", "wheat", "contains"),
    ("yorkshire puddings", "egg", "contains"),
    ("black pudding", "gluten", "may_contain"),
    ("hummous", "sesame", "contains"),
])
def test_a_british_name_carries_its_allergen(text, allergen, state):
    assert screen([text], ALL).verdict(allergen).state.value == state


@pytest.mark.parametrize("text, allergen", [
    ("scones", "milk"), ("crumpets", "egg"), ("teacakes", "sulfites"),
    ("hot cross buns", "tree_nuts"), ("malt loaf", "egg"), ("salad cream", "soybeans"),
    ("fromage frais", "egg"), ("black pudding", "milk"), ("hummous", "peanuts"),
    ("crabsticks", "sulfites"), ("yorkshire pudding", "soybeans"),
])
def test_naming_one_allergen_does_not_clear_the_others(text, allergen):
    """Mutation-checked: a baked or mixed food stays `unknown` for the rest, as
    it was when the word was not recognised at all."""
    assert screen([text], ALL).verdict(allergen).state.value == "unknown"


@pytest.mark.parametrize("group", ["fish", "crustacean_shellfish", "molluscs"])
def test_every_fish_and_shellfish_term_is_barred_from_a_vegetarian_diet(group):
    """The two rule files list these separately. Mutation-checked: "winkles"
    used to be a mollusc to one and nothing to the other."""
    for terms in allergens_v1.TERMS[group].values():
        for term in terms:
            for verdict in screen_diets([term], ("vegan", "vegetarian")).verdicts:
                assert verdict.state.value == "incompatible", (term, verdict.diet)


@pytest.mark.parametrize("text", [
    "self-raising flour", "wholemeal flour", "porridge oats", "treacle"])
def test_keto_flags_the_british_name_like_the_american_one(text):
    assert screen_diets([text], ("keto",)).verdicts[0].state.value == "uncertain"


@pytest.mark.parametrize("group", sorted(allergens_v1.MARKET_NAMES))
def test_a_market_name_is_its_allergen_and_nothing_else_is_cleared(group):
    """Mutation-checked: turbot is a fish, and nobody has reviewed the rest."""
    for name in allergens_v1.MARKET_NAMES[group]:
        for verdict in screen([name], ALL).verdicts:
            state = verdict.state.value
            if verdict.allergen == group:
                assert state == "contains", name
            else:
                assert state in ("unknown", "may_contain"), (name, verdict.allergen)
        if group != "tree_nuts":
            for verdict in screen_diets([name], ("vegan", "vegetarian")).verdicts:
                assert verdict.state.value == "incompatible", (name, verdict.diet)


def test_a_plain_fish_is_not_called_a_composite():
    # Why it is unknown reaches the user, and a turbot has no ingredient list.
    [note] = {e.note for e in screen(["turbot"], ALL).verdict("milk").evidence}
    assert "composite" not in note and "turbot" in note


@pytest.mark.parametrize("text, allergen, state", [
    ("half and half", "milk", "contains"),
    ("bechamel", "wheat", "contains"),
    ("brioche", "milk", "contains"),
    ("brioche", "egg", "contains"),
    ("hollandaise", "milk", "contains"),
    ("nutella", "milk", "contains"),
    ("nutella", "soybeans", "contains"),
    ("frangipane", "egg", "contains"),
    ("macaroons", "egg", "contains"),
    ("nougat", "egg", "contains"),
    ("creme patissiere", "wheat", "contains"),
    ("baklava", "wheat", "contains"),
    ("burger buns", "wheat", "contains"),
    ("caesar dressing", "egg", "contains"),
    ("fried chicken", "wheat", "may_contain"),
    ("surimi", "wheat", "may_contain"),
    ("surimi", "egg", "may_contain"),
    ("satay sauce", "soybeans", "may_contain"),
    ("oyster sauce", "wheat", "may_contain"),
    ("miso", "gluten", "may_contain"),
    ("naan", "milk", "may_contain"),
    ("roux", "milk", "may_contain"),
    ("marzipan", "egg", "may_contain"),
    ("custard", "egg", "may_contain"),
    ("mixed nuts", "peanuts", "may_contain"),
    ("dark chocolate", "soybeans", "may_contain"),
    ("seafood", "crustacean_shellfish", "may_contain"),
    # the longer names must not lose the wheat that "bread" gave them
    ("garlic bread", "wheat", "contains"),
    ("corn bread", "wheat", "contains"),
])
def test_an_allergen_the_name_does_not_say(text, allergen, state):
    assert screen([text], ALL).verdict(allergen).state.value == state


@pytest.mark.parametrize("text, row", [
    ("ham roll", "Ham and cheese loaf or roll"),
    ("pulled pork", "Pulled pork in barbecue sauce"),
    ("salad egg", "Potato salad with egg"),
    ("meatloaf", "Vegetarian meatloaf or patties"),
    ("bacon bits", "Bacon bits, meatless"),
    ("cherry yogurt", "SILK Black Cherry soy yogurt"),
    ("vermicelli", "Vermicelli, made from soy"),
    ("chocolate spread", "Chocolate-flavored hazelnut spread"),
])
def test_a_row_with_a_food_nobody_named_is_only_offered(shipped_dataset, text, row):
    """Mutation-checked: each was a confident match."""
    match = shipped_dataset.resolve_food(text)
    assert not match.confident and row in _names(f for f, _ in match.candidates)


@pytest.mark.parametrize("text", [
    "ham and cheese loaf", "ham cheese roll", "pulled pork in barbecue sauce",
    "vegetarian meatloaf", "silk black cherry yogurt", "vermicelli made from soy",
    "tamari", "potato salad with egg", "incaparina",
])
def test_naming_the_second_food_still_matches(shipped_dataset, text):
    assert shipped_dataset.resolve_food(text).confident
