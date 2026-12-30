"""How a line is read before any rule applies: punctuation, and harmless words."""
import re
import sys
import unicodedata

import pytest

from foodcore.allergens import (
    APART,
    BREAK,
    IngredientRef,
    SensitivityProfile,
    screen,
    tokenize,
    words_of,
)
from foodcore.dietary import screen_diets
from foodcore.rules import allergen_ruleset, allergens_v1, dietary_ruleset
from foodcore.rules.household_v1 import plant_dairy
from foodcore.rules.text_v1 import STOP_PHRASES, STOP_WORDS

ALL = SensitivityProfile(allergens=tuple(allergens_v1.ALLERGENS))
CLEAR = {"no_known_ingredient_identified", "no_conflict_identified"}


def _states(*lines):
    return {**{v.allergen: v.state.value for v in screen(lines, ALL).verdicts},
            **{v.diet: v.state.value for v in screen_diets(lines).verdicts}}


@pytest.mark.parametrize("text, hidden", [
    ("1 cup rice, milk", "milk"), ("butter, beans", "milk"), ("oat, milk", "milk"),
    ("coconut, milk", "milk"), ("coconut, cream", "milk"), ("potatoes, milk", "milk"),
    ("chickpeas, flour", "wheat"), ("apple, butter", "milk"), ("coconut, oil", "tree_nuts"),
    ("2 eggs, plant-based", "egg"), ("2 eggs, plants", "egg"), ("almond, milk", "milk"),
    ("peanut, butter", "milk"), ("soy, milk", "milk"), ("beef, tomato", "wheat"),
    ("jalape\u00f1o rice, milk", "milk"), ("may contain rice, milk", "milk"), ("onion, may contain butter, beans", "milk")])
def test_two_foods_with_a_comma_are_not_reported_clear_as_one(text, hidden):
    """Mutation-checked: "rice, milk" was read as rice milk, and clear of milk."""
    assert _states(text)[hidden] not in CLEAR


@pytest.mark.parametrize("sep", [", ", ",", "; ", ": ", " / ", " & ", " + ", " - ", " \u2013 ",
                                 "\n", " | ", ". ", " (", "\uff0c", "\u3001", " \u2022 ",
                                 "\t", "\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\u2014",
                                 "\u2015", "\n* ", " * ", " \u201e", " \u201a", " _ ", "\u00b4", "  ", "    ", "\u2013", "\u00a0 "])
def test_any_punctuation_may_part_two_foods(sep):
    states = _states(f"rice{sep}milk")
    assert {states[k] for k in ("milk", "vegan", "dairy_free")} == {"unknown"}


#: Written out: a character joins two foods only if somebody put it here.
JOINS = {" ", "\u00a0", "\u202f", "\u3000", "'", "\u2018", "\u2019", "\u02bc", "\uff07",
         "-", "\u2010", "\u2011"}


def test_every_other_character_parts_two_foods():
    """Every separator, control, punctuation mark and symbol in Unicode, tight and
    spaced. Mutation-checked: a tab and an em dash used to join."""
    checked = 0
    for char in map(chr, range(sys.maxunicode + 1)):
        if unicodedata.category(char)[0] not in "ZCPS" or unicodedata.category(char) == "Cn":
            continue
        checked += 1
        assert (words_of(f"rice{char}milk", APART) == ("rice", "milk")) is (char in JOINS), hex(ord(char))
        if char not in JOINS:
            assert words_of(f"rice {char} milk", APART) != ("rice", "milk"), hex(ord(char))
    assert checked > 5000


def test_the_breaks_are_counted_on_the_same_words():
    """The second reading differs in its breaks only, whatever the character."""
    for char in map(chr, range(sys.maxunicode + 1)):
        if unicodedata.category(char) in ("Cn", "Co", "Cs", "Lo"):
            continue
        text = f"5{char} rice{char}a, {char}milk"
        assert tuple(w for w in words_of(text, APART) if w != BREAK) == words_of(text), hex(ord(char))


@pytest.mark.parametrize("text", [
    "rice milk", "rice-milk", "'butter' beans", "rice\u00a0milk",
    "rice\u2011milk", "rice milk, unsweetened", "1 cup butter beans, drained",
    "butter beans (1 can)", "coconut oil, melted", "chickpea flour, sifted"])
