"""Region-qualified volume table and region vocabulary (backlog #65).

The anchors below are re-derived from the cited definitions with exact
arithmetic, independently of the figures stored in units.py: that is the
proof that "the value matches the cited source", and it is regression-shaped
— it fails for every qualified key that is missing, moved, or rounded wrong.
"""
from fractions import Fraction

import pytest

from foodcore.convert import convert, parse_quantity
from foodcore.units import (
    REGIONS,
    REGION_LABELS,
    UNIT_REGIONS,
    VOLUME_ML,
    VOLUME_REGION_SOURCES,
    normalise_unit,
    unit_kind,
)

# --- Exact anchors, re-derived from the cited definitions -------------------
# 1 US gallon = 231 cubic inches; 1 inch = 25.4 mm exactly (1959 international
# yard and pound agreement; NIST Handbook 44, US customary fluid definitions).
# 1 cm^3 = 1 mL.
_US_GAL_ML = Fraction(231) * Fraction(254, 100) ** 3
# Weights and Measures Act 1985 (UK), Sch. 1 Pt. IV: "GALLON = 4.54609 cubic
# decimetres"; "LITRE = a cubic decimetre".
_IMP_GAL_ML = Fraction(454609, 100)
# 21 CFR 101.9 (FDA nutrition labelling): "a cup means 240 mL".
# Metric cup = 250 mL (Wikipedia, "Cup (unit)"); both exact by definition.

DERIVED_ANCHORS = {
    "us cup": _US_GAL_ML / 16,
    "us legal cup": Fraction(240),
    "metric cup": Fraction(250),
    "us pint": _US_GAL_ML / 8,
    "imperial pint": _IMP_GAL_ML / 8,
    "us quart": _US_GAL_ML / 4,
    "imperial quart": _IMP_GAL_ML / 4,
    "us gallon": _US_GAL_ML,
    "imperial gallon": _IMP_GAL_ML,
}

#: The table as it stood before #65: the bare keys and values, untouched.
BARE_VOLUME_ML = {
    "ml": 1.0,
    "l": 1000.0,
    "tsp": 4.92892,
    "tbsp": 14.7868,
    "fl oz": 29.5735,
    "cup": 236.588,
    "pint": 473.176,
    "quart": 946.353,
    "gallon": 3785.41,
    "cubic inch": 16.3871,
    "cubic centimeter": 1.0,
}


def test_bare_keys_and_values_unchanged():
    """The boundary: #65 adds qualified keys BESIDE the bare table; it does
    not edit the bare table (datasets.py indexes it directly)."""
    for unit, ml in BARE_VOLUME_ML.items():
        assert VOLUME_ML[unit] == ml, unit


def test_qualified_keys_are_in_the_table_and_the_source_records():
    assert set(VOLUME_REGION_SOURCES) == set(DERIVED_ANCHORS)
    for key in DERIVED_ANCHORS:
        assert key in VOLUME_ML, key


def test_stored_value_is_within_half_an_ulp_of_its_anchor():
    """The anchor test: |stored - anchor| <= one half unit-in-the-last-place
    at the table's stated precision, in exact arithmetic (floats would round
    the Imperial-quart tie wrongly)."""
    for key, anchor in DERIVED_ANCHORS.items():
        places = VOLUME_REGION_SOURCES[key].places
        half_ulp = Fraction(1, 2 * 10 ** places)
        diff = abs(Fraction(VOLUME_ML[key]) - anchor)
        assert diff <= half_ulp, f"{key}: {float(diff)} > {float(half_ulp)}"


def test_source_records_agree_with_the_cited_definitions():
    for key, anchor in DERIVED_ANCHORS.items():
        record = VOLUME_REGION_SOURCES[key]
        assert record.anchor == anchor, key
        assert record.citation.strip(), key
        assert record.region in REGIONS, key
        base = key.rsplit(" ", 1)[1]
        assert record.region in UNIT_REGIONS[base], key


def test_imperial_quart_tie_is_the_documented_choice():
    """1136.5225 mL is an exact tie at 3 decimals. The table stores 1136.523
    (tie rounded up): the only 3-decimal candidate whose nearest double lies
    within half an ulp of the exact anchor — 1136.522's does not."""
    anchor = _IMP_GAL_ML / 4
    assert anchor == Fraction(454609, 400)  # = 1136.5225 exactly
    assert abs(Fraction(1136.523) - anchor) <= Fraction(1, 2000)
    assert abs(Fraction(1136.522) - anchor) > Fraction(1, 2000)


