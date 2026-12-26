# Changelog

What a host app will notice. Rule and dataset-schema history is in the README.

## 0.3.0 (2026-12-26)

Everything since `v0.2.4`. Minor rather than patch: some conversions and name
matches that answered before now refuse, and some weights move.

### Answers that change

- **A cup that is only published prepared is refused by `convert` too.** Celery,
  raw peppers, parsley and 27 other foods used to get a figure scaled from another
  measure. They now return `qualifier_required` with the choices, as
  `portion_grams` always did, and so does the same question asked from grams.
  Pass `qualifier=` to answer. The 30 are listed at the end of this section.
- **Powdered sugar and whipping cream answer as bought, and say so.** A cup is
  unsifted (120 g) and fluid (238 g; light whipping cream 239 g). `portion_grams`
  used to refuse these; `convert` used to answer them as `calculated`. Every unit
  is now `inferred`, confidence 0.6, with `?assumed=unsifted` in its `source_id`,
  except the two USDA publishes with no state: a teaspoon of the sugar and a
  tablespoon of the cream. "Sifted powdered sugar" and "whipped heavy cream" get
  their own weights.
  **A host that refuses `inferred` loses answers it gives today.** Edibl is one:
  for powdered sugar (every volume but the teaspoon) and for products stored as
  heavy or light whipping cream (every volume but the tablespoon) it returns
  nothing until it accepts answers marked `?assumed=`.
- **Weights come from the nearest measure.** A teaspoon is scaled from the
  tablespoon, not the cup: grated parmesan is 1.67 g, not 2.08 g. Most changes
  are under 5%. Millilitres, litres and fluid ounces change only for the two
  creams (under 1%) and Butterfinger.
- **A pack or a shape is not a preparation.** "Tsp or 1 packet" of mustard is a
  teaspoon (5 g), and a pint of raspberries or strawberries "as purchased" is a
  pint (312 g, 357 g). The dry mix that makes half a cup of pudding or gelatin is
  no longer offered as a kind of cup.
- **`resolve_food` needs evidence even for a lone candidate.** "Dried onions" is
  no longer potato chips and "whole oats" no longer a breakfast cereal. Both come
  back as unconfident candidates. **Some correct names now need confirming too**,
  with the right food still the first candidate. Mostly they are a variety
  without its food ("romaine", where "romaine lettuce" is confident); the ones
  found are listed at the end of this section.
- **`resolve_food` knows cooking words.** "Flour", "milk", "heavy cream" and
  about 85 others now name their usual food there, not only in `convert_text`.
  Most used to be refusals. `FoodMatch.convention` says what was assumed, and is
  empty for an ordinary match. The list wins over the matcher: vegetable oil, soy
  sauce, hazelnuts and potato chips each named an unusual product before.
- **A usual meaning is not an identity.** "Rice", "oats", "lentils" and "quinoa"
  may be cooked; "oil", "cream" and "yogurt" may be another kind. `resolve_food`
  offers the usual row first and is not confident, as before; `convert_text`
  answers them. **"Red lentils", "pink lentils" and "split green peas" were
  confident and no longer are**, for the same reason. In `convert_text` they are
  now `inferred` at 0.6 instead of `calculated` at 0.9.
- **A meat is not answered with another.** "Canned pork sausage" no longer
  matches one of chicken, beef and pork, nor "frozen chicken thighs" breaded ones.
- **27 phrases are never confident**, because the match was another food:
  "boiled chicken" (chicken feet), "dried milk" (buttermilk), "ground sausage"
  (chorizo) and others in `REFUSED_NAMES`.
- **New cooking words**: shredded cheddar, cake flour, dry yeast, condensed milk,
  tomato paste, crushed tomatoes, dehydrated onions, scallions, green onions,
  fresh dill, kimchi, ghee, cumin, raw cashews and others. "Cheddar" now points
  at a row with cup weights, so a cup asks shredded, diced or melted.
- `rule_version(...)` now ends in `/2`. Nutrition, allergen and dietary results
  are unchanged; the wording of explanations is not, see below.

**Foods that lost a derived weight.** By cup: white chocolate; low-sodium
parmesan; boiled white mushrooms (with and without salt); raw ginger root; boiled
carrots (both); raw celery; green onion tops; sweet peppers (red raw, green raw,
red boiled with and without salt, green boiled with salt); black walnuts; fresh
parsley; blanched almonds; dry-roasted cashews; dried egg (whole, whole
stabilized, white, white powder, yolk); hard-boiled egg; roasted chicken; stewed
chicken; soy flour (low-fat, full-fat raw). By tablespoon: boiled onions (with and
without salt).

**Correct names that now need confirming**, found by reading 30 modifiers on 633
names and most single words of the food names. The list is not complete.

- Vegetables, fruit and herbs: romaine, iceberg, wakame, laver, chanterelle,
  enoki, maitake, morel, ancho, pasilla, serrano, fuji, gala, granny smith, golden
  delicious, red delicious, bartlett, bosc, medjool, deglet noor, red or green
  lettuce, red or green pears, green olives, anise, fenugreek, chia, raw or canned
  jalapeno, raw scallions, raw ginger, raw cilantro, canned zucchini, dried
  shallots, leeks, chives, dill and coriander.
- Meat, fish and egg: chorizo, beef jerky, knockwurst, corned beef hash, suet,
  bacon grease, caviar, fish sticks, tuna salad, raw or canned anchovies, boiled
  eggs, salted egg yolk.
- Dairy: whole or dried buttermilk, whole ricotta, cotija, asadero.
- Nuts, grains and baking: raw pistachios, roasted hazelnuts, salted almonds,
  dried sunflower or pumpkin seeds, raw or roasted tahini, toasted coconut,
  sweetened shredded coconut, toasted wheat germ, cooked buckwheat, white cake
  flour, unsalted crackers.
- Other: grapeseed, balsamic, turbinado, stevia, grenadine, cream soda, banana
  chips, bagel chips, merlot and other grape varieties, canned lemon juice,
  unsweetened lime juice, whole cranberry sauce.

### Added

- Refusals carry their choices as data: `Unresolved.options`, a tuple of
  `ReaskOption`. Send a choice back with `qualifier=`, `size=` or `food_key=`.
- `check_dataset()` and `foodcore check` validate a dataset file.
- `FoodMatch.convention`.
- `foodcore.test_contract`: contract tests a host can run on its pinned version.

### Changed

- `Unresolved.detail` and the `describe()` / `explain()` / `reasons()` text of
  allergen and dietary results are plain sentences: `Peanuts: contains. The
  ingredient "3 tbsp peanut butter" contains peanut butter.` Rule ids, versions,
  notes and scores are in the data fields only. `explain()` names at most three
  ingredients and `reasons()` one, then a count; each is cut at 80 characters.
- `Provenance` refuses a `version` or `source_id` over 128 characters or with
  control characters. Ids the engine composes itself are shortened to a digest
  instead of raising (#55).
- **Custom exclusions can now raise `ValueError`**, where any input was accepted
  before: more than 32 distinct terms, a term over 64 characters, a term with a
  control character, or a custom diet key that is not `[a-z0-9_-]{1,32}` ("My
  Diet" is refused). Check a user's list before passing it. A custom ruleset's
  version carries a digest rather than the user's words.
- A dataset file whose tables do not match its declared schema is refused when it
  is opened, not at the first lookup.

### Fixed

- Converting a package with no label to a volume raised; it now answers (#55).

### Not in this release

- The food-diary modules, and the `test` console script that shadowed the system
  `test` command, were on `main` between releases and were removed before this one
  (#54, #55). `v0.2.4` had neither.
