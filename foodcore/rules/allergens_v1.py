"""Allergen rule data, version 1 — DATA ONLY, no logic.

Everything here is a lookup table. The matcher in ``foodcore/allergens.py`` contains
no allergen names and no food names; adding an alias is a one-line change to
this file and bumps ``VERSION``, which every piece of evidence records.

Six things make this data safe rather than merely long:

1. **Longest phrase wins, and a matched phrase consumes its tokens.** That is
   how the material-boundary rule of ``docs/adr/0001`` is enforced without a
   separate guard: ``almond milk`` is a longer entry than ``milk``, so it
   matches first, consumes both tokens, and ``milk`` can never fire. Any
   compound whose head word belongs to another material MUST be listed in
   :data:`MATERIAL_PHRASES`.
2. **Unlisted compounds fail toward over-restriction.** "tiger nut milk" is not
   in the table, so ``milk`` matches and the recipe is excluded from a
   milk-avoiding search. That is the opposite failure direction from
   ``food_resolve.normalize`` (which prefers "didn't normalise"), and it is the
   correct direction here: a missing alias costs a false exclusion, never a
   false clearance.
3. **Ambiguity is data too.** :data:`MAY_CONTAIN_TERMS` holds the things that
   usually but not always carry an allergen (``noodles`` → wheat, ``lecithin``
   → soy, ``oats`` → gluten by cross-contact). They can never produce
   ``contains``, and they can never produce a clearance either.
4. **Opaque things are named.** :data:`OPAQUE_TERMS` are composites whose
   composition we do not have ("sauce", "seasoning blend"). They force
   ``unknown`` rather than letting a recognised head word imply we screened the
   whole product.

5. **A longer entry never says less than a shorter one inside it.** It inherits
   their allergens and their `unknown`, so "fresh pasta" keeps the wheat of
   "pasta". The exceptions are :data:`MATERIAL_PHRASES` and
   :data:`COMPLETE_TERMS`, where the shorter word is only part of the name.
6. **A word for coating, filling or assembling is not ignorable.**
   :data:`PROCESS_WORDS` make a line `unknown` for whatever it does not name:
   "fried" may be floured, and we were not told.

Coconut is listed under tree nuts deliberately: the FDA's labelling guidance
counts it as one even though allergists frequently do not. Following the
regulatory list over-restricts, which is the safe direction, and the rule note
says so, so a UI can explain it.
"""
from __future__ import annotations

VERSION = "allergens/2026.12.2"
LICENSE = "CC0-1.0"
# When this rule data was last reviewed against its sources. Recorded on every
# piece of evidence as the provenance `retrieved` field.
RETRIEVED = "2026-10-16"
#: `source` is the closed provider vocabulary (provenance.SOURCES). These
#: rules are authored by foodcore itself — the spec's "internally authored
#: reference rules" tier — so the provider is `internal` and the module
#: identity is already carried by VERSION (e.g. "allergens/2026.12.1"),
#: which reaches Provenance.version, while Provenance.source_id holds the
#: individual rule id — so the pair stays fully traceable without a
#: third field repeating the module name.
SOURCE = "internal"

# --- allergen catalogue ------------------------------------------------------
# key -> (label, is_us_major_allergen, groups this key also implies)
ALLERGENS: dict[str, tuple[str, bool, tuple[str, ...]]] = {
    # The nine US major allergens (FALCPA + the FASTER Act's sesame).
    "milk": ("Milk", True, ()),
    "egg": ("Egg", True, ()),
    "fish": ("Fish", True, ()),
    "crustacean_shellfish": ("Crustacean shellfish", True, ()),
    "tree_nuts": ("Tree nuts", True, ()),
    "peanuts": ("Peanuts", True, ()),
    "wheat": ("Wheat", True, ("gluten",)),
    "soybeans": ("Soybeans", True, ()),
    "sesame": ("Sesame", True, ()),
    # Configurable sensitivity profiles — not US majors, commonly avoided.
    "gluten": ("Gluten", False, ()),
    "sulfites": ("Sulfites", False, ()),
    "molluscs": ("Molluscs", False, ()),
}