def test_one_food_with_a_note_is_still_fully_read(text):
    """Mutation-checked: the comma has to fall inside the name."""
    assert _states(text)["milk"] == "no_known_ingredient_identified"
    assert screen([text], ALL).fully_screened


def test_the_usda_order_keeps_its_answer():
    assert _states("milk, coconut")["milk"] == "contains"
    assert _states("flour, chickpea")["wheat"] == "contains"
    assert _states("beans, butter")["milk"] == "contains"
    assert _states("half & half")["egg"] == "no_known_ingredient_identified"


def test_the_line_says_why():
    line = screen(["rice, milk"], ALL).coverage[0]
    assert line.unscreened == ("'rice milk' may be one food or more than one",)
    line = screen(["1 cup jalape\u00f1o rice milk, butter, beans"], ALL).coverage[0]
    assert line.unscreened[0] == "'butter beans' may be one food or more than one"


def test_a_declared_composition_does_not_hide_the_second_food():
    line = IngredientRef(text="rice, milk", components=(IngredientRef(text="rice"),))
    assert {v.allergen: v.state.value for v in screen([line], ALL).verdicts}["milk"] == "unknown"


def test_a_diet_only_difference_is_seen(monkeypatch):
    """Mutation-checked: the diet's own names are read both ways too."""
    rules = dietary_ruleset().with_custom_exclusions("mine", "Mine", ("beet",))
    from foodcore import dietary
    index, longest = dietary._index_for(rules)
    joined = {**index, ("beet", "root"): ("beet root", ())}
    monkeypatch.setattr(dietary, "_index_for", lambda _: (joined, max(longest, 2)))
    scan, = dietary._scan(IngredientRef(text="beet, root"), rules)
    assert scan.unscreened == ("'beet root' may be one food or more than one",)
    assert not dietary._scan(IngredientRef(text="beet root"), rules)[0].unscreened


def test_no_name_hides_what_its_parts_hold():
    """Every name of two words or more, parted at each gap. A part that names no
    food ("boiling, water") is not a second one. Mutation-checked."""
    checked = 0
    for phrase in sorted({*allergen_ruleset().phrases, *dietary_ruleset().term_classes}):
        words = re.split(r"\s+", phrase)
        for i in range(1, len(words)):
            parts = [" ".join(words[:i]), " ".join(words[i:])]
            if "&" in phrase or any("no food is named" in reason for part in parts
                                    for reason in screen([part], ALL).coverage[0].unscreened):
                continue
            apart, together = _states(*parts), _states(", ".join(parts))
            hidden = [k for k in apart if apart[k] not in CLEAR and together[k] in CLEAR]
            assert not hidden, (parts, hidden)
            checked += 1
    assert checked > 400


HARMLESS = ("at temp least packed firmly loosely lightly heaped inch chunks removed stems dry "
            "patted frying greasing dusting squeezed soaked overnight shaken well picked finish "
            "adjust rough plus lengthways this").split()


@pytest.mark.parametrize("word", HARMLESS)
def test_a_harmless_word_leaves_the_line_fully_read(word):
    """Mutation-checked: "plus" was reported as "plu"."""
    assert screen([f"onion, {word}"], ALL).fully_screened
    # It names no food, so it is no answer on its own.
    assert _states(word)["milk"] == "unknown"


def test_every_harmless_word_is_harmless_as_written():
    for word in STOP_WORDS - set(allergens_v1.PROCESS_WORDS):
        left = [r for r in screen([f"onion {word} onion"], ALL).coverage[0].unscreened
                if r.startswith("unrecognised")]
        assert not left, (word, left)


@pytest.mark.parametrize("note", [
    "at room temperature", "firmly packed", "cut into 1 inch chunks", "stems removed",
    "patted dry", "plus extra for dusting", "plus extra for greasing", "for frying",
    "freshly squeezed", "soaked overnight", "well shaken", "leaves picked", "to finish",
    "adjust to taste", "zest and juice", "juice and zest", "leaves only", "see note"])
def test_an_ordinary_note_is_read(note):
    assert screen([f"chicken, {note}"], ALL).fully_screened
    assert screen([f"onion, {note}"], ALL).fully_screened


@pytest.mark.parametrize("text", [
    "onion, for the sauce", "onion, for the topping", "onion, juice reserved", "juice",
    "zest", "leaves", "onion, leaves", "note", "onion and juice", "onion, zest",
    "clam juice", "zest, onion and juice", "zest and juice", "leaves only", "see note"])
