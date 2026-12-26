"""British and everyday names, on the REAL dataset.

A name USDA files differently is translated or offered; a word that changes the
food is never dropped on the way.
"""
import pytest

from foodcore import SourceRecord
from foodcore.allergens import (
    SensitivityProfile,
    _index_for,
    build_phrase_index,
    screen,
    tokenize,
)
from foodcore.convert import convert_text
from foodcore.datasets import _has_what_it_is_free_of, build_dataset, load_dataset
from foodcore.dietary import screen_diets
from foodcore.rules import allergen_ruleset, allergens_v1
from foodcore.rules.household_v1 import (
    HOUSEHOLD_FOODS,
    NAME_CHOICES,
    REFUSED_NAMES,
    USDA_WORDS,
    free_from,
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


def _tiny(tmp_path, *names):
    path = str(tmp_path / "x.sqlite")
    build_dataset(path, sources=[SourceRecord(
        provider="usda", dataset_version="t", retrieved_at="2025-04-01",
        license="CC0-1.0", record_count=len(names))],
        foods=[{"key": f"usda:{i}", "name": name, "provider": "usda", "source_id": str(i)}
               for i, name in enumerate(names, 1)],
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
    ("humous", "egg"), ("worcester sauce", "egg"), ("tempura", "milk"), ("gnocchi", "egg"),
    ("seafood", "milk"), ("fried chicken", "milk"), ("satay sauce", "egg"),
    ("oyster sauce", "milk"), ("mini fish pie", "milk"),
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


#: Every allergen entry added since 0.3.0, written out so that losing one fails.
ENTRIES = {
    ("crustacean_shellfish", "contains"): (
        "xo sauce"
    ),
    ("crustacean_shellfish", "may_contain"): (
        "crab stick|crabstick|seafood"
    ),
    ("egg", "contains"): (
        "amaretti|banana bread|brioche|caesar dressing|caesar salad dressing|"
        "chicken egg|creme anglaise|creme patissiere|duck egg|frangipane|goose egg|"
        "lemon curd|macaroon|nougat|salad cream|yorkshire pudding|pumpkin bread|"
        "zucchini bread|courgette bread|lime curd|orange curd"
    ),
    ("egg", "may_contain"): (
        "chicken fried steak|corn bread|crab stick|crabstick|custard|fried rice|"
        "ice cream|lasagne|marzipan|surimi|tagliatelle"
    ),
    ("fish", "contains"): (
        "crabstick|lemon sole|worcester sauce"
    ),
    ("fish", "may_contain"): (
        "furikake|ponzu|seafood|xo sauce"
    ),
    ("gluten", "may_contain"): (
        "pickled onions|plant milk|worcester sauce|worcestershire sauce"
    ),
    ("milk", "contains"): (
        "brioche|caesar dressing|caesar salad dressing|frangipane|fromage frais|"
        "half & half|half and half|hollandaise|nutella|peanut butter cup|pesto|"
        "yorkshire pudding"
    ),
    ("milk", "may_contain"): (
        "baklava|banana bread|biscuit|chicken fried steak|corn bread|frittata|"
        "garlic bread|gentleman's relish|gianduja|ginger nuts|lasagne|lobster bisque|"
        "naan|pastry|pie crust|praline|roux|garlic baguette|garlic ciabatta|"
        "pumpkin bread|zucchini bread|courgette bread"
    ),
    ("molluscs", "contains"): (
        "xo sauce"
    ),
    ("molluscs", "may_contain"): (
        "seafood"
    ),
    ("peanuts", "may_contain"): (
        "nut|nut milk|nut butter"
    ),
    ("sesame", "contains"): (
        "hummous|humous"
    ),
    ("sesame", "may_contain"): (
        "hoisin sauce"
    ),
    ("soybeans", "contains"): (
        "nutella"
    ),
    ("soybeans", "may_contain"): (
        "chocolate|crab stick|crabstick|fried rice|furikake|oyster sauce|plant milk|"
        "rice cracker|satay|surimi|xo sauce"
    ),
    ("sulfites", "may_contain"): (
        "bottled lemon juice|dried mango|molasses|pickled onions"
    ),
    ("tree_nuts", "contains"): (
        "cashew nut|macadamia nut|pecan nut|pistachio nut"
    ),
    ("tree_nuts", "may_contain"): (
        "butter chicken|plant milk"
    ),
    ("wheat", "contains"): (
        "baklava|bechamel|burger bun|chicken fried steak|creme patissiere|crumpet|custard cream|"
        "egg noodles|fish sticks|ginger nuts|gnocchi|hot cross bun|malt loaf|"
        "mini cheddars|mornay sauce|ponzu|scone|shoyu|teacake|tempura|"
        "yorkshire pudding"
    ),
    ("wheat", "may_contain"): (
        "black pudding|cauliflower cheese|cheese sticks|crab stick|crabstick|falafel|"
        "fried calamari|fried chicken|fried cod|fried fish|fried haddock|"
        "fried mozzarella|fried onions|fried plaice|fried prawns|fried rice|"
        "fried shrimp|fried squid|furikake|lobster bisque|miso|mozzarella sticks|"
        "oat flour|oat milk|oyster sauce|satay|scampi|surimi|cream of mushroom|"
        "cream of tomato|cream of chicken|cream of celery"
    ),
}

#: Written out again for the same reason.
MARKET = {
    "fish": (
        "arbroath smokie|arctic char|bacalao|barramundi|basa|bass|blackfish|bloater|"
        "bluefish|bombay duck|bream|brill|burbot|butterfish|carp|catfish|cisco|"
        "coalfish|coley|croaker|cusk|dogfish|elver|escolar|fishcake|flatfish|"
        "flounder|gefiltefish|gravadlax|gravlax|grouper|gurnard|hoki|huss|ikura|"
        "john dory|kingfish|ling|lingcod|lox|mahi mahi|mahimahi|masago|megrim|"
        "milkfish|mullet|pangasius|patum peperium|perch|pike|pilchard|pollack|"
        "pompano|pout|ray wing|redfish|river cobbler|rockfish|rollmop|roughy|"
        "sablefish|saithe|scrod|scup|seafood stick|seatrout|shad|shark|sheefish|"
        "sheepshead|skate|smelt|sprat|stockfish|sturgeon|sunfish|swordfish|"
        "taramasalata|taramosalata|tilefish|tobiko|turbot|unagi|wahoo|whitefish|"
        "whiting|wolffish|yellowtail|zander"
    ),
    "crustacean_shellfish": (
        "barnacle|crabmeat|crawdad|langouste"
    ),
    "molluscs": (
        "conch|cuttlefish|geoduck|limpet|periwinkle|queenie"
    ),
    "tree_nuts": (
        "beechnut|brazilnut|cob nut|cobnut|hazel nut|hickorynut|pilinut|pine kernel|"
        "pinoli|pinon"
    ),
}


def _states(text):
    return {v.allergen: v.state.value for v in screen([text], ALL).verdicts}


@pytest.mark.parametrize("name, allergen, state", [
    (name, allergen, state) for (allergen, state), names in ENTRIES.items()
    for name in names.split("|")])
def test_every_entry_says_its_allergen(name, allergen, state):
    """Mutation-checked: each entry was removed in turn, and this failed."""
    assert _states(name)[allergen] == state


@pytest.mark.parametrize("name, allergen", [
    (name, allergen) for allergen, names in MARKET.items() for name in names.split("|")])
def test_a_market_name_is_its_allergen_and_nothing_else_is_cleared(name, allergen):
    """Mutation-checked: turbot is a fish, and nobody has reviewed the rest."""
    states = _states(name)
    assert states.pop(allergen) == "contains"
    assert set(states.values()) <= {"unknown", "may_contain"}
    if allergen != "tree_nuts":
        for verdict in screen_diets([name], ("vegan", "vegetarian")).verdicts:
            assert verdict.state.value == "incompatible", verdict.diet


def test_a_complete_entry_hides_its_words_from_a_longer_one():
    # Cider often has sulfites. Cider vinegar is listed as complete.
    assert _states("apple cider vinegar")["sulfites"] == "no_known_ingredient_identified"


def test_the_market_names_are_exactly_these():
    assert {k: set(v) for k, v in allergens_v1.MARKET_NAMES.items()} == {
        k: set(v.split("|")) for k, v in MARKET.items()}


def test_a_longer_entry_never_says_less_than_one_inside_it():
    """Over the whole table. Mutation-checked: "fresh pasta" was listed for egg
    and so lost the wheat of "pasta"."""
    ruleset = allergen_ruleset()
    rank = {"contains": 3, "may_contain": 2, "unknown": 1, "no_known_ingredient_identified": 0}
    entries = {tokenize(p): p for p in ruleset.phrases}
    listed = {tokenize(p) for p in ruleset.complete}
    hides, checked = set(), 0
    for key, phrase in entries.items():
        spans = [(i, j) for i in range(len(key)) for j in range(i + 1, len(key) + 1)
                 if key[i:j] in entries and key[i:j] != key]
        kept = [s for s in spans if key[s[0]:s[1]] in listed]
        for i, j in spans:
            if any(a <= i and j <= b and (a, b) != (i, j) for a, b in kept):
                continue   # inside "peanut butter", "butter" is not an ingredient
            inner, outer = _states(entries[key[i:j]]), _states(phrase)
            less = [a for a in outer if rank[outer[a]] < rank[inner[a]]]
            checked += 1
            if key in listed:
                hides |= {key} if less else set()
            else:
                assert not less, (phrase, entries[key[i:j]], less)
    assert checked > 200
    # An exception that hides nothing is not one.
    assert {tokenize(p) for p in allergens_v1.COMPLETE_TERMS} == hides & {
        tokenize(p) for p in allergens_v1.COMPLETE_TERMS}


@pytest.mark.parametrize("word", allergens_v1.PROCESS_WORDS)
def test_a_word_for_processing_leaves_the_rest_unknown(word):
    """Mutation-checked: "fried" used to be skipped like "chopped"."""
    assert _states(f"{word} potato")["wheat"] == "unknown"
    assert _states(f"potato {word}")["egg"] == "unknown"


def test_the_words_for_processing_are_exactly_these():
    assert set(allergens_v1.PROCESS_WORDS) == {
        "fried", "battered", "breaded", "crumbed", "coated", "crispy", "stuffed", "filled",
        "filling", "topping", "glazed", "marinated", "pickled", "nuggets", "fingers",
        "bites", "balls", "bar", "roll", "pie", "bake", "dip", "style", "flavoured",
        "flavored"}


@pytest.mark.parametrize("meat", allergens_v1.MEAT)
def test_a_meat_beside_another_food_is_a_dish(meat):
    assert _states(f"{meat} and broccoli")["soybeans"] == "unknown"
    assert _states(meat)["soybeans"] == "no_known_ingredient_identified"


def test_mutton_swede_and_wholemeal_are_known_words(shipped_dataset):
    """Named here because the tests above read the lists they check."""
    assert "mutton" in allergens_v1.MEAT
    assert "unknown" not in _states("swede").values()
    assert shipped_dataset.search_foods("swede")[0].source_id == "168454"
    assert _states("wholemeal flour")["wheat"] == "contains"
    assert "unknown" not in _states("wholemeal flour").values()
    assert shipped_dataset.resolve_food("wholemeal flour").food.source_id == "168893"
    assert usda_wording("wholemeal pasta") == "whole wheat pasta"


@pytest.mark.parametrize("text", [
    "steak slice", "chicken slice", "vanilla slice", "date slice", "custard slice",
    "steak slice, 200 g", "chicken cube", "lemon drizzle", "rice thins", "potato skins"])
def test_a_form_that_ends_the_name_leaves_the_rest_unknown(text):
    """Mutation-checked: a steak slice is pastry."""
    assert _states(text)["wheat"] == "unknown"


@pytest.mark.parametrize("text", [
    "2 slices ham", "chicken slices", "1 slice lemon", "ham, 1 slice", "slice of ham",
    "beef cubes", "2 ice cubes", "1 sugar cube", "potatoes, skins on", "thin rice"])
def test_a_form_that_measures_the_food_does_not(text):
    assert "unknown" not in _states(text).values()


@pytest.mark.parametrize("text", ["100 g", "2 cups", "123", "½", "fresh", "chopped", "!!"])
def test_a_line_without_a_food_is_unknown(text):
    """Mutation-checked: a line of only amounts used to read as nothing found."""
    assert set(_states(text).values()) == {"unknown"}


@pytest.mark.parametrize("text", [
    "chocolate cups", "corn cup", "potato sticks", "carrot small sticks",
    "lemon chicken", "beef and broccoli", "sesame chicken", "coconut shrimp"])
def test_a_form_or_a_dish_leaves_the_rest_unknown(text):
    assert _states(text)["wheat"] == "unknown"


@pytest.mark.parametrize("text", [
    "boiled egg", "raw carrots", "chopped onion", "1 cup rice", "rice, 1 cup",
    "half a cup of rice", "2 sticks butter", "butter, 2 sticks", "cinnamon stick",
    "celery sticks", "grilled chicken breast", "tuna in olive oil", "smoked salmon",
    "salt and pepper", "carrot and celery", "chicken or turkey", "lemon sole",
    "beef tomato", "2 duck eggs", "goose egg", "chicken egg", "canned tomatoes", "1 cup peanut butter"])
def test_a_plain_ingredient_is_still_fully_read(text):
    """Mutation-checked: a rule that caught these would say `unknown` to
    everything, and nobody would read it."""
    assert "unknown" not in _states(text).values()


@pytest.mark.parametrize("text", [
    "cashew nuts", "macadamia nuts", "pecan nuts", "pistachio nuts", "pine nuts",
    "brazil nuts", "cob nuts", "hazel nuts"])
def test_a_named_nut_is_not_mixed_nuts(text):
    """Plain "nuts" may include peanuts. Mutation-checked, a name at a time."""
    states = _states(text)
    assert states["tree_nuts"] == "contains" and states["peanuts"] != "may_contain"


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
    # said by a shorter entry inside
    ("fresh pasta", "wheat", "contains"),
    ("banana bread", "wheat", "contains"),
    ("rye bread", "wheat", "contains"),
    ("egg fried rice", "egg", "contains"),
    ("egg fried rice", "wheat", "may_contain"),
    ("prawn fried rice", "crustacean_shellfish", "contains"),
    ("chicken fried rice", "soybeans", "may_contain"),
    ("satay sauce", "wheat", "may_contain"),
    ("peanut butter cups", "peanuts", "contains"),
    ("cauliflower cheese", "milk", "contains"),
    ("digestive biscuits", "milk", "may_contain"),
    ("puff pastry", "milk", "may_contain"),
    ("chopped nuts", "peanuts", "may_contain"),
    ("nut oil", "peanuts", "may_contain"),
    ("rolled oats", "wheat", "may_contain"),
    ("porridge oats", "wheat", "may_contain"),
    ("milk chocolate", "soybeans", "may_contain"),
    ("white wine vinegar", "sulfites", "may_contain"),
    ("crab sticks", "crustacean_shellfish", "may_contain"),
    ("crabsticks", "fish", "contains"),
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


@pytest.mark.parametrize("text", [
    "milk free chocolate", "dairy free chocolate", "chocolate without milk",
    "meat free ham", "pea milk", "potato milk", "peanut milk",
    "unsweetened pea milk", "lupin milk", "egg free noodles", "milk free, chocolate"])
def test_a_free_from_name_is_not_offered_what_it_is_free_of(shipped_dataset, text):
    """Mutation-checked: "free" used to match "fat free"."""
    match = shipped_dataset.resolve_food(text)
    rows = _names(f for f, _ in match.candidates) + _names(shipped_dataset.search_foods(text, 50))
    assert rows == []


@pytest.mark.parametrize("text, row", [
    ("gluten free pasta", "Pasta, gluten-free, corn, dry"),
    ("wheat free bread", "Schar, Gluten-Free, Wheat-Free, Classic White Bread"),
    ("fat free milk", "Milk, fluid, nonfat, calcium fortified (fat free or skim)"),
    ("meatless bacon", "Bacon, meatless"),
    ("butter without salt", "Butter, without salt"),
    ("potatoes without milk", "Potatoes, mashed, dehydrated, flakes without milk, dry form"),
    ("apple butter", "Fruit butters, apple"),
    ("chocolate milk", "Milk, chocolate, lowfat, reduced sugar"),
    ("chocolate milk", "Candies, milk chocolate"),   # chocolate is no plant milk
    ("Potatoes, mashed, dehydrated, prepared from granules without milk, whole milk and butter added",
     "Potatoes, mashed, dehydrated, prepared from granules without milk, whole milk and butter added"),
    ("goat cheese", "Cheese, goat, hard type"),
    ("macaroni cheese", "Macaroni and cheese, frozen entree"),
    ("Burrito, bean and cheese, frozen", "Burrito, bean and cheese, frozen"),
])
def test_a_row_that_makes_the_claim_or_is_the_food_is_still_offered(shipped_dataset, text, row):
    assert row in (_names(f for f, _ in shipped_dataset.resolve_food(text).candidates)
                   + _names(shipped_dataset.search_foods(text, 50)))


def test_a_row_that_claims_it_and_then_adds_it_is_not_offered(shipped_dataset):
    rows = _names(shipped_dataset.search_foods("potatoes granules without milk", 50))
    assert rows and not any("milk and butter added" in r for r in rows)


def test_what_a_name_says_it_is_free_of():
    for text, free in [("milk free chocolate", {"milk"}), ("free from gluten and milk", {"gluten", "milk"}),
                       ("gluten and dairy free bread", {"gluten", "dairy"}),
                       ("soup, no milk", {"milk"}), ("no added sugar jam", {"sugar"}),
                       ("nuts, without salt or oil", {"salt", "oil"}), ("non-dairy cream", {"dairy"}),
                       ("bread free of milk", {"milk"}),
                       ("free range eggs", set()), ("eggs, free range", set()),
                       ("meatless ham", {"meat"}), ("ham (96% fat free)", {"fat"}), ("ham", set())]:
        assert free_from(text)[0] == free, text


def test_long_text_finds_nothing_at_once(shipped_dataset, monkeypatch):
    """Mutation-checked: no query is even made."""
    monkeypatch.setattr(type(shipped_dataset), "_query", lambda *a: pytest.fail("queried"))
    for text in ("milk " * 101, "a," * 251, "x" * 10_000_000):
        assert shipped_dataset.resolve_food(text).candidates == ()
        assert shipped_dataset.search_foods(text) == []


def test_text_as_long_as_is_read_does_not_raise(shipped_dataset):
    text = " ".join(f"{i:x}" for i in range(200))[:500]
    assert shipped_dataset.resolve_food(text).candidates == ()
    assert shipped_dataset.search_foods(text) == []


def test_a_frozen_row_is_not_what_meatballs_means(shipped_dataset):
    match = shipped_dataset.resolve_food("meatballs")
    assert not match.confident
    assert "Meatballs, frozen, Italian style" in _names(f for f, _ in match.candidates)


def test_a_dropped_row_does_not_use_up_the_limit(tmp_path):
    """Mutation-checked: the limit used to be applied before the rows were read."""
    ds = _tiny(tmp_path, "Oat milk", "Oat milk, butter", "Oat milk, unsweetened")
    assert _names(ds.search_foods("oat milk", 2)) == ["Oat milk", "Oat milk, unsweetened"]


@pytest.mark.parametrize("text, allergen", [
    (text, allergen) for allergen, texts in {
        "egg": ("free range eggs", "eggs free range", "eggs free-range", "Eggs, free range",
                "free-range chicken eggs", "eggs, large, free range", "eggs (free range)",
                "eggs - free range", "free run eggs", "eggs free run", "eggs free roaming",
                "cage free eggs", "eggs, cage-free", "eggs free from cages", "eggs, free",
                "egg free eggs"),
        "milk": ("milk hormone free", "hormone free milk", "antibiotic free milk",
                 "milk free from hormones", "milk free of antibiotics", "milk free flowing",
                 "milk powder, free flowing", "milk, fat free", "sugar free milk chocolate",
                 "caffeine free milk tea", "lactose free milk", "milk, lactose free",
                 "lactose free cheese", "allergen free milk"),
        "soybeans": ("gmo free soy", "soy, gmo free", "soy free soy sauce"),
        "gluten": ("alcohol free beer",),
        "fish": ("fish, free swimming",),
        "tree_nuts": ("nut free nuts",),
    }.items() for text in texts])
def test_a_claim_about_something_else_weakens_nothing(text, allergen):
    """Mutation-checked: "eggs, free range" was read as egg-free."""
    assert _states(text)[allergen] == "contains"


@pytest.mark.parametrize("text, allergen", [
    ("egg free mayonnaise", "egg"), ("egg-free cake", "egg"), ("milk free chocolate", "milk"),
    ("dairy free butter", "milk"), ("gluten free bread", "wheat"),
    ("bread, gluten free", "wheat"), ("gluten free soy sauce", "wheat"),
    ("lactose free chocolate", "milk"), ("allergen free bread", "wheat")])
def test_a_claim_about_the_allergen_still_counts(text, allergen):
    assert _states(text)[allergen] == "may_contain"


BROKEN = ["\ud800", "\ud800 rice", "rice \udfff", "ri\ud83ece", "rice \ufffd", "rice, \ud83e"]


@pytest.mark.parametrize("text", BROKEN)
def test_a_broken_character_finds_nothing(shipped_dataset, text):
    """Mutation-checked: SQLite raised UnicodeEncodeError."""
    assert shipped_dataset.resolve_food(text).candidates == ()
    assert shipped_dataset.search_foods(text) == []
    assert not convert_text(f"2 cups {text}", "g", dataset=shipped_dataset).resolved


@pytest.mark.parametrize("text", [*BROKEN, "牛奶", "молоко", "rice 米", "🥛", "!!",
                                  "rice 🍚", "rice 🥜", "🧀 potato", "salad🦐", "tea ☕"])
def test_text_the_screen_cannot_read_is_unknown(text):
    """Mutation-checked: the characters were dropped, and what was left screened."""
    assert set(_states(text).values()) == {"unknown"}
    assert "no_conflict_identified" not in {
        v.state.value for v in screen_diets([text]).verdicts}


@pytest.mark.parametrize("text", ["jalapeño", "½ cup rice", "rice™", "rice®", "rice ©", "rice ⚠️",
                                  "✨ rice ✨", "rice 🍴", "Kiwi"])
def test_accents_and_symbols_are_read(text):
    assert "unknown" not in _states(text).values()


def test_free_of_says_nothing_about_the_word_before_it():
    """Mutation-checked: "bread free of milk" is not free of bread."""
    assert _states("bread free of milk")["wheat"] == "contains"
    assert _states("cheese free of egg")["milk"] == "contains"


@pytest.mark.parametrize("text, row, dropped", [
    ("flakes without milk", "flakes without milk", False),
    ("flakes without milk", "flakes with milk", True),
    ("flakes without milk", "flakes without milk, whole milk added", True),
    ("flakes without milk, whole milk added", "flakes without milk, whole milk added", False),
    ("milk without milk", "milk, whole", True),
])
def test_a_row_may_name_the_thing_only_in_a_claim(text, row, dropped):
    """Mutation-checked: a row that claims it and adds it needs text that does both."""
    assert _has_what_it_is_free_of(*free_from(text), row) is dropped


def test_an_entry_inherits_nothing_it_already_says():
    """Mutation-checked: its own answer for an allergen wins over a weaker one."""
    rules = allergen_ruleset()
    own, _ = build_phrase_index(rules.phrases)
    entries, _ = _index_for(rules)
    for key, (phrase, entry) in entries.items():
        mine = own[key][1]
        said = {(h.allergen, h.state) for h in mine}
        for hit in entry.hits[len(mine):]:
            assert not said & {(hit.allergen, "contains"), (hit.allergen, hit.state)}, phrase
            said.add((hit.allergen, hit.state))


#: Every "Nuts, X" row USDA has, without the ten that are mixed nuts, and what
#: 0.3.0 said about peanuts: "?" is `unknown`, "-" is nothing found.
NUT_ROWS = """
? acorn flour, full fat
? acorns, dried
? acorns, raw
? almond butter, plain, with salt added
? almond butter, plain, without salt added
? almond paste
- almonds
? almonds, blanched
? almonds, dry roasted, with salt added
? almonds, dry roasted, without salt added
? almonds, honey roasted, unblanched
? almonds, oil roasted, lightly salted
? almonds, oil roasted, with salt added
? almonds, oil roasted, with salt added, smoke flavor
? almonds, oil roasted, without salt added
? beechnuts, dried
? brazilnuts, dried, unblanched
- butternuts, dried
? cashew butter, plain, with salt added
? cashew butter, plain, without salt added
? cashew nuts, dry roasted, with salt added
? cashew nuts, dry roasted, without salt added
? cashew nuts, oil roasted, with salt added
? cashew nuts, oil roasted, without salt added
- cashew nuts, raw
? chestnuts, chinese, boiled and steamed
? chestnuts, chinese, dried
? chestnuts, chinese, raw
? chestnuts, chinese, roasted
? chestnuts, european, boiled and steamed
? chestnuts, european, dried, peeled
? chestnuts, european, dried, unpeeled
? chestnuts, european, raw, peeled
? chestnuts, european, raw, unpeeled
? chestnuts, european, roasted
? chestnuts, japanese, boiled and steamed
? chestnuts, japanese, dried
? chestnuts, japanese, raw
? chestnuts, japanese, roasted
- coconut cream, canned, sweetened
? coconut cream, raw (liquid expressed from grated meat)
? coconut meat, dried (desiccated), creamed
? coconut meat, dried (desiccated), not sweetened
? coconut meat, dried (desiccated), sweetened, flaked, canned
? coconut meat, dried (desiccated), sweetened, flaked, packaged
? coconut meat, dried (desiccated), sweetened, shredded
? coconut meat, dried (desiccated), toasted
? coconut meat, raw
? coconut milk, canned (liquid expressed from grated meat and water)
? coconut milk, frozen (liquid expressed from grated meat and water)
? coconut milk, raw (liquid expressed from grated meat and water)
? coconut water (liquid from coconuts)
? formulated, wheat-based, all flavors except macadamia, without salt
? formulated, wheat-based, unflavored, with salt added
? ginkgo nuts, canned
? ginkgo nuts, dried
? ginkgo nuts, raw
- hazelnuts or filberts
? hazelnuts or filberts, blanched
? hazelnuts or filberts, dry roasted, without salt added
? hickorynuts, dried
? macadamia nuts, dry roasted, with salt added
? macadamia nuts, dry roasted, without salt added
- macadamia nuts, raw
- pecans
? pecans, dry roasted, with salt added
? pecans, dry roasted, without salt added
? pecans, oil roasted, with salt added
? pecans, oil roasted, without salt added
? pilinuts, dried
- pine nuts, dried
? pine nuts, pinyon, dried
? pistachio nuts, dry roasted, with salt added
? pistachio nuts, dry roasted, without salt added
- pistachio nuts, raw
? walnuts, black, dried
? walnuts, dry roasted, with salt added
? walnuts, english
? walnuts, glazed
"""
#: Stricter than 0.3.0: no nut the rules know is named, so the heading still counts.
NOT_A_KNOWN_NUT = ("acorn", "butternuts", "formulated, wheat-based, unflavored", "ginkgo")


def test_a_heading_does_not_accuse_the_nut_it_groups():
    """Mutation-checked: the answer for peanuts is 0.3.0's, row by row."""
    rows = [line.split(" ", 1) for line in NUT_ROWS.strip().splitlines()]
    assert len(rows) == 79
    for before, name in rows:
        expected = ("may_contain" if name.startswith(NOT_A_KNOWN_NUT) else
                    {"?": "unknown", "-": "no_known_ingredient_identified"}[before])
        assert _states(f"Nuts, {name}")["peanuts"] == expected, name


@pytest.mark.parametrize("text", [
    "nuts", "mixed nuts", "assorted nuts", "nuts, assorted", "Nuts, mixed, with almonds",
    "nuts, chopped", "Nuts, almonds and others", "nuts almonds", "nut butter",
    "Nuts, nut butter", "may contain nuts"])
def test_unnamed_nuts_may_still_be_peanuts(text):
    """Mutation-checked."""
    assert _states(text)["peanuts"] == "may_contain"


def test_a_nut_heading_hides_no_peanut_that_is_named():
    assert _states("Nuts, almonds, peanuts")["peanuts"] == "contains"
    assert _states("Nuts, almonds")["tree_nuts"] == "contains"