# allergen -> match_kind -> terms. The kind is recorded in the evidence trail so
# a user can see WHY: a canonical name, a regional alias, or a derived
# substance whose name does not contain the allergen's own name at all.
TERMS: dict[str, dict[str, tuple[str, ...]]] = {
    "milk": {
        "canonical": ("milk", "dairy"),
        "alias": ("buttermilk", "skimmed milk", "whole milk", "semi skimmed milk"),
        "derivative": (
            "butter", "butterfat", "butter oil", "ghee", "cream", "creme fraiche",
            "cheese", "parmesan", "parmigiano reggiano", "pecorino", "cheddar",
            "mozzarella", "feta", "ricotta", "mascarpone", "halloumi", "paneer",
            "gruyere", "emmental", "brie", "camembert", "stilton", "gorgonzola",
            "yoghurt", "yogurt", "kefir", "quark", "curd", "casein", "caseinate",
            "sodium caseinate", "calcium caseinate", "whey", "whey protein",
            "whey powder", "lactose", "lactalbumin", "lactoglobulin",
            "milk powder", "milk solids", "condensed milk", "evaporated milk",
            "custard", "creme anglaise", "dulce de leche", "ice cream",
            "milk chocolate", "white chocolate", "clotted cream", "sour cream",
            "double cream", "heavy cream", "single cream", "whipping cream",
            "creme patissiere", "bechamel", "mornay sauce",
            "fromage frais", "yorkshire pudding",
            "half and half", "half & half", "hollandaise", "nutella", "frangipane", "brioche",
            "pesto", "peanut butter cup",
            "caesar dressing", "caesar salad dressing",
        ),
    },
    "egg": {
        "canonical": ("egg", "eggs"),
        "alias": ("chicken egg", "duck egg", "goose egg",
                  "egg white", "egg whites", "egg yolk", "egg yolks", "egg powder"),
        "derivative": (
            "albumen", "albumin", "ovalbumin", "globulin", "lysozyme",
            "mayonnaise", "mayo", "aioli", "meringue", "hollandaise",
            "egg wash", "dried egg", "egg noodles", "frittata",
            "salad cream", "lemon curd", "yorkshire pudding",
            "creme anglaise", "creme patissiere", "frangipane", "macaroon",
            "amaretti", "nougat", "banana bread", "pumpkin bread", "zucchini bread",
            "courgette bread", "lime curd", "orange curd", "brioche",
            "caesar dressing", "caesar salad dressing",
        ),
    },
    "fish": {
        "canonical": ("fish",),
        "alias": (
            "anchovy", "anchovies", "sardine", "sardines", "salmon", "tuna",
            "cod", "haddock", "mackerel", "trout", "sea bass", "pollock",
            "tilapia", "halibut", "sole", "lemon sole", "snapper", "hake", "herring",
            "kipper", "whitebait", "monkfish", "plaice", "eel",
        ),
        "derivative": (
            "fish sauce", "nam pla", "nuoc mam", "worcestershire sauce",
            "caviar", "roe", "bottarga", "bonito", "katsuobushi", "dashi",
            "isinglass", "fish stock", "garum", "colatura", "surimi",
            "crab stick", "crab sticks", "crabstick",
            "gentleman's relish", "worcester sauce",
        ),
    },
    "crustacean_shellfish": {
        "canonical": ("crustacean", "crustaceans", "shellfish"),
        "alias": (
            "shrimp", "shrimps", "prawn", "prawns", "king prawn", "king prawns",
            "crab", "lobster", "langoustine", "langoustines", "crayfish",
            "crawfish", "krill", "scampi",
        ),
        "derivative": ("shrimp paste", "belacan", "crab paste", "lobster bisque", "crab meat",
                       "xo sauce"),
    },
    "molluscs": {
        "canonical": ("mollusc", "molluscs", "mollusk", "mollusks"),
        "alias": (
            "mussel", "mussels", "clam", "clams", "oyster", "oysters",
            "squid", "calamari", "octopus", "scallop", "scallops", "cockle",
            "cockles", "whelk", "winkle", "abalone", "snail", "escargot",
        ),
        "derivative": ("oyster sauce", "squid ink", "cuttlefish ink", "xo sauce"),
    },
    "tree_nuts": {
        "canonical": ("tree nut", "tree nuts", "nut", "nuts"),
        "alias": (
            "almond", "almonds", "hazelnut", "hazelnuts", "filbert", "walnut",
            "walnuts", "pecan", "pecans", "pistachio", "pistachios", "cashew",
            "cashews", "macadamia", "macadamias", "brazil nut", "brazil nuts",
            "pine nut", "pine nuts", "pignoli", "chestnut", "chestnuts",
            "mixed nuts", "cashew nut", "macadamia nut", "pecan nut",
            "pistachio nut",
        ),
        "derivative": (
            "marzipan", "frangipane", "praline", "nougat", "gianduja",
            "nutella", "amaretti", "amaretto", "almond extract", "almond essence",
            "almond flour", "almond meal", "ground almonds", "flaked almonds",
            "nut butter", "pesto", "baklava", "nut oil", "walnut oil",
            "hazelnut oil", "almond oil", "macaroon",
            # Regulatory inclusion, not a botanical one — see the module
            # docstring. Over-restricting is the safe direction.
            "coconut", "desiccated coconut", "coconut flakes",
        ),
    },
    "peanuts": {
        "canonical": ("peanut", "peanuts"),
        "alias": ("groundnut", "groundnuts", "monkey nut", "monkey nuts", "beer nuts"),
        "derivative": (
            "peanut butter", "peanut oil", "arachis", "arachis oil",
            "satay", "satay sauce", "peanut flour", "pb powder",
        ),
    },
    "wheat": {
        "canonical": ("wheat", "wheat flour", "whole wheat", "wholewheat"),
        "alias": (
            "semolina", "durum", "durum wheat", "farina", "spelt", "kamut",
            "einkorn", "emmer", "bulgur", "bulghur", "freekeh", "farro",
            "couscous", "matzo", "matzah", "triticale",
        ),
        "derivative": (
            "flour", "plain flour", "all purpose flour", "bread flour",
            "strong flour", "cake flour", "self raising flour",
            "self rising flour", "wholemeal flour", "bread", "breadcrumbs",
            "bread crumbs", "panko", "croutons", "pasta", "spaghetti",
            "macaroni", "penne", "fusilli", "tagliatelle", "lasagne",
            "lasagna sheets", "orzo", "vermicelli", "seitan", "wheat gluten",
            "vital wheat gluten", "wheat starch", "wheat bran", "wheat germ",
            "cracker", "crackers", "biscuit", "biscuits", "pastry",
            "puff pastry", "shortcrust pastry", "filo", "phyllo", "pita",
            "pitta", "naan", "brioche", "ciabatta", "focaccia", "baguette",
            "pretzel", "pretzels", "roux", "pie crust", "digestive biscuits",
            "yufka", "udon", "soy sauce", "teriyaki sauce", "hoisin sauce",
            "egg noodles", "custard cream", "scone",
            "crumpet", "teacake", "hot cross bun",
            "malt loaf", "yorkshire pudding",
            "fish sticks",
            "bechamel", "mornay sauce", "creme patissiere", "baklava",
            "ginger nuts", "shoyu", "ponzu", "tempura",
            "gnocchi", "burger bun", "chicken fried steak", "mini cheddars",
        ),
    },
    "soybeans": {
        "canonical": ("soy", "soya", "soybean", "soybeans", "soya bean", "soya beans"),
        "alias": ("edamame", "yuba", "okara"),
        "derivative": (
            "soy sauce", "shoyu", "tamari", "tofu", "bean curd", "tempeh",
            "miso", "miso paste", "natto", "soy protein", "soya protein",
            "textured vegetable protein", "tvp", "soy lecithin",
            "soya lecithin", "teriyaki sauce", "hoisin sauce", "ponzu",
            "soy flour", "soya flour", "nutella",
        ),
    },
    "sesame": {
        "canonical": ("sesame", "sesame seed", "sesame seeds", "simsim", "benne"),
        "alias": ("gingelly", "til"),
        "derivative": (
            "tahini", "tahina", "tahin", "sesame oil", "toasted sesame oil",
            "halva", "halvah", "gomashio", "gomasio", "zaatar", "za atar",
            "hummus", "houmous", "hummous", "humous", "baba ganoush", "furikake", "sesame paste",
            "burger bun", "burger buns",
        ),
    },
    "gluten": {
        "canonical": ("gluten",),
        "alias": ("barley", "rye", "pumpernickel", "malt", "malt extract",
                  "malted barley", "malt vinegar", "barley malt"),
        "derivative": ("beer", "ale", "stout", "lager", "brewers yeast",
                       "brewer's yeast", "seitan", "rye bread", "barley flour"),
    },
    "sulfites": {
        "canonical": ("sulfite", "sulfites", "sulphite", "sulphites"),
        "alias": ("sulfur dioxide", "sulphur dioxide", "e220", "e221", "e222",
                  "e223", "e224", "e226", "e227", "e228"),
        "derivative": ("sodium metabisulfite", "potassium metabisulfite",
                       "sodium metabisulphite", "sodium bisulfite"),
    },
}