def test_a_note_that_may_name_a_food_is_not(text):
    """Mutation-checked: juice, zest and leaves only count as whole phrases."""
    assert _states(text)["milk"] == "unknown"


@pytest.mark.parametrize("text, allergen", [
    ("dry milk", "milk"), ("dry white wine", "sulfites"), ("dry breadcrumbs", "wheat"),
    ("raisins, soaked in milk", "milk"), ("bread soaked in egg", "egg"),
    ("butter, for greasing", "milk"), ("flour, plus extra for dusting", "wheat"),
    ("dusting of flour", "wheat"), ("rough puff pastry", "wheat"), ("butter to finish", "milk"),
    ("rice, plus milk", "milk"), ("tuna packed in soy sauce", "soybeans"),
    ("picked crab", "crustacean_shellfish"), ("chocolate chunks", "milk"),
    ("lightly salted butter", "milk"), ("salmon trimmings", "fish"),
    ("overnight oats", "gluten"), ("milk, see note", "milk")])
def test_a_harmless_word_hides_no_allergen(text, allergen):
    assert _states(text)[allergen] in ("contains", "may_contain")


@pytest.mark.parametrize("text", [
    "overnight oats", "dry roasted peanuts", "dry-roasted almonds", "dry ginger", "dry ginger ale",
    "chocolate chunk",
    "steak chunk", "chicken chunks", "chicken breast chunks", "fish chunks", "cod chunks", "salmon chunks",
    "turkey chunks", "chicken thigh chunks", "chunks of chicken", "chicken, chunks", "beef chunks",
    "turkey with trimmings", "turkey and trimmings", "turkey, the trimmings", "turkey & trimmings",
    "chicken + trimmings", "turkey/trimmings", "turkey, trimmings", "turkey plus trimmings",
    "salmon, trimmings", "salmon and trimmings", "cod and scraps", "dry mango", "dry mangoes",
    "dry mango slices", "mango, dry", "mango, dry, rice", "turkey trimmings", "dry sliced mango", "mango, dried", "lightly battered cod",
    "lightly breaded chicken", "lightly floured onion", "tuna chunks in broth", "chicken in chunks", "tuna packed in broth", "dry mix",
    "greasing spray", "packed lunch", "rough puff", "batter for frying"])
def test_a_harmless_word_in_a_product_name_clears_nothing(text):
    """Mutation-checked: the word is part of what the food is."""
    assert _states(text)["egg"] == "unknown"


def test_a_note_after_a_plant_milk_does_not_make_it_dairy():
    """Mutation-checked: "plus" was cut to "plu" here too."""
    assert plant_dairy("oat milk plus") == ("oat", "milk")
    assert plant_dairy("oat milk, shaken well") == ("oat", "milk")


@pytest.mark.parametrize("text", [
    "chicken, cut into chunks", "cod, cut into 2 inch chunks", "onion chunks", "pineapple chunks",
    "chicken breast cut into large chunks", "chicken cut in chunks", "salmon trimmings", "200g smoked salmon trimmings",
    "turkey, trimmings removed", "dried mango", "mango, dried thyme", "apple, dry white wine",
    "dried thyme and mango", "dry pasta", "onion, plus cups of rice"])
def test_the_same_words_as_a_note_are_still_read(text):
    """Mutation-checked: only the words beside the food decide."""
    assert screen([text], ALL).fully_screened


