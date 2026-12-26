"""What a cook means by a bare food word.

A recipe line says "2 cups flour". A USDA import contains 7,793 foods, of which
"flour" legitimately matches arrowroot, carob, millet, potato and barley malt
flour — so the confidence-tiered matcher refuses, correctly, and the whole
feature returns nothing useful. That refusal is right about the DATA and wrong
about the QUESTION: nobody writing "flour" in a recipe means barley malt.

This module is the missing half: a small, curated, cited vocabulary mapping the
bare words cooks actually write to the specific reference food they mean.

**It is an assumption, and it is labelled as one.** Every resolution through
this table carries ``method="inferred"`` and a confidence well below a direct
match, because "flour means wheat flour" is a cultural convention, not a
measurement. Only the exact phrases below are covered, so "arrowroot flour"
still resolves to arrowroot flour and never comes near this file. A phrase that
IS listed wins over the matcher: the row was chosen by hand, and "vegetable oil"
otherwise names a palm kernel oil. ``Dataset.resolve_food`` applies the table
and says so in ``FoodMatch.convention``; a caller that wants no conventions
ignores a match that carries one.

Two smaller reviewed tables sit beside it. ``REFUSED_NAMES`` lists phrases the
matcher would answer confidently with the wrong food. ``AS_IS`` says which
published state a food is in before a kitchen step changes it.

**The convention encoded here is Anglo-American home cooking**, because that is
what the recipe corpus these apps import is written in. "Flour" is wheat;
"sugar" is granulated white; "cream" is heavy; "rice" is raw long-grain white.
Those defaults are wrong in other cuisines and other kitchens, which is why
this is a versioned rule module rather than a constant buried in the resolver —
a household that disagrees can ship a different version, and the version is
recorded in every value's provenance so a stored figure can be traced to the
assumption that produced it.

Every id below was looked up in a real SR Legacy import and the description is
quoted verbatim, so a reviewer can check the claim without running anything. An
id that does not exist in the loaded dataset is skipped silently: datasets
differ by release and by data-type filter, and a missing row must degrade to
"no household default" rather than to an error.
"""
from __future__ import annotations

from typing import NamedTuple

from ..units import tokenise

#: Bumped whenever a mapping changes meaning. Reaches Provenance.version, so a
#: stored conversion can be traced to the assumption that produced it.
VERSION = "household/2026.12.1"

#: Deliberately lower than a direct catalogue match (0.9) and than a derived
#: density (0.8): this is a convention about language, sitting on top of a
#: measured weight. The weight is solid; the identification is a judgement.
CONFIDENCE = 0.6

#: ``source`` must be a member of provenance.SOURCES. These rules are authored
#: here, so the provider is `internal`; the FDC id of the food they point AT
#: still reaches provenance through the resolved food itself.
SOURCE = "internal"

class UsualMeaning(NamedTuple):
    """A table entry that says what a RECIPE means by the word, where a stored
    product of that name could be something else: "rice" may be cooked, "oil"
    may be sunflower, "yogurt" may be a flavoured one. ``convert_text`` uses the
    row and says so. ``resolve_food`` offers it first and is not confident.

    Fresh produce is not marked: a raw carrot is simply a carrot as bought.
    """

    source_id: str
    description: str
    why: str


