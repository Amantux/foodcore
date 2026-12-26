"""Text-matching data shared by the allergen and dietary screens — DATA ONLY.

``STOP_WORDS`` is the list of tokens that carry quantity, preparation or grade
rather than identity. It exists for ONE purpose: deciding whether a leftover,
unmatched token means "we did not understand this ingredient" (→ ``unknown``)
or just "this word was 'finely'".

Getting it wrong is asymmetric, and the asymmetry is in our favour: a word
missing from this list makes an ingredient look unrecognised, which produces
``unknown``, which a strict profile excludes. The cost is a false exclusion,
never a false clearance.

⚠️ This is NOT ``food_resolve.PREPARATION_WORDS`` and must not be merged with
it. That list answers "do these two texts mean the same food?" and so contains
``plain`` (plain and self-raising flour weigh the same). Here, dropping a word
means "ignore it for screening", and the two lists have different safety
properties — the same reason ``food_resolve`` keeps ``PREPARATION_WORDS`` and
``FUNCTIONAL_QUALIFIERS`` apart.
"""
from __future__ import annotations

VERSION = "text/2026.12.1"

#: After "free" these make it something other than "contains no": "eggs, free
#: range", "milk free from hormones", "nuts, free flowing". The word before it is
#: then the food, not what the food is free of.
NOT_FREE_OF: frozenset[str] = frozenset({
    "range", "ranging", "ranged", "run", "running", "roam", "roaming", "from",
    "of", "flow", "flowing", "swimming", "living", "grazing", "pouring", "trade",
})

#: Emoji of something to eat or drink, as ranges of code points. Beside a name
#: they can add to it, and the screen cannot read them. Any other symbol is
#: decoration. Knives, forks, spoons and chopsticks are left out.
FOOD_EMOJI: tuple[tuple[int, int], ...] = (
    (0x1F32D, 0x1F330), (0x1F336, 0x1F336), (0x1F33D, 0x1F33F), (0x1F344, 0x1F373),
    (0x1F375, 0x1F37C), (0x1F37E, 0x1F37F), (0x1F382, 0x1F382), (0x1F41F, 0x1F421),
    (0x1F950, 0x1F961), (0x1F963, 0x1F96F), (0x1F980, 0x1F980), (0x1F990, 0x1F991),
    (0x1F99E, 0x1F99E), (0x1F9AA, 0x1F9AA), (0x1F9C0, 0x1F9C6), (0x1F9C8, 0x1F9CB),
    (0x1FAD0, 0x1FADF), (0x2615, 0x2615),
)

#: Units that also start a listed name: "200 gram flour" is wheat, "gram flour"
#: is chickpea, and "2 glasses noodles" are not glass noodles. A test puts every
#: unit in front of every name, so a new pair shows up there.
UNITS_IN_NAMES: frozenset[str] = frozenset({"gram", "glass"})

#: Numbers in words. Before one of :data:`UNITS_IN_NAMES` they make it the unit.
NUMBER_WORDS: frozenset[str] = frozenset({
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "fifteen", "twenty", "thirty", "forty", "fifty", "sixty",
    "seventy", "eighty", "ninety", "hundred", "hundreds", "thousand", "dozen", "few",
    "several", "couple", "many",
})
#: Before one of them these may count it or not: "a gram flour".
MAYBE_NUMBERS: frozenset[str] = frozenset({
    "a", "an", "half", "quarter", "third", "per", "each", "x",
})

STOP_WORDS: frozenset[str] = frozenset({
    # quantities and units
    "g", "gram", "grams", "kg", "kilo", "kilos", "mg", "ml", "l", "litre",
    "litres", "liter", "liters", "cup", "cups", "tbsp", "tbs", "tsp",
    "teaspoon", "teaspoons", "tablespoon", "tablespoons", "oz", "ounce",
    "ounces", "lb", "lbs", "pound", "pounds", "pint", "pints", "quart",
    "fl", "pinch", "pinches", "dash", "splash", "drizzle", "knob", "clove",
    "cloves", "sprig", "sprigs", "stalk", "stalks", "stick", "sticks",
    "head", "heads", "bunch", "bunches", "handful", "handfuls", "slice",
    "slices", "piece", "pieces", "can", "cans", "tin", "tins", "jar",
    "jars", "packet", "packets", "pack", "packs", "box", "bag", "bottle",
    "sachet", "cube", "cubes", "portion", "portions", "serving", "servings",
    "x",
    # size and grade
    "large", "small", "medium", "big", "little", "extra", "jumbo", "baby",
    "mini", "thin", "thick", "good", "quality", "best", "nice", "any",
    "some", "few", "free", "range", "organic", "wild", "farmed",
    "low", "full", "reduced", "half", "light", "lean",
    # preparation
    "fresh", "freshly", "dried", "chopped", "finely", "roughly", "coarsely",
    "diced", "sliced", "thinly", "thickly", "minced", "grated", "shredded",
    "torn", "crushed", "cubed", "halved", "quartered", "peeled", "deseeded",
    "seeded", "cored", "trimmed", "rinsed", "washed", "drained", "cooked",
    "uncooked", "raw", "ripe", "unripe", "melted", "softened", "soft",
    "firm", "ground", "whole", "beaten", "whisked", "sifted", "sieved",
    "toasted", "roasted", "boiled", "steamed", "fried", "grilled", "baked",
    "warmed", "chilled", "frozen", "defrosted", "thawed", "canned",
    "tinned", "jarred", "bottled", "pitted", "stoned", "zested", "juiced",
    "divided", "separated", "reserved", "optional", "cut", "lengthways",
    "crosswise", "julienned", "smoked", "cured", "pickled", "marinated",
    "room", "temperature", "warm", "cold", "hot", "boiling", "lukewarm",
    "unsalted", "salted", "sweetened", "unsweetened", "skinless",
    "boneless", "skin", "bone", "in", "on", "off",
    # cuts and portions — identity lives in the head word ("salmon", "pork"),
    # so leaving these unlisted made "salmon fillet" look unrecognised.
    "fillet", "fillets", "loin", "rump", "joint", "rack", "shank", "chop",
    "chops", "drumstick", "drumsticks", "wing", "wings", "leg", "legs",
    "thigh", "thighs", "breast", "breasts", "shoulder", "flesh", "skinned",
    "deboned", "butterflied",
    # glue words
    "a", "an", "the", "of", "to", "and", "or", "plus", "with", "without",
    "for", "from", "into", "per", "about", "approx", "approximately",
    "around", "each", "more", "less", "as", "needed", "required", "taste",
    "garnish", "serve", "served", "topping", "filling", "if", "you", "your",
    "my", "it", "them", "this", "that", "very", "just", "only", "etc",
    "plain",
    # notes after a name. Each was checked for names in which it says more:
    # "overnight oats" and "dry roasted" are opaque terms, "chocolate chunk" is a
    # form at the end of a name.
    "at", "temp", "least", "packed", "firmly", "loosely", "lightly", "heaped",
    "inch", "chunks", "removed", "stems", "dry", "patted", "frying", "greasing",
    "dusting", "squeezed", "soaked", "overnight", "shaken", "well", "picked",
    "finish", "adjust", "rough",
})

#: Notes whose words can be a food or carry one, so harmless only when written
#: whole: "juice" alone may be any juice, and "note" may be anything.
STOP_PHRASES: tuple[str, ...] = (
    "zest and juice", "juice and zest", "leaves only", "leaves picked", "see note",
    "trimmings removed",
)
