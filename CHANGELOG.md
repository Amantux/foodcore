# Changelog

What a host app will notice. Rule and dataset-schema history is in the README.

## 0.4.0 (2026-12-29)

Everything since `v0.3.2`. Minor rather than patch: volume conversions that
answered with silent US numbers before now name their region or ask (#65).

### Answers that change

- **A bare cup, pint, quart or gallon is never silently read as US.**
  `convert` and `convert_text` used to answer "1 pint" with 473.176 mL stamped
  with the 1959 yard-and-pound citation — true for the pound, silent about
  pints, and naming no region. An Imperial kitchen reading that as its own pint
  is a 20% silent error, so the region is now pinned or asked for, on the
  `qualifier_required` precedent. In priority order: a qualified unit string
  ("metric cup", "us legal cup", "imperial pint") names its own region; the new
  `region=` hint pins every bare region-sensitive unit in the call; a food with
  published volume rows pins US customary, because those rows were read in the
  region that published them; and when nothing pins it, the call returns
  `region_required`, naming every figure on the table and offering the regions
  that define every unit in the call as choices (`kind="region"`). Re-ask
  through the same entry point with the tapped option's `value` as `region=`.
- **Which callers' answers change: every host doing a bare cup/pint/quart/gallon
  volume conversion with no food pin now refuses-with-options instead of
  returning US numbers.** Foods with published or curated rows are unaffected in
  value: "1 cup flour" still answers 125 g from its USDA row, and a household
  default ("1 cup rice") pins US customary the same, because every cup weight in
  `household_v1` points at a USDA FDC row. **Edibl** (regional grocery labels)
  and **myMeal** (regional recipes) — host apps in their own repos, simulated by
  `foodcore.test_contract` — each adopt with one line: pass `region=` once per
  regional context (label market / recipe origin) and render `region_required`
  options as a choice. Edibl gets region-correct label conversions, myMeal
  region-correct recipe conversions, and both stop shipping silently-US numbers
  to metric and Imperial households.
- **Volume answers name their region in provenance.** A same-dimension volume
  answer's `source_id` leads with the region definition its figure is read in
  (`metric-cooking-cup:metric cup->ml`, `21-cfr-101-9:us legal cup->ml`); a
  figure read through a published row names the row and the region beside it
  (`168894#83944+metric-cooking-cup`). A direct published-row answer carries no
  region segment — grams come from the row itself, exactly as before. Mass,
  identity and region-neutral pairs keep byte-identical ids.
- **A metric pint or an Imperial cup is refused plainly, never approximated.**
  No metric pint exists and no Imperial cup, so those spellings stay
  unparseable, and `region="metric"` with "pint" is a `region_conflict` refusal
  — never a silent fallback to a neighbour's value. A region outside the closed
  vocabulary is `unknown_region`, naming the four valid keys.

### Added

- **Region-qualified volume keys beside the unchanged bare US keys**: "us cup",
  "us legal cup" (240 mL, 21 CFR 101.9), "metric cup" (250 mL), "us pint",
  "imperial pint", "us quart", "imperial quart", "us gallon", "imperial
  gallon". Every figure carries its exact anchor and cited source as data next
  to the number, and the tests re-derive every anchor in exact arithmetic. The
  closed region vocabulary (`REGIONS`, `REGION_LABELS`, `UNIT_REGIONS`) lives in
  `units.py`, and `convert_text` parses the qualified spellings ("2 us legal
  cups") through the existing normaliser.
- **`region=` on `convert()` and `convert_text()`**, the `region_required`,
  `region_conflict` and `unknown_region` refusal reasons, and the `"region"`
  re-ask kind.
- **`docs/units.md`**: the region policy — the sourced table with each figure's
  anchor and citation, the resolution priority, the source-pin rule, and the
  one-line adoption for each host app.

### Not in this release

- The host apps adopt `region=` in their own repos; until they do, their bare
  cup/pint/quart/gallon conversions with no food pin refuse with options rather
  than answering. A household's own measurement winning over the published
  region is backlog #67.

## 0.3.2 (2026-12-26)

### Allergens and diets

- **Safety: punctuation no longer joins two foods into one.** "1 cup rice, milk"
  was read as rice milk and "butter, beans" as butter beans, so milk was reported
  as nothing found. The same went for "coconut, oil", "chickpeas, flour" and any
  listed name, with a comma, "&", "/", a bracket, a tab, two spaces or a new line in it:
  only a space, an apostrophe or a tight hyphen may stand inside a name. USDA writes
  one food that way too, so the line is now `unknown` for whatever is not named,
  and says "may be one food or more than one". Names in the other order ("milk,
  coconut") and notes after a name ("rice milk, unsweetened") keep their answers.
  No verdict got weaker. **Screen stored recipes again** if a clear answer is kept.

- **Safety: "200 grams flour" is wheat flour.** It was read as gram flour, which is
  chickpea, and was clear of wheat and gluten. After an amount, or written "grams",
  it is the unit. "Gram flour" and "200 g gram flour" are still chickpea flour, and
  where it could be either ("a gram flour") the line is `unknown`. "2 glasses
  noodles" had the same fault.
- **A word in front no longer breaks up a longer name.** "Dried egg noodles" and
  "fried fish sticks" were only possibly wheat, and "wild rice cracker" was clear
  of soy: "dried egg" and "wild rice" were matched first.
- **Ordinary notes no longer leave a line "not fully read".** "Plus" was on the
  list of harmless words but looked up as "plu"; lengthways and this had
  the same fault. Added: at, temp, least, packed, firmly, loosely,
  lightly, heaped, inch, chunks, removed, stems, dry, patted, frying, greasing,
  dusting, squeezed, soaked, overnight, shaken, well, picked, finish, adjust and
  rough; and, only as whole phrases, "zest and juice", "juice and zest", "leaves
  only", "leaves picked", "trimmings removed" and "see note". These lines go from `unknown` to nothing
  found; nothing that was `contains` or `may_contain` changed.
- **Where such a word is part of the food, the line stays `unknown`**: overnight
  oats, dry roasted nuts, dry ginger, meat or fish chunks ("chicken, cut into
  chunks" is read), a name ending in "chunk", and "dry mango" or "mango, dried",
  because dried mango may contain sulfites. "Trimmings" are read after a fish
  only. "Scraps", "for the sauce" and "for the topping" stay `unknown` too.

- **Dried fruit by name may contain sulfites**, as "dried fruit", dried mango and
  dried apricots already did: apple, pear, banana, peach, nectarine, plum, grape,
  fig, pineapple, cherry, kiwi, melon and the berries. So may raisins, sultanas,
  currants, and dried and desiccated coconut. Sources are in the rules.

Rule versions: `allergens/2026.12.2`, `dietary/2026.12.2`, `text/2026.12.1`.

## 0.3.1 (2026-12-26)

British and other everyday names. No weight changes for a food you already
store by key.

### Names

- **British words find USDA's foods** in `resolve_food`, `search_foods` and
  `convert_text`: courgette, aubergine, prawns, soya, rocket, beetroot, broad
  beans, butter beans, haricot beans, mangetout, sweetcorn, gherkins, linseed,
  monkey nuts, rapeseed oil, wholemeal, tinned, and minced beef or beef mince
  (any meat). Only that word is translated. The rest of the name must still
  match, and a confident match says so in `convention`.
- **Newly confident**: semi-skimmed milk (USDA's 2% row, the nearest to 1.7%),
  skimmed and skim milk, self-raising flour, single cream, rocket, soya sauce,
  rapeseed oil, potato crisps, black pudding, bicarb, fresh coriander, strong
  white bread flour, and rice milk.
- **Cornflour is no longer confident.** It is cornstarch in Britain and a milled
  grain elsewhere, so both are offered, cornstarch first. "1 cup cornflour" still
  converts with `convert_text`. **A host that converts only confident names, as
  Edibl does, stops converting cornflour** until a person picks the food.
- **Words that name several foods offer the likely ones first**, never as a
  confident match: biscuit, chips, pudding, swede, coriander, mince, porridge,
  chilli powder, gammon, bacon, bread, white and brown bread, chopped and canned
  tomatoes, chicken breast, ground beef, salmon, apples, baked beans, chickpeas.
- **"Beef bacon" is no longer "Bacon and beef sticks".** It offers beef breakfast
  strips.
- **A row containing a food you did not name is offered, not confident.** "Ham
  roll" matched "Ham and cheese loaf or roll", "vermicelli" the soy noodle,
  "cherry yogurt" a soy yogurt, "chocolate spread" the hazelnut one, and
  "meatloaf" and "bacon bits" the meatless ones. "Pulled pork" (USDA's is in
  barbecue sauce), "yellow rice" and "granola bar" stop being confident too.
- **Rolled and porridge oats, crisps, sultanas and treacle** have a usual meaning
  only: offered, not confident, and `convert_text` uses it.
- **A plant milk, cream, butter, cheese or yogurt is never offered a dairy food**,
  for any plant in the dataset. "Rice milk" used to list rice puddings made with
  whole milk, and "pea milk" a soup made with milk.
- **"X free", "free from X", "no X" and "without X" are read as claims.** A food
  naming X is not offered unless its own name makes the claim. "Milk free chocolate" used to find "fat free" milk, and "meat free ham" a
  96% fat free ham. Often nothing is left to offer.
- **"Meatballs" is not confident**: USDA's only plain row is a frozen one.
- **`search_foods` order changed.** The reviewed foods for a listed word come
  first, then names containing the text. If there are none, or the word is
  British, names with all its words in any order follow. Text with a comma is
  matched as written, as before.
- **Text over 500 characters finds nothing**, at once, in `search_foods` and
  `resolve_food`. More than about 1,000 words used to raise `DatasetError`. So
  does text with a broken character, which used to raise `UnicodeEncodeError`.

### Allergens and diets

Every change is stricter: no verdict got weaker over the 50,035 phrases compared.

**FoodCore does not check mustard, celery or lupin.** They must be declared in the
UK and EU, and no answer here says anything about them, "nothing found" included.

Seven rules, because "nothing found" was said about words that had been skipped:

- **A longer entry never says less than a shorter one inside it.** "Fresh pasta"
  was listed for its egg and so lost the wheat of "pasta". The exceptions, such as
  "butter beans" and "soy sauce", are listed.
- **Words for coating, filling or assembling are no longer skipped**: fried,
  battered, breaded, crispy, stuffed, filled, glazed, marinated, pickled, nuggets,
  fingers, bites, balls, bar, roll, pie, bake, dip, style, flavoured, and stick or
  cup when it is the food and not the measure. Allergens the name does not give
  are `unknown`.
- **Meat or fish named with another food is a dish**, so the same applies to
  "lemon chicken" and "beef and broccoli". Plain ingredients keep their answers.
  Of 633 ingredient names, five are newly `unknown`: fish stock and hoisin,
  oyster, teriyaki and Worcestershire sauce.

- **The same for slice, cube, drizzle, thins and skins at the end of a name**:
  "steak slice" and "vanilla slice" are pastries. "2 slices ham", "chicken slices"
  and "1 slice lemon" keep their answers; "lemon slice" is `unknown`.
- **A line that names no food is `unknown`**: "100 g", "2 cups", "½".
- **Text the screen cannot read is `unknown`**: broken characters, any letters
  that are not Latin, and a food emoji ("rice 🍚"). "牛奶" and "молоко" (milk) were
  reported as nothing found. ™, ® and plain decoration are still ignored.
- **Only a claim about an allergen lowers `contains` to `may_contain`.** "Eggs,
  free range" and "milk free from hormones" were read as egg-free and milk-free.
  Nor does a claim lower the food it names: "lactose free milk" and "egg free
  eggs" are `contains`.

And the entries:

- **Now `contains`**: wheat in egg noodles and custard creams; egg in lemon, lime
  and orange curd.
- **Now `may_contain`**: crustaceans in crab sticks, wheat in scampi.
- **Common foods whose allergen is not in the name** were reported as nothing
  found for it.
  - Now `contains`: milk in half and half, hollandaise, brioche, nutella,
    frangipane, pesto, peanut butter cups and Caesar dressing; egg in brioche, macaroons, amaretti, nougat,
    frangipane, crème anglaise, crème pâtissière, banana, pumpkin and
    zucchini bread and Caesar dressing; wheat in béchamel, mornay sauce, crème pâtissière, baklava, burger
    buns, fresh pasta, rye bread, chicken fried steak, mini cheddars, fish sticks,
    ginger nuts, shoyu and ponzu; soy in nutella; crustaceans and molluscs in XO
    sauce.
  - Now `may_contain`: milk in roux, naan, pastry, pie crust, biscuits, garlic
    bread, garlic baguette and ciabatta, corn, banana, pumpkin and zucchini bread, praline, gianduja, baklava, lasagne,
    frittata, digestive biscuits, chicken fried steak, lobster bisque and
    gentleman's relish; egg in custard, ice cream, marzipan, lasagne, corn bread,
    fried rice, tagliatelle, chicken fried steak, crab sticks and surimi; wheat in
    fried chicken, fish, seafood, onions and mozzarella, mozzarella and cheese
    sticks, cauliflower cheese, surimi, crab sticks, satay, oyster sauce, falafel,
    miso, cream of mushroom, tomato, chicken and celery, oats, oat milk and flour, lobster bisque, furikake and fried rice; gluten
    in pickled onions, plant milk and Worcestershire sauce; soy in chocolate,
    satay, oyster sauce, XO sauce, surimi, crab sticks, rice crackers, plant milk,
    furikake and fried rice; fish in furikake, ponzu and XO sauce; tree nuts in
    butter chicken and plant milk; peanuts in unnamed, chopped and mixed nuts, nut
    oil, nut milk and nut butter (not in "Nuts, almonds", where the nut is named); sesame in hoisin sauce; sulfites in wine vinegar,
    pickled onions, bottled lemon juice, dried mango and molasses.
- **Fish, shellfish and nuts by their market names** now `contains` that one
  allergen, were `unknown`, and stay `unknown` for the others: 89 names of fish
  (pilchards, sprats, coley, whiting, turbot, skate, swordfish, bass and so on),
  crabmeat, crawdads, cuttlefish, conch, periwinkles, limpets, cobnuts, pine
  kernels, brazilnuts. They also count as fish or shellfish for diets.
- **Seafood** may be fish, crustaceans or molluscs. **Tempura and gnocchi**
  contain wheat; the rest of the recipe stays `unknown`.
- **Were `unknown`, now named**: wheat in scones, crumpets, teacakes, hot cross
  buns and malt loaf; wheat, egg and milk in Yorkshire pudding; egg in salad
  cream; milk in fromage frais; sesame in hummous and humous; fish, and possibly
  crustaceans, in crabsticks; possibly wheat and gluten in black pudding. Their
  other allergens stay `unknown`.
- **No longer passed as vegan or vegetarian**: winkles, mollusk, cuttlefish ink,
  nuoc mam, bottarga, garum, colatura, gentleman's relish.
- **Flagged for keto and low-carb** like their American names: self-raising flour,
  wholemeal flour, porridge oats, treacle.

Rule versions: `household/2026.12.2`, `allergens/2026.12.1`, `dietary/2026.12.1`.
`RULE_EPOCH` stays 2.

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