# Fruits that may be sold dried with sulphur dioxide, by name, so that "dried
# apple" says what "dried fruit" does. Health Canada lists "dried fruits and
# vegetables, such as apricots, coconut and raisins, mango" among foods that often
# contain sulphites ("Sulphites - Priority allergens"). UK SI 1995/3187, Schedule 2
# Part B, sets a maximum for dried peaches, grapes, prunes and figs, for bananas,
# for apples and pears, and for "other" dried fruits, which pineapple and the
# berries fall under: they may be treated, and the note does not say how often.
DRIED_FRUIT: tuple[str, ...] = (
    "apple", "pear", "banana", "peach", "nectarine", "plum", "grape", "fig",
    "pineapple", "cherry", "cranberry", "strawberry", "raspberry", "blueberry",
    "blackberry", "kiwi", "melon",
)

# Terms that USUALLY but not always carry the allergen. These can only ever
# produce `may_contain`: never a `contains`, and never a clearance.
MAY_CONTAIN_TERMS: dict[str, tuple[tuple[str, str], ...]] = {
    "wheat": (
        ("noodles", "noodles may be wheat, rice or buckwheat"),
        ("tortilla", "tortillas may be wheat or corn"),
        ("tortillas", "tortillas may be wheat or corn"),
        ("stuffing", "stuffing is usually bread-based"),
        ("tamari", "tamari is usually but not always wheat-free"),
        ("baking powder", "some baking powders use wheat starch as the filler"),
        ("oats", "oats are routinely cross-contacted with wheat"),
        ("black pudding", "often bound with oatmeal, barley or rusk"),
        ("scampi", "usually sold breaded"),
        ("fried chicken", "usually floured or battered"),
        ("fried fish", "often floured or battered"),
        ("fried cod", "often floured or battered"),
        ("fried haddock", "often floured or battered"),
        ("fried plaice", "often floured or battered"),
        ("fried shrimp", "often floured or battered"),
        ("fried prawns", "often floured or battered"),
        ("fried calamari", "often floured or battered"),
        ("fried squid", "often floured or battered"),
        ("fried onions", "often floured or battered"),
        ("fried mozzarella", "often floured or battered"),
        ("mozzarella sticks", "usually breaded"),
        ("cheese sticks", "often breaded, or made of pastry"),
        ("cream of mushroom", "the soup is usually thickened with flour"),
        ("cream of tomato", "the soup is usually thickened with flour"),
        ("cream of chicken", "the soup is usually thickened with flour"),
        ("cream of celery", "the soup is usually thickened with flour"),
        ("cauliflower cheese", "the sauce is usually thickened with flour"),
        ("fried rice", "usually seasoned with soy sauce"),
        ("miso", "some miso is made with barley or wheat"),
        ("oyster sauce", "usually thickened with wheat flour or made with soy sauce"),
        ("satay", "the sauce is usually made with soy sauce"),
        ("furikake", "often seasoned with soy sauce"),
        ("falafel", "often bound with wheat flour"),
        ("lobster bisque", "often thickened with flour"),
        ("surimi", "usually bound with wheat starch"),
        ("crab stick", "usually bound with wheat starch"),
        ("crabstick", "usually bound with wheat starch"),
    ),
    "gluten": (
        ("oats", "oats are gluten-free botanically but routinely cross-contacted"),
        ("pickled onions", "often in barley malt vinegar"),
        ("worcestershire sauce", "the British recipe uses barley malt vinegar"),
        ("worcester sauce", "the British recipe uses barley malt vinegar"),
        ("oat milk", "made from oats; cross-contact risk unless certified"),
        ("oat flour", "made from oats; cross-contact risk unless certified"),
        ("porridge oats", "cross-contact risk unless certified"),
        ("rolled oats", "cross-contact risk unless certified"),
        ("noodles", "noodles may be wheat, rice or buckwheat"),
    ),
    "soybeans": (
        ("lecithin", "lecithin is most commonly soy-derived"),
        ("chocolate", "usually made with soy lecithin"),
        ("oyster sauce", "often made with soy sauce"),
        ("satay", "the sauce is usually made with soy sauce"),
        ("fried rice", "usually seasoned with soy sauce"),
        ("rice cracker", "often glazed with soy sauce"),
        ("xo sauce", "often made with soy sauce"),
        ("furikake", "often seasoned with soy sauce"),
        ("surimi", "often contains soy protein"),
        ("crab stick", "often contains soy protein"),
        ("crabstick", "often contains soy protein"),
        ("vegetable oil", "unspecified vegetable oil may be soybean oil"),
        ("vegetable protein", "unspecified vegetable protein is often soy"),
        ("natural flavouring", "undeclared carriers may be soy-based"),
        ("natural flavoring", "undeclared carriers may be soy-based"),
    ),
    "milk": (
        ("chocolate", "plain chocolate is commonly made on milk-shared lines"),
        ("dark chocolate", "commonly made on milk-shared lines"),
        ("chocolate chips", "commonly made on milk-shared lines"),
        ("caramel", "caramel is usually but not always dairy-based"),
        ("nougat", "many recipes include milk powder"),
        ("chicken fried steak", "often dipped in milk"),
        ("roux", "usually made with butter"),
        ("garlic bread", "usually made with butter"),
        ("garlic baguette", "usually made with butter"),
        ("garlic ciabatta", "usually made with butter"),
        ("pumpkin bread", "usually made with butter or milk"),
        ("zucchini bread", "usually made with butter or milk"),
        ("courgette bread", "usually made with butter or milk"),
        ("corn bread", "usually made with milk or buttermilk"),
        ("naan", "usually enriched with yoghurt or ghee"),
        ("pastry", "often made with butter"),
        ("pie crust", "often made with butter"),
        ("biscuit", "often made with butter or milk"),
        ("ginger nuts", "often made with butter or whey"),
        ("baklava", "usually brushed with butter"),
        ("praline", "often made with milk or cream"),
        ("gianduja", "often made with milk chocolate"),
        ("banana bread", "usually made with butter or milk"),
        ("lasagne", "the dish is made with cheese and white sauce"),
        ("frittata", "usually made with cheese or milk"),
        ("lobster bisque", "usually finished with cream"),
        ("gentleman's relish", "made with butter"),
    ),
    "tree_nuts": (
        ("pesto", "most pesto contains pine nuts"),
        ("praline", "usually hazelnut or almond"),
        ("butter chicken", "often thickened with cashews"),
        ("granola", "granola commonly contains nuts"),
        ("muesli", "muesli commonly contains nuts"),
    ),
    "fish": (
        ("furikake", "usually contains dried bonito"),
        ("xo sauce", "often contains dried fish"),
        ("seafood", "may be fish, crustaceans or molluscs"),
        ("ponzu", "usually made with bonito stock"),
        ("caesar dressing", "classic Caesar dressing contains anchovy"),
        ("caesar salad dressing", "classic Caesar dressing contains anchovy"),
        ("kimchi", "many kimchi recipes include fish sauce or shrimp"),
    ),
    "crustacean_shellfish": (
        ("surimi", "surimi is fish, but is routinely crab-flavoured and co-processed"),
        ("seafood", "may be fish, crustaceans or molluscs"),
        ("crab stick", "made from fish, usually with crab extract"),
        ("crabstick", "made from fish, usually with crab extract"),
        ("kimchi", "many kimchi recipes include salted shrimp"),
    ),
    "egg": (
        ("pasta", "fresh pasta is usually egg-based; dried pasta usually is not"),
        ("tagliatelle", "often made with egg"),
        ("fried rice", "usually made with egg"),
        ("chicken fried steak", "usually dipped in egg"),
        ("corn bread", "usually made with egg"),
        ("custard", "usually egg-based, though custard powder is not"),
        ("ice cream", "often made with an egg custard"),
        ("marzipan", "often bound with egg white"),
        ("lasagne", "fresh sheets are egg-based"),
        ("surimi", "usually bound with egg white"),
        ("crab stick", "usually bound with egg white"),
        ("crabstick", "usually bound with egg white"),
        ("brioche", "enriched doughs are usually egg-washed or egg-enriched"),
    ),
    "sesame": (
        ("burger bun", "seeded buns are common and seeds are often undeclared on menus"),
        ("falafel", "frequently served with tahini"),
        ("hoisin sauce", "often made with sesame oil"),
    ),
    "molluscs": (
        ("seafood", "may be fish, crustaceans or molluscs"),
    ),
    "peanuts": (
        ("nut", "mixed and unnamed nuts often include peanuts"),
        ("nut butter", "often made with peanuts"),
    ),
    "sulfites": (
        ("bottled lemon juice", "commonly preserved with sulfites"),
        ("pickled onions", "commonly preserved with sulfites"),
        ("dried mango", "commonly treated with sulphur dioxide"),
        ("molasses", "some molasses is treated with sulphur dioxide"),
        ("wine", "wine almost always contains added or natural sulfites"),
        ("white wine", "sulfites are near-universal"),
        ("red wine", "sulfites are near-universal"),
        ("balsamic vinegar", "commonly sulfited"),
        ("dried apricots", "commonly sulfited"),
        ("dried fruit", "commonly sulfited"),
        *((f"dried {fruit}", "dried fruit is commonly sulfited") for fruit in DRIED_FRUIT),
        # Health Canada's list, quoted above DRIED_FRUIT, names raisins and coconut.
        ("raisins", "dried fruit is commonly sulfited"),
        ("sultanas", "dried fruit is commonly sulfited"),
        ("currants", "dried fruit is commonly sulfited"),
        ("dried coconut", "dried coconut may be treated with sulphur dioxide"),
        ("desiccated coconut", "dried coconut may be treated with sulphur dioxide"),
        ("cider", "commonly sulfited"),
    ),
}

