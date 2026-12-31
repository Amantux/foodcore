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

Smaller reviewed tables sit beside it. ``USDA_WORDS`` translates a British word
into USDA's ("courgette", "zucchini") and changes nothing else in the phrase.
``REFUSED_NAMES`` lists phrases the matcher would answer confidently with the
wrong food, and ``NAME_CHOICES`` words that name several foods, with the ones to
offer first. ``AS_IS`` says which published state a food is in before a kitchen
step changes it.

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

import re
from typing import NamedTuple

from ..units import tokenise
from .text_v1 import NOT_FREE_OF, STOP_WORDS

#: Bumped whenever a mapping changes meaning. Reaches Provenance.version, so a
#: stored conversion can be traced to the assumption that produced it.
VERSION = "household/2026.12.2"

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
    "cornflour": UsualMeaning("169698", "Cornstarch",
                  "British 'cornflour' is American cornstarch, NOT corn flour "
                  "the milled grain — a genuine false friend, so a stored "
                  "product of that name may be either"),
    "baking powder": ("172804", "Leavening agents, baking powder, double-acting",
                      "double-acting is the domestic default"),
    "baking soda": ("175040", "Leavening agents, baking soda", "exact"),
    "bicarbonate of soda": ("175040", "Leavening agents, baking soda", "British name"),
    "bicarb": ("175040", "Leavening agents, baking soda", "British, short"),
    "vanilla extract": ("173471", "Vanilla extract", "exact"),
    "oats": UsualMeaning("173904", "Cereals, oats, regular and quick, not fortified, dry",
             "dry, as bought; cooked oats are a different weight entirely"),
    "rolled oats": UsualMeaning("173904", "Cereals, oats, regular and quick, not fortified, dry",
                                "the same oats, named by how they are milled"),
    "porridge oats": UsualMeaning("173904", "Cereals, oats, regular and quick, not fortified, dry",
                                  "British name for rolled oats"),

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
    "strong white bread flour": ("168896", "Wheat flour, white, bread, enriched",
                                 "as written on the bag"),
    **dict.fromkeys(
        ("self-raising flour", "self raising flour", "self-rising flour", "self rising flour"),
        ("168895", "Wheat flour, white, all-purpose, self-rising, enriched",
         "the only self-rising wheat flour row; the matcher sees cornmeals too")),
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
    "black treacle": UsualMeaning("168820", "Molasses",
                                  "the nearest row; treacle is a blend with molasses in it"),
    "treacle": UsualMeaning("168820", "Molasses",
                            "black treacle, though golden syrup is also called treacle"),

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
    **dict.fromkeys(
        ("semi-skimmed milk", "semi skimmed milk"),
        ("171267", "Milk, reduced fat, fluid, 2% milkfat, with added vitamin A and vitamin D",
         "the nearest row: British semi-skimmed is 1.7% fat")),
    **dict.fromkeys(
        ("skimmed milk", "skim milk"),
        ("171269", "Milk, nonfat, fluid, with added vitamin A and vitamin D (fat free or skim)",
         "named in the description; the other rows differ in what is added")),
    "butter": ("173410", "Butter, salted",
               "salted is the default tub; unsalted differs in sodium, not weight"),
    "cream": UsualMeaning("170859", "Cream, fluid, heavy whipping",
              "unqualified cream in cooking is heavy/double"),
    "heavy cream": ("170859", "Cream, fluid, heavy whipping", "named"),
    "double cream": ("170859", "Cream, fluid, heavy whipping", "British name"),
    "single cream": ("170857", "Cream, fluid, light (coffee cream or table cream)",
                     "British name for pouring cream; both are 18 to 20% fat"),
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
    "fresh coriander": ("169997", "Coriander (cilantro) leaves, raw",
                        "the leaf; the seed is never sold fresh"),
    "sultanas": UsualMeaning("168164", "Raisins, golden, seedless",
                             "the nearest row; the same grape, dried a different way"),
    "crisps": UsualMeaning("169677", "Snacks, potato chips, plain, salted",
                           "British name for potato chips; the flavour is not stated"),
    "black pudding": ("171618", "Blood sausage", "British name"),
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
    "meatballs": ((), "USDA's only plain row is a frozen, Italian style one"),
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

