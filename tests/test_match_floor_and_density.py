"""Confident matches, and the weights derived from them, on the REAL dataset.

A 37-food fixture cannot show any of this: being the only row that contains a
word is a property of the whole catalogue.
"""
import pytest

from foodcore.convert import convert_text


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


def test_polenta_is_still_refused(shipped_dataset):
    """No SR Legacy row says polenta, and the cornmeals it could mean weigh
    122 g and 157 g a cup. Refuse rather than pick one."""
    got = convert_text("1 cup polenta", "g", dataset=shipped_dataset)
    assert got.reason == "unknown_food"
