"""The unit and food-text vocabulary — ONE spelling table for the whole package.

Why this is its own module rather than living in the USDA adapter (where it was
first written): three layers need it, and they must not be stacked in the wrong
order.

* ``sources/usda.py`` normalises USDA's free-text modifiers while parsing.
* ``datasets.py`` normalises a measure on the way INTO the dataset file and on
  the way out of a lookup, so ``"liter"``, ``"litres"`` and ``"l"`` are the same
  row rather than three.
* ``convert.py`` normalises whatever a host app or a recipe line says.

If the table lived in the adapter, the storage layer would import an adapter —
a library importing its own plug-in — and a second provider adapter would have
nowhere to put the shared spellings but a copy. The estate already pays for
duplicated unit tables (myMeal's ``units.py``, Edibl's ``quantity.py``); the
whole point of foodcore is to have one.

The volume table also carries region-qualified keys ("us cup", "metric cup",
"imperial pint", ...) beside the unchanged bare US-customary keys, and the
closed REGIONS vocabulary that names them: a cup is 236.588 mL in the US
customary system and 250 mL in the metric system, and both are real. Every
qualified figure carries its exact anchor and cited source next to the number
(``VOLUME_REGION_SOURCES``), and a region that has no such unit — there is no
metric pint and no Imperial cup — is declared absent in ``UNIT_REGIONS``, so a
query for one is refused plainly later, never approximated.

Pure data and pure functions: no I/O, no clock, no state.
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import NamedTuple

#: Volume units, in millilitres. US customary — FDC is a US dataset. The bare
#: keys are the unqualified US-customary readings and must not change: the
#: dataset layer indexes them directly. The region-qualified keys at the end
#: name the region of every definition; their exact anchors and cited sources
#: live in ``VOLUME_REGION_SOURCES`` below.
VOLUME_ML = {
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
    # Region-qualified keys (backlog #65), beside — not replacing — the bare
    # keys above: the same volume with the region named. "cup" stays the
    # unqualified US customary cup. Every figure here is its exact anchor
    # rounded to the precision written, the convention the bare keys already
    # follow (anchors and citations: VOLUME_REGION_SOURCES; proof:
    # tests/test_units.py).
    #
    # The one exact tie at 3 decimals is the Imperial quart, 1136.5225 mL:
    # stored 1136.523, the tie rounded up — what round() gives for the float
    # anchor, and the only 3-decimal candidate whose nearest double lies
    # within half an ulp of the exact anchor (1136.522's does not).
    "us cup": 236.588,
    "us legal cup": 240.0,
    "metric cup": 250.0,
    "us pint": 473.176,
    "imperial pint": 568.261,
    "us quart": 946.353,
    "imperial quart": 1136.523,
    "us gallon": 3785.41,
    "imperial gallon": 4546.09,
}

#: Volume units read off a jug's scale rather than filled like a cup or spoon.
SCALE_VOLUMES = {"ml", "l", "cubic centimeter", "fl oz"}

# --- Region vocabulary (backlog #65) ----------------------------------------

#: The closed vocabulary of measurement regions, mirroring the SOURCES /
#: METHODS pattern in provenance.py: the set is closed, and a region outside
#: it does not exist here and must never be invented. `us_customary` is the
#: cup of US recipe text and FDC; `us_legal` the 240 mL cup of 21 CFR 101.9
#: nutrition labelling; `metric` the 250 mL cooking cup of AU/CA/NZ/UK
#: recipes; `imperial` the pre-metrication UK units recipes still name.
REGIONS = ("us_customary", "us_legal", "metric", "imperial")

#: Plain labels for human-readable surfaces: "US customary cup", not
#: "us_customary cup".
REGION_LABELS = {
    "us_customary": "US customary",
    "us_legal": "US legal",
    "metric": "metric",
    "imperial": "Imperial",
}

#: The regions in which each region-sensitive base unit actually exists.
#: Deliberately NOT all of REGIONS: there is no metric pint and no Imperial
#: cup, so a query for one must be refused plainly later — never answered
#: with a neighbour's value.
UNIT_REGIONS = {
    "cup": ("us_customary", "us_legal", "metric"),
    "pint": ("us_customary", "imperial"),
    "quart": ("us_customary", "imperial"),
    "gallon": ("us_customary", "imperial"),
}

# The two exact root definitions every qualified anchor derives from:
# 1 US gallon = 231 cubic inches and 1 inch = 25.4 mm exactly (1959
# international yard and pound agreement; NIST Handbook 44, US customary
# fluid definitions), and 1 Imperial gallon = 4.54609 cubic decimetres
# (Weights and Measures Act 1985, UK, Sch. 1 Pt. IV), where 1 dm^3 = 1 L =
# 1000 mL.
_US_GAL_ML = Fraction(231) * Fraction(254, 100) ** 3  # 3785.411784 mL exactly
_IMP_GAL_ML = Fraction(454609, 100)                   # 4546.09 mL exactly


class VolumeSource(NamedTuple):
    """Where one region-qualified ``VOLUME_ML`` figure comes from: the region
    it belongs to, the exact anchor it was derived from, the precision (decimal
    places) the table stores it at, and the cited source. The citation lives
    with the figure, not in a README."""

    region: str
    anchor: Fraction
    places: int
    citation: str


#: Per-entry provenance for the region-qualified VOLUME_ML keys: the citation
#: and the exact anchor as data next to the number. tests/test_units.py
#: re-derives every anchor from the cited definitions with exact arithmetic
#: and proves the stored figure is that anchor at the stated precision.
VOLUME_REGION_SOURCES: dict[str, VolumeSource] = {
    "us cup": VolumeSource(
        region="us_customary",
        anchor=_US_GAL_ML / 16,
        places=3,
        citation="1 US cup = 1/16 US gallon; 1 US gallon = 231 cubic inches, "
                 "1 inch = 25.4 mm exactly (1959 international yard and pound "
                 "agreement; NIST Handbook 44, US customary fluid definitions)",
    ),
    "us legal cup": VolumeSource(
        region="us_legal",
        anchor=Fraction(240),
        places=1,
        citation="21 CFR 101.9 (FDA nutrition labelling): \"a cup means "
                 "240 mL\" — exact by definition",
    ),
    "metric cup": VolumeSource(
        region="metric",
        anchor=Fraction(250),
        places=1,
        citation="Wikipedia, \"Cup (unit)\": the metric cup is 250 mL, the "
                 "standard cooking cup in Australia, Canada, New Zealand and "
                 "the UK — exact by definition",
    ),
    "us pint": VolumeSource(
        region="us_customary",
        anchor=_US_GAL_ML / 8,
        places=3,
        citation="1 US pint = 1/8 US gallon; 1 US gallon = 231 cubic inches, "
                 "1 inch = 25.4 mm exactly (1959 international yard and pound "
                 "agreement; NIST Handbook 44, US customary fluid definitions)",
    ),
    "imperial pint": VolumeSource(
        region="imperial",
        anchor=_IMP_GAL_ML / 8,
        places=3,
        citation="Imperial pint = 20 Imperial fluid ounces: Weights and "
                 "Measures Act 1985 (UK), Sch. 1 Pt. IV, \"Fluid ounce = "
                 "1/20 pint\"; \"GALLON = 4.54609 cubic decimetres\"",
    ),
    "us quart": VolumeSource(
        region="us_customary",
        anchor=_US_GAL_ML / 4,
        places=3,
        citation="1 US quart = 1/4 US gallon; 1 US gallon = 231 cubic inches, "
                 "1 inch = 25.4 mm exactly (1959 international yard and pound "
                 "agreement; NIST Handbook 44, US customary fluid definitions)",
    ),
    "imperial quart": VolumeSource(
        region="imperial",
        anchor=_IMP_GAL_ML / 4,
        places=3,
        citation="Weights and Measures Act 1985 (UK), Sch. 1 Pt. IV: \"GALLON "
                 "= 4.54609 cubic decimetres\"; \"Quart = 1/4 gallon\" — the "
                 "exact anchor 1136.5225 mL is a tie at 3 decimals, stored "
                 "1136.523 (see the VOLUME_ML comment)",
    ),
    "us gallon": VolumeSource(
        region="us_customary",
        anchor=_US_GAL_ML,
        places=2,
        citation="1 US gallon = 231 cubic inches, 1 inch = 25.4 mm exactly "
                 "(1959 international yard and pound agreement; NIST Handbook "
                 "44, US customary fluid definitions)",
    ),
    "imperial gallon": VolumeSource(
        region="imperial",
        anchor=_IMP_GAL_ML,
        places=2,
        citation="Weights and Measures Act 1985 (UK), Sch. 1 Pt. IV: \"GALLON "
                 "= 4.54609 cubic decimetres\"; 1 dm^3 = 1 L = 1000 mL",
    ),
}

#: Mass units, in grams. `lb` and `oz` are exact by the 1959 international
#: yard-and-pound agreement, which is why mass<->mass is `measured`, not an
#: approximation.
MASS_G = {
    "g": 1.0,
    "kg": 1000.0,
    "mg": 0.001,
    "oz": 28.349523125,
    "lb": 453.59237,
}

#: Discrete things a recipe counts. There is no honest millilitre value for a
#: clove, so these NEVER get a physical conversion — they resolve only against
#: a portion record, and then the method is `estimated`.
COUNT_UNITS = {
    "piece", "clove", "slice", "leaf", "stalk", "sprig", "bunch", "head",
    "stick", "wedge", "fillet", "breast", "link", "loaf", "muffin", "cookie",
    "cracker", "biscuit", "pat", "cube", "ear", "ring", "floret", "serving",
}

#: Packaging. A package unit is a statement about SOMEONE'S PACKAGE, not about
#: the food, so it is never resolved from the food reference data — see
#: `convert.PACKAGE_REFUSAL_NOTE`.
PACKAGE_UNITS = {
    "can", "tin", "jar", "bottle", "package", "packet", "box", "container",
    "carton", "bag", "sachet", "tub", "pouch", "envelope",
}

#: Size words are first-class: "3 medium onions" and "3 large onions" are
#: different weights and the dataset carries both.
SIZE_WORDS = {
    "extra small", "small", "medium", "large", "extra large", "jumbo",
    "mini", "giant", "baby",
}

_UNIT_ALIASES = {
    "milliliter": "ml", "millilitre": "ml", "milliliters": "ml",
    "millilitres": "ml", "cc": "ml",
    "liter": "l", "litre": "l", "liters": "l", "litres": "l",
    "teaspoon": "tsp", "teaspoons": "tsp", "ts": "tsp", "t": "tsp",
    "tablespoon": "tbsp", "tablespoons": "tbsp", "tbs": "tbsp", "tbl": "tbsp",
    "cups": "cup", "c": "cup",
    "fluid ounce": "fl oz", "fluid ounces": "fl oz", "floz": "fl oz",
    "fl. oz.": "fl oz", "fl. oz": "fl oz", "fluid oz": "fl oz",
    "pints": "pint", "pt": "pint",
    "quarts": "quart", "qt": "quart",
    "gallons": "gallon", "gal": "gallon",
    # Region-qualified spellings (backlog #65). Plurals are listed explicitly,
    # as above, because normalise_unit does not singularise. Deliberately
    # absent: "metric pint" and "uk cup"/"imperial cup" — those regions have
    # no such unit, so the spelling stays unparseable rather than borrowing a
    # neighbour's value. Note: parse_quantity joins at most two tokens, so the
    # three-token spellings "us legal cup" and "us customary cup" reach
    # normalise_unit only as whole strings until convert.py grows the trigram.
    "metric cup": "metric cup",
    "metric cups": "metric cup",
    "us customary cup": "us cup",
    "us customary cups": "us cup",
    "us cup": "us cup",
    "us cups": "us cup",
    "us legal cup": "us legal cup",
    "us legal cups": "us legal cup",
    "legal cup": "us legal cup",
    "legal cups": "us legal cup",
    "us pint": "us pint",
    "us pints": "us pint",
    "imperial pint": "imperial pint",
    "imperial pints": "imperial pint",
    "uk pint": "imperial pint",
    "uk pints": "imperial pint",
    "british pint": "imperial pint",
    "british pints": "imperial pint",
    "us quart": "us quart",
    "us quarts": "us quart",
    "imperial quart": "imperial quart",
    "imperial quarts": "imperial quart",
    "uk quart": "imperial quart",
    "uk quarts": "imperial quart",
    "us gallon": "us gallon",
    "us gallons": "us gallon",
    "imperial gallon": "imperial gallon",
    "imperial gallons": "imperial gallon",
    "uk gallon": "imperial gallon",
    "uk gallons": "imperial gallon",
    "gram": "g", "grams": "g", "gramme": "g", "grammes": "g", "gm": "g",
    "gr": "g",
    "kilogram": "kg", "kilograms": "kg", "kilo": "kg", "kilos": "kg",
    "kgs": "kg",
    "milligram": "mg", "milligrams": "mg",
    "ounce": "oz", "ounces": "oz", "ozs": "oz",
    "pound": "lb", "pounds": "lb", "lbs": "lb", "#": "lb",
    # Count/piece synonyms. USDA writes a whole fruit as "fruit", a recipe
    # writes "1 orange" — both mean one piece.
    "fruit": "piece", "whole": "piece", "each": "piece", "item": "piece",
    "pieces": "piece", "unit": "piece",
    "cloves": "clove", "slices": "slice", "leaves": "leaf",
    "stalks": "stalk", "sprigs": "sprig", "bunches": "bunch",
    "heads": "head", "sticks": "stick", "wedges": "wedge",
    "fillets": "fillet", "breasts": "breast", "links": "link",
    "loaves": "loaf", "muffins": "muffin", "cookies": "cookie",
    "crackers": "cracker", "biscuits": "biscuit", "pats": "pat",
    "cubes": "cube", "ears": "ear", "rings": "ring", "florets": "floret",
    "servings": "serving",
    "cans": "can", "tins": "tin", "jars": "jar", "bottles": "bottle",
    "packages": "package", "pkg": "package", "pkgs": "package",
    "packets": "packet", "boxes": "box", "containers": "container",
    "cartons": "carton", "bags": "bag", "sachets": "sachet", "tubs": "tub",
    "pouches": "pouch", "envelopes": "envelope",
}


def normalise_unit(raw: str | None) -> str | None:
    """Map any spelling of a unit onto its canonical key, or None."""
    u = (raw or "").strip().lower().rstrip(".")
    if not u:
        return None
    u = _UNIT_ALIASES.get(u, u)
    if u in VOLUME_ML or u in MASS_G or u in COUNT_UNITS or u in PACKAGE_UNITS:
        return u
    return None


def unit_kind(unit: str | None) -> str | None:
    """'volume' | 'mass' | 'count' | 'package' | None."""
    if unit is None:
        return None
    if unit in VOLUME_ML:
        return "volume"
    if unit in MASS_G:
        return "mass"
    if unit in COUNT_UNITS:
        return "count"
    if unit in PACKAGE_UNITS:
        return "package"
    return None


def measure_key(raw: str | None) -> str:
    """The string a measure is STORED and LOOKED UP under in a dataset file.

    Canonical when we recognise the unit (so ``"liter"`` and ``"litres"`` land
    on the same row as ``"l"``), and merely trimmed-and-lowercased when we do
    not. The permissive tail matters: a host app building its own dataset may
    legitimately have a measure foodcore has no opinion about ("scoop"), and
    dropping it would lose data the host put there on purpose.
    """
    return normalise_unit(raw) or (raw or "").strip().lower()


def singularise(word: str) -> str:
    """Crude but sufficient for food descriptions: tomatoes->tomato, whites->white."""
    w = word
    if len(w) > 3 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("oes"):
        return w[:-2]
    if len(w) > 3 and w.endswith("ses"):
        return w[:-2]
    if len(w) > 2 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokenise(text: str) -> tuple[str, ...]:
    """Lowercase alphanumeric tokens, singularised, order preserved."""
    words = re.findall(r"[a-z0-9%]+", (text or "").lower())
    return tuple(singularise(w) for w in words if w)


def extract_size(tokens: list[str]) -> str | None:
    """Pull a size word out of `tokens` (mutating it), handling 'extra large'."""
    for i, tok in enumerate(tokens):
        if tok == "extra" and i + 1 < len(tokens):
            pair = f"extra {tokens[i + 1]}"
            if pair in SIZE_WORDS:
                del tokens[i:i + 2]
                return pair
        if tok in SIZE_WORDS:
            del tokens[i]
            return tok
    return None