def test_region_vocabulary_is_closed_and_consistent():
    assert REGIONS == ("us_customary", "us_legal", "metric", "imperial")
    assert set(REGION_LABELS) == set(REGIONS)
    assert UNIT_REGIONS["cup"] == ("us_customary", "us_legal", "metric")
    for base in ("pint", "quart", "gallon"):
        assert UNIT_REGIONS[base] == ("us_customary", "imperial"), base
    # The deliberate absences: no metric pint, no Imperial cup.
    for base in ("pint", "quart", "gallon"):
        assert "metric" not in UNIT_REGIONS[base], base
    assert "imperial" not in UNIT_REGIONS["cup"]
    for regions in UNIT_REGIONS.values():
        assert set(regions) <= set(REGIONS)
        assert len(set(regions)) == len(regions)


def test_qualified_entries_cover_exactly_the_declared_regions():
    """The qualified keys and UNIT_REGIONS encode the same facts; a drift in
    either would show up here."""
    seen: dict[str, set] = {}
    for key, record in VOLUME_REGION_SOURCES.items():
        seen.setdefault(key.rsplit(" ", 1)[1], set()).add(record.region)
    for base, regions in UNIT_REGIONS.items():
        assert seen.get(base, set()) == set(regions), base
    assert set(seen) == set(UNIT_REGIONS)


SPELLINGS = [
    ("metric cup", "metric cup"),
    ("metric cups", "metric cup"),
    ("us customary cup", "us cup"),
    ("us customary cups", "us cup"),
    ("us cup", "us cup"),
    ("us cups", "us cup"),
    ("us legal cup", "us legal cup"),
    ("us legal cups", "us legal cup"),
    ("legal cup", "us legal cup"),
    ("legal cups", "us legal cup"),
    ("us pint", "us pint"),
    ("us pints", "us pint"),
    ("imperial pint", "imperial pint"),
    ("imperial pints", "imperial pint"),
    ("uk pint", "imperial pint"),
    ("uk pints", "imperial pint"),
    ("british pint", "imperial pint"),
    ("british pints", "imperial pint"),
    ("us quart", "us quart"),
    ("us quarts", "us quart"),
    ("imperial quart", "imperial quart"),
    ("imperial quarts", "imperial quart"),
    ("uk quart", "imperial quart"),
    ("uk quarts", "imperial quart"),
    ("us gallon", "us gallon"),
    ("us gallons", "us gallon"),
    ("imperial gallon", "imperial gallon"),
    ("imperial gallons", "imperial gallon"),
    ("uk gallon", "imperial gallon"),
    ("uk gallons", "imperial gallon"),
    # Case and a trailing period are handled by normalise_unit itself.
    ("UK Pint.", "imperial pint"),
    ("Metric Cups", "metric cup"),
    ("US Legal CUP", "us legal cup"),
]


@pytest.mark.parametrize("spelling,canonical", SPELLINGS)
def test_normalise_unit_accepts_every_spelling(spelling, canonical):
    assert normalise_unit(spelling) == canonical, spelling


@pytest.mark.parametrize("spelling", [
    "metric pint", "metric quart", "metric gallon",  # no metric pints/quarts/gallons
    "uk cup", "imperial cup",                        # no Imperial cup
])
def test_absent_regions_stay_unparseable(spelling):
    """A query for a unit a region does not have must be refused plainly
    later, never approximated — so it must not parse at all."""
    assert normalise_unit(spelling) is None, spelling


def test_unit_kind_is_volume_for_bare_and_qualified_keys():
    for unit in VOLUME_ML:
        assert unit_kind(unit) == "volume", unit


@pytest.mark.parametrize("text,expected", [
    ("2 metric cups", "metric cup"),
    ("1 us cup", "us cup"),
    ("1 legal cup", "us legal cup"),
    ("1 uk pint", "imperial pint"),
    ("2 british pints", "imperial pint"),
    ("1 imperial quart", "imperial quart"),
    ("1 uk gallon", "imperial gallon"),
    ("1.5 us cups", "us cup"),
])
def test_parse_quantity_resolves_qualified_spellings(text, expected):
    """End to end through the EXISTING machinery: parse_quantity joins at
    most two tokens, and these spellings are one or two tokens after the
    amount. (The three-token "us legal cup"/"us customary cup" need the
    parse trigram that belongs to the convert.py card.)"""
    pq = parse_quantity(text)
    assert pq.unit == expected, text
    assert pq.amount == pytest.approx(float(text.split()[0]))


def test_qualified_keys_convert_through_the_existing_physical_path():
    """No convert.py change was needed: a qualified key is a VOLUME_ML
    member, so _physical() already resolves volume<->volume for it."""
    assert convert(1, "us cup", "ml").value == pytest.approx(236.588)
    assert convert(1, "imperial gallon", "l").value == pytest.approx(4.54609)
    assert convert(2, "us cup", "fl oz").value == pytest.approx(16.0)