# --- the material-boundary table (ADR-0001 guard 2) -------------------------
# Compounds whose head word belongs to a DIFFERENT material. Each entry states
# the allergens the compound really carries, which may be none. These are
# longer than the bare head word, so longest-match-first consumption means the
# head word never gets a chance to fire. "almond milk" must never read as milk.
#
# `()` means "recognised, and carries no allergen we know of" — which is
# evidence of screening, NOT a safety claim; see allergens.py.
MATERIAL_PHRASES: dict[str, tuple[tuple[str, str], ...]] = {
    # plant milks — the motivating case for the whole table
    "almond milk": (("tree_nuts", "contains"),),
    "cashew milk": (("tree_nuts", "contains"),),
    "hazelnut milk": (("tree_nuts", "contains"),),
    "walnut milk": (("tree_nuts", "contains"),),
    "coconut milk": (("tree_nuts", "contains"),),
    "coconut cream": (("tree_nuts", "contains"),),
    "coconut yoghurt": (("tree_nuts", "contains"),),
    "coconut yogurt": (("tree_nuts", "contains"),),
    "soy milk": (("soybeans", "contains"),),
    "soya milk": (("soybeans", "contains"),),
    "oat milk": (("wheat", "may_contain"), ("gluten", "may_contain")),
    "rice milk": (),
    "hemp milk": (),
    "flax milk": (),
    "pea milk": (),
    "potato milk": (),
    "tiger nut milk": (),
    "nut milk": (("tree_nuts", "contains"), ("peanuts", "may_contain")),
    "plant milk": (("soybeans", "may_contain"), ("tree_nuts", "may_contain"),
                   ("gluten", "may_contain")),
    # butters that are not butter
    "peanut butter": (("peanuts", "contains"),),
    "almond butter": (("tree_nuts", "contains"),),
    "cashew butter": (("tree_nuts", "contains"),),
    "hazelnut butter": (("tree_nuts", "contains"),),
    "cocoa butter": (),
    "cacao butter": (),
    "shea butter": (),
    "apple butter": (),
    "sunflower seed butter": (),
    "sunflower butter": (),
    "coconut butter": (("tree_nuts", "contains"),),
    "coconut oil": (),
    # flours that are not wheat
    "rice flour": (),
    "corn flour": (),
    "cornflour": (),
    "corn starch": (),
    "cornstarch": (),
    "potato flour": (),
    "potato starch": (),
    "tapioca flour": (),
    "tapioca starch": (),
    "chickpea flour": (),
    "gram flour": (),
    "buckwheat flour": (),
    "buckwheat": (),
    "almond flour": (("tree_nuts", "contains"),),
    "coconut flour": (("tree_nuts", "contains"),),
    "soy flour": (("soybeans", "contains"),),
    "oat flour": (("wheat", "may_contain"), ("gluten", "may_contain")),
    # things that merely sound like an allergen
    "egg plant": (),
    "eggplant": (),
    "aubergine": (),
    "butternut squash": (),
    "butternut": (),
    "water chestnut": (),
    "water chestnuts": (),
    "nutmeg": (),
    "milk thistle": (),
    "coconut aminos": (),
    "nutritional yeast": (),
    "cream of tartar": (),
    "creme de menthe": (),
    # grains that are not gluten grains
    "rice noodles": (),
    "glass noodles": (),
    "soba noodles": (("wheat", "may_contain"), ("gluten", "may_contain")),
    "rice vinegar": (),
    "quinoa": (),
    "millet": (),
    "sorghum": (),
    "amaranth": (),
    "teff": (),
    "polenta": (),
    "corn tortilla": (),
    "corn tortillas": (),
}

