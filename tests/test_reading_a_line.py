"""How a line is read before any rule applies: punctuation, and harmless words."""
import re

import pytest

from foodcore.allergens import IngredientRef, SensitivityProfile, screen
from foodcore.dietary import screen_diets
from foodcore.rules import allergen_ruleset, allergens_v1, dietary_ruleset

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
    ("may contain rice, milk", "milk"), ("onion, may contain butter, beans", "milk")])
def test_two_foods_with_a_comma_are_not_reported_clear_as_one(text, hidden):
    """Mutation-checked: "rice, milk" was read as rice milk, and clear of milk."""
    assert _states(text)[hidden] not in CLEAR


@pytest.mark.parametrize("sep", [", ", ",", "; ", ": ", " / ", " & ", " + ", " - ", " \u2013 ",
                                 "\n", " | ", ". ", " (", "\uff0c", "\u3001", " \u2022 "])
def test_any_punctuation_may_part_two_foods(sep):
    states = _states(f"rice{sep}milk")
    assert states["milk"] == "unknown" and states["vegan"] == "unknown"


@pytest.mark.parametrize("text", [
    "rice milk", "rice-milk", "rice  milk", "\u201crice\u201d milk", "'butter' beans",
    "Rice\u00ae milk", "rice milk, unsweetened", "1 cup butter beans, drained",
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