#: phrase -> (FDC ids to offer first, why the word alone does not decide)
#:
#: Matched like REFUSED_NAMES, and never confident either, unless a small
#: dataset has none of the listed foods or only one. All but "beef bacon" were unconfident already;
#: what the table adds is the ordinary foods, ahead of "Bacon, meatless".
NAME_CHOICES: dict[str, tuple[tuple[str, ...], str]] = {
    # --- one word, different foods ---
    "cornflour": (("170290", "169748"), "the milled grain, for an American reader"),
    "corn flour": (("170290", "169748", "169698"), "the milled grain, or British cornstarch"),
    "biscuit": (("174950", "174957", "171856", "172670"),
                "a British biscuit is a cookie or cracker; an American one is a soft roll"),
    "digestive biscuits": (("174957",), "graham crackers are the nearest row, not the same"),
    "chips": (("170118", "169677", "167558"), "British chips are fries; American ones are crisps"),
    "pudding": (("168782", "168778", "171618"),
                "a milk dessert, any British dessert, or black pudding"),
    "swede": (("168454", "168455", "170465"),
              "the rutabaga, which some regions call turnip and the reverse"),
    "coriander": (("169997", "170922", "170921"), "the fresh leaf, the seed or the dried leaf"),
    "ground coriander": (("170922",), "the seed; its spoon weights are for whole seed"),
    "chilli powder": (("170932", "171319"), "ground chillies, or the American spice mix"),
    "porridge": (("173905", "173904"), "cooked, or the dry oats"),
    "mince": (("174036", "174370", "167902", "171505"), "beef unless said, but any meat is sold so"),
    # --- one food, filed under a name nobody types or in many rows ---
    "bacon": (("168277", "168322"), "filed as 'Pork, cured, bacon'"),
    "streaky bacon": (("168277", "168322"), "the American cut"),
    "back bacon": (("167869", "168383"), "Canadian bacon is the nearest cut"),
    "beef bacon": (("170197", "170198"), "matched 'Bacon and beef sticks', a snack of both"),
    "gammon": (("167875", "167874", "168284"), "cured ham, sold raw; the cut is not stated"),
    "bread": (("174924", "172688"), "white or whole-wheat"),
    "white bread": (("174924", "174925"), "commercially made, plain or toasted"),
    "brown bread": (("172688",), "whole-wheat, though the British loaf may be part white"),
    "whole wheat bread": (("172688", "172689"), "commercially made, plain or toasted"),
    "chopped tomatoes": (("170051", "170501", "170457"), "a British tin, or fresh ones cut up"),
    "canned chopped tomatoes": (("170051", "170138", "170501"), "with or without salt"),
    "canned tomatoes": (("170051", "170138", "170501"), "with or without salt, whole or crushed"),
    "chicken breast": (("171077", "171474", "171477"), "with or without skin, raw or cooked"),
    "ground beef": (("174036", "171796", "174030", "171790"), "the fat is not stated"),
    "salmon": (("175167", "173686", "173691"), "farmed, wild or sockeye"),
    "salmon fillet": (("175167", "173686", "173691"), "farmed, wild or sockeye"),
    "apple": (("171688", "171689"), "with or without skin"),
    "baked beans": (("175182", "168128", "173731"), "canned, with or without salt, or home made"),
    "chickpeas": (("173800", "173756", "173757"), "canned, dry or cooked"),
    "butter beans": (("174254", "174252"), "the large white ones, canned or dry"),
    "soymilk": (("172456", "172446", "175215"), "fortified or not, sweetened or not"),
    "shrimp": (("175179", "175180"), "raw or cooked, ahead of a snack"),
    "zucchini": (("169291",), "the ordinary one, ahead of baby ones"),
    "eggplant": (("169228", "169229"), "raw or cooked, ahead of pickled"),
}
_CHOICE_TOKENS = {frozenset(tokenise(name)): ids
                  for name, (ids, _why) in NAME_CHOICES.items()}