# Entries that may say less than a shorter entry inside them, as every
# MATERIAL_PHRASES entry may: the shorter word is part of the name ("butter
# beans"), or the whole product is reviewed ("soy sauce").
COMPLETE_TERMS: tuple[str, ...] = (
    "barley flour", "bean curd", "beer nuts", "butter beans", "cider vinegar",
    "icing sugar", "nut butter", "peanut flour",
    "soya flour", "plant based butter", "plant butter", "vegan butter",
    "vegan cheese", "monkey nut", "soy sauce", "fish sauce", "sea bass",
    "crab stick", "tree nut", "brazil nut", "pine nut", "cashew nut",
    "macadamia nut", "pecan nut", "pistachio nut", "hazel nut", "cob nut",
)

# --- declared free-from claims ----------------------------------------------
# "<claim> free" in an ingredient's own text is a DECLARED claim. We respect it
# by downgrading an inferred `contains` to `may_contain` — never to a clearance,
# because we did not verify the label. Under a strict profile the ingredient is
# still excluded; under a preference profile it passes with the claim shown.
FREE_FROM_CLAIMS: dict[str, tuple[str, ...]] = {
    "gluten": ("gluten", "wheat"),
    "wheat": ("wheat",),
    "dairy": ("milk",),
    "milk": ("milk",),
    "lactose": ("milk",),
    "egg": ("egg",),
    "nut": ("tree_nuts", "peanuts"),
    "nuts": ("tree_nuts", "peanuts"),
    "peanut": ("peanuts",),
    "soy": ("soybeans",),
    "soya": ("soybeans",),
    "sesame": ("sesame",),
    "fish": ("fish",),
    "shellfish": ("crustacean_shellfish", "molluscs"),
    "sulfite": ("sulfites",),
    "sulphite": ("sulfites",),
    "allergen": tuple(ALLERGENS),
}

# A "vegan" claim on a product is a declared claim about animal ingredients.
# Same treatment as a free-from claim: downgrade, never clear.
VEGAN_CLAIM_ALLERGENS: tuple[str, ...] = (
    "milk", "egg", "fish", "crustacean_shellfish", "molluscs",
)

# --- precaution and opacity --------------------------------------------------
# Anything after one of these markers is a PRECAUTIONARY statement: matches in
# that segment can only produce `may_contain`.
PRECAUTION_MARKERS: tuple[str, ...] = (
    "may contain", "may also contain", "might contain", "traces of",
    "trace of", "trace amounts", "produced in a facility",
    "made in a facility", "packed in a facility", "shared equipment",
    "manufactured on equipment", "processed in a plant", "not suitable for",
    "cannot guarantee",
)

# Composites whose composition we do not hold. Recognising the head word is NOT
# screening the product, so these force `unknown` for every allergen that has
# no stronger evidence. The hidden-allergen substitution case lives here.
OPAQUE_TERMS: tuple[str, ...] = (
    "sauce", "sauces", "seasoning", "seasoning blend", "spice blend",
    "spice mix", "curry paste", "curry powder", "marinade", "dressing",
    "gravy", "gravy granules", "bouillon", "stock cube", "stock cubes",
    "stock pot", "broth concentrate", "flavouring", "flavoring",
    "natural flavouring", "natural flavoring", "spread", "margarine",
    "shortening", "mix", "blend", "sprinkles", "icing", "frosting",
    "protein powder", "meal replacement", "energy bar", "cereal bar",
    "granola", "muesli", "ready meal", "pastry case", "puff pastry sheet",
    "vegan cheese", "vegan butter", "plant based butter", "plant butter",
    "meat substitute", "plant based mince", "veggie burger", "burger",
    "sausage", "sausages", "stock", "broth", "hot sauce", "bbq sauce",
    "barbecue sauce", "worcestershire", "liquid smoke", "bitters",
    # Named above for what they do contain; the rest of the recipe is not known.
    "fromage frais", "salad cream", "crabstick", "crabsticks", "scone",
    "scones", "crumpet", "crumpets", "teacake", "teacakes", "hot cross bun",
    "hot cross buns", "malt loaf", "yorkshire pudding", "yorkshire puddings",
    "black pudding", "hummous", "humous", "worcester sauce", "tempura",
    "gnocchi", "seafood", "fried chicken",
    # Products, and not the harmless words they are made of: dry roasted nuts are
    # often dusted with flour, and dry ginger is a drink.
    "overnight oats", "dry roasted", "dry ginger",
)

