# Changelog

What a host app will notice. Rule and dataset-schema history is in the README.

## 0.3.0 (unreleased)

Everything since `v0.2.4`. Minor rather than patch: some conversions and name
matches that answered before now refuse, and some weights move.

### Answers that change

- **A cup that is only published prepared is refused by `convert` too.** Powdered
  sugar (sifted 100 g, unsifted 120 g), heavy cream (fluid, whipped), celery and
  31 other foods used to get a figure scaled from another measure. They now
  return `qualifier_required` with the choices, as `portion_grams` always did,
  and so does the same question asked from grams. Pass `qualifier=` to answer.
- **Weights come from the nearest measure.** A teaspoon is scaled from the
  tablespoon, not the cup: grated parmesan is 1.67 g, not 2.08 g. Most changes
  are under 5%. Millilitres, litres and fluid ounces are unchanged.
- **`resolve_food` needs evidence even for a lone candidate.** "Dried onions" is
  no longer potato chips and "whole oats" no longer a breakfast cereal. Both come
  back as unconfident candidates. A few correct names go with them, such as
  "heavy cream" and "tomato paste"; `convert_text` still knows those through the
  household table.
- **New household names**: shredded cheddar, cake flour, dry yeast, condensed
  milk, tomato paste, crushed tomatoes, dehydrated onions, scallions, fresh dill,
  kimchi, ghee, cumin.
- `rule_version(...)` now ends in `/2`. Nutrition, allergen and dietary results
  are unchanged.

### Added

- Refusals carry their choices as data: `Unresolved.options`, a tuple of
  `ReaskOption`. Send a choice back with `qualifier=`, `size=` or `food_key=`.
- `check_dataset()` and `foodcore check` validate a dataset file.
- `foodcore.test_contract`: contract tests a host can run on its pinned version.

### Changed

- `Unresolved.detail` and the `describe()` / `explain()` / `reasons()` text of
  allergen and dietary results are plain sentences. Rule ids, versions and scores
  are in the data fields only.
- `Provenance` refuses a `version` or `source_id` over 128 characters or with
  control characters. Ids the engine composes itself are shortened to a digest
  instead of raising (#55).
- Custom exclusions are bounded (32 terms, 64 characters each), and a custom
  ruleset's version carries a digest rather than the user's words.
- A dataset file whose tables do not match its declared schema is refused when it
  is opened, not at the first lookup.

### Fixed

- Converting a package with no label to a volume raised; it now answers (#55).

### Not in this release

- The food-diary modules, and the `test` console script that shadowed the system
  `test` command, were on `main` between releases and were removed before this one
  (#54, #55). `v0.2.4` had neither.