#: Written out, so that adding a word here is a decision: each one is skipped
#: wherever it stands. "Coating" or "sauce" in this list would clear a dish.
SKIPPED = """
    a about adjust an and any approx approximately around as at baby bag baked beaten best
    big boiled boiling bone boneless bottle bottled box breast breasts bunch bunches
    butterflied can canned cans chilled chop chopped chops chunks clove cloves coarsely cold
    cooked cored crosswise crushed cube cubed cubes cup cups cured cut dash deboned
    defrosted deseeded diced divided drained dried drizzle drumstick drumsticks dry dusting
    each etc extra farmed few fillet fillets filling finely finish firm firmly fl flesh for
    free fresh freshly fried from frozen frying full g garnish good gram grams grated
    greasing grilled ground half halved handful handfuls head heads heaped hot if in inch
    into it jar jarred jars joint juiced julienned jumbo just kg kilo kilos knob l large lb
    lbs lean least leg legs lengthways less light lightly liter liters litre litres little
    loin loosely low lukewarm marinated medium melted mg minced mini ml more my needed nice
    of off on only optional or organic ounce ounces overnight oz pack packed packet packets
    packs patted peeled per picked pickled piece pieces pinch pinches pint pints pitted
    plain plus portion portions pound pounds quality quart quartered rack range raw reduced
    removed required reserved rinsed ripe roasted room rough roughly rump sachet salted
    seeded separated serve served serving servings shaken shank shoulder shredded sieved
    sifted skin skinless skinned slice sliced slices small smoked soaked soft softened some
    splash sprig sprigs squeezed stalk stalks steamed stems stick sticks stoned sweetened
    tablespoon tablespoons taste tbs tbsp teaspoon teaspoons temp temperature that thawed
    the them thick thickly thigh thighs thin thinly this tin tinned tins to toasted topping
    torn trimmed tsp uncooked unripe unsalted unsweetened very warm warmed washed well
    whisked whole wild wing wings with without x you your zested
"""


def test_the_harmless_words_are_exactly_these():
    assert set(SKIPPED.split()) == STOP_WORDS
    assert set(STOP_PHRASES) == {
        "zest and juice", "juice and zest", "leaves only", "leaves picked", "see note",
        "trimmings removed"}


@pytest.mark.parametrize("fruit", [
    "apple", "apples", "pear", "banana", "peach", "nectarine", "plum", "grape", "fig",
    "pineapple", "cherries", "cranberries", "strawberries", "raspberries", "blueberries",
    "blackberries", "kiwi", "melon", "mango", "apricots", "fruit"])
def test_dried_fruit_may_contain_sulfites(fruit):
    """Mutation-checked: "dried apple" was clear and "dried fruit" was not."""
    assert _states(f"dried {fruit}")["sulfites"] == "may_contain"
    assert _states(f"dry {fruit}")["sulfites"] == "unknown"
    assert _states(f"{fruit}, dried")["sulfites"] == "unknown"


#: Every unit, container, cut and size a recipe counts in.
COUNTED_IN = """
    g kg mg oz lb gram kilo kilogram milligram ounce pound ml l liter litre millilitre
    milliliter cup tbsp tbs tablespoon tsp teaspoon pint quart gallon gal floz stone cc
    pinch dash drop splash drizzle knob smidgen glug dollop scoop handful clove slice piece
    stick cube ball sheet head ear round bar square block slab wheel wedge strip stalk sprig
    stem leaf bunch bulb loaf roll rasher link fillet breast thigh leg wing rack joint side
    floret ring pat spear segment chunk can tin jar bottle box bag packet pack package pkg
    carton container tub tube pouch sachet envelope case tray punnet pot bowl glass mug plate
    portion serving helping batch dozen pair item unit whole small medium large mini baby
    jumbo giant extra biscuit cookie cracker muffin cake patty log brick finger nugget bite
"""
RANK = {"contains": 3, "may_contain": 2, "unknown": 1, "no_known_ingredient_identified": 0,
        "incompatible": 3, "uncertain": 2, "no_conflict_identified": 0}


def _weakened(fronts):
    """(line, what got weaker) for each word in front of each listed name, where a
    listed name starts with the word. Nothing else can change what is matched."""
    names = sorted({*allergen_ruleset().phrases, *dietary_ruleset().term_classes})
    listed = {tokenize(n) for n in names}
    alone, found = {}, {}
    for front in fronts:
        last = tokenize(front)[-1:]
        spans = [entry[1:] for entry in listed if entry[:1] == last and len(entry) > 1]
        for name in names:
            if not any(tokenize(name)[:len(rest)] == rest for rest in spans):
                continue
            was = alone.setdefault(name, _states(name))
            now = _states(f"{front} {name}")
            less = sorted(k for k in was if RANK[now[k]] < RANK[was[k]])
            if less:
                found[f"{front} {name}"] = less
    return found


def test_an_amount_never_weakens_a_listed_name():
    """Mutation-checked: "200 grams flour" was gram flour, and clear of wheat."""
    units = [u for w in COUNTED_IN.split() for u in (w, f"{w}es" if w[-1] in "shx" else f"{w}s")]
    assert not _weakened([f"200 {unit}" for unit in units])