# Words that say something was done to the food or put round it, without saying
# with what. Alone, or inside an entry that is not a complete one, they leave
# every allergen not named `unknown`.
PROCESS_WORDS: tuple[str, ...] = (
    "fried", "battered", "breaded", "crumbed", "coated", "crispy", "stuffed",
    "filled", "filling", "topping", "glazed", "marinated", "pickled", "nuggets",
    "fingers", "bites", "balls", "bar", "roll", "pie", "bake", "dip", "style",
    "flavoured", "flavored",
)

# The same when they are the food ("mozzarella sticks", "peanut butter cups"),
# and only an amount when they measure it ("2 sticks butter", "1 cup rice").
# "Cinnamon stick" is in KNOWN_FREE.
FORM_OR_UNIT_WORDS: tuple[str, ...] = ("stick", "cup")

# The same, but only at the end of a name and spelled just so: a "steak slice",
# a "chicken cube", a "lemon drizzle", "rice thins", "potato skins". "Chicken
# slices" are chicken, and "beef cubes" are beef.
FORMS_AT_THE_END: tuple[str, ...] = ("slice", "cube", "chunk", "drizzle", "thins", "skins")

# A heading in front of the food it groups: "Nuts, almonds". Its `may_contain` is
# about unnamed ones, so it is dropped when one is named and none of
# UNNAMED_WORDS is there ("Nuts, mixed, with almonds").
HEADINGS: tuple[str, ...] = ("nut",)
UNNAMED_WORDS: tuple[str, ...] = ("mixed", "assorted", "mix", "selection", "other")

# Market names of single foods, by the allergen they are. Each is `contains`
# for that one, and like the opaque terms stays `unknown` for every other: these
# are sold smoked, tinned in sauce or breaded as often as plain, and nobody has
# reviewed what else is in them. Left out because the word is commonly something
# else: "dab" (of butter), "char", "drum", "spot", "sucker", "acorn" (squash).
MARKET_NAMES: dict[str, tuple[str, ...]] = {
    "fish": (
        "pilchard", "sprat", "coley", "saithe", "coalfish", "pollack",
        "whiting", "turbot", "skate", "ray wing", "swordfish", "dogfish",
        "huss", "john dory", "gurnard", "mullet", "brill", "flounder",
        "megrim", "ling", "bream", "barramundi", "basa", "pangasius",
        "river cobbler", "carp", "pike", "perch", "zander", "arctic char",
        "mahi mahi", "mahimahi", "grouper", "redfish", "sturgeon", "wahoo",
        "yellowtail", "kingfish", "hoki", "roughy", "escolar", "smelt", "shad",
        "bass", "bluefish", "blackfish", "butterfish", "catfish", "cusk",
        "croaker", "lingcod", "rockfish", "sablefish", "scrod", "tilefish",
        "whitefish", "flatfish", "burbot", "cisco", "milkfish", "pompano",
        "pout", "scup", "seatrout", "shark", "sheefish", "wolffish", "sunfish",
        "sheepshead", "bloater", "arbroath smokie", "rollmop", "gravlax",
        "gravadlax", "lox", "elver", "taramasalata", "taramosalata",
        "bombay duck", "patum peperium", "fishcake", "bacalao", "stockfish",
        "unagi", "ikura", "tobiko", "masago", "gefiltefish",
        "seafood stick",
    ),
    "crustacean_shellfish": ("crabmeat", "crawdad", "langouste", "barnacle"),
    "molluscs": (
        "cuttlefish", "conch", "limpet", "periwinkle", "geoduck", "queenie",
    ),
    "tree_nuts": (
        "cobnut", "cob nut", "hazel nut", "pine kernel", "pinoli", "pinon", "brazilnut", "beechnut",
        "hickorynut", "pilinut",
    ),
}

# Meat and poultry. Also KNOWN_FREE, but not beside another food: see DISH_NEUTRAL.
MEAT: tuple[str, ...] = (
    "chicken", "chicken breast", "chicken breasts", "chicken thigh",
    "chicken thighs", "chicken wings", "whole chicken", "beef", "beef mince",
    "minced beef", "ground beef", "steak", "braising steak", "brisket",
    "pork", "pork belly", "pork chop", "pork chops", "pork mince", "bacon",
    "pancetta", "ham", "gammon", "lamb", "lamb mince", "leg of lamb", "mutton",
    "turkey", "turkey mince", "duck", "duck breast", "goose", "venison",
    "rabbit", "chorizo", "prosciutto", "guanciale", "ox cheek", "oxtail",
    "liver", "kidney", "mince",
)

# Meat or fish named with another food is a dish ("lemon chicken", "beef and
# broccoli"), and a dish has a sauce or coating nobody mentioned. These do not
# make one: what plain meat or fish is packed or cooked in.
DISH_NEUTRAL: tuple[str, ...] = (
    "water", "cold water", "salt", "sea salt", "table salt", "olive oil",
    "extra virgin olive oil", "sunflower oil", "rapeseed oil", "canola oil",
)

# Recognised and carrying no allergen we know of. Needed so that a plain,
# fully-recognised recipe can reach `no_known_ingredient_identified` instead of
# every ingredient reading as unknown. Deliberately conservative: a single-
# ingredient whole food, or a compound already covered by MATERIAL_PHRASES.
KNOWN_FREE: tuple[str, ...] = (
    # vegetables and fruit
    "onion", "onions", "red onion", "white onion", "spring onion",
    "green onion", "scallion", "scallions", "shallot", "shallots", "garlic",
    "ginger", "potato", "potatoes", "sweet potato", "sweet potatoes",
    "tomato", "tomatoes", "cherry tomatoes", "tinned tomatoes",
    "chopped tomatoes", "tomato puree", "tomato paste", "passata", "carrot",
    "carrots", "celery", "celeriac", "pepper", "peppers", "red pepper",
    "green pepper", "yellow pepper", "bell pepper", "chilli", "chillies",
    "chili", "jalapeno", "mushroom", "mushrooms", "spinach", "kale",
    "cabbage", "broccoli", "cauliflower", "courgette", "courgettes",
    "zucchini", "cucumber", "lettuce", "rocket", "arugula", "watercress",
    "leek", "leeks", "parsnip", "parsnips", "turnip", "swede", "beetroot",
    "pumpkin", "squash", "green beans", "runner beans", "peas", "sugar snap peas",
    "mangetout", "sweetcorn", "sweet corn", "corn", "corn on the cob",
    "asparagus", "artichoke", "fennel", "radish", "radishes", "pak choi",
    "bok choy", "avocado", "olive", "olives", "caper", "capers", "samphire",
    "lemon", "lemons", "lemon juice", "lemon zest", "lime", "limes",
    "lime juice", "orange", "oranges", "orange juice", "apple", "apples",
    "pear", "pears", "banana", "bananas", "strawberry", "strawberries",
    "raspberry", "raspberries", "blueberry", "blueberries", "blackberry",
    "blackberries", "cherry", "cherries", "grape", "grapes", "peach",
    "peaches", "nectarine", "plum", "plums", "mango", "pineapple",
    "watermelon", "melon", "kiwi", "pomegranate", "fig", "figs", "date",
    "dates", "raisin", "raisins", "sultana", "sultanas", "currants",
    "cranberry", "cranberries", "rhubarb",
    *MEAT,
    # grains, pulses, seeds
    "rice", "white rice", "brown rice", "basmati rice", "jasmine rice",
    "arborio rice", "risotto rice", "wild rice", "lentil", "lentils",
    "red lentils", "green lentils", "puy lentils", "chickpea", "chickpeas",
    "black beans", "kidney beans", "cannellini beans", "butter beans",
    "borlotti beans", "haricot beans", "broad beans", "split peas",
    "sunflower seeds", "pumpkin seeds", "poppy seeds", "chia seeds",
    "flaxseed", "linseed", "hemp seeds", "nigella seeds",
    # fats, seasonings, baking, drinks
    "olive oil", "extra virgin olive oil", "rapeseed oil", "canola oil",
    "sunflower oil", "avocado oil", "salt", "sea salt",
    "table salt", "black pepper", "white pepper", "paprika", "smoked paprika",
    "cumin", "coriander", "cilantro", "turmeric", "cinnamon", "cardamom",
    "cloves", "star anise", "fennel seeds", "mustard seeds", "mustard",
    "dijon mustard", "wholegrain mustard", "bay leaf", "bay leaves",
    "parsley", "basil", "thyme", "rosemary", "oregano", "sage", "mint",
    "dill", "tarragon", "chives", "saffron", "vanilla", "vanilla extract",
    "sugar", "caster sugar", "granulated sugar", "brown sugar",
    "icing sugar", "honey", "maple syrup", "golden syrup", "treacle",
    "molasses", "agave syrup", "baking soda", "bicarbonate of soda",
    "yeast", "dried yeast", "cocoa", "cocoa powder", "cacao",
    "beef tomato", "beef tomatoes",
    "ice cube", "sugar cube", "cinnamon stick", "celery stick", "carrot stick", "cucumber stick",
    "water", "cold water", "boiling water", "ice", "vinegar",
    "white wine vinegar", "red wine vinegar", "cider vinegar",
    "apple cider vinegar", "tea", "green tea", "coffee", "espresso",
)
