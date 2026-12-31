# foodcore

Shared food reference logic for **myMeal** and **Edibl**: unit conversion, USDA
portion weights, nutrition arithmetic, allergen and dietary rules — where every
answer either carries its provenance or says, explicitly, that it does not know.

It is a **library**, not a service. No container, no database server, no HTTP
port, no Home Assistant add-on. A host app installs the package and calls it
in-process.

```python
import foodcore

dataset = foodcore.load_dataset("/config/mymeal/foodcore.sqlite")
outcome = dataset.portion_grams("usda:168894", "cup",
                                version=foodcore.rule_version("convert"))

if outcome.resolved:
    print(outcome.value, outcome.unit)        # 125.0 g
    print(outcome.provenance.to_dict())       # source, method, licence, confidence…
else:
    print(outcome.reason, outcome.detail)     # "no_portion_data", "…give a weight"
```

When the refusal is a *say which* one, the choices come back as data too: the
host renders the labels, the user taps one, and the **same call** re-asks with
its `value` — the refusal's answer is one keyword argument away.

```python
ask = dataset.portion_grams("usda:170000", "cup",
                            version=foodcore.rule_version("convert"))
# Unresolved(reason="qualifier_required",
#            detail="Onions, raw publishes 'cup' only as chopped, sliced — …",
#            options=(ReaskOption("qualifier", "chopped", "chopped"),
#                     ReaskOption("qualifier", "sliced", "sliced")))

opt = ask.options[0]                          # the host displays opt.label …
answer = dataset.portion_grams("usda:170000", "cup",
                               version=foodcore.rule_version("convert"),
                               qualifier=opt.value)  # … and sends back opt.value
# Resolved(160.0, "g", provenance=…) — the same provenance contract as any
# direct answer; answering a refusal's own question loses nothing
```

An ambiguous food name loops the same way, except the option `value` is the
food **key**, so no refusal prose is ever parsed — and `convert_text` takes
the key straight back:

```python
from foodcore import convert

got = convert.convert_text("1 cup grain", "g", dataset=dataset)
# Unresolved(reason="ambiguous_food", options=(
#     ReaskOption("food", "Rye grain",     "usda:168884"),
#     ReaskOption("food", "Sorghum grain", "usda:169716"), …))

answer = convert.convert_text("1 cup grain", "g", dataset=dataset,
                              food_key=got.options[0].value)  # the value IS the key
# Resolved(169.0, "g", provenance=…) — the same answer the engine gives at
# the record level:
#   convert.convert(1, "cup", "g",
#                   food=dataset.food_record(got.options[0].value),
#                   dataset=dataset)   # 169.0 g
```

**Scope and backlog:** [`docs/ROADMAP.md`](docs/ROADMAP.md) says what belongs
here, what does not (the food diary is parked), and what is wanted next. Read it
before proposing a feature.

## The one rule

**Every engine returns `Resolved` or `Unresolved`. Never `None`, and never `0`
standing in for unknown.**

"Zero grams of fat" and "we don't know the fat content" are different facts.
Conflating them is how a nutrition panel quietly lies and how an allergen filter
calls an unknown food safe, and preventing that is why this package exists.
`Unresolved` is a legitimate answer, not an error: it carries a machine-readable
`reason` your code can branch on, a one-sentence `detail` you can show a user,
and — when a choice would fix it — the choices themselves as data in `options`,
each `value` the exact argument to re-ask with.

```python
from foodcore import Provenance, Resolved, Unresolved

Resolved(value=125.0, unit="g", provenance=Provenance(
    source="usda",          # usda | off | foodon | internal
    source_id="168894",     # FDC id, GTIN, rule id — empty for internal defaults
    retrieved="2025-04-01", # ISO date of the dataset snapshot
    method="measured",      # measured | declared | calculated | inferred | estimated
    version="convert/2",    # which rule produced this
    confidence=0.95,        # 0.0–1.0
    license="CC0-1.0",      # CC0-1.0 | ODbL-1.0 | CC-BY-4.0 | internal
))

Unresolved(reason="no_portion_data",
           detail="No weight for 'can' of canned tomatoes; give a weight or a volume.")
```

`source`, `method` and `license` are **closed vocabularies** — constructing a
`Provenance` with a value outside them raises `VocabularyError`, so a typo can
never be stored and later mistaken for evidence. Both classes are frozen and
have `to_dict()`, whose `"status"` key (`"resolved"` / `"unresolved"`) is the
discriminator to serialise and branch on.