_GROUND_MEATS = ("beef", "lamb", "pork", "turkey", "chicken", "veal", "venison")
#: British wording -> USDA's wording for the SAME food.
#:
#: A translation, not a match: every other word of the phrase is kept and must
#: still be found, so "soya milk" can only reach soymilk. "minced" is translated
#: only beside a meat, because minced garlic is not ground. Not here: words that
#: also mean something else ("chilli" alone is a stew to USDA).
USDA_WORDS: dict[str, str] = {
    "courgette": "zucchini", "aubergine": "eggplant", "rocket": "arugula",
    "beetroot": "beets", "broad beans": "fava beans", "butter beans": "lima beans",
    "haricot beans": "navy beans", "mangetout": "edible-podded peas",
    "mangetout peas": "edible-podded peas", "mange tout": "edible-podded peas",
    "sweetcorn": "sweet corn", "gherkins": "cucumber pickles",
    "prawns": "shrimp", "king prawns": "shrimp", "tiger prawns": "shrimp", "linseed": "flaxseed", "monkey nuts": "peanuts",
    "rapeseed oil": "canola oil",
    "soya": "soy", "soya milk": "soymilk", "soy milk": "soymilk",
    "soya beans": "soybeans", "soy beans": "soybeans",
    "wholemeal": "whole wheat", "wholewheat": "whole wheat",
    "potato crisps": "potato chips", "tinned": "canned",
    **{phrase: f"ground {meat}" for meat in _GROUND_MEATS
       for phrase in (f"minced {meat}", f"{meat} mince", f"mince {meat}")},
}
_USDA_TOKENS = {tokenise(said): usda for said, usda in USDA_WORDS.items()}
_LONGEST_SAID = max(map(len, _USDA_TOKENS))
_WORD_RE = re.compile(r"[a-z0-9%]+")

#: Plants made into something called milk, cream, butter, cheese or yogurt.
_PLANTS = frozenset(tokenise("soy soya almond oat rice coconut cashew hazelnut hemp"))
_DAIRY_WORDS = frozenset(tokenise("milk cream butter cheese yogurt yoghurt"))

_FREE_WORDS = {"meatless": "meat", "eggless": "egg", "nondairy": "dairy"}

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


def usda_wording(food_text: str) -> str:
    """The phrase with its British words in USDA's, or as it was."""
    text = (food_text or "").lower()
    words = list(_WORD_RE.finditer(text))
    said = [tokenise(w.group())[0] for w in words]
    out, end, i = [], 0, 0
    while i < len(words):
        for width in range(min(_LONGEST_SAID, len(words) - i), 0, -1):
            usda = _USDA_TOKENS.get(tuple(said[i:i + width]))
            if usda is not None:
                out += [text[end:words[i].start()], usda]
                i += width
                end = words[i - 1].end()
                break
        else:
            i += 1
    return "".join(out) + text[end:] if out else food_text


def is_other_milk(food_text: str, description: str) -> bool:
    """True when the phrase names a plant milk (or cream, butter, cheese,
    yogurt) and the row is not one: "rice milk" is not a rice pudding made with
    whole milk, and "almond milk" is not milk chocolate with almonds."""
    said, row = tokenise(food_text), tokenise(description)
    pairs = {(a, b) for a, b in zip(said, said[1:])
             if a in _PLANTS and b in _DAIRY_WORDS}
    if not pairs:
        return False
    in_row = list(zip(("", *row), row))
    # "Pudding, coconut cream, prepared with whole milk" names both kinds.
    dairy = {b for a, b in in_row if b in _DAIRY_WORDS and a not in _PLANTS}
    asked = {b for a, b in zip(("", *said), said) if b in _DAIRY_WORDS and a not in _PLANTS}
    return bool(dairy - asked) or any(pair not in in_row and "".join(pair) not in row for pair in pairs)


def free_from(food_text: str) -> tuple[frozenset[str], tuple[str, ...]]:
    """(what the name says it is free of, its other words).

    "Milk free chocolate" is free of milk; "96% fat free ham" only of fat. Reads
    "X free", "free from X", "no X", "without X", and "X and Y" in each.
    """
    words = tokenise(food_text)
    claimed: set[str] = set()
    used: set[int] = set()

    def take(i: int, step: int) -> None:
        while 0 <= i < len(words) and words[i] not in ("and", "or"):
            claimed.add(words[i])
            used.add(i)
            if not (0 <= i + 2 * step < len(words) and words[i + step] in ("and", "or")):
                return
            i += 2 * step

    for i, word in enumerate(words):
        following = words[i + 1] if i + 1 < len(words) else ""
        if word in _FREE_WORDS:
            claimed.add(_FREE_WORDS[word])
        elif word == "free" and following in ("from", "of"):
            take(i + 2, 1)
        elif word == "free" and following not in NOT_FREE_OF:
            take(i - 1, -1)
        elif word in ("no", "non", "without"):
            take(i + (2 if following in ("added", "any") else 1), 1)
        else:
            continue
        used.add(i)
    return frozenset(claimed), tuple(w for i, w in enumerate(words) if i not in used)


#: As :func:`tokenise` leaves them: "plus" is "plu".
_STOP_TOKENS = STOP_WORDS | {token for word in STOP_WORDS for token in tokenise(word)}


def plant_dairy(food_text: str) -> tuple[str, str] | None:
    """The last two words of "unsweetened pea milk", when they are a food and a
    dairy word. Not "peanut milk chocolate", which is milk chocolate, or "bean
    and cheese"."""
    words = list(tokenise(food_text))
    while words and (words[-1] in _STOP_TOKENS or words[-1].isdigit()):
        words.pop()
    if len(words) > 1 and words[-1] in _DAIRY_WORDS and words[-2] not in _DAIRY_WORDS:
        return words[-2], words[-1]
    return None


def refused_name(food_text: str) -> tuple[str, ...] | None:
    """FDC ids to offer for a phrase the matcher must not answer, or None if
    the phrase is not one of them. An empty tuple means "refuse, and offer only
    what the matcher found"."""
    return _listed(_REFUSED_TOKENS, food_text)


def name_choices(food_text: str) -> tuple[str, ...]:
    """FDC ids to offer first for a word that names several foods, or ()."""
    return _listed(_CHOICE_TOKENS, food_text) or ()


def _listed(table: dict[frozenset[str], tuple[str, ...]],
            food_text: str) -> tuple[str, ...] | None:
    said = table.get(frozenset(tokenise(food_text)))
    return said if said is not None else table.get(
        frozenset(tokenise(usda_wording(food_text))))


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


def _entry(food_text: str) -> tuple[str, tuple[str, str, str] | UsualMeaning] | None:
    for text in (food_text or "", usda_wording(food_text or "")):
        key = " ".join(text.lower().split())
        if key in HOUSEHOLD_FOODS:
            return " ".join((food_text or "").lower().split()), HOUSEHOLD_FOODS[key]
    return None


def household_source_id(food_text: str) -> str | None:
    """The FDC id a cook's bare word means, or None if this is not one.

    Case- and whitespace-insensitive, and a British word may stand for USDA's
    ("soya sauce"); no stemming, no fuzzy matching. A word either IS one of the
    conventions above or it is not, because a near-miss here silently converts
    the wrong food — the failure this whole module is meant to avoid rather than
    cause.
    """
    entry = _entry(food_text)
    return entry[1][0] if entry else None


def is_usual_meaning(food_text: str) -> bool:
    """True when the word's entry is good for a recipe line but not enough to
    say what a stored product is."""
    entry = _entry(food_text)
    return entry is not None and isinstance(entry[1], UsualMeaning)


def household_note(food_text: str) -> str:
    """Why that food was chosen, for a caller that wants to show its working."""
    entry = _entry(food_text)
    return f"{entry[0]!r} taken as {entry[1][1]!r}: {entry[1][2]}" if entry else ""


def wording_note(food_text: str) -> str:
    """Says a British word was read as USDA's, or "" when none was."""
    usda = usda_wording(food_text)
    return (f"{' '.join(food_text.lower().split())!r} read as {usda.strip()!r}"
            if usda != food_text else "")
