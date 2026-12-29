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
import foodcore.nutrition as nutrition
from foodcore import Provenance, Resolved, Unresolved
from foodcore.allergens import (
    AllergenState,
    AllergenVerdict,
    AvoidancePolicy,
    Evidence,
    IngredientRef,
    SensitivityProfile,
    allergen_ruleset,
    screen,
    screen_text,
)
from foodcore.convert import PackageSize, convert, convert_text
from foodcore.dietary import DietEvidence, DietPolicy, screen_diets
from foodcore.rules.household_v1 import household_source_id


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


def test_british_names_reach_the_same_foods():
    for word, source_id in {
        "semi-skimmed milk": "171267", "skimmed milk": "171269",
        "self-raising flour": "168895", "single cream": "170857",
        "rocket": "169387", "soya sauce": "174277",
    }.items():
        match = _dataset().resolve_food(word)
        assert match.confident and match.food.source_id == source_id, word
        assert match.convention, word
    for word, source_id in {
        "courgette": "169291", "aubergine": "169228", "prawns": "175179",
        "minced beef": "174036", "beetroot": "169145", "tinned tomatoes": "170051",
        "bacon": "168277", "bread": "174924", "chicken breast": "171077",
        "swede": "168454", "coriander": "169997", "biscuits": "174950",
        "cornflour": "169698",
    }.items():
        match = _dataset().resolve_food(word)
        assert not match.confident, word
        assert match.candidates[0][0].source_id == source_id, word
        assert _dataset().search_foods(word, limit=5), word


def test_a_word_that_changes_the_food_is_never_dropped():
    ds = _dataset()
    for text, needed in {"soya milk": "soymilk", "oat milk": "oat milk",
                         "gluten free flour": "gluten"}.items():
        match = ds.resolve_food(text)
        assert not match.confident, text
        names = [f.description for f, _ in match.candidates]
        names += [row.name for row in ds.search_foods(text)]
        assert all(needed in name.lower() for name in names), (text, names)
    assert not ds.resolve_food("beef bacon").confident


def test_a_name_with_only_a_usual_meaning_is_offered_not_chosen():
    for word, source_id in {"rice": "168877", "oats": "173904",
                            "lentils": "172420", "quinoa": "168874",
                            "red lentils": "174284", "oil": "171413",
                            "cream": "170859", "yogurt": "171284"}.items():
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


def test_every_route_to_an_assumed_state_marks_it():
    """`?assumed=` in `source_id` is how a host can tell this from any other
    inferred answer, so it is part of the contract."""
    version = foodcore.rule_version("convert")
    cream = _food("usda:170859")
    box = PackageSize(net_g=238.0, source_id="pkg:1")
    bottle = PackageSize(net_ml=236.588, source_id="pkg:1")
    routes = {
        "cup": _grams(1, "cup", "usda:170859"),
        "quart": _grams(1, "quart", "usda:170859"),
        "from grams": convert(238, "g", "cup", food=cream, dataset=_dataset()),
        "portion_grams": _dataset().portion_grams("usda:170859", "cup", version=version),
        "text": convert_text("1 cup heavy cream", "g", dataset=_dataset()),
        "box": convert(1, "box", "cup", food=cream, dataset=_dataset(), package=box),
        "bottle": convert(1, "bottle", "g", food=cream, dataset=_dataset(), package=bottle),
    }
    for route, got in routes.items():
        assert got.resolved, (route, got)
        assert got.provenance.method == "inferred", route
        assert got.provenance.confidence == 0.6, route
        assert "?assumed=fluid" in got.provenance.source_id, route


def test_a_state_written_in_the_text_wins_over_the_assumption():
    for key in (None, "usda:169656"):
        got = convert_text("1 cup sifted powdered sugar", "g", dataset=_dataset(),
                           food_key=key)
        assert got.resolved and got.value == 100.0, key
        assert "assumed" not in got.provenance.source_id, key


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


def test_the_dataset_lookups_a_host_calls():
    ds = _dataset()
    assert household_source_id("Flour") == "168894"
    assert household_source_id("arrowroot flour") is None
    assert ds.food_by_source_id("168894").key == "usda:168894"
    assert ds.food_by_source_id("no-such-id") is None
    assert ds.food_record("usda:no-such-id") is None

    rows = ds.search_foods("paprika", limit=3)
    assert rows and rows[0].key == "usda:171329" and rows[0].provider == "usda"

    source = next(s for s in ds.sources if s.provider == "usda")
    assert source.dataset_version and source.retrieved_at
    prov = ds.provenance_for("usda", "168894", "calculated", 0.8, "host/1")
    assert (prov.source, prov.source_id, prov.license) == ("usda", "168894", "CC0-1.0")
    assert prov.retrieved == source.retrieved_at and prov.version == "host/1"
    assert prov.to_dict()["method"] == "calculated"

    kcal = ds.nutrient_per_100g("usda:168894", "calories", version="host/1")
    assert kcal.resolved and 350 < kcal.value < 380 and kcal.unit == "kcal"
    states = _food("usda:169753").states
    assert "cooked" in states and "raw" not in states