#: bare word -> (FDC id, the description it names, why this one)
#:
#: Keys are lowercase and matched against the already-normalised food text, so
#: "Flour" and "flour" both arrive here as "flour". Plurals that cooks actually
#: write are listed explicitly rather than stemmed, because stemming "oats" to
#: "oat" would collide with "Oil, oat" — a real near-miss found while building
#: this table.
HOUSEHOLD_FOODS: dict[str, tuple[str, str, str] | UsualMeaning] = {
    # --- baking staples ---
    "flour": ("168894", "Wheat flour, white, all-purpose, enriched, bleached",
              "unqualified flour in a Western recipe is wheat, white, plain"),
    "plain flour": ("168894", "Wheat flour, white, all-purpose, enriched, bleached",
                    "British name for all-purpose"),
    "all-purpose flour": ("168894", "Wheat flour, white, all-purpose, enriched, bleached",
                          "the American name, spelled out"),
    "sugar": ("169655", "Sugars, granulated",
              "white granulated is the default a recipe assumes"),
    "granulated sugar": ("169655", "Sugars, granulated", "named explicitly"),
    "caster sugar": ("169655", "Sugars, granulated",
                     "finer grind of the same thing; weight per cup differs "
                     "slightly but no separate SR row exists"),
    "brown sugar": ("168833", "Sugars, brown", "packed vs loose is a qualifier, not a food"),
    "cornstarch": ("169698", "Cornstarch", "exact"),
    "cornflour": ("169698", "Cornstarch",
                  "British 'cornflour' is American cornstarch, NOT corn flour "
                  "the milled grain — a genuine false friend"),
    "baking powder": ("172804", "Leavening agents, baking powder, double-acting",
                      "double-acting is the domestic default"),
    "baking soda": ("175040", "Leavening agents, baking soda", "exact"),
    "bicarbonate of soda": ("175040", "Leavening agents, baking soda", "British name"),
    "vanilla extract": ("173471", "Vanilla extract", "exact"),
    "oats": UsualMeaning("173904", "Cereals, oats, regular and quick, not fortified, dry",
             "dry, as bought; cooked oats are a different weight entirely"),

    # --- flours and sugars the matcher reaches but cannot name ---
    #
    # Every one of these HAS a published cup weight that the confidence-tiered
    # matcher cannot get to from a cook's word, so the line silently fell back
    # to a hand-written density or to the wrong flour. They are the highest-value
    # entries in the table precisely because the data was already there.
    "whole wheat flour": ("168893", "Wheat flour, whole-grain",
                          "120 g/cup, not plain flour's 125 -- a different grain "
                          "with different hydration. Consumers strip 'whole' "
                          "during canonicalisation, so this is the only route "
                          "to the right row"),
    "wholemeal flour": ("168893", "Wheat flour, whole-grain", "British name"),
    "wholewheat flour": ("168893", "Wheat flour, whole-grain", "one-word spelling"),
    "bread flour": ("168896", "Wheat flour, white, bread, enriched",
                    "137 g/cup against plain flour's 125. The 9.6% gap sits "
                    "INSIDE a scoop tolerance, so answering with plain flour "
                    "looked correct and was not"),
    "strong flour": ("168896", "Wheat flour, white, bread, enriched",
                     "British name for bread flour"),
    "strong white flour": ("168896", "Wheat flour, white, bread, enriched", "British"),
    "powdered sugar": ("169656", "Sugars, powdered",
                       "120 g/cup unsifted against granulated's 200 -- aeration, "
                       "not a qualifier"),
    "icing sugar": ("169656", "Sugars, powdered", "British name"),
    "confectioners sugar": ("169656", "Sugars, powdered", "American, spelled out"),
    "confectioner's sugar": ("169656", "Sugars, powdered", "with the apostrophe"),
    "cornmeal": ("169697", "Cornmeal, whole-grain, yellow",
                 "122 g/cup. Degermed is 157, so the choice matters; whole-grain "
                 "is what 'cornmeal' unqualified means in a recipe"),
    "cream of tartar": ("175041", "Leavening agents, cream of tartar",
                        "3 g/tsp; always measured by spoon, never by cup"),
    "cocoa powder": ("169593", "Cocoa, dry powder, unsweetened",
                     "unsweetened is the baking default; sweetened is a "
                     "different product entirely"),
    "breadcrumbs": ("174928", "Bread, crumbs, dry, grated, plain",
                    "108 g/cup. The PLAIN row, not the seasoned one at 120 -- "
                    "seasoned is a different product and a different weight"),
    "bread crumbs": ("174928", "Bread, crumbs, dry, grated, plain", "spelled as two words"),
    "molasses": ("168820", "Molasses",
                 "337 g/cup. Filed as plain 'Molasses', NOT under 'Syrups' -- "
                 "which is why a description search for it fails"),

    # --- store-cupboard savoury ---
    "garlic powder": ("171325", "Spices, garlic powder",
                      "3.1 g/tsp. Distinct from fresh garlic by an order of "
                      "magnitude, so resolving it to garlic is not a near-miss"),
    "vinegar": ("172237", "Vinegar, distilled",
                "238 g/cup. Unqualified vinegar is distilled white; a named "
                "vinegar resolves on its own merits before reaching here"),
    "white vinegar": ("172237", "Vinegar, distilled", "named"),
    "ketchup": ("168556", "Catsup",
                "240 g/cup. USDA files it under the archaic 'Catsup', so no "
                "search for 'ketchup' can ever find it -- the single clearest "
                "case for this table existing"),
    "tomato ketchup": ("168556", "Catsup", "as written on the bottle"),
    "lentils": UsualMeaning("172420", "Lentils, raw",
                "192 g/cup RAW. Cooked lentils are a different weight; a line "
                "saying 'cooked' carries that word and is handled upstream"),
    "quinoa": UsualMeaning("168874", "Quinoa, uncooked",
               "170 g/cup UNCOOKED. The cooked row (168917) is 185 and is the "
               "one a description search lands on first"),
    "parsley": ("170416", "Parsley, fresh",
                "3.8 g/tbsp, which is how herbs are actually measured"),
    "cream cheese": ("173418", "Cheese, cream",
                     "232 g/cup. Not 'cheese' and not 'cream'; its own food"),

    # --- dairy ---
    "milk": ("171265", "Milk, whole, 3.25% milkfat, with added vitamin D",
             "unqualified milk is whole cow's milk"),
    "whole milk": ("171265", "Milk, whole, 3.25% milkfat, with added vitamin D", "named"),
    "butter": ("173410", "Butter, salted",
               "salted is the default tub; unsalted differs in sodium, not weight"),
    "cream": UsualMeaning("170859", "Cream, fluid, heavy whipping",
              "unqualified cream in cooking is heavy/double"),
    "heavy cream": ("170859", "Cream, fluid, heavy whipping", "named"),
    "double cream": ("170859", "Cream, fluid, heavy whipping", "British name"),
    "sour cream": ("171257", "Cream, sour, cultured", "exact"),
    "yogurt": UsualMeaning("171284", "Yogurt, plain, whole milk", "unqualified yogurt is plain, whole"),
    "yoghurt": UsualMeaning("171284", "Yogurt, plain, whole milk", "British spelling"),
    "parmesan": ("171247", "Cheese, parmesan, grated",
                 "recipes call for it grated, which is how it is measured"),
    "mozzarella": ("170845", "Cheese, mozzarella, whole milk", "whole milk is the default"),
    "cheddar": ("173414", "Cheese, cheddar",
                "the block; its cup is published shredded, diced and melted, so "
                "a cup still asks which. The sliced row has no cup at all"),

    # --- eggs ---
    "egg": ("171287", "Egg, whole, raw, fresh", "whole and raw unless stated"),
    "eggs": ("171287", "Egg, whole, raw, fresh", "plural as written"),

    # --- fats and liquids ---
    "oil": UsualMeaning("171413", "Oil, olive, salad or cooking",
            "ambiguous in principle; olive is the commonest cooking oil in the "
            "recipe corpus these apps import, and all cooking oils are within "
            "a few percent of each other by density anyway"),
    "olive oil": ("171413", "Oil, olive, salad or cooking", "exact"),
    "vegetable oil": ("172370", "Oil, vegetable, soybean, refined",
                      "what 'vegetable oil' is sold as; NOT 'Oil, oat', which a "
                      "substring search reaches first"),
    "canola oil": ("172336", "Oil, canola", "exact"),
    "water": ("173647", "Beverages, water, tap, drinking", "1 g/ml by definition"),
    "honey": ("169640", "Honey", "exact"),
    "maple syrup": ("169661", "Syrups, maple", "exact"),
    "lemon juice": ("167747", "Lemon juice, raw", "raw, not bottled concentrate"),
    "peanut butter": ("172470", "Peanut butter, smooth style", "smooth is the default"),

    # --- produce, raw unless a recipe says otherwise ---
    "onion": ("170000", "Onions, raw", "raw; a cup chopped and a cup sliced differ "
              "and the qualifier rule handles that separately"),
    "onions": ("170000", "Onions, raw", "plural as written"),
    "garlic": ("169230", "Garlic, raw", "exact"),
    "tomatoes": ("170457", "Tomatoes, red, ripe, raw", "fresh, not canned"),
    "carrots": ("170393", "Carrots, raw", "exact"),
    "potatoes": ("170026", "Potatoes, flesh and skin, raw", "raw, skin on"),
    "celery": ("169988", "Celery, raw", "exact"),

    # --- grains ---
    "rice": UsualMeaning("168877", "Rice, white, long-grain, regular, raw, enriched",
             "RAW is the critical half: a cup of cooked rice weighs a quarter "
             "less, and a recipe measuring rice measures it dry"),
    "salt": ("173468", "Salt, table", "exact"),

    # --- names whose one row the matcher sees but cannot be sure of ---
    #
    # `resolve_food` holds a lone candidate to the same floor as any other, so
    # a cook's name that USDA spells as part of a longer phrase no longer
    # resolves there. Each of these reached the row below before that floor.
    "cake flour": ("169723", "Wheat flour, white, cake, enriched", "the only cake flour row"),
    "dry yeast": ("175043", "Leavening agents, yeast, baker's, active dry",
                  "the only dry baker's yeast row; the other is compressed"),
    "condensed milk": ("171275", "Milk, canned, condensed, sweetened",
                       "condensed milk is sold canned and sweetened"),
    "sweetened condensed milk": ("171275", "Milk, canned, condensed, sweetened",
                                 "as written on the can"),
    "tomato paste": ("170459", "Tomato products, canned, paste, without salt added",
                     "the only tomato paste row"),
    "crushed tomatoes": ("170501", "Tomatoes, crushed, canned",
                         "crushed tomatoes are a canned product"),
    "dehydrated onions": ("170002", "Onions, dehydrated flakes", "the only dehydrated row"),
    "scallions": ("170005", "Onions, spring or scallions (includes tops and bulb), raw",
                  "named in the description"),
    "green onions": ("170005", "Onions, spring or scallions (includes tops and bulb), raw",
                     "the American name for the same plant"),
    "raw cashews": ("170162", "Nuts, cashew nuts, raw",
                    "exact; USDA publishes no cup weight for them"),
    "fresh dill": ("172233", "Dill weed, fresh", "the leaf; dried is filed under Spices"),
    "kimchi": ("170392", "Cabbage, kimchi", "exact"),
    "ghee": ("171314", "Butter, Clarified butter (ghee)", "named in the description"),
    "cumin": ("170923", "Spices, cumin seed",
              "the only cumin row; its spoon weights are for whole seed, so "
              "the qualifier rule still asks"),

    # --- names whose confident match was a different product ---
    "soy sauce": ("174277", "Soy sauce made from soy and wheat (shoyu)",
                  "the ordinary bottle; the matcher preferred a reduced-sodium one"),
    "hazelnuts": ("170581", "Nuts, hazelnuts or filberts",
                  "the shop nut; the matcher preferred a wild beaked species"),
    "potato chips": ("169677", "Snacks, potato chips, plain, salted",
                     "plain and salted; the matcher preferred a reduced-fat, "
                     "unsalted one"),
    "dry grated parmesan": ("171247", "Cheese, parmesan, grated",
                            "the matcher preferred a reduced-fat one"),
    "cooked macaroni": ("169737", "Pasta, cooked, enriched, without added salt",
                        "a pasta shape; the matcher preferred vegetable macaroni"),
    "plain cooked pasta": ("169737", "Pasta, cooked, enriched, without added salt",
                           "dried pasta, cooked; the matcher preferred "
                           "fresh-refrigerated"),

    # --- a cook's word that already contains the preparation ---
    "shredded cheddar": ("173414", "Cheese, cheddar",
                         "113 g/cup, the row published as 'cup, shredded'"),
    "shredded cheddar cheese": ("173414", "Cheese, cheddar", "spelled out"),

    # --- cooked forms, which are genuinely different foods ---
    #
    # NOT redundant with the raw entries above. "cooked rice" is ambiguous in
    # the data for a real reason — it matches rice noodles, wild rice,
    # glutinous and brown parboiled rice — so without a convention the MORE
    # specific phrase refused while the vaguer "rice" resolved, which is
    # backwards from a cook's point of view.
    "cooked rice": ("169753", "Rice, white, long-grain, regular, cooked, enriched",
                    "white long-grain is what 'cooked rice' means unqualified; "
                    "a cup weighs 158 g against 185 g raw, so keeping the "
                    "distinction matters more than the ambiguity"),
    "cooked pasta": ("169751", "Pasta, cooked, enriched", "same reasoning as cooked rice"),
}