def test_a_harmless_word_never_weakens_a_listed_name():
    """Mutation-checked: "dried banana" + "bread" lost the egg of banana bread."""
    words = {*STOP_WORDS, *allergens_v1.PROCESS_WORDS}
    assert set(_weakened(sorted(words))) == {
        # Foods of their own.
        "gram flour", "bone broth", "bone broth concentrate",
        # Diets only: the diet entry for fried rice does not say that rice is a grain.
        "fried rice", "fried rice cracker", "fried rice milk", "fried rice vinegar",
    }


@pytest.mark.parametrize("text", [
    "200 grams flour", "200 gram flour", "100 grams flour, sifted", "1/2 gram flour",
    "\u00bd gram flour", "200-250 gram flour", "200 \u2013 250 gram flour", "0.5 gram flour",
    "two hundred gram flour", "a few gram flour", "a dozen gram flour", "200- gram flour",
    "200-gram flour", "x 200 gram flour", "2 x 200 gram flour", "(200) gram flour",
    "(200 gram) flour", "200  gram flour", "grams flour", "Grams Flour", "2 onions, 200 gram flour",
    "1. 200 gram flour"])
def test_after_an_amount_gram_is_the_unit(text):
    states = _states(text)
    assert states["wheat"] == "contains" and states["gluten_free"] == "incompatible"


@pytest.mark.parametrize("text", [
    "gram flour", "200 g gram flour", "200 grams gram flour", "200 gram gram flour",
    "1 cup gram flour", "200 g sifted gram flour", "100% gram flour", "gram flour, 200 g",
    "2 tbsp (30 g) gram flour", "sifted gram flour", "200 g glass noodles"])
def test_gram_flour_is_still_chickpea_flour(text):
    assert _states(text)["wheat"] == "no_known_ingredient_identified"


@pytest.mark.parametrize("text", [
    "a gram flour", "half gram flour", "x gram flour", "1. gram flour", "1) gram flour",
    "200 large gram flour", "200 whole gram flour", "\u0662\u0660\u0660 gram flour"])
def test_an_unclear_gram_is_unknown(text):
    """Mutation-checked: neither chickpea nor wheat, and never clear."""
    assert _states(text)["wheat"] == "unknown" == _states(text)["gluten_free"]


def test_a_may_contain_line_reads_its_amounts_too():
    assert _states("onion, may contain 200 gram flour")["wheat"] == "may_contain"
    assert _states("pure milk 5%, may contain 2 gram flour")["wheat"] == "may_contain"
    assert _states("onion 3, may contain a gram flour")["wheat"] == "unknown"


@pytest.mark.parametrize("text, allergen, state", [
    ("dried banana bread", "egg", "contains"), ("dried banana bread", "milk", "may_contain"),
    ("dried banana bread", "sulfites", "may_contain"),
    ("dry ginger nuts", "wheat", "contains"), ("dried apple butter", "milk", "unknown"),
    ("dried apple butter", "sulfites", "may_contain"),
    ("dried egg noodles", "wheat", "contains"), ("dried egg noodles", "egg", "contains"),
    ("fried fish sticks", "wheat", "contains"), ("fried fish sticks", "fish", "contains"),
    ("whole chicken fried steak", "wheat", "contains"), ("wild rice cracker", "soybeans", "may_contain"),
    ("fried rice cracker", "egg", "may_contain"),
    # The longer name would drop an allergen, so the first one is kept.
    ("wild rice milk", "milk", "contains"), ("ground almonds flour", "wheat", "contains"),
    ("dried egg plant", "egg", "contains"),
    # "Oat" is a food, not a harmless word: this is no milk chocolate.
    ("oat milk chocolate", "milk", "may_contain")])
def test_the_longer_name_after_a_harmless_word_is_kept(text, allergen, state):
    """Mutation-checked, both ways: what the shorter name may hold is kept too."""
    assert _states(text)[allergen] == state


@pytest.mark.parametrize("text", [
    "raisin", "raisins", "sultanas", "currants", "dried coconut", "desiccated coconut"])
def test_raisins_and_dried_coconut_may_contain_sulfites_and_nothing_else_moved(text):
    states = _states(text)
    assert states.pop("sulfites") == "may_contain"
    nuts = states.pop("tree_nuts")
    assert nuts == ("contains" if "coconut" in text else "no_known_ingredient_identified")
    assert set(states.values()) & {"unknown", "contains", "may_contain"} == set()
