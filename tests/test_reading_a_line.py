"""How a line is read before any rule applies: punctuation, and harmless words."""
import re
import sys
import unicodedata

import pytest

from foodcore.allergens import (
    BREAK,
    IngredientRef,
    SensitivityProfile,
    screen,
    tokenize,
    tokens_apart,
)
from foodcore.dietary import screen_diets
from foodcore.rules import allergen_ruleset, allergens_v1, dietary_ruleset
from foodcore.rules.household_v1 import plant_dairy
from foodcore.rules.text_v1 import STOP_WORDS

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
                                 "\u2015", "\n* ", " * ", " \u201e", " \u201a", " _ ", "\u00b4"])
def test_any_punctuation_may_part_two_foods(sep):
    states = _states(f"rice{sep}milk")
    assert {states[k] for k in ("milk", "vegan", "dairy_free")} == {"unknown"}


#: Written out: a character joins two foods only if somebody put it here.
JOINS = {" ", "\u00a0", "\u202f", "\u3000", "'", "\u2018", "\u2019", "\u02bc", "\uff07",
         "-", "\u2010", "\u2011", "\u2013"}


def test_every_other_character_parts_two_foods():
    """Every separator, control, punctuation mark and symbol in Unicode, tight and
    spaced. Mutation-checked: a tab and an em dash used to join."""
    checked = 0
    for char in map(chr, range(sys.maxunicode + 1)):
        if unicodedata.category(char)[0] not in "ZCPS" or unicodedata.category(char) == "Cn":
            continue
        checked += 1
        assert (tokens_apart(f"rice{char}milk") == ("rice", "milk")) is (char in JOINS), hex(ord(char))
        if char not in JOINS:
            assert tokens_apart(f"rice {char} milk") != ("rice", "milk"), hex(ord(char))
    assert checked > 5000


def test_the_breaks_are_counted_on_the_same_words():
    """The second reading differs in its breaks only, whatever the character."""
    for char in map(chr, range(sys.maxunicode + 1)):
        text = f"5{char} rice{char}a, {char}milk"
        assert tuple(t for t in tokens_apart(text) if t != BREAK) == tokenize(text), hex(ord(char))


@pytest.mark.parametrize("text", [
    "rice milk", "rice-milk", "rice  milk", "'butter' beans", "rice\u00a0milk",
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
            "adjust rough plus lengthways scraps this trimmings").split()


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
    "overnight oats", "dry roasted peanuts", "dry-roasted almonds", "chocolate chunk",
    "steak chunk", "chicken chunks", "chicken breast chunks", "fish chunks",
    "turkey with trimmings", "turkey and trimmings", "turkey, the trimmings", "lightly battered cod",
    "lightly breaded chicken", "lightly floured onion", "tuna packed in broth", "dry mix",
    "greasing spray", "packed lunch", "rough puff", "batter for frying"])
def test_a_harmless_word_in_a_product_name_clears_nothing(text):
    """Mutation-checked: the word is part of what the food is."""
    assert _states(text)["egg"] == "unknown"


def test_a_note_after_a_plant_milk_does_not_make_it_dairy():
    """Mutation-checked: "plus" was cut to "plu" here too."""
    assert plant_dairy("oat milk plus") == ("oat", "milk")
    assert plant_dairy("oat milk, shaken well") == ("oat", "milk")