#: phrase -> (FDC ids to offer instead, why the confident match was wrong)
#:
#: Found by reading every confident match over 633 ingredient names and 30
#: modifiers whose USDA name says something the phrase does not. Matched on
#: tokens, so word order and plurals do not matter. A stricter general rule
#: was measured and lost more right answers (red lentils, cayenne pepper) than
#: it removed wrong ones.
_DRY_MILK = ("173454", "170877")
REFUSED_NAMES: dict[str, tuple[tuple[str, ...], str]] = {
    "dried milk": (_DRY_MILK, "matched dried buttermilk; whole and nonfat dry milk differ"),
    "powdered milk": (_DRY_MILK, "matched a dessert topping; whole and nonfat differ"),
    "boiled chicken": (("171451",), "matched chicken feet"),
    "sweetened cherries": ((), "matched dried cherries; canned ones are sweetened too"),
    "sweetened mango": ((), "matched dried mango"),
    "dried walnuts": (("170187",), "matched black walnuts, not the common English ones"),
    "dried mushrooms": ((), "matched shiitake; the phrase names no species"),
    "salted cabbage": ((), "matched mustard cabbage, a different vegetable"),
    "ground sausage": ((), "matched chorizo"),
    "ground pork sausage": ((), "matched chorizo"),
    "raw ground sausage": ((), "matched chorizo"),
    "raw ground pork sausage": ((), "matched chorizo"),
    "canned spaghetti": ((), "matched one with meatballs"),
    "mustard seed": ((), "matched ground mustard; whole seeds weigh more a spoon"),
    "frozen peaches": ((), "matched sweetened ones; most are sold unsweetened"),
    "frozen sliced peaches": ((), "matched sweetened ones, as above"),
    "frozen apricots": ((), "matched sweetened ones; the phrase does not say so"),
    "sliced frozen strawberries": (("168173",), "matched sweetened ones"),
    "smoked italian sausage": ((), "matched a turkey one; the ordinary one is pork"),
    "dry grated cheese": ((), "matched reduced-fat parmesan; the phrase names no cheese"),
    "arrowroot": (("170684",), "matched the raw root; a cook means the starch"),
    "canned jackfruit": ((), "matched syrup pack; the one cooks use is in brine"),
    "instant green tea": ((), "matched a decaffeinated, lemon, fortified one"),
    "smoked cooked ham": ((), "matched a honey ham"),
    "sliced salami": ((), "matched one with 50% less sodium"),
    "venison": (("173855",), "matched one Alaskan species; any deer is venison"),
    "whipped topping": (("170868", "170867"), "matched a low-fat one"),
}
_REFUSED_TOKENS = {frozenset(tokenise(name)): ids
                   for name, (ids, _why) in REFUSED_NAMES.items()}