def _composition(key, per_100g):
    food = _food(key)
    return nutrition.Composition(
        food_id=key, description=food.description,
        basis=nutrition.BASIS_UNSPECIFIED, per_100g=per_100g,
        provenance=_dataset().provenance_for(
            "usda", food.source_id, nutrition.weakest_method("measured", "calculated"),
            0.9, foodcore.rule_version("nutrition")))


def test_a_recipe_total_is_arithmetic_and_admits_what_it_lacks():
    assert "calories" in nutrition.NUTRIENTS and nutrition.BASIS_COOKED
    assert nutrition.ALGORITHM_VERSION
    grams = Resolved(200.0, "g", Provenance(
        source="internal", source_id="", retrieved="", method="calculated",
        version="host/1", confidence=1.0, license="internal"))
    kcal = nutrition.NutrientAmount(amount=364.0, unit="kcal")
    flour = nutrition.RecipeLine(
        label="200 g flour", edible_grams=grams,
        composition=_composition("usda:168894", {"calories": kcal}))
    mystery = nutrition.RecipeLine(
        label="200 g mystery", edible_grams=grams,
        composition=Unresolved(reason="no_composition", detail="Not in the data."))
    pinch = nutrition.RecipeLine(
        label="salt to taste", composition=mystery.composition,
        edible_grams=Unresolved(reason="no_gram_weight", detail="No amount given."))

    def total(*lines):
        return nutrition.compute_recipe(
            nutrition.RecipeInput(label="", servings=2, lines=list(lines)),
            nutrients=("calories",))

    whole = total(flour, pinch)
    assert isinstance(whole, nutrition.RecipeNutrition)
    energy = whole.per_serving["calories"]
    assert energy.resolved and abs(energy.value - 364.0) < 1e-6
    assert energy.completeness == 1.0
    assert energy.outcome.provenance.method == "calculated"
    assert list(whole.unweighable) == ["salt to taste"]
    assert 0 < whole.min_completeness <= 1
    # Half the weight is unknown: a total would be too low, so there is none.
    assert not total(flour, mystery).per_serving["calories"].resolved


def test_a_host_can_build_a_verdict_of_its_own():
    """Edibl turns a package label's declarations into these."""
    ruleset = allergen_ruleset()
    assert "milk" in ruleset.keys and ruleset.label("milk") == "Milk"
    verdict = AllergenVerdict(
        allergen="milk", label=ruleset.label("milk"), state=AllergenState.CONTAINS,
        evidence=(Evidence(
            ingredient="", matched_term="en:milk", rule_id="host:label",
            rule_version=ruleset.version, match_kind="declared_tag",
            contributes=AllergenState.CONTAINS),),
        ruleset_version=ruleset.version)
    assert not verdict.permitted_under(AvoidancePolicy.STRICT)
    try:
        AllergenVerdict(allergen="milk", label="Milk", state=AllergenState.UNKNOWN,
                        evidence=(), ruleset_version=ruleset.version)
    except ValueError:
        pass
    else:
        raise AssertionError("a verdict without evidence must be refused")


def test_a_recipe_is_screened_with_its_components():
    lines = [IngredientRef(text="satay", components=(IngredientRef(text="peanuts"),)),
             IngredientRef(text="2 eggs", optional=True)]
    screening = screen(lines, SensitivityProfile.us_major_allergens())
    peanuts = screening.verdict("peanuts")
    assert peanuts.state is AllergenState.CONTAINS
    assert peanuts.evidence and peanuts.evidence[0].rule_id
    assert "peanut" in peanuts.explain()
    assert screening.verdict("egg").state is AllergenState.MAY_CONTAIN
    assert len(screening.coverage) >= 2
    decision = screening.decide(AvoidancePolicy.STRICT)
    assert not decision.allowed and decision.reasons()

    diets = screen_diets(lines)
    vegan = next(v for v in diets.verdicts if v.diet == "vegan")
    assert isinstance(vegan.evidence[0], DietEvidence) and "egg" in vegan.explain()
    assert not diets.decide(DietPolicy.STRICT).allowed
