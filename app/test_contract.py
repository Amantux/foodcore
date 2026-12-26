"""What Edibl and myMeal both rely on, runnable against the INSTALLED foodcore.

    python -m pytest --pyargs foodcore.test_contract

It ships inside the package so that a host's CI tests the version the host has
actually pinned. Keep it to facts a host would break on; the engine's own
behaviour is tested in the repository's ``tests/``.

Standard library only, so importing foodcore never needs pytest.
"""
import atexit
import functools
import gzip
import os
import shutil
import tempfile

import foodcore
from foodcore.allergens import AllergenState, AvoidancePolicy, SensitivityProfile, screen_text
from foodcore.convert import convert, convert_text


@functools.lru_cache(maxsize=1)
def _dataset():
    source = os.path.join(os.path.dirname(foodcore.__file__), "data",
                          "usda-sr-legacy-2018-04.sqlite.gz")
    folder = tempfile.mkdtemp(prefix="foodcore-contract-")
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    target = os.path.join(folder, "usda.sqlite")
    with gzip.open(source, "rb") as src, open(target, "wb") as dst:
        shutil.copyfileobj(src, dst)
    return foodcore.load_dataset(target, allow_minimal=False)


def _food(key):
    record = _dataset().food_record(key)
    assert record is not None, f"{key} is stored by a host and no longer resolves"
    return record


def _grams(amount, unit, key):
    return convert(amount, unit, "g", food=_food(key), dataset=_dataset())


def test_ids_a_host_may_have_stored_still_name_the_same_food():
    for key, name in {
        "usda:168894": "Wheat flour, white, all-purpose",
        "usda:169655": "Sugars, granulated",
        "usda:171265": "Milk, whole",
        "usda:168877": "Rice, white, long-grain, regular, raw",
        "usda:169753": "Rice, white, long-grain, regular, cooked",
        "usda:170000": "Onions, raw",
    }.items():
        assert _food(key).description.startswith(name), key


def test_cooking_words_name_a_food_and_say_it_was_assumed():
    for word, source_id in {
        "flour": "168894", "milk": "171265",
        "cooked rice": "169753", "heavy cream": "170859", "cake flour": "169723",
        "dry yeast": "175043", "condensed milk": "171275",
        "sweetened condensed milk": "171275", "tomato paste": "170459",
        "crushed tomatoes": "170501", "dehydrated onions": "170002",
        "scallions": "170005", "green onions": "170005", "fresh dill": "172233",
        "kimchi": "170392", "ghee": "171314", "cumin": "170923",
        "raw cashews": "170162", "cheddar": "173414", "powdered sugar": "169656",
    }.items():
        match = _dataset().resolve_food(word)
        assert match.confident and match.food.source_id == source_id, word
        assert match.convention or word == "powdered sugar", word


def test_a_name_that_could_mean_cooked_is_offered_not_chosen():
    for word, source_id in {"rice": "168877", "oats": "173904",
                            "lentils": "172420", "quinoa": "168874"}.items():
        match = _dataset().resolve_food(word)
        assert not match.confident and match.food is None, word
        assert match.candidates[0][0].source_id == source_id, word
        assert match.convention, word
        assert convert_text(f"1 cup {word}", "g", dataset=_dataset()).resolved, word


def test_an_assumed_state_answers_says_so_and_yields_to_a_stated_one():
    for key, assumed, grams, stated, stated_grams in (
        ("usda:169656", "unsifted", 120.0, "sifted", 100.0),
        ("usda:170859", "fluid", 238.0, "whipped", 120.0),
    ):
        got = _grams(1, "cup", key)
        assert got.resolved and got.value == grams, (key, got)
        assert got.provenance.method == "inferred"
        assert got.provenance.confidence < 0.9
        assert f"assumed={assumed}" in got.provenance.source_id
        said = convert(1, "cup", "g", food=_food(key), dataset=_dataset(),
                       qualifier=stated)
        assert said.resolved and said.value == stated_grams, (key, said)


def test_units_convert():
    for amount, unit, key, grams in (
        (1, "cup", "usda:168894", 125.0),
        (1, "cup", "usda:169655", 200.0),
        (1, "cup", "usda:171265", 244.0),
        (1, "cup", "usda:168877", 185.0),
        (1, "cup", "usda:169753", 158.0),
    ):
        got = _grams(amount, unit, key)
        assert got.resolved and abs(got.value - grams) < 0.01, (unit, key, got)
        back = convert(grams, "g", unit, food=_food(key), dataset=_dataset())
        assert back.resolved and abs(back.value - amount) < 1e-6, (unit, key, back)
    pound = convert(1, "lb", "g")
    assert pound.resolved and abs(pound.value - 453.59237) < 1e-9


def test_an_answer_carries_its_provenance():
    prov = _grams(1, "cup", "usda:168894").provenance
    assert (prov.source, prov.license) == ("usda", "CC0-1.0")
    assert prov.method == "calculated"
    assert prov.version == foodcore.rule_version("convert")


def test_an_under_specified_measure_refuses_with_choices_that_answer_it():
    onions = "usda:170000"
    version = foodcore.rule_version("convert")
    for ask in (_grams(1, "cup", onions),
                _dataset().portion_grams(onions, "cup", version=version)):
        assert not ask.resolved
        assert ask.reason == "qualifier_required"
        assert ask.options
        for option in ask.options:
            assert _dataset().portion_grams(
                onions, "cup", version=version, qualifier=option.value).resolved
            assert convert(1, "cup", "g", food=_food(onions), dataset=_dataset(),
                           qualifier=option.value).resolved


def test_a_name_that_only_happens_to_match_is_not_confident():
    for name in ("whole oats", "dried onions", "dried milk", "boiled chicken",
                 "sweetened cherries", "no such food"):
        match = _dataset().resolve_food(name)
        assert not match.confident and match.food is None, name
    assert _dataset().resolve_food("paprika").confident


def test_a_can_is_never_weighed_without_its_label():
    got = _grams(1, "can", "usda:170051")
    assert not got.resolved and got.reason == "no_package_size"


def test_a_missing_nutrient_is_not_zero():
    got = _dataset().nutrient_per_100g("usda:170000", "no-such-nutrient",
                                       version=foodcore.rule_version("nutrition"))
    assert not got.resolved


def test_absence_is_never_clearance():
    """Nothing found is not "free from", and no verdict can be read as a bool."""
    profile = SensitivityProfile(allergens=("peanuts",))
    states = {text: screen_text(text, profile).verdict("peanuts").state
              for text in ("peanut butter", "carrots", "zxqv", "peanut free sauce")}
    assert states["peanut butter"] is AllergenState.CONTAINS
    assert states["carrots"] is AllergenState.NO_KNOWN_INGREDIENT_IDENTIFIED
    assert states["zxqv"] is AllergenState.UNKNOWN
    assert states["peanut free sauce"] is AllergenState.MAY_CONTAIN

    unknown = screen_text("zxqv", profile).verdict("peanuts")
    assert not unknown.permitted_under(AvoidancePolicy.STRICT)
    try:
        bool(unknown)
    except TypeError:
        pass
    else:
        raise AssertionError("a verdict must not have a truth value")