#: FDC id -> (the qualifier the food carries before a kitchen step, why)
#:
#: Only for one food measured before and after whipping or sifting, which a
#: recipe names when it means it. NOT for cut size (chopped, sliced), packing
#: (brown sugar) or cooking: there the plain word does not say which.
AS_IS: dict[str, tuple[str, str]] = {
    "169656": ("unsifted", "powdered sugar is scooped as bought unless 'sifted' is said"),
    "170859": ("fluid", "heavy cream is measured as poured unless 'whipped' is said"),
    "170858": ("fluid", "light whipping cream, the same"),
}


def refused_name(food_text: str) -> tuple[str, ...] | None:
    """FDC ids to offer for a phrase the matcher must not answer, or None if
    the phrase is not one of them. An empty tuple means "refuse, and offer only
    what the matcher found"."""
    return _REFUSED_TOKENS.get(frozenset(tokenise(food_text)))


#: First segments, as tokens, of the grains and pulses USDA files both dry and
#: cooked. The fresh ones among them (green beans, garden peas, sprouts) are
#: told apart by ``MATURE``.
DRY_STAPLES = frozenset(tokenise(name) for name in (
    "Lentils", "Rice", "Wild rice", "Quinoa", "Barley", "Bulgur", "Couscous",
    "Millet", "Spelt", "Teff", "Wheat", "Amaranth grain", "Buckwheat groats",
    "Oat bran", "Pasta", "Spaghetti", "Macaroni", "Noodles", "Rice noodles",
))
_DRY = {"raw", "dry", "uncooked"}