`source_id` and `version` are bounded — at most 128 characters, no control
characters — and constructing a `Provenance` outside that raises `ValueError`.
That rule is for values you pass in. An id the engines put together themselves
(`168894#p1`, `calc(usda:1,usda:2)`, a package's label) is cited verbatim when
it fits and as `<kind>(<count>:<digest>)` — `row(2:74e500084969)` — when it
would not, so a long id in your data never turns an answer into an exception.

`license` matters downstream: USDA is CC0 (no duties), Open Food Facts is ODbL
(attribution and share-alike). The licence travels with the value because a host
app cannot work out its obligations from an aggregate number.

## What the allergen screen does not check

**Mustard, celery and lupin are not checked.** All three must be declared in the
UK and EU. No verdict covers them, so "no known ingredient identified" says
nothing about them, and an app used there must tell people so. The allergens that
are checked are the nine US majors, gluten, sulfites and molluscs.

**"Lactose" is treated as milk**, so lactose-free milk reads `contains` milk.

## Installing

```bash
pip install "foodcore @ git+https://github.com/Amantux/foodcore.git@v0.3.0"
pip install .                   # from this checkout
```

Zero runtime dependencies, and that is a hard rule rather than a current
accident: this installs into two host apps, so anything added here is added to
both. The package uses only the standard library (`sqlite3`, `csv`, `json`).

> **Import it as `foodcore`, never as `app`.** The source directory is named
> `app/` for historical reasons and `pyproject.toml` installs it as `foodcore`;
> both host apps already have their own top-level `app` package. Importing both
> names loads every module twice and yields two incompatible `Provenance`
> classes.

## Public API

Everything else is private and may change without notice.

| Name | What it is |
|---|---|
| `Provenance`, `Resolved`, `Unresolved`, `ReaskOption`, `Outcome` | the contract above. `Outcome = Resolved \| Unresolved` is the return type to annotate. An `Unresolved` may carry `options`: the published choices as a tuple of `ReaskOption(kind, label, value)`, each `value` the exact argument to pass back to re-ask (`kind` is `"qualifier"`, `"size"`, `"food"`, or `"region"`) |
| `VocabularyError`, `SOURCES`, `METHODS`, `LICENSES` | the closed vocabularies and the error raised on a violation |
| `load_dataset(path=None, *, allow_minimal=True)` | open the reference dataset (see below) |
| `Dataset` | the **one** reference dataset (see below). `portion_grams(food_key, measure, *, version, qualifier=None, size=None)`, `nutrient_per_100g(food_key, nutrient, *, version)` → `Outcome`; `food_record(key)`, `food_by_source_id(id)` → `FoodRecord` or None; `resolve_food(text)` → `FoodMatch`; `search_foods(text, limit)` → `[FoodRow]`; `food(key)` → `FoodRow`; `provenance_for(...)`, `retrieved_for(provider)`; `sources` → `(SourceRecord, …)`; `is_minimal`, `path`, `schema_version` |
| `Dataset.nutrient_for_portion(food_key, measure, nutrient, *, version, qualifier=None, size=None)` | how much of `<nutrient>` is in one described portion? → `Outcome`: `portion_grams` × `nutrient_per_100g` ÷ 100 in one call, cited to both rows; a refusal from either lookup comes back unchanged (example below) |
| `FoodRow` | `key`, `name`, `provider`, `source_id` — a **candidate**, without measurements. What `search_foods` returns |
| `FoodRecord` | a food **with** its `portions` and `nutrients`, plus `head` / `tokens` / `states` and the selection helpers `portion(measure, size=None, *, qualifier=None)`, `sized_portions`, `qualified_portions`, `volume_portion`. What the engines take |
| `Portion` | one measured portion: `measure`, `size`, `qualifier`, `amount`, `gram_weight`, `grams_per_unit`, `method`, `confidence`, `source_id`, `raw_text` |
| `FoodMatch` | `query`, `confident`, `convention`, `candidates` → `((FoodRecord, score), …)`, `food` (None unless confident), `describe(limit)` |
| `SourceRecord` | one dataset snapshot as **plain frozen data**: provider, dataset version, retrieved date, licence, record count, notes. `to_dict()` / `from_dict()`, and `provenance(...)` to mint a `Provenance` that cannot disagree with the snapshot it came from |
| `build_dataset(out_path, *, sources, foods, portions, nutrients)` | write a dataset file (used by the CLI, tests, and any host with a source foodcore has no adapter for). Returns row counts **counted from the finished file**, so rows that collapsed on a primary key are reported as one — compare them against what you passed in. Raises `DatasetError` for a bad destination, `ValueError` for a bad row |
| `check_dataset(path=None)`, `Finding` | validate a dataset file: one `Finding(rule_id, detail)` per problem, empty when clean. The `check` command prints the same list |
| `rule_version(kind)`, `RULE_EPOCH`, `__version__`, `DATASET_SCHEMA_VERSION` | versioning (see below) |
| `foodcore.convert`, `.nutrition`, `.allergens`, `.dietary` | the engines, imported lazily so `import foodcore` works without them |

From the engines and rules, these names are public. Edibl or myMeal calls each of
them, and `foodcore.test_contract` calls each one too:

| Module | Public names |
|---|---|
| `foodcore.convert` | `convert`, `convert_text`, `PackageSize` |
| `foodcore.rules.household_v1` | `household_source_id` |
| `foodcore.nutrition` | `compute_recipe`, `RecipeInput`, `RecipeLine`, `RecipeNutrition`, `Composition`, `NutrientAmount`, `NUTRIENTS`, `ALGORITHM_VERSION`, `BASIS_COOKED`, `BASIS_UNSPECIFIED`, `weakest_method` |
| `foodcore.allergens` | `screen`, `screen_text`, `allergen_ruleset`, `SensitivityProfile`, `IngredientRef`, `AvoidancePolicy`, `AllergenState`, `AllergenVerdict`, `Evidence` |
| `foodcore.dietary` | `screen_diets`, `DietPolicy`, `DietEvidence` |

An answer that assumed a state (heavy cream "fluid", powdered sugar "unsifted")
has `?assumed=<state>` in `provenance.source_id`, and only those do. That marker
is public: it is how a host accepts these without accepting every `inferred`
answer.

Two ways to get from a name to a food, and they are not interchangeable:

* **`search_foods(text)`** decides nothing: candidates for a human to pick from.
  The reviewed foods for a listed cooking word come first, then names containing
  the text, shortest first. When there are none, or the word is British, names
  containing all its words in any order follow. A comma means USDA's own wording,
  matched only as written.
* **`resolve_food(text)`** applies the confidence-tiered policy and **refuses
  rather than guesses**. Candidates must contain *every* token of the query;
  a match is confident only when it is a dataset key, a provider id, or its
  words name the food and beat the runner-up by a wide margin. Being the only
  row that contains the words is not enough: "whole oats" appears only in a
  branded breakfast cereal, and comes back as a candidate, not an answer. Check
  `confident` before using `.food`; show `describe()` when you cannot.

  Reviewed tables in `foodcore.rules.household_v1` come first. A British word is
  read as USDA's (`"courgette"` as `"zucchini"`) and every other word is kept, so
  `"soya milk"` finds soymilk or nothing, never cow's milk. A listed
  cooking word names its usual food: `"flour"` is white wheat flour. Unless the
  matcher had picked that row by itself, the match carries the reason in
  `convention`, and the alternatives stay in `candidates`. **The weight is
  measured but the choice of food is assumed**, so show `convention` where the
  difference matters, or treat a match that has one as unconfirmed.
  (`convert_text` stamps such answers `inferred`, confidence 0.6; `convert` only
  sees the food you pass it.) A listed trap, such as `"boiled chicken"`, which
  only chicken feet match, is never confident. Neither is a word that names
  several foods (`"biscuit"`, `"bacon"`): the likely ones are offered first.

  Some words have a usual meaning in a recipe but do not say what a stored
  product is: `"rice"`, `"oats"`, `"lentils"` and `"quinoa"` may be cooked,
  `"oil"`, `"cream"` and `"yogurt"` may be another kind, and `"cornflour"` may be
  cornstarch or the milled grain. They stay
  `confident=False` with the usual row as the first candidate and `convention`
  set, and `convert_text` uses that row, so `"1 cup rice"` still converts. Any
  other grain or pulse that matches a raw or dry row without saying so
  (`"red lentils"`) is treated the same.

`FoodRow` vs `FoodRecord` is a real distinction, not duplication: a `FoodRecord`
whose `portions` is empty means *this food publishes no portions*, and a
candidate list must not say that about every candidate. Ask for
`food_record(key)` when you need the measurements.

**One call, one answer: a nutrient for one portion.** `nutrient_for_portion`
composes the two lookups above into the question a diary actually asks — *how
much of a nutrient is in one described portion?* — with the same
`(grams / 100) × per_100g` arithmetic `compute_recipe` applies internally,
cited to both rows it was derived from:

```python
banana = dataset.resolve_food("banana").food      # confident: the lone match
outcome = dataset.nutrient_for_portion(banana.key, "banana", "protein",
                                       version=foodcore.rule_version("convert"),
                                       size="medium")
# Resolved(1.3, "g", provenance=…) — one call, one answer: the protein in one
# medium banana, ~118 g × the recorded rate per 100 g ÷ 100, cited to the
# portion row AND the nutrient row alike
```

Nothing is invented to produce that answer, and nothing is swallowed to avoid
one: a refusal from either layer comes back **unchanged** — same reason, same
detail, same options — so the re-ask loop keeps working and no new refusal
reason exists. A measure the food publishes only prepared refuses through the
composed call with the onion's own choices:

```python
ask = dataset.nutrient_for_portion("usda:170000", "cup", "protein",
                                   version=foodcore.rule_version("convert"))
# Unresolved(reason="qualifier_required",
#            detail="Onions, raw publishes 'cup' only as chopped, sliced —
#                    these differ materially; say which",
#            options=(ReaskOption("qualifier", "chopped", "chopped"),
#                     ReaskOption("qualifier", "sliced", "sliced")))
# re-asking with options[0].value goes through this same call — the option
# IS the argument
```

A nutrient the file does not record likewise refuses with the nutrient
lookup's own sentence — missing is never zero:

```python
missing = dataset.nutrient_for_portion(banana.key, "banana", "sodium",
                                       version=foodcore.rule_version("convert"),
                                       size="medium")
# Unresolved(reason="no_nutrient_data",
#            detail="The reference dataset records no 'sodium' for 'usda:…'.
#                    This is not zero — import a dataset that covers this
#                    food, or pick a closer match.")
```

## Volume units and their region

A bare "cup" is 236.588 mL to a US customary kitchen, 240 mL to one measuring by
the US legal cup, 250 mL to one using the metric cooking cup — and a "pint"
differs by 20% between the US and Imperial systems. So a bare cup, pint, quart
or gallon is never silently read as US: the region is named or asked for, the
one rule applied to volume. In priority order, the region is pinned by:

1. **a qualified unit string** — `"metric cup"`, `"us legal cup"`,
   `"imperial pint"` — which names its own region and contradicts a hint naming
   another (`region_conflict`);
2. **the `region=` hint** on `convert()` / `convert_text()` — one setting per
   household, market or recipe origin, pinning every bare region-sensitive unit
   in the call;
3. **the published source** — a food with published volume rows (a USDA row, or
   a `household_v1` word, which points at USDA FDC rows) pins `us_customary`,
   because those rows were read in the region that published them;
4. **nothing**: the call returns `region_required`, naming every figure on the
   table and offering the regions that define every unit in the call as
   `ReaskOption`s. Re-ask through the same entry point with the tapped option's
   `value` as `region=`.

A region outside the closed `REGIONS` vocabulary is refused `unknown_region`,
and a region that defines no unit in the call — there is no metric pint and no
Imperial cup — is refused `region_conflict`, never approximated with a
neighbour's value.

Every same-dimension volume answer's provenance names the region its figure is
read in (`metric-cooking-cup:metric cup->ml`); a figure read through a published
row names the row and the region beside it. A direct published-row answer
carries no region segment, because grams come from the row itself. Mass,
identity and region-neutral pairs keep exactly the ids they always carried.

The full policy — the sourced table with each figure's anchor and citation, and
the one-line adoption for Edibl and myMeal — is
[`docs/units.md`](docs/units.md).

## Reference data: the host owns the file

foodcore never looks in a hardcoded location — a library guessing at `/data` is
how two host apps end up fighting over one file. Resolution order:

1. the path you pass to `load_dataset(path)` — **use this**; your app knows its
   own data dir;
2. `$FOODCORE_DATASET`, for a host that configures by environment;
3. a tiny **bundled fallback**, so `import foodcore` and your test suite work
   with no setup at all.

The fallback holds definitional facts only (US customary volume sizes and the
water gram/millilitre identity), labelled `source="internal"`,
`method="inferred"`. It contains **no USDA or Open Food Facts data**: shipping
plausible-looking nutrient numbers under a `measured`/`CC0-1.0` label would be
fabricated provenance. Check `dataset.is_minimal` and tell your user their
reference data has not been imported yet.

Pass `allow_minimal=False` if your app has imported real data and wants a loud
failure instead of silently thin answers.

### One dataset, one loader

There is exactly one `Dataset` class and one way to build a dataset file. The
layers are split by responsibility, not by storage:

| Layer | Module | Owns |
|---|---|---|
| vocabulary | `units.py` | unit spellings, sizes, tokenisation — one table for the whole package |
| parsing | `sources/usda.py` | reading **one** provider's export into `FoodRecord` / `Portion` |
| storage + lookup | `datasets.py` | the record types, the file format, and reading it back |

A source adapter parses; it does not store, and it does not define its own
`Dataset`. Adding a provider (Open Food Facts next) is a new module under
`sources/` that returns the same records — not a second dataset type.

**Why SQLite**: the data is tens of megabytes of mostly-cold rows queried by
key. In-memory JSON would be hundreds of MB resident in every worker of every
host app; a database server is the deployment this package was made a library to
avoid. One file gives random access without loading the dataset, lives in the
host's own data dir, is backed up with everything else — and `sqlite3` is in the
standard library, so it costs no dependency.

**The package ships one real dataset**, gzipped: USDA SR Legacy, April 2018, at
`foodcore/data/usda-sr-legacy-2018-04.sqlite.gz` (see `app/data/DATASET.md`).
It is never loaded implicitly: expand it into a directory your app owns and pass
that path. To use a newer export instead, build it on the host:

```bash
python3 -m foodcore.cli build-usda \
    --fdc-dir ./FoodData_Central_csv \
    --out /config/mymeal/foodcore.sqlite \
    --dataset-version "April 2025" --retrieved 2025-04-01

python3 -m foodcore.cli info --dataset /config/mymeal/foodcore.sqlite
```

`--dataset-version` is required: a snapshot that cannot say which release it is
cannot be cited, and an uncitable value is one this package will not serve. The
build reports what it wrote, what it skipped, and which upstream nutrients were
unmapped — nothing is dropped silently, and that report is stored on the
snapshot's `SourceRecord.notes` so months later you can still see what the
dataset does *not* contain.

Before pointing a host at a dataset file, validate it:

```bash
python3 -m foodcore.cli check --dataset /config/mymeal/foodcore.sqlite
```

`check` runs the conformance rules over the file — the layout the schema
declares, then the content rules — each finding carrying a stable id
(`structure`, `food_key_format`, `nutrient_undeclared`, …). It resolves the
dataset exactly like `info` does (explicit path → `$FOODCORE_DATASET` → the
bundled minimal file), prints one line per finding, and exits 0 when the file
is clean, 1 when any finding exists.

**Ambiguity is refused, one layer down.** `portion_grams` applies the same
refuse-rather-than-fabricate rule the conversion engine does, so it has three
failure reasons, not one — and `convert_text`'s food matcher adds a fourth when
a name matches several distinct foods. Branch on all of them:

| `reason` | Means |
|---|---|
| `qualifier_required` | the food publishes this measure only *prepared*, and no as-is state is known for it (onion `cup, chopped` 160 g vs `cup, sliced` 115 g). `options` carry the variants as `ReaskOption`s — `value` the exact `qualifier=` to re-ask with; `food_record(key).qualified_portions(measure)` is the deeper enumeration |
| `size_required` | published only by size (small/medium/large). `options` carry the sizes a re-ask can answer — `value` the exact `size=`; `sized_portions(measure)` enumerates the published ones |
| `no_portion_data` | genuinely absent from the dataset |
| `ambiguous_food` | `convert_text`'s matcher found several distinct foods and refused to pick. `options` carry the candidates; each `value` is the food key you can hand to `food_record(key)`, `portion_grams(key, …)` — or straight back to `convert_text(..., food_key=key)`, which finishes the conversion in one call. A key in no dataset refuses `unknown_food` naming the key, never a fallback to the text |

`nutrient_for_portion` adds **no refusal reason of its own**: it refuses at
these same layers with these same options. A portion refusal comes back with
the identical reason, detail and `ReaskOption`s, so re-asking through it works
exactly as through `portion_grams`; and a nutrient the file does not record
comes back as `nutrient_per_100g`'s own `no_nutrient_data` — the "this is not
zero" sentence — never a computed zero.

There is deliberately **no spread threshold**. A food either publishes an
unqualified row for the measure or it does not; inventing "refuse only if they
differ by more than N%" would be a magic number standing between the user and
a fact the dataset already states plainly.

**A dataset version is a file, not a row.** `build_dataset` writes to a
temporary path and renames, so a build either replaces the dataset atomically
or leaves it alone; keep the previous file if you want the previous snapshot.
Rebuilding from the same export produces a byte-identical file, which is what
makes "re-importing changes nothing" checkable rather than merely claimed.
Several *providers* can coexist inside one file, and each value's provenance
names the snapshot and licence it came from.

### The two USDA traps the importer handles

Both are in the published schema, both silently corrupt a hand-written reader,
and both have tests against real rows:

1. **The unit is not always in `measure_unit_id`.** SR Legacy parks every
   portion on id 9999 ("undetermined") and writes the unit as free text in
   `modifier` (`"cup, chopped"`, `"stalk, medium (7-1/2\" long)"`); Foundation
   Foods does the opposite. Read one column only and most of the dataset's
   portions vanish.
2. **`amount` is not always 1.** `amount=3, modifier="cloves", gram_weight=9`
   is 3 g per clove, not 9. Both numbers are stored as published and
   `Portion.grams_per_unit` does the division, so a reader can still see what
   upstream said.

A consequence of the first: the preparation qualifier has to survive *storage*
too. Onions publish `cup, chopped` 160 g and `cup, sliced` 115 g and no plain
cup, so the `portion` table is keyed on `(food_key, measure, size, qualifier,
source_id)`. Flatten that to one `measure` string and `"1 cup onion"` silently
answers with whichever row was written last — a 39% error. foodcore instead
returns `Unresolved("qualifier_required")` and names the choices.

## Persistence is yours

`SourceRecord` is a frozen dataclass, not an ORM model. If you want the snapshot
registry in your own schema, map `to_dict()` into your table; if you don't, ignore
it. An ORM base class here would drag SQLAlchemy into every consumer.

## Versioning

- `foodcore.__version__` — the package version.
- `foodcore.RULE_EPOCH` — the number in every `Provenance.version` string.
  `rule_version("convert")` → `"convert/2"`. Use it instead of hardcoding the
  string, so the whole package moves together and a host app can tell which
  foodcore computed a value it stored. It is **not** the package version: a
  patch release must not invalidate stored provenance. Bump it only when an
  algorithm's *output* changes, and note the change here.
- `foodcore.DATASET_SCHEMA_VERSION` — the dataset file layout. A `Dataset`
  refuses to open a file from any *other* schema rather than mis-reading it.

Releases are listed in `CHANGELOG.md`. A pushed `v*` tag is checked against the
version in `pyproject.toml` (`.github/workflows/release-tag.yml`); the check runs
after the push, so wait for it before pinning a new tag. A tag placed on a
commit from before 0.3.0 is not checked: that commit has no such workflow.

### Contract tests

`foodcore/test_contract.py` ships in the package. A host runs it against the
version it has installed, without a foodcore checkout:

```bash
python -m pytest --pyargs foodcore.test_contract
```

It covers what a host would break on: stored food ids still name the same food,
common units convert, under-specified measures refuse with usable choices, and
nothing found is never reported as clearance.

### Rule history

| Epoch | What changed |
|---|---|
| 1 | Initial release. |
| 2 | `convert`: a measure the dataset publishes only prepared ("cup, sifted" / "cup, unsifted") refuses with `qualifier_required` in both directions, as `portion_grams` always did, instead of deriving a figure from another measure. Both now assume the state before a kitchen step for three foods (powdered sugar unsifted, whipping creams fluid), at confidence 0.6, method `inferred`, with `?assumed=unsifted` in `source_id`. A density comes from the published measure nearest the one asked for (millilitres, litres and fluid ounces keep the largest). `resolve_food`: a lone candidate must clear the same evidence floor as any other, and reviewed cooking words and traps are applied first. Nutrition, allergen and dietary output is unchanged; the epoch is shared. |

Dataset schema history:

| Schema | What changed |
|---|---|
| 1 | Initial layout. Portions keyed `(food_key, measure)`. |
| 2 | Portions carry `size`, `qualifier`, `amount`, `seq_num`, `raw_text` and are keyed on all of them, so two preparations of one measure no longer collide; foods carry a token index for `resolve_food`. Rebuild with `build-usda`; a schema-1 file is refused rather than mis-read. |
| 3 | Nutrient ids became the ones `nutrition.NUTRIENTS` declares (`energy` → `calories`, `fat_total` → `fat`, …). The layout is unchanged, but a schema-2 file is refused: its nutrients would all read as missing. |

### Upgrading an integration from before the consolidation

- **Rebuild your dataset file.** A schema-1 file is refused with a message
  naming the fix; it is not migrated, because schema 1 had already lost the
  preparation qualifiers a migration would need.
- **`portion_grams` has two new refusal reasons** (above). Code that treated
  `no_portion_data` as the only failure will now see `qualifier_required` /
  `size_required` for foods that previously returned a single confident —
  and sometimes 39% wrong — number.
- **The say-which refusals carry the choices that fix them as data.** Beside
  `reason` and `detail`, `Unresolved.options` lists the published choices as
  `ReaskOption`s: render `label`, re-ask with `value` — `qualifier=` / `size=`
  back into `portion_grams`, `qualifier=` into `convert_text` / `convert`, or a
  food key into `food_record` / `convert_text(..., food_key=key)`. `to_dict()`
  adds the `options` key only when there are choices to offer.
- **`convert(..., food=…)` takes a `FoodRecord`**, from `food_record(key)` or
  `resolve_food(text).food`. `Dataset.food(key)` still returns a `FoodRow`.
- **`convert_text` and `convert` take `qualifier=`** (and `convert` also takes
  `size=`), and `convert_text` takes `food_key=`: a say-which refusal re-asks
  through the same entry point that refused it — `qualifier=` answers
  `qualifier_required`, `food_key=` answers `ambiguous_food` with the tapped
  option's key (a key in no dataset refuses `unknown_food` naming the key).
  `convert_text` needs no size parameter — in free text the size is part of
  the sentence ("3 small onions").
- **`build_dataset` is stricter**: every portion row needs a non-empty
  `source_id` (it is part of the portion key) and `amount > 0`.
- Unchanged: `load_dataset`, `rule_version`, `SourceRecord`, and the
  `Provenance` / `Resolved` / `Unresolved` contract — `options` defaults to
  empty, so existing constructions and `to_dict()` consumers are unaffected.

## Extraction

Lifting this directory into its own repository must not change one import line:
there are no imports reaching into a host app, no absolute paths outside the
package, and all intra-package imports are relative. `tests/test_package.py`
enforces that structurally, including for modules added later.

## Development

```bash
cd foodcore
python3 -m pytest -q      # works from the checkout; no install needed
ruff check .
```

A fix card for an existing PR closes only when its row's guard in tests/test_regression_ledger.py passes on revert; a missing row is added as part of the fix, not as a follow-up.

`conftest.py` registers the `app/` directory under the single name `foodcore`
so the tests import exactly what a host app imports — **unconditionally**, so a
copy of foodcore already installed on the machine cannot shadow the checkout and
leave you testing code you are not editing.

### The install acceptance test (CI: `installed-artifact`)

The checkout suite cannot see packaging defects: a subpackage missing from
`pyproject.toml`'s `packages` list is right there on disk and only vanishes
from an installed wheel, and the reference dataset is package DATA that a
pyproject edit can silently drop. Running the suite from the checkout cannot
see them either way — the `conftest.py` shim above makes the source tree
answer for `import foodcore`, so even a pytest run with a wheel installed
still tests the tree, not the artifact.

So CI verifies the artifact the hosts actually consume, in a job separate
from the checkout suite: `python -m build` produces the wheel and sdist,
`wheelcheck/check_wheel.py` inspects them against the tree (the dataset
shipped at full size, every subpackage present, no top-level `app/`
entries, `foodcore` the only console script), the wheel goes into a fresh
venv whose `pip freeze` must show only pip/setuptools/wheel before pytest is
even installed, and
`wheelcheck/test_wheel.py` then runs from outside the checkout with the
checkout off `sys.path` — zero skips by construction, so a wheel that cannot
load its bundled dataset fails the job. See `wheelcheck/README.md` for the
local recipe; run it before calling any packaging-affecting change done.
