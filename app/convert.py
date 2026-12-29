"""The conversion engine: a quantity in, a quantity out, or an honest refusal.

Spec FR-02. Four kinds of conversion exist and they are NOT interchangeable —
the whole point of recording `Provenance.method` is that a caller can tell which
one it got:

  (a) EXACT PHYSICAL      tsp -> ml, lb -> g. Definitional, needs no food.
                          method=measured, confidence 1.0
  (b) INGREDIENT-DEPENDENT  cup -> g. Needs a food, because a cup of flour and
                          a cup of honey differ by 2.7x.
                          method=calculated from a measured portion record
  (c) PRODUCT / PACKAGE   "1 can" -> g. Needs the PACKAGE, not the food.
                          method=declared, from a caller-supplied net weight
  (d) ESTIMATED COUNT     "3 medium onions" -> g. A size word is a convention,
                          not a measurement.
                          method=estimated, confidence <= 0.55

And the rule that matters more than any of them: **refuse rather than
fabricate**. Every failure path returns `Unresolved(reason, detail)` naming what
was missing. There is no "best guess" branch anywhere in this module.

Pure: no Flask, no ORM, no network, no clock. All provenance dates come from the
dataset or from a definitional constant.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from .datasets import Dataset, FoodRecord, assumed_ref, only_as
from .provenance import (
    MAX_PROVENANCE_FIELD_LEN,
    Provenance,
    ReaskOption,
    Resolved,
    Unresolved,
    bounded_ref,
)
from .rules.household_v1 import AS_IS
from .units import (
    COUNT_UNITS,
    MASS_G,
    PACKAGE_UNITS,
    REGIONS,
    REGION_LABELS,
    SIZE_WORDS,
    UNIT_REGIONS,
    VOLUME_ML,
    VOLUME_REGION_SOURCES,
    normalise_unit,
    tokenise,
    unit_kind,
)

#: Mass and volume conversions among US-customary and SI units are definitional
#: (the international yard-and-pound agreement, 1959-07-01), so their provenance
#: is a fixed fact rather than a dataset reading. This date is what makes the
#: `retrieved` field honest for a conversion that never touched a dataset.
#: `source` is a CLOSED vocabulary (provenance.SOURCES) naming WHERE data came
#: from — a dataset provider, or `internal` for rules foodcore itself asserts.
#: A unit definition is the second kind, so the specificity moves to
#: `source_id`, which is exactly what that field is for. Widening SOURCES with
#: one entry per kind of internal rule would turn a 4-value provider vocabulary
#: into an open-ended grab bag and make cross-source reasoning impossible.
#: The transformation version that appears in Provenance.version. It is what
#: lets a stored gram value be traced to the rule that produced it, so it must
#: change whenever this module's arithmetic does.
CONVERT_VERSION = "convert/2"

PHYSICAL_SOURCE = "internal"
PHYSICAL_SOURCE_ID = "intl-yard-and-pound-1959"
PHYSICAL_VERSION = "intl-yard-and-pound-1959"
PHYSICAL_RETRIEVED = "1959-07-01"
#: Likewise `license`: a 1959 treaty definition is not a dataset licence, and
#: `internal` is the vocabulary's slot for "foodcore's own assertion".
PHYSICAL_LICENSE = "internal"

#: The region behind a volume figure, named by the definition that fixes it —
#: the machine-side anchor a volume answer's provenance cites. Closed
#: vocabulary exactly like SOURCES and REGIONS: the keys are exactly
#: ``units.REGIONS``, and a region outside it does not exist here and must
#: never be invented. ``us_customary`` keeps the 1959 agreement id already
#: carried by every mass and bare US volume answer; the others name the
#: definition each region's figures come from — 21 CFR 101.9 for the 240 mL
#: cup, the 250 mL metric cooking cup, the Imperial gallon of the Weights and
#: Measures Act 1985 (UK). These are identifiers, never prose: a region's
#: plain label (``REGION_LABELS``) is for human-readable surfaces.
REGION_SOURCE_IDS = {
    "us_customary": PHYSICAL_SOURCE_ID,
    "us_legal": "21-cfr-101-9",
    "metric": "metric-cooking-cup",
    "imperial": "imperial-gallon-1985",
}

PACKAGE_DEFAULT_SOURCE = "internal"

#: Why a USDA "can" portion row is NOT used to resolve "1 can of tomatoes".
#: The dataset genuinely has one (fdc 170051, `modifier="can"`, 190 g) and using
#: it is the tempting, wrong answer: 190 g is the drained weight of one USDA
#: reference can, while the tin in a UK cupboard is 400 g and a US #10 catering
#: can is 2.8 kg. A package unit is a fact about someone's package, so the
#: package size has to come from the caller (label, barcode lookup, or the user)
#: or the conversion is refused.
PACKAGE_REFUSAL_NOTE = (
    "a package unit describes a specific product, not the food; "
    "supply package=PackageSize(net_g=...) from a label or barcode lookup"
)

# --- Confidence, in one auditable place -------------------------------------
CONF_PHYSICAL = 1.0           # definitional
CONF_PACKAGE_DECLARED = 0.95  # a manufacturer's own net weight
CONF_PORTION_DIRECT = 0.9     # a measured portion row for exactly this unit
CONF_PORTION_DERIVED = 0.8    # density derived from a portion in another volume unit
CONF_AS_IS = 0.6              # published only prepared; the as-is state was assumed
CONF_COUNT_SIZED = 0.55       # "3 medium onions" — size word matched the data
CONF_COUNT_UNSIZED = 0.4      # "1 onion" — no size given, a convention was used
CONF_MASS_TO_COUNT = 0.35     # "1.5 lb of oranges is about 5 oranges"


@dataclass(frozen=True)
class PackageSize:
    """A declared package size. `source_id` says who declared it."""
    net_g: float | None = None
    net_ml: float | None = None
    label: str = ""
    source_id: str = ""
    retrieved: str = ""
    #: WHICH provider declared it, from provenance.SOURCES. A package size can
    #: arrive from an Open Food Facts record, a USDA branded entry, or the user
    #: reading a tin in their kitchen — defaulting to "off" would attribute a
    #: hand-typed number to a dataset that never saw it, and a provenance lie is
    #: the one failure this module exists to prevent. `internal` means "foodcore
    #: is repeating what its caller declared", which is the truth when unset.
    source: str = "internal"


#: Licence follows the provider: OFF data carries ODbL's share-alike duty even
#: when it reaches us through a caller, USDA is CC0, and anything the caller
#: simply asserted is `internal`. Hardcoding one licence at the call site is how
#: an ODbL obligation silently goes missing.
_SOURCE_LICENSE = {"off": "ODbL-1.0", "usda": "CC0-1.0",
                   "foodon": "CC-BY-4.0", "internal": "internal"}


def _license_for(source: str) -> str:
    return _SOURCE_LICENSE.get(source, "internal")


def _prov(source: str, source_id: str, retrieved: str, method: str,
          version: str, confidence: float, lic: str) -> Provenance:
    return Provenance(
        source=source, source_id=source_id, retrieved=retrieved, method=method,
        version=version, confidence=confidence, license=lic,
    )


def _dataset_prov(dataset: Dataset, food: FoodRecord, row_id: str, method: str,
                  confidence: float, *, region: str | None = None) -> Provenance:
    """Cite the snapshot the portion row actually came from.

    Delegated to the dataset rather than assembled here: the provider, the
    retrieval date and the LICENCE must agree with the `source` row in the file,
    and an engine that assembles its own provenance is how CC0 ends up stamped
    on ODbL data. `version` is this module's rule version — the dataset's own
    edition travels in `SourceRecord.dataset_version`, which is where a reader
    looks it up.

    `region` names the region the answer's volume figure is read in, when a
    VOLUME_ML figure entered the grams: the region's definition anchor is
    appended to the row ref ('<row>+metric-cooking-cup'), the head bounded to
    leave it readable. None — a published row that answered directly —
    appends nothing, and the row stays the whole citation.
    """
    ref = _region_ref(bounded_ref(f"{food.source_id}#{row_id}", "row", 2),
                      region)
    return dataset.provenance_for(
        food.provider, ref, method, confidence, CONVERT_VERSION,
    )


def _physical_prov(from_unit: str, to_unit: str) -> Provenance:
    return _prov(PHYSICAL_SOURCE, _physical_source_id(from_unit, to_unit), PHYSICAL_RETRIEVED,
                 "measured", PHYSICAL_VERSION, CONF_PHYSICAL, PHYSICAL_LICENSE)


#: Volume units whose bare spelling names no region: the four sensitive bases
#: (the gate leaves them bare only for us_customary) and the single-definition
#: US units — the table has no Imperial teaspoon, so tsp/tbsp/fl oz are US
#: figures. A qualified key ('metric cup') already names its region in the key.
_PLAIN_LABEL_UNITS = frozenset(UNIT_REGIONS) | {"tsp", "tbsp", "fl oz"}


def _volume_region(unit: str) -> str | None:
    """The region a volume figure is read in, or None when the unit is
    region-neutral (SI) or is not a volume unit at all."""
    record = VOLUME_REGION_SOURCES.get(unit)
    if record is not None:
        return record.region
    if unit in _PLAIN_LABEL_UNITS:
        return "us_customary"
    return None


def _region_label(unit: str, region: str) -> str:
    """The unit as a source id spells it: with the plain region label where
    the bare spelling names none ('US customary cup'), without when the key
    already does ('metric cup')."""
    if unit in _PLAIN_LABEL_UNITS:
        return f"{REGION_LABELS[region]} {unit}"
    return unit


def _region_ref(ref: str, region: str | None) -> str:
    """A citation ref with the region named: '<ref>+<region definition>'.

    The anchor is appended to a ref that may already be at the field limit,
    so the head is bounded to leave room for it and stays readable while it
    fits — the same pattern _as_convention uses for its suffix. A
    region-neutral figure (region=None) appends nothing.
    """
    if region is None:
        return ref
    tail = f"+{REGION_SOURCE_IDS[region]}"
    return bounded_ref(ref, "id",
                       room=MAX_PROVENANCE_FIELD_LEN - len(tail)) + tail


def _physical_source_id(from_unit: str, to_unit: str) -> str:
    """The citation for one same-dimension conversion, region named.

    A volume figure is read in a region, so a volume pair's id leads with the
    region's own definition identifier and keeps the pair readable:
    'metric-cooking-cup:metric cup->ml'. The pair carries the plain region
    label only where the bare spelling names no region ('US customary cup');
    a qualified key already names its own. Mass, identity and region-neutral
    pairs keep the 1959 agreement id unchanged: the pound and the ounce are
    exact by that agreement, an identity produces no region-dependent number,
    and mass answers' provenance stays byte-identical to what every existing
    citation names.
    """
    plain = f"{from_unit}->{to_unit}"
    if (from_unit == to_unit or from_unit not in VOLUME_ML
            or to_unit not in VOLUME_ML):
        return f"{PHYSICAL_SOURCE_ID}:{plain}"
    region = _volume_region(from_unit) or _volume_region(to_unit)
    if region is None:
        return f"{PHYSICAL_SOURCE_ID}:{plain}"
    return (f"{REGION_SOURCE_IDS[region]}:"
            f"{_region_label(from_unit, region)}->{_region_label(to_unit, region)}")


# --- (a) exact physical conversion ------------------------------------------

def _physical(amount: float, from_unit: str, to_unit: str) -> Resolved | None:
    """Same-dimension conversion, or None if the dimensions differ."""
    if from_unit in MASS_G and to_unit in MASS_G:
        return Resolved(amount * MASS_G[from_unit] / MASS_G[to_unit], to_unit,
                        _physical_prov(from_unit, to_unit))
    if from_unit in VOLUME_ML and to_unit in VOLUME_ML:
        return Resolved(amount * VOLUME_ML[from_unit] / VOLUME_ML[to_unit], to_unit,
                        _physical_prov(from_unit, to_unit))
    if from_unit == to_unit:
        return Resolved(amount, to_unit, _physical_prov(from_unit, to_unit))
    return None


# --- (b) ingredient-dependent volume <-> mass -------------------------------

def _grams_per_volume(unit: str, food: FoodRecord, *,
                      qualifier: str | None = None
                      ) -> tuple[float, str, float, str, str | None] | Unresolved:
    """Grams in ONE `unit` of `food`: (grams, portion_id, confidence, method,
    region).

    Both directions (cup -> g and g -> cup) come through here, so they cannot
    disagree about the weight or about when to refuse.

    `region` is the region the answer's volume figure is read in — set only
    by the derived branch, where a VOLUME_ML figure entered the grams. A
    published row that answered directly, or an as-is row whose own grams are
    the answer (no scaling), carries None: no VOLUME_ML figure entered, and
    the row is the whole citation.
    """
    # A qualifier is the caller answering "say which": look for the published
    # row it names first. None keeps the unqualified-only match.
    direct = food.portion(unit, qualifier=qualifier)
    if direct is not None and direct.grams_per_unit > 0:
        return (direct.grams_per_unit, direct.source_id, CONF_PORTION_DIRECT,
                "calculated", None)
    # Nothing said, and the food has a reviewed as-is state: cream as poured.
    as_is = food.as_is_portion(unit) if qualifier is None else None
    if as_is is not None and as_is.grams_per_unit > 0:
        return (as_is.grams_per_unit, assumed_ref(as_is), CONF_AS_IS, "inferred",
                None)
    # Before any density: when the asked-for measure IS published, but only
    # prepared, a figure derived from some other measure answers a question the
    # dataset says is under-specified. `Dataset.portion_grams` refuses here too.
    quals = sorted({p.qualifier for p in food.qualified_portions(unit)})
    if quals:
        # "1 cup onion": the dataset knows chopped (160 g) and sliced
        # (115 g) and nothing else. Picking one is a 39% silent error.
        return Unresolved(
            "qualifier_required",
            only_as(food.description, unit, quals),
            options=tuple(ReaskOption("qualifier", q, q) for q in quals),
        )
    # A NAMED qualifier skips the density fallback: deriving from density
    # would silently answer a preparation the dataset does not publish.
    near, assumed = None, False
    if qualifier is None:
        # A food with an as-is state is derived from its as-is rows, so a quart
        # is the same assumption, as openly made, as the cup it comes from.
        if food.as_is_state:
            near = food.volume_portion(near=unit, state=food.as_is_state)
            assumed = near is not None
        near = near or food.volume_portion(near=unit)
    if near is None:
        return Unresolved(
            "no_portion_record",
            f'{food.description} publishes no "{unit}" as {qualifier}'
            if qualifier is not None else
            f"{food.description} publishes no volume portion, "
            f"so {unit} cannot be weighed",
        )
    g_per_ml = near.grams_per_unit / VOLUME_ML[near.measure]
    grams = VOLUME_ML[unit] * g_per_ml
    if assumed:
        return (grams, assumed_ref(near), CONF_AS_IS, "inferred",
                _volume_region(unit))
    return (grams, near.source_id, CONF_PORTION_DERIVED, "calculated",
            _volume_region(unit))


def _volume_to_grams(amount: float, unit: str, food: FoodRecord,
                     dataset: Dataset, *,
                     qualifier: str | None = None) -> tuple[float, Provenance] | Unresolved:
    got = _grams_per_volume(unit, food, qualifier=qualifier)
    if isinstance(got, Unresolved):
        return got
    grams, pid, conf, method, region = got
    return (amount * grams,
            _dataset_prov(dataset, food, pid, method, conf, region=region))


# --- (d) counts and size words ----------------------------------------------

def _count_to_grams(amount: float, unit: str, size: str | None, food: FoodRecord,
                    dataset: Dataset) -> tuple[float, Provenance] | Unresolved:
    if size is not None:
        p = food.portion(unit, size)
        if p is None:
            available = sorted({x.size for x in food.sized_portions(unit) if x.size})
            return Unresolved(
                "no_portion_record",
                f'{food.description} has no "{size} {unit}" portion'
                + (f"; published sizes: {', '.join(available)}" if available else ""),
            )
        return (amount * p.grams_per_unit,
                _dataset_prov(dataset, food, p.source_id,
                              "estimated", CONF_COUNT_SIZED))

    p = food.portion(unit)
    if p is not None:
        return (amount * p.grams_per_unit,
                _dataset_prov(dataset, food, p.source_id,
                              "estimated", CONF_COUNT_SIZED))

    # No size asked for and no sizeless row: the dataset only knows small /
    # medium / large. Standing "medium" in is a CONVENTION, so it is reported as
    # estimated at the lowest count confidence, with the assumption spelled out
    # in the provenance id rather than hidden.
    medium = food.portion(unit, "medium")
    if medium is not None:
        return (amount * medium.grams_per_unit,
                _dataset_prov(dataset, food, f"{medium.source_id}?size=medium",
                              "estimated", CONF_COUNT_UNSIZED))
    # Only rows a re-ask can actually resolve become options: portion()
    # matches UNQUALIFIED sized rows, so a qualified+sized row would publish
    # a choice the caller can never answer. The same filtered list feeds the
    # sentence and the options, so reason and choices cannot disagree.
    sizes = sorted({x.size for x in food.sized_portions(unit)
                    if x.size and not x.qualifier})
    if sizes:
        return Unresolved(
            "size_required",
            f'{food.description} publishes "{unit}" only by size '
            f"({', '.join(sizes)}); say which one",
            options=tuple(ReaskOption("size", s, s) for s in sizes),
        )
    return Unresolved(
        "no_portion_record",
        f'{food.description} publishes no "{unit}" portion',
    )


def _grams_to_count(grams: float, unit: str, size: str | None, food: FoodRecord,
                    dataset: Dataset) -> tuple[float, Provenance] | Unresolved:
    """'1.5 pounds of oranges' -> about how many oranges. Deliberately not
    rounded: the caller decides whether 5.19 reads as '5' or '5-6'."""
    p = food.portion(unit, size) if size is not None else food.portion(unit)
    if p is None and size is None:
        p = food.portion(unit, "medium")
    if p is None or p.grams_per_unit <= 0:
        return Unresolved(
            "no_portion_record",
            f'{food.description} publishes no "{unit}" weight, so a count '
            f"cannot be estimated from a mass",
        )
    return (grams / p.grams_per_unit,
            _dataset_prov(dataset, food, p.source_id, "estimated",
                          CONF_MASS_TO_COUNT))


# --- region gate: a bare volume unit is never silently read as US -----------
#
# 'cup' means 236.588 ml to a US customary kitchen, 240 ml to one measuring
# by the US legal cup, 250 ml to one using the metric cooking cup — and
# 'pint' differs by 20% between the US and Imperial systems. Before this
# gate, convert() read VOLUME_ML['pint'] directly and stamped the 1959
# yard-and-pound citation on it: true for the pound, silent about pints,
# and naming no region. The fix follows the qualifier_required precedent
# ('picking one is a 39% silent error'): a bare region-sensitive unit with
# nothing pinning its region is ASKED about, as data.

#: (region, bare unit) -> the region-qualified key carrying that region's
#: figure. Derived from the closed vocabulary rather than written out, so a
#: new sourced region key joins the gate without touching it.
_QUALIFIED_KEY = {
    (src.region, base): key
    for key, src in VOLUME_REGION_SOURCES.items()
    for base in UNIT_REGIONS
    if key.endswith(" " + base)
}

#: A region-qualified unit string -> the region it names.
_REGION_OF = {key: src.region for key, src in VOLUME_REGION_SOURCES.items()}


def _millilitres(ml: float) -> str:
    """The figure as it would be said: 236.588, 240, 250."""
    return f"{ml:.3f}".rstrip("0").rstrip(".")


def _region_readings(unit: str) -> list[str]:
    """One reading per region that defines `unit`, e.g. '236.588 millilitres
    in the US customary system'. The order is REGIONS' own."""
    out = []
    for region in UNIT_REGIONS[unit]:
        ml = VOLUME_ML[_QUALIFIED_KEY[(region, unit)]]
        if region in ("us_customary", "imperial"):
            where = f"in the {REGION_LABELS[region]} system"
        else:
            where = f"in the {REGION_LABELS[region]} {unit}"
        out.append(f"{_millilitres(ml)} millilitres {where}")
    return out


def _region_gate(src: str, dst: str, *, region: str | None,
                 food: FoodRecord | None,
                 dataset: Dataset | None) -> tuple[str, str, Unresolved | None]:
    """Pin the region of every bare region-sensitive unit, or refuse.

    Returns ``(src, dst, None)`` with the resolved unit strings when every
    unit's region is pinned, or ``(src, dst, refusal)``. The gate sits in
    convert() before _physical and before the food/grams branches: a call
    involving a bare cup/pint/quart/gallon never reaches a number without a
    region behind it.
    """
    if src == dst:
        # Identity: no region-dependent number is produced, so no region
        # needs naming.
        return src, dst, None

    if region is not None and region not in REGIONS:
        return src, dst, Unresolved(
            "unknown_region",
            f"unrecognised region {region}; the regions are "
            f"{', '.join(REGIONS[:-1])} and {REGIONS[-1]}",
        )

    # (a) A qualified unit string pins its own region, and contradicts an
    # explicit hint naming another — never silently prefer one. Checked
    # BEFORE the sensitive-unit scan below: a qualified string is not in
    # UNIT_REGIONS (that map holds bare units), so it would slip through.
    for unit in (src, dst):
        named = _REGION_OF.get(unit)
        if named is not None and region is not None and named != region:
            return src, dst, Unresolved(
                "region_conflict",
                f"the {unit} you named is from the {REGION_LABELS[named]} "
                f"system, but the region hint says {REGION_LABELS[region]}; "
                f"say which region you mean",
            )

    sensitive = [u for u in (src, dst) if u in UNIT_REGIONS]
    if not sensitive:
        return src, dst, None

    # (c) Implicit source pin: a food's published volume rows were read in
    # their source's region — USDA rows are US data. Traced 2026-12-29: every
    # cup weight in rules/household_v1 is a USDA FDC row, so a household
    # default pins us_customary too. An explicit hint or a qualified unit
    # string overrides this.
    pinned_by_source = (
        food is not None and dataset is not None
        and any(p.measure in VOLUME_ML for p in food.portions)
    )

    resolved: dict[str, str] = {}
    ask: list[str] = []
    for unit in sensitive:
        if region is not None:
            # (b) The hint pins the unit — or the call is refused plainly.
            if region not in UNIT_REGIONS[unit]:
                return src, dst, Unresolved(
                    "region_conflict",
                    f"the {REGION_LABELS[region]} system does not define a "
                    f"{unit}; name a region that does, or drop the region hint",
                )
            resolved[unit] = region
        elif pinned_by_source and "us_customary" in UNIT_REGIONS[unit]:
            resolved[unit] = "us_customary"
        else:
            # (d) Nothing pins it: ask, as data.
            ask.append(unit)

    if ask:
        # Options offer ONLY regions defining EVERY sensitive unit in the
        # call, so a tapped option is always coherent: bare 'cup' -> 'ml'
        # offers all three cups; 'cup' -> 'pint' offers only the US
        # customary system, the sole region defining both — a confirm, not
        # a guess.
        offered = [r for r in REGIONS
                   if all(r in UNIT_REGIONS[u] for u in sensitive)]
        clauses = []
        for unit in ask:
            readings = _region_readings(unit)
            joined = (f"{readings[0]} and {readings[1]}" if len(readings) == 2
                      else ", ".join(readings[:-1]) + f", and {readings[-1]}")
            clauses.append(f"a {unit} is {joined}")
        detail = ("; ".join(clauses)
                  + f"; say which {' and '.join(ask)} you mean")
        if len(ask) == 1:
            options = tuple(ReaskOption("region", f"{REGION_LABELS[r]} {ask[0]}", r)
                            for r in offered)
        else:
            options = tuple(ReaskOption("region", REGION_LABELS[r], r)
                            for r in offered)
        return src, dst, Unresolved("region_required", detail, options=options)

    # Apply: a bare sensitive unit becomes its region-qualified key, except
    # in us_customary, where the bare key already holds the US figure — the
    # keys stay byte-stable for the region every existing citation names.
    out = {}
    for side, unit in (("src", src), ("dst", dst)):
        pinned = resolved.get(unit)
        out[side] = (unit if pinned == "us_customary"
                     else _QUALIFIED_KEY[(pinned, unit)]) if pinned else unit
    return out["src"], out["dst"], None


# --- the engine --------------------------------------------------------------

def convert(amount: float, unit: str, to_unit: str, *,
            food: FoodRecord | None = None,
            dataset: Dataset | None = None,
            size: str | None = None,
            package: PackageSize | None = None,
            qualifier: str | None = None,
            region: str | None = None) -> Resolved | Unresolved:
    """Convert `amount` `unit` into `to_unit`, or say why not.

    `food` + `dataset` are needed for anything that crosses dimensions;
    `package` is needed for any package unit. Never raises, never guesses.

    `qualifier` is a published preparation modifier ("chopped") accepted back
    from a `qualifier_required` refusal's options, through the same entry
    point that refused. It affects the step between volume and mass
    ONLY; a count question takes `size` instead.

    `region` is the measuring-system hint (the Edibl/myMeal-style "I measure
    in metric" setting): it pins every bare region-sensitive unit — cup,
    pint, quart, gallon — in the call to that region. A qualified unit
    string ('metric cup') pins its own region and contradicts a hint naming
    another; a food whose published volume rows were read in their source's
    region pins that region implicitly. When nothing pins it, the call is
    refused with `region_required` offering the regions that define every
    unit in the call — the engine never silently picks one.
    """
    if amount is None or amount <= 0:
        return Unresolved("nonpositive_amount",
                          f"amount must be greater than zero, got {amount}")

    src = normalise_unit(unit)
    dst = normalise_unit(to_unit)
    if src is None:
        return Unresolved("unknown_unit", f"unrecognised source unit {unit}")
    if dst is None:
        return Unresolved("unknown_unit", f"unrecognised target unit {to_unit}")

    # The region gate sits before _physical and before the food/grams
    # branches: a bare volume unit never reaches a number unpinned.
    src, dst, gate = _region_gate(src, dst, region=region,
                                  food=food, dataset=dataset)
    if gate is not None:
        return gate

    src_kind, dst_kind = unit_kind(src), unit_kind(dst)

    # (c) PACKAGE. Checked before everything else: no amount of reference data
    # about the FOOD tells you how big someone's can is.
    if src_kind == "package" or dst_kind == "package":
        return _convert_package(amount, src, dst, src_kind, dst_kind,
                                food=food, dataset=dataset, package=package,
                                qualifier=qualifier)

    # (a) EXACT PHYSICAL.
    same = _physical(amount, src, dst)
    if same is not None:
        return same

    if food is None or dataset is None:
        return Unresolved(
            "food_required",
            f"converting {src} to {dst} depends on the ingredient; name the food",
        )

    grams: float
    prov: Provenance

    # Everything else routes through grams, because grams is what the dataset
    # measures. Convert to grams, then out to the target unit.
    if src_kind == "mass":
        grams = amount * MASS_G[src]
        gprov = _physical_prov(src, "g")
    elif src_kind == "volume":
        got = _volume_to_grams(amount, src, food, dataset, qualifier=qualifier)
        if isinstance(got, Unresolved):
            return got
        grams, gprov = got
    elif src_kind == "count":
        got = _count_to_grams(amount, src, size, food, dataset)
        if isinstance(got, Unresolved):
            return got
        grams, gprov = got
    else:  # pragma: no cover - unit_kind only returns the four handled kinds
        return Unresolved("unknown_unit", f"unhandled unit kind for {src}")

    if dst_kind == "mass":
        return Resolved(grams / MASS_G[dst], dst, _weaken(gprov, dst))
    if dst_kind == "volume":
        per_unit = _grams_per_volume(dst, food, qualifier=qualifier)
        if isinstance(per_unit, Unresolved):
            return per_unit
        unit_grams, pid, conf, method, region = per_unit
        prov = _dataset_prov(dataset, food, pid, method,
                             min(gprov.confidence, conf), region=region)
        return Resolved(grams / unit_grams, dst, prov)
    if dst_kind == "count":
        got = _grams_to_count(grams, dst, size, food, dataset)
        if isinstance(got, Unresolved):
            return got
        count, cprov = got
        return Resolved(count, dst, _combine(gprov, cprov))
    return Unresolved("unknown_unit", f"unhandled unit kind for {dst}")


def _weaken(prov: Provenance, _dst: str) -> Provenance:
    return prov


def _combine(a: Provenance, b: Provenance) -> Provenance:
    """Two-step conversion is only as trustworthy as its weaker half, and its
    method is the weaker half's method."""
    ladder = ["measured", "declared", "calculated", "inferred", "estimated"]
    method = max((a.method, b.method), key=lambda m: ladder.index(m)
                 if m in ladder else len(ladder))
    weaker = a if a.confidence <= b.confidence else b
    return _prov(weaker.source,
                 bounded_ref(f"{a.source_id}+{b.source_id}", "combined", 2),
                 weaker.retrieved, method, weaker.version,
                 min(a.confidence, b.confidence), weaker.license)


def _package_ref(package_id: str, row: str,
                 room: int = MAX_PROVENANCE_FIELD_LEN) -> str:
    """A package's id and the food row it was weighed with, the row readable."""
    tail = f"+{row}"
    return bounded_ref(package_id, "package", room=room - len(tail)) + tail


def _convert_package(amount: float, src: str, dst: str, src_kind: str | None,
                     dst_kind: str | None, *, food: FoodRecord | None,
                     dataset: Dataset | None,
                     package: PackageSize | None,
                     qualifier: str | None = None) -> Resolved | Unresolved:
    """(c) product/package-specific. The refusal branch is the headline one."""
    if package is None or (package.net_g is None and package.net_ml is None):
        which = src if src_kind == "package" else dst
        # Mutation-checked 2026-10-16: replacing this refusal with a lookup of
        # the food's own 'can' portion row makes 5 tests go red and returns
        # 190 g for "1 can tomatoes" — the plausible wrong answer. Do not.
        return Unresolved(
            "no_package_size",
            f"'{which}' has no known size for "
            f"{(food.description if food else 'this food')}: {PACKAGE_REFUSAL_NOTE}",
        )

    # A label is free text off a tin and an id is whatever the caller's record
    # held: either can be longer than Provenance allows, or carry a tab. The
    # declared size is still a fact we can convert, so the id is bounded here
    # rather than left to make the conversion raise.
    pid = bounded_ref(
        package.source_id or package.label or "caller-declared", "package")
    declared_by = package.source or PACKAGE_DEFAULT_SOURCE
    # Date AND licence come from the same place, or neither does. Taking
    # `retrieved` from the dataset's snapshot while hardcoding `license` from
    # the table below produced a Provenance citing the file's retrieval date
    # under a licence the file does not claim — half-delegated provenance is
    # how an ODbL duty goes missing.
    snapshot_prov = (
        dataset.provenance_for(declared_by, pid, "declared",
                               CONF_PACKAGE_DECLARED, CONVERT_VERSION)
        if (dataset is not None and not package.retrieved
            and dataset.retrieved_for(declared_by))
        else None
    )
    if snapshot_prov is not None:
        dprov = snapshot_prov
        retrieved = dprov.retrieved
    else:
        retrieved = package.retrieved
        dprov = _prov(declared_by, pid, retrieved, "declared", CONVERT_VERSION,
                      CONF_PACKAGE_DECLARED, _license_for(declared_by))

    if src_kind == "package" and dst_kind == "package":
        if src != dst:
            return Unresolved(
                "no_package_size",
                f"'{src}' and '{dst}' are different packages; {PACKAGE_REFUSAL_NOTE}",
            )
        return Resolved(amount, dst, dprov)

    if src_kind == "package":
        if package.net_g is not None:
            grams = amount * package.net_g
        elif package.net_ml is not None:
            if food is None or dataset is None:
                return Unresolved(
                    "food_required",
                    f"the package is declared in ml and {dst} is a weight; a food "
                    f"reference is needed to weigh it",
                )
            got = _volume_to_grams(amount * package.net_ml, "ml", food, dataset,
                                   qualifier=qualifier)
            if isinstance(got, Unresolved):
                return got
            grams, gprov = got
            if gprov.method == "inferred":    # an assumed state must stay visible
                dprov = _prov(declared_by, _package_ref(pid, gprov.source_id),
                              retrieved, "inferred", dprov.version,
                              min(dprov.confidence, gprov.confidence), dprov.license)
        else:  # pragma: no cover - the guard above proves one of the two is set
            return Unresolved("no_package_size", PACKAGE_REFUSAL_NOTE)
        if dst_kind == "mass":
            return Resolved(grams / MASS_G[dst], dst, dprov)
        if dst_kind == "volume":
            if package.net_ml is not None:
                # The declared millilitres divided by VOLUME_ML[dst]: the
                # region that figure is read in is part of the answer, so the
                # package citation names it beside the declared size.
                region = _volume_region(dst)
                if region is not None:
                    dprov = _prov(dprov.source,
                                  _region_ref(dprov.source_id, region),
                                  dprov.retrieved, dprov.method, dprov.version,
                                  dprov.confidence, dprov.license)
                return Resolved(amount * package.net_ml / VOLUME_ML[dst], dst, dprov)
            if food is None or dataset is None:
                return Unresolved(
                    "food_required",
                    f"the package is declared by weight and {dst} is a volume; a "
                    f"food reference is needed to convert it",
                )
            per_unit = _grams_per_volume(dst, food, qualifier=qualifier)
            if isinstance(per_unit, Unresolved):
                return per_unit
            unit_grams, row, conf, method, region = per_unit
            if method == "inferred":      # an assumed state must stay visible
                pid = _package_ref(pid, f"{food.source_id}#{row}")
            pid = _region_ref(pid, region)
            # The version slot has carried the package's LABEL here since
            # v0.2.4, which is kept so stored values do not change — but a
            # package with no label left it empty, and Provenance refuses an
            # empty version, so this one path raised. No label: our own rule
            # version, as every other path in this function stamps.
            return Resolved(grams / unit_grams, dst,
                            _prov(declared_by, pid, retrieved, method,
                                  bounded_ref(package.label or CONVERT_VERSION,
                                              "package"),
                                  min(CONF_PACKAGE_DECLARED, conf),
                                  dprov.license))
        return Unresolved(
            "no_package_size",
            f"converting a package into '{dst}' is not defined; {PACKAGE_REFUSAL_NOTE}",
        )

    # mass/volume -> package ("how many cans is 1.2 kg?")
    if package.net_g is not None and src_kind == "mass":
        return Resolved(amount * MASS_G[src] / package.net_g, dst, dprov)
    if package.net_ml is not None and src_kind == "volume":
        # The answer's unit is a package count, not a volume, so no region
        # segment: the citation names the declared size, and the gate has
        # already pinned the region the input figure is read in.
        return Resolved(amount * VOLUME_ML[src] / package.net_ml, dst, dprov)
    return Unresolved(
        "no_package_size",
        f"the declared package size is not in a dimension comparable to '{src}'; "
        f"{PACKAGE_REFUSAL_NOTE}",
    )


# --- free-text entry point ---------------------------------------------------

_UNICODE_FRACTIONS = {
    "½": Fraction(1, 2), "⅓": Fraction(1, 3), "⅔": Fraction(2, 3),
    "¼": Fraction(1, 4), "¾": Fraction(3, 4), "⅕": Fraction(1, 5),
    "⅙": Fraction(1, 6), "⅐": Fraction(1, 7),
    "⅛": Fraction(1, 8), "⅜": Fraction(3, 8), "⅝": Fraction(5, 8),
    "⅞": Fraction(7, 8),
}
_LEADING_PAREN_RE = re.compile(r"^\s*\([^)]*\)\s*")
_APPROXIMATORS = (
    "approximately", "approx.", "approx", "about", "around", "roughly", "scant",
    "heaping", "heaped", "generous", "a",
)


@dataclass(frozen=True)
class ParsedQuantity:
    amount: float | None
    unit: str | None
    size: str | None
    food_text: str


def _parse_amount(tokens: list[str]) -> tuple[float | None, list[str]]:
    """Leading number: '2', '1.5', '1/2', '1 1/2', '1½', '½'."""
    total = Fraction(0)
    taken = 0
    for tok in tokens:
        frac = None
        if tok in _UNICODE_FRACTIONS:
            frac = _UNICODE_FRACTIONS[tok]
        elif len(tok) > 1 and tok[-1] in _UNICODE_FRACTIONS and tok[:-1].isdigit():
            frac = Fraction(int(tok[:-1])) + _UNICODE_FRACTIONS[tok[-1]]
        else:
            try:
                frac = Fraction(tok)
            except (ValueError, ZeroDivisionError):
                frac = None
        if frac is None:
            break
        total += frac
        taken += 1
        # "1 1/2" is one quantity; "2 2" is not a thing, so stop after a
        # whole number followed by a fraction.
        if taken == 2:
            break
    if taken == 0:
        return None, tokens
    return float(total), tokens[taken:]


def parse_quantity(text: str) -> ParsedQuantity:
    """Split '3 medium onions' into (3, 'piece', 'medium', 'onions').

    Only as clever as the conversion engine needs. Recipe-line parsing proper
    (comments, alternatives, ranges) belongs to the importing app; this exists
    so callers and tests can express a real user phrase without hand-building
    four arguments.
    """
    raw = _LEADING_PAREN_RE.sub("", (text or "").strip())
    tokens = raw.split()
    while tokens and tokens[0].lower().strip(".") in _APPROXIMATORS:
        tokens.pop(0)
    tokens = [t for t in tokens if t]

    amount, tokens = _parse_amount([t.strip(",") for t in tokens])
    tokens = [t for t in tokens if t]
    tokens = [t for t in tokens if t.lower().strip(".") not in _APPROXIMATORS]

    size: str | None = None
    if tokens:
        low = [t.lower().strip(",.") for t in tokens]
        if len(low) >= 2 and f"{low[0]} {low[1]}" in SIZE_WORDS:
            size = f"{low[0]} {low[1]}"
            tokens = tokens[2:]
        elif low[0] in SIZE_WORDS:
            size = low[0]
            tokens = tokens[1:]

    unit: str | None = None
    if tokens:
        # 'us legal cup' before 'legal cup'/... before 'fl oz' before 'oz'.
        # The longest candidates first, but only exact vocabulary hits count:
        # the unit vocabulary is closed, so a three-token FOOD phrase can
        # never normalise and is never eaten ('2 cups chicken broth' keeps
        # its unit at 'cup' and its whole food phrase).
        for take in (3, 2, 1):
            if len(tokens) >= take:
                cand = normalise_unit(" ".join(t.strip(",.") for t in tokens[:take]))
                if cand is not None:
                    unit, tokens = cand, tokens[take:]
                    break

    # A size word can also sit after the unit ('1 slice, large').
    if size is None and tokens:
        low0 = tokens[0].lower().strip(",.")
        if low0 in SIZE_WORDS:
            size, tokens = low0, tokens[1:]

    food_text = " ".join(tokens).strip(" ,.;")
    if unit is None and size is not None and food_text:
        unit = "piece"        # '3 medium onions'
    return ParsedQuantity(amount=amount, unit=unit, size=size, food_text=food_text)


def _said_state(food: FoodRecord | None, food_text: str) -> str | None:
    """"sifted" for "sifted powdered sugar" when that is `food`, or None.

    Only a leading word, and only a state published for a food in ``AS_IS``.
    "Heavy cream, whipped" is left alone: after a comma it is an instruction
    for later, and the cup was measured before whipping.
    """
    if food is None or food.provider != "usda" or food.source_id not in AS_IS:
        return None
    word = food_text.lower().partition(" ")[0]
    return word if word in {p.qualifier for p in food.portions if p.qualifier} else None


def _as_convention(outcome):
    """Re-stamp a resolved value as an inferred one.

    The WEIGHT is still measured; the IDENTIFICATION is a convention, and the
    chain is only as strong as its weakest link. Presenting "2 cups flour" with
    the same confidence as an explicitly-named food would be the quiet
    overclaim this library exists to avoid.
    """
    from .rules.household_v1 import CONFIDENCE, VERSION

    if not getattr(outcome, "resolved", False):
        return outcome
    prov = outcome.provenance
    # The convention is appended to an id and a version that are already as
    # long as they are; what is appended stays readable and the rest is
    # shortened if the two no longer fit together.
    via = f" via {VERSION}"
    room = MAX_PROVENANCE_FIELD_LEN - len(via)
    package, plus, row = prov.source_id.rpartition("+")
    ref = (_package_ref(package, row, room) if plus and "?assumed=" in row
           else bounded_ref(prov.source_id, "id", room=room))
    return Resolved(
        outcome.value,
        outcome.unit,
        Provenance(
            source=prov.source,
            source_id=ref + via,
            retrieved=prov.retrieved,
            method="inferred",
            version=bounded_ref(
                prov.version, "versions",
                room=MAX_PROVENANCE_FIELD_LEN - len(VERSION) - 1) + f"+{VERSION}",
            confidence=min(prov.confidence, CONFIDENCE),
            license=prov.license,
        ),
    )


def convert_text(text: str, to_unit: str, *, dataset: Dataset | None = None,
                 package: PackageSize | None = None,
                 qualifier: str | None = None,
                 food_key: str | None = None,
                 region: str | None = None) -> Resolved | Unresolved:
    """Resolve a written quantity ('2 cups flour') into `to_unit`.

    Food resolution is the dataset's confidence-tiered matcher, and a LOW match
    refuses with the candidates rather than picking the first row. A reviewed
    cooking word ('1 cup rice') takes its usual food, stamped ``inferred``.

    **But only when the food actually matters.** Pounds to grams is the 1959
    yard-and-pound agreement, true of flour and feathers alike; millilitres to
    litres likewise. Resolving the food first made '2 lb flour' refuse as
    `ambiguous_food` against a real USDA import, where "flour" legitimately
    matches arrowroot, carob, millet and potato flour — a REGRESSION against a
    plain unit table, and invisible against a small fixture where nothing
    collides. So the definitional conversion is attempted first and the food is
    only consulted when the units cross dimensions.

    `qualifier` is a published preparation modifier ("chopped") accepted back
    from a `qualifier_required` refusal's options — the same entry point that
    refused answers the re-ask. It affects the step between volume and
    mass ONLY. Sizes re-ask through the text itself ('3
    small onions'), so there is no size parameter here.

    `food_key` is the food-name analogue of `qualifier`: the entry point that
    refused with `ambiguous_food` options accepts a tapped option's `value`
    back. A tapped key is an explicit human choice, so it bypasses the matcher
    and the household convention entirely; a key in no dataset refuses with
    `unknown_food` naming the key — never a silent fallback to the text.

    `region` is passed through to `convert`: the measuring-system hint pins
    every bare region-sensitive unit in the text ('1 cup' with region='metric'
    is 250 ml). A `region_required` refusal re-asks through this same entry
    point — a tapped option's `value` goes back in as `region`.
    """
    parsed = parse_quantity(text)
    if parsed.amount is None:
        return Unresolved("no_quantity", f'no amount found at the start of "{text}"')

    unit = parsed.unit
    # Same-dimension conversions are physics, not food science. Try that before
    # touching the dataset — it also means these keep working with no dataset
    # loaded at all.
    if unit is not None and parsed.size is None and package is None:
        physical = convert(parsed.amount, unit, to_unit, food=None,
                           dataset=dataset, region=region)
        if getattr(physical, "resolved", False):
            return physical

    if dataset is None:
        return Unresolved(
            "no_dataset",
            "a food-specific conversion needs the reference dataset; load "
            "one, or convert between like units",
        )

    food: FoodRecord | None = None
    if food_key is not None:
        # A tapped option's value is an explicit human choice: it IS the food,
        # so resolve_food and the household convention are bypassed entirely.
        # A key in no dataset refuses — never a silent fallback to the text.
        rec = dataset.food_record(food_key)
        if rec is None:
            return Unresolved(
                "unknown_food",
                f"no food with key {food_key!r} in the reference dataset",
            )
        food = rec
        if qualifier is None:
            qualifier = _said_state(food, parsed.food_text)
        if unit is None:
            unit = "piece"        # count default, mirroring the confident-match path
    elif parsed.food_text:
        match = dataset.resolve_food(parsed.food_text)
        if not match.candidates and qualifier is None:
            rest = dataset.resolve_food(parsed.food_text.partition(" ")[2])
            state = _said_state(rest.food, parsed.food_text)
            if state is not None:
                match, qualifier = rest, state
        # A bare cooking word ("flour", "milk") is ambiguous as DATA and
        # unambiguous as LANGUAGE; the answer is stamped as that assumption.
        if match.convention:
            usual = match.candidates[0][0]   # `food` is None for "rice": see UsualMeaning
            unit = unit or "piece"
            out = convert(parsed.amount, unit, to_unit, food=usual,
                          dataset=dataset, size=parsed.size, package=package,
                          qualifier=qualifier, region=region)
            # "shredded cheddar" already says which: when the written words
            # contain exactly one of the choices, that IS the answer.
            if (not out.resolved and out.reason == "qualifier_required"
                    and qualifier is None):
                words = set(tokenise(parsed.food_text))
                said = [o.value for o in out.options
                        if set(tokenise(o.value)) <= words]
                if len(said) == 1:
                    out = convert(parsed.amount, unit, to_unit, food=usual,
                                  dataset=dataset, size=parsed.size,
                                  package=package, qualifier=said[0],
                                  region=region)
            return _as_convention(out)
        if not match.candidates:
            return Unresolved(
                "unknown_food",
                f'no food in the reference dataset matches "{parsed.food_text}"',
            )
        if not match.confident:
            return Unresolved(
                "ambiguous_food",
                (f'"{parsed.food_text}" matches several foods; choose one:'
                 if len(match.candidates) > 1 else
                 f'"{parsed.food_text}" only loosely matches one food; '
                 "confirm it:"),
                # The option VALUE is the food KEY, not the source_id:
                # portion_grams, food_record and food all take the key, so a
                # host re-asks with opt.value and never parses the sentence
                # (food_by_source_id degrades to None by design). The matcher
                # already caps the candidate count.
                options=tuple(ReaskOption("food", rec.description, rec.key)
                              for rec, _ in match.candidates),
            )
        food = match.food
        if unit is None:
            unit = "piece"        # '3 onions'
    if unit is None:
        return Unresolved("unknown_unit", f'no unit found in "{text}"')

    return convert(parsed.amount, unit, to_unit, food=food, dataset=dataset,
                   size=parsed.size, package=package, qualifier=qualifier,
                   region=region)


__all__ = [
    "COUNT_UNITS",
    "PACKAGE_REFUSAL_NOTE",
    "PACKAGE_UNITS",
    "PackageSize",
    "ParsedQuantity",
    "Provenance",
    "Resolved",
    "Unresolved",
    "convert",
    "convert_text",
    "parse_quantity",
]