def usual_state_note(food_text: str, description: str) -> str:
    """Why a matched row is only the usual meaning, or "" when it is simply the
    food: "red lentils" matched the raw row, and nobody said raw.

    The same rule as :class:`UsualMeaning`, for names that are not in the table.
    """
    said, row = set(tokenise(food_text)), tokenise(description)
    staple = (tokenise(description.split(",")[0]) in DRY_STAPLES or {"mature", "seed"} <= set(row))
    if (not staple or not _DRY & set(row) or "sprouted" in row
            or said & (_DRY | {"dried", "cooked", "boiled"})):
        return ""
    return (f"{' '.join(food_text.lower().split())!r} taken as {description!r}: "
            "a recipe measures it dry; a stored one may be cooked")


def household_source_id(food_text: str) -> str | None:
    """The FDC id a cook's bare word means, or None if this is not one.

    Case- and whitespace-insensitive; no stemming, no fuzzy matching. A word
    either IS one of the conventions above or it is not, because a near-miss
    here silently converts the wrong food — the failure this whole module is
    meant to avoid rather than cause.
    """
    key = " ".join((food_text or "").lower().split())
    entry = HOUSEHOLD_FOODS.get(key)
    return entry[0] if entry else None


def is_usual_meaning(food_text: str) -> bool:
    """True when the word's entry is good for a recipe line but not enough to
    say what a stored product is."""
    key = " ".join((food_text or "").lower().split())
    return isinstance(HOUSEHOLD_FOODS.get(key), UsualMeaning)


def household_note(food_text: str) -> str:
    """Why that food was chosen, for a caller that wants to show its working."""
    key = " ".join((food_text or "").lower().split())
    entry = HOUSEHOLD_FOODS.get(key)
    return f"{key!r} taken as {entry[1]!r}: {entry[2]}" if entry else ""
