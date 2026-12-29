# Volume units and their region

The conversion table in `app/units.py` holds one figure per volume unit, and a
figure is only true for a region: a "cup" is 236.588 mL to a US customary
kitchen, 240 mL to one measuring by the US legal cup, 250 mL to one using the
metric cooking cup — and a "pint" differs by 20% between the US and Imperial
systems. This document states the policy that keeps those figures from being
confused: which units carry a region, how a region is pinned, what happens when
nothing pins it, and what a host app does about it.

The short version is the package's one rule applied to volume: **a region is
named or asked for, never silently picked.**

## The table

Bare keys are the unchanged US-customary readings the dataset layer indexes
directly (`cup` = 236.588, `pint` = 473.176, `quart` = 946.353,
`gallon` = 3785.41, plus `tsp`, `tbsp`, `fl oz`, `ml`, `l`). Region-qualified
keys sit beside them, each figure carrying its exact anchor, stated precision
and cited source next to the number in `VOLUME_REGION_SOURCES`:

| Key | mL | Definition | Citation |
|---|---|---|---|
| `us cup` | 236.588 | 1/16 of the US gallon (231 in³, inch = 25.4 mm exactly) | 1959 international yard and pound agreement; NIST Handbook 44 |
| `us legal cup` | 240 | the cup a nutrition label declares | 21 CFR 101.9 |
| `metric cup` | 250 | the metric cooking cup | Wikipedia, "Cup (unit)": the standard cooking cup in Australia, Canada, New Zealand and the UK |
| `us pint` | 473.176 | 1/8 of the US gallon | as `us cup` |
| `imperial pint` | 568.261 | 20 Imperial fluid ounces | Weights and Measures Act 1985 (UK), Sch. 1 |
| `us quart` | 946.353 | 1/4 of the US gallon | as `us cup` |
| `imperial quart` | 1136.523 | 1/4 of the Imperial gallon | as `imperial pint` |
| `us gallon` | 3785.41 | 231 in³ | as `us cup` |
| `imperial gallon` | 4546.09 | 4.54609 dm³ exactly | as `imperial pint` |

Two rules keep this honest:

- **Every anchor is exact arithmetic.** `tests/test_units.py` re-derives each
  stored figure from its definition in exact arithmetic (fractions, not
  floats), so a stored value cannot drift from its cited source. The one exact
  tie at three decimals is the Imperial quart — 1136.5225 mL — stored as
  1136.523, rounded up; the choice and its reason are documented next to the
  table and pinned by a test.
- **Plurals and British spellings parse through the existing normaliser.**
  `normalise_unit` handles them with no new logic, so `"2 us legal cups"` and
  `"1 imperial pint"` resolve like any other unit spelling.

## The region vocabulary

`REGIONS` is a closed vocabulary — the same pattern as `SOURCES` and
`METHODS`: a region outside the set does not exist here and must never be
invented.

| Key | Label | Defines (gated units) |
|---|---|---|
| `us_customary` | US customary | cup, pint, quart, gallon |
| `us_legal` | US legal | cup (240 mL, nutrition labelling) |
| `metric` | metric | cup (250 mL) |
| `imperial` | Imperial | pint, quart, gallon |

`tsp`, `tbsp` and `fl oz` have a single (US customary) definition and are not
gated: the table has no Imperial teaspoon, so they answer without a region and
their citation names that region (`intl-yard-and-pound-1959:US customary fl
oz->ml`).

`UNIT_REGIONS` declares which regions define each region-sensitive unit, and
what it declares is complete: **there is no metric pint and no Imperial cup.**
Those spellings stay unparseable, and a hint asking for a region that defines
no unit in the call is refused plainly — never approximated with a neighbour's
value. A query for a unit that does not exist in a region gets a refusal, not
a guess.

## How a region is resolved

The gate in `convert()` (`_region_gate`, `app/convert.py`) runs before any
physical or food conversion, so a bare volume unit never reaches a number
unpinned. An identity (`1 cup` → `cup`) produces no region-dependent figure,
so the gate stands aside. Otherwise the region is pinned in exactly one of
four ways, in this order:

1. **A qualified unit string pins its own region.** `"metric cup"`,
   `"us legal cup"`, `"imperial pint"` name their region in the key. If the
   call also carries a `region=` hint naming a *different* region, the call is
   refused `region_conflict` — the engine never silently prefers one.
2. **The `region=` hint pins every bare region-sensitive unit in the call.**
   `convert(1, "cup", "ml", region="metric")` is 250 mL. This is the host
   channel: one setting per household, market or recipe origin. A hint for a
   region that defines no unit in the call (a metric pint, an Imperial cup) is
   refused `region_conflict`, never a silent fallback to the US figure.
3. **A published source pins its region implicitly.** A food passed with a
   dataset whose rows include published volume measures pins `us_customary`:
   USDA rows are US data, read in the region that published them. The curated
   words in `foodcore.rules.household_v1` point at USDA FDC rows, so a
   household default (`"1 cup flour"`) pins `us_customary` too. An explicit
   hint or a qualified string overrides the implicit pin.
4. **Nothing pins it: the call asks.** `convert(1, "pint", "ml")` returns
   `region_required`, naming every reading on the table before asking — the
   US figure named as US, the Imperial figure named as Imperial — and offering
   the regions that define *every* unit in the call as
   `ReaskOption(kind="region", label, value)`. A cup → millilitre call offers
   three cups; a cup → pint call offers only `us_customary`, because only the
   US customary system defines both, so that single option is a confirm, not a
   guess. The detail and the options name every figure on the table before the
   question is asked.

A `region` value outside `REGIONS` is refused `unknown_region`, naming the
four valid keys — the closed vocabulary again.

Re-asking goes through the same entry point that refused: take the tapped
option's `value` and pass it back as `region=`.

```python
got = convert(1, "pint", "ml")                 # region_required
convert(1, "pint", "ml", region="imperial")    # 568.261, named as Imperial
```

## Dataset rows are read in their source's region

A published row *is* the region: grams come from the row the source published,
so a direct row answer carries no region segment in its provenance — the row
is the whole citation, exactly as before. USDA rows are US customary, and a
food with published volume rows pins `us_customary` for the bare units in the
same call (priority 3 above).

When a figure from `VOLUME_ML` does enter the answer — a hinted metric cup
weighed through a US row, a package answered in metric cups — the row stays
the source and the region names the figure beside it: the row id leads and the
region anchor rides after a `+` (`168894#83944+metric-cooking-cup` — wheat
flour, its cup row, read in the metric cup). The region
ids are a closed vocabulary over `REGIONS` (`REGION_SOURCE_IDS`), machine-side
identifiers only: no `Provenance` schema change, no dataset change.

## What the answer's provenance says

Every same-dimension volume answer's `source_id` leads with the region
definition its figure is read in:

- `metric cup` → ml: `metric-cooking-cup:metric cup->ml`
- `us legal cup` → ml: `21-cfr-101-9:us legal cup->ml`
- `imperial pint` → ml: `imperial-gallon-1985:imperial pint->ml`
- a bare `cup` pinned to `us_customary`: `intl-yard-and-pound-1959:US
  customary cup->ml` — the 1959 agreement id, with the region named where the
  bare spelling names none.

Mass answers (`lb` → g, `oz` → g), region-neutral pairs (`ml` → l) and
identities keep exactly the ids they always carried. The region naming rides on
volume answers only.

## What a host app does

`region=` is the one-line adoption, and it is per regional context, not per
call site:

- **Edibl** (regional grocery labels): pass `region=` once per label market —
  the market's measuring system — and every bare volume on the label is read
  in that region. Edibl gets region-correct label conversions.
- **myMeal** (regional recipes): pass `region=` once per recipe origin, and
  render `region_required` options as a choice the user picks once. myMeal
  gets region-correct recipe conversions.

Both stop shipping silently-US numbers to metric and Imperial households.
Until a host passes `region=`, its bare cup/pint/quart/gallon conversions with
no food pin refuse with options instead of answering — which is the point: a
refusal with named choices beats a confident wrong number, most of all where
an allergen or a dosage rides on it.

The host apps live in their own repos; `foodcore.test_contract` is their
simulation in this tree. Its volume conversions pass a food with published
rows, so the gate leaves them untouched — `region=` is the hint each host adds
when it adopts.