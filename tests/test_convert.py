"""The conversion engine, including the user's real cases.

Expected grams come from the real USDA portion rows in the fixture, so where a
number here disagrees with folklore ("a cup of flour is 120 g") the dataset
wins — that is the entire point of importing it.
"""
import re

import pytest

from foodcore import (ReaskOption, SourceRecord, build_dataset, load_dataset,
                      rule_version)
from foodcore.convert import (
    CONF_COUNT_SIZED,
    CONF_COUNT_UNSIZED,
    CONF_PHYSICAL,
    CONF_PORTION_DIRECT,
    REGION_SOURCE_IDS,
    PackageSize,
    convert,
    convert_text,
    parse_quantity,
)
from foodcore.provenance import (
    MAX_PROVENANCE_FIELD_LEN,
    Provenance,
    Resolved,
    Unresolved,
    bounded_ref,
)
from foodcore.units import REGIONS

FLOUR = "168894"
ONION = "170000"
RICE_RAW = "168877"
RICE_COOKED = "168878"
EGG_WHITE = "172183"
ORANGE = "169097"
TOMATO_CAN = "170051"
HONEY = "169640"
MILK = "171265"
GARLIC = "169230"
OIL = "171413"
BREAD = "174924"
CELERY = "169988"
SPINACH = "168462"


def rec(dataset, fdc_id):
    """The full record for an FDC id, the way a host app asks for one.

    `Dataset.food(key)` is the lightweight candidate projection; the engines
    take a `FoodRecord`, which is what `food_record(key)` returns.
    """
    return dataset.food_record(f"usda:{fdc_id}")


def approx(value, expected, tol=0.01):
    assert value == pytest.approx(expected, rel=tol), f"{value} != {expected}"


# =========================================================================
# (a) exact physical conversion — method=measured, confidence 1.0
# =========================================================================

@pytest.mark.parametrize(("amount", "src", "dst", "expected"), [
    (1, "tsp", "ml", 4.92892),
    (2, "tbsp", "ml", 29.5736),
    (1, "lb", "g", 453.59237),
    (1.5, "pounds", "g", 680.388555),
    (16, "oz", "lb", 1.0),
    (1000, "g", "kg", 1.0),
])
def test_physical_conversions_need_no_food(amount, src, dst, expected):
    # Bare cup/pint/quart/gallon are NOT here: a region-sensitive unit with
    # nothing pinning its region is a region_required refusal, never a silent
    # US number (backlog #65 — see the region gate below).
    got = convert(amount, src, dst)
    assert isinstance(got, Resolved)
    approx(got.value, expected)
    assert got.unit == dst
    assert got.provenance.method == "measured"
    assert got.provenance.confidence == CONF_PHYSICAL


def test_physical_provenance_is_definitional_not_a_dataset_reading():
    prov = convert(1, "lb", "g").provenance
    assert prov.source == "internal"   # closed vocabulary; the citation...
    assert prov.source_id.startswith("intl-yard-and-pound-1959:")  # ...lives here
    assert prov.retrieved == "1959-07-01"       # intl. yard-and-pound agreement
    assert prov.license == "internal"


# =========================================================================
# (a2) region gate — a bare volume unit is never silently read as US
# =========================================================================

def test_a_bare_pint_never_silently_returns_the_us_number():
    """Backlog #65 AC1. 'pint' alone used to answer 473.176 ml stamped with
    the 1959 yard-and-pound citation — true for the pound, silent about
    pints, and naming no region. An Imperial kitchen reading that as its own
    pint is a 20% silent error, so the engine asks instead, and the detail
    names every figure on the table before asking."""
    got = convert(1, "pint", "ml")
    assert isinstance(got, Unresolved)
    assert got.reason == "region_required"
    assert "473.176" in got.detail        # the US figure, named as US
    assert "Imperial" in got.detail       # ... and the alternative, named
    # The options are the regions that define a pint, and each value is the
    # exact argument to pass back.
    assert [(o.kind, o.label, o.value) for o in got.options] == [
        ("region", "US customary pint", "us_customary"),
        ("region", "Imperial pint", "imperial"),
    ]


def test_an_imperial_pint_resolves_to_the_imperial_figure():
    got = convert(1, "imperial pint", "ml")
    assert isinstance(got, Resolved)
    approx(got.value, 568.261)
    # The citation names the region the figure was read in: the Imperial
    # gallon is the definition that region's volume figures come from.
    assert got.provenance.source_id == "imperial-gallon-1985:imperial pint->ml"


def test_a_metric_cup_resolves_to_250_ml():
    got = convert(1, "metric cup", "ml")
    assert isinstance(got, Resolved)
    approx(got.value, 250.0)
    assert got.provenance.source_id == "metric-cooking-cup:metric cup->ml"


def test_a_us_legal_cup_resolves_to_240_ml():
    got = convert(1, "us legal cup", "ml")
    assert isinstance(got, Resolved)
    approx(got.value, 240.0)
    assert got.provenance.source_id == "21-cfr-101-9:us legal cup->ml"


@pytest.mark.parametrize(("unit", "dst", "region", "expected"), [
    ("cup", "ml", "us_customary", 236.588),
    ("cup", "ml", "us_legal", 240.0),
    ("cup", "ml", "metric", 250.0),
    ("gallon", "l", "us_customary", 3.78541),
    ("pint", "ml", "imperial", 568.261),
])
def test_a_region_hint_pins_a_bare_unit(unit, dst, region, expected):
    """The region= hint is the Edibl/myMeal channel: one setting, and every
    bare region-sensitive unit in the call is read in that region."""
    got = convert(1, unit, dst, region=region)
    assert isinstance(got, Resolved)
    approx(got.value, expected)


def test_the_options_offer_only_regions_defining_every_unit_in_the_call():
    # cup -> ml: three cups exist, so three options.
    got = convert(1, "cup", "ml")
    assert [o.value for o in got.options] == ["us_customary", "us_legal", "metric"]
    assert [o.label for o in got.options] == [
        "US customary cup", "US legal cup", "metric cup"]
    assert "236.588" in got.detail and "240" in got.detail
    assert "250" in got.detail
    # cup -> pint: only the US customary system defines both, so the single
    # option is a confirm, not a guess.
    both = convert(1, "cup", "pint")
    assert [o.value for o in both.options] == ["us_customary"]
    assert [o.label for o in both.options] == ["US customary"]


def test_a_qualified_unit_contradicting_the_hint_is_refused():
    """Never silently prefer one: the call names two regions, so it gets no
    number until the caller drops one."""
    got = convert(1, "metric cup", "ml", region="us_legal")
    assert isinstance(got, Unresolved)
    assert got.reason == "region_conflict"


def test_a_hint_for_a_region_that_defines_no_unit_is_refused():
    """'metric' + 'pint' has no metric pint; the answer is a plain refusal,
    never a silent fallback to the US figure."""
    got = convert(1, "pint", "ml", region="metric")
    assert isinstance(got, Unresolved)
    assert got.reason == "region_conflict"


def test_an_unknown_region_is_refused_naming_the_valid_keys():
    got = convert(1, "cup", "ml", region="mars")
    assert isinstance(got, Unresolved)
    assert got.reason == "unknown_region"
    for key in ("us_customary", "us_legal", "metric", "imperial"):
        assert key in got.detail


def test_identity_needs_no_region():
    """No region-dependent number is produced, so the gate stands aside."""
    got = convert(1, "cup", "cup")
    assert isinstance(got, Resolved)
    approx(got.value, 1.0)


# --- Backlog #65: every volume answer names its region ------------------------

def test_region_source_ids_form_a_closed_vocabulary():
    """The anchors are exactly REGIONS — the same closed-vocabulary pattern as
    SOURCES and METHODS: a region outside the set has no id and cannot be
    invented. Anchors are bounded-ref-safe identifiers, never prose."""
    assert set(REGION_SOURCE_IDS) == set(REGIONS)
    for anchor in REGION_SOURCE_IDS.values():
        assert bounded_ref(anchor, "id") == anchor
        assert len(anchor) <= MAX_PROVENANCE_FIELD_LEN


@pytest.mark.parametrize(("unit", "dst", "region", "expected"), [
    # Single-definition US units: the us_customary anchor, the plain label
    # where the bare spelling names no region.
    ("fl oz", "ml", None, "intl-yard-and-pound-1959:US customary fl oz->ml"),
    ("tsp", "ml", None, "intl-yard-and-pound-1959:US customary tsp->ml"),
    # A hinted bare unit: the region it was pinned to names the answer. A
    # non-US hint rewrites the bare unit to its qualified key (self-naming);
    # us_customary keeps the bare key, so its label appears here.
    ("cup", "ml", "us_customary",
     "intl-yard-and-pound-1959:US customary cup->ml"),
    ("cup", "ml", "us_legal", "21-cfr-101-9:us legal cup->ml"),
    ("cup", "ml", "metric", "metric-cooking-cup:metric cup->ml"),
    ("gallon", "l", "imperial", "imperial-gallon-1985:imperial gallon->l"),
    # A qualified key names its own region in the key: no extra label.
    ("imperial pint", "ml", None, "imperial-gallon-1985:imperial pint->ml"),
    ("us legal cup", "ml", None, "21-cfr-101-9:us legal cup->ml"),
    ("metric cup", "ml", None, "metric-cooking-cup:metric cup->ml"),
    # The region can sit on either side of the pair.
    ("ml", "metric cup", None, "metric-cooking-cup:ml->metric cup"),
])
def test_a_same_dimension_volume_id_names_the_region(unit, dst, region,
                                                     expected):
    """Backlog #65 step 1: every same-dimension volume answer's citation
    leads with the region definition its figure is read in."""
    got = convert(1, unit, dst, region=region)
    assert isinstance(got, Resolved)
    assert got.provenance.source_id == expected


def test_mass_and_neutral_provenance_is_byte_identical():
    """Backlog #65 step 5: mass answers (lb->g, oz->g) and region-neutral
    pairs keep exactly the ids they always carried — the region naming rides
    on volume answers only, and an identity produces no region-dependent
    number."""
    for src, dst in (("lb", "g"), ("oz", "g"), ("g", "kg"), ("oz", "lb")):
        got = convert(1, src, dst)
        assert got.provenance.source_id == f"intl-yard-and-pound-1959:{src}->{dst}"
    assert convert(1, "ml", "l").provenance.source_id == \
        "intl-yard-and-pound-1959:ml->l"
    assert convert(1, "cup", "cup").provenance.source_id == \
        "intl-yard-and-pound-1959:cup->cup"


def test_a_hinted_metric_cup_weighed_through_a_us_row_names_the_region(dataset):
    """Backlog #65 step 2: the published cup row still wins the density (it
    is named), and the metric region the 250 mL figure is read in is named
    beside it — the row is the source, the anchor is the region."""
    flour = rec(dataset, FLOUR)
    got = convert(1, "cup", "g", food=flour, dataset=dataset, region="metric")
    assert isinstance(got, Resolved)
    approx(got.value, 250.0 * 125.0 / 236.588)
    assert got.provenance.source_id.startswith(FLOUR + "#")
    assert got.provenance.source_id.endswith("+metric-cooking-cup")


def test_a_published_row_answer_carries_no_region_segment(dataset):
    """Step 3: grams come from the row itself — no VOLUME_ML figure entered —
    so the row is the whole citation, exactly as before."""
    flour = rec(dataset, FLOUR)
    got = convert(1, "cup", "g", food=flour, dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 125.0)
    assert got.provenance.source_id.startswith(FLOUR + "#")
    assert "+" not in got.provenance.source_id


def test_a_us_only_unit_names_its_region_when_derived(dataset):
    """tsp has a single (US) definition in the table; deriving it through
    cream's assumed fluid row names that region beside the assumption."""
    cream = rec(dataset, "170859")   # heavy cream: the cup is published fluid
    got = convert(1, "tsp", "g", food=cream, dataset=dataset)
    assert isinstance(got, Resolved)
    assert "?assumed=fluid" in got.provenance.source_id
    assert got.provenance.source_id.endswith("+intl-yard-and-pound-1959")


def test_a_derived_mass_to_volume_answer_names_the_region(dataset):
    """The reverse direction reads the same way: the winning row is named,
    and the metric cup's region names the figure the grams are divided by."""
    flour = rec(dataset, FLOUR)
    got = convert(244, "g", "metric cup", food=flour, dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 244.0 / (250.0 * 125.0 / 236.588))
    assert got.provenance.source_id.startswith(FLOUR + "#")
    assert got.provenance.source_id.endswith("+metric-cooking-cup")


def test_a_package_answered_in_a_region_unit_names_that_region(dataset):
    """'1 quart carton' into metric cups: the declared millilitres divided by
    the metric cup's 250 mL — the package citation names the region."""
    pkg = PackageSize(net_ml=946.353, label="1 quart", source_id="pkg:q")
    flour = rec(dataset, FLOUR)
    got = convert(1, "carton", "metric cup", food=flour, dataset=dataset,
                  package=pkg)
    assert isinstance(got, Resolved)
    approx(got.value, 946.353 / 250.0)
    assert got.provenance.source_id == "pkg:q+metric-cooking-cup"


def test_a_published_portion_row_pins_the_region(dataset):
    """(c) USDA rows are read in their source's region, so a food with a
    published cup row answers a bare cup without being asked — and an
    explicit hint overrides that implicit pin."""
    flour = rec(dataset, FLOUR)
    got = convert(1, "cup", "g", food=flour, dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 125.0)
    hinted = convert(1, "cup", "g", food=flour, dataset=dataset,
                     region="metric")
    assert isinstance(hinted, Resolved)
    approx(hinted.value, 250.0 * 125.0 / 236.588)


def test_convert_text_parses_and_resolves_region_qualified_units():
    parsed = parse_quantity("2 us legal cups flour")
    assert parsed.unit == "us legal cup"
    assert parsed.food_text == "flour"
    # The trigram must not eat three-token food phrases.
    parsed = parse_quantity("2 cups chicken broth")
    assert parsed.unit == "cup"
    assert parsed.food_text == "chicken broth"

    got = convert_text("1 metric cup", "ml")
    assert isinstance(got, Resolved)
    approx(got.value, 250.0)

    got = convert_text("2 us legal cups", "ml")
    assert isinstance(got, Resolved)
    approx(got.value, 480.0)

    got = convert_text("1 cup", "ml", region="metric")
    assert isinstance(got, Resolved)
    approx(got.value, 250.0)


def test_user_case_240_g_egg_whites(dataset):
    """'240 g egg whites' is already a weight: identity, measured, 1.0."""
    got = convert_text("240 g egg whites", "g", dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 240.0)
    assert got.provenance.method == "measured"
    assert got.provenance.confidence == 1.0


# =========================================================================
# (b) ingredient-dependent volume -> mass — method=calculated
# =========================================================================

def test_user_case_2_cups_flour(dataset):
    """USDA 168894: 1 cup = 125 g, so two cups is 250 g. (Folk wisdom says
    120-140 g/cup; the measured record is what we ship.)"""
    got = convert_text("2 cups flour", "g", dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 250.0)
    assert got.unit == "g"
    assert got.provenance.method == "calculated"
    assert got.provenance.source == "usda"
    assert got.provenance.source_id.startswith(FLOUR + "#")
    assert got.provenance.license == "CC0-1.0"
    assert got.provenance.confidence == 0.9


def test_user_case_2_tablespoons_honey(dataset):
    """USDA 169640: 1 tbsp honey = 21 g."""
    got = convert_text("2 tablespoons honey", "g", dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 42.0)
    assert got.provenance.method == "calculated"


def test_the_same_volume_of_different_foods_differs(dataset):
    """The reason (b) cannot be folded into (a): a cup is not a weight."""
    flour = convert_text("1 cup flour", "g", dataset=dataset).value
    honey = convert_text("1 cup honey", "g", dataset=dataset).value
    oil = convert_text("1 cup olive oil", "g", dataset=dataset).value
    approx(flour, 125.0)
    approx(honey, 339.0)
    approx(oil, 216.0)


def test_volume_unit_without_its_own_portion_row_derives_a_density(dataset):
    """Milk publishes cup/tbsp/fl oz/quart but not litres. 244 g per 236.588 ml
    is 1.0313 g/ml, so 2 l is ~2062 g — derived, and flagged as less certain
    than a direct portion row."""
    got = convert(2, "l", "g", food=rec(dataset, MILK), dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 2062.6, tol=0.005)
    assert got.provenance.method == "calculated"
    assert got.provenance.confidence == 0.8


def test_mass_to_volume_uses_the_same_density(dataset):
    got = convert(244, "g", "cup", food=rec(dataset, MILK), dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 1.0)
    assert got.provenance.method == "calculated"


@pytest.mark.parametrize(("phrase", "expect_in_detail"), [
    # 'cup, chopped' 160 g vs 'cup, sliced' 115 g — a 39% spread
    ("1 cup onions", ("chopped", "sliced")),
    # 'cup packed' 220 g vs 'cup unpacked' 145 g — a 52% spread
    ("1 cup brown sugar", ("packed", "unpacked")),
])
def test_a_bare_cup_is_refused_when_only_prepared_cups_are_published(
    dataset, phrase, expect_in_detail
):
    """The dataset has rows that would answer this, and they disagree with each
    other by up to 2x. Choosing one silently is the fabrication being refused."""
    got = convert_text(phrase, "g", dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "qualifier_required"
    for word in expect_in_detail:
        assert word in got.detail


def test_a_measure_published_only_prepared_is_not_derived_from_another(dataset):
    """Cream publishes 'cup, whipped' (120 g) and 'cup, fluid' (238 g), and a
    plain 'fl oz' (29.8 g). Until 0.3.0 the fl oz answered for the cup, at
    238.4 g and as if it had been measured; now the published fluid row does,
    and says what was assumed."""
    got = convert_text("1 cup cream", "g", dataset=dataset)
    approx(got.value, 238.0)
    assert "?assumed=fluid" in got.provenance.source_id
    whipped = convert_text("1 cup cream", "g", dataset=dataset, qualifier="whipped")
    approx(whipped.value, 120.0)
    # A measure with no row of its own derives from that same row, so it makes
    # the same assumption and must not look surer of itself.
    derived = convert_text("1 tsp cream", "g", dataset=dataset)
    assert derived.provenance.confidence == got.provenance.confidence
    assert "?assumed=fluid" in derived.provenance.source_id
    approx(derived.value, 238 / 48, tol=0.02)


def test_volume_to_mass_without_a_food_is_refused():
    got = convert(1, "cup", "g")
    assert isinstance(got, Unresolved)
    # The region gate sits BEFORE the food/grams branch: a bare cup is asked
    # about first, whether or not a food was named (backlog #65).
    assert got.reason == "region_required"
    assert "cup" in got.detail


# =========================================================================
# (c) product / package specific — the headline refusal
# =========================================================================

def test_user_case_1_can_tomatoes_is_unresolved(dataset):
    """Spec FR-02's acceptance criterion. The dataset DOES publish a 'can'
    portion for this food (190 g drained), and using it would be the plausible
    wrong answer — a UK tin is 400 g."""
    got = convert_text("1 can tomatoes", "g", dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "no_package_size"
    assert "package" in got.detail


def test_the_dataset_really_does_contain_a_tempting_can_row(dataset):
    """Mutation canary: if someone 'fixes' the refusal by using this row, the
    test above goes red — and this one documents what they would have used."""
    can_rows = [p for p in rec(dataset, TOMATO_CAN).portions if p.measure == "can"]
    assert can_rows and can_rows[0].gram_weight == 190.0


@pytest.mark.parametrize("unit", ["can", "tin", "jar", "bottle", "package",
                                  "packet", "box", "container", "carton"])
def test_every_package_unit_refuses_without_a_declared_size(dataset, unit):
    got = convert(1, unit, "g", food=rec(dataset, TOMATO_CAN), dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "no_package_size"


def test_a_declared_package_size_resolves_as_declared(dataset):
    pkg = PackageSize(net_g=400.0, label="Mutti polpa 400g",
                      source_id="ean:8005110012345", retrieved="2026-10-01")
    got = convert(2, "can", "g", food=rec(dataset, TOMATO_CAN), dataset=dataset,
                  package=pkg)
    assert isinstance(got, Resolved)
    approx(got.value, 800.0)
    assert got.provenance.method == "declared"
    assert got.provenance.source == "internal"  # caller-declared, not a dataset
    assert got.provenance.version == "convert/2"
    assert got.provenance.source_id == "ean:8005110012345"
    assert got.provenance.confidence == 0.95


def test_a_declared_package_in_ml_is_weighed_through_the_food(dataset):
    """A 1-litre carton of milk weighs more than a kilo."""
    pkg = PackageSize(net_ml=1000.0, label="1 l carton", source_id="pkg:milk-1l")
    got = convert(1, "carton", "g", food=rec(dataset, MILK), dataset=dataset,
                  package=pkg)
    assert isinstance(got, Resolved)
    approx(got.value, 1031.3, tol=0.005)


def test_mass_to_package_count(dataset):
    pkg = PackageSize(net_g=400.0, source_id="pkg:tin-400")
    got = convert(1.2, "kg", "can", food=rec(dataset, TOMATO_CAN),
                  dataset=dataset, package=pkg)
    assert isinstance(got, Resolved)
    approx(got.value, 3.0)


def test_package_refusal_survives_an_empty_package(dataset):
    got = convert(1, "can", "g", food=rec(dataset, TOMATO_CAN), dataset=dataset,
                  package=PackageSize())
    assert isinstance(got, Unresolved)
    assert got.reason == "no_package_size"


# =========================================================================
# (d) estimated count -> mass — method=estimated, lower confidence
# =========================================================================

def test_user_case_3_medium_onions(dataset):
    """USDA 170000: 1 medium onion = 110 g."""
    got = convert_text("3 medium onions", "g", dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 330.0)
    assert got.provenance.method == "estimated"
    assert got.provenance.confidence == CONF_COUNT_SIZED
    assert got.provenance.confidence < CONF_PHYSICAL


@pytest.mark.parametrize(("phrase", "expected"), [
    ("3 small onions", 210.0),
    ("3 medium onions", 330.0),
    ("3 large onions", 450.0),
])
def test_size_words_change_the_answer(dataset, phrase, expected):
    approx(convert_text(phrase, "g", dataset=dataset).value, expected)


def test_count_units_are_first_class(dataset):
    approx(convert_text("4 cloves garlic", "g", dataset=dataset).value, 12.0)
    approx(convert_text("2 slices bread", "g", dataset=dataset).value, 58.0)
    approx(convert_text("1 bunch spinach", "g", dataset=dataset).value, 340.0)
    approx(convert_text("2 medium stalks celery", "g", dataset=dataset).value, 80.0)


def test_a_sizeless_count_is_resolved_at_lower_confidence(dataset):
    """'1 onion' — the dataset only knows small/medium/large, so standing
    'medium' in is a convention and must be reported as the weakest estimate."""
    got = convert(1, "piece", "g", food=rec(dataset, ONION), dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 110.0)
    assert got.provenance.method == "estimated"
    assert got.provenance.confidence == CONF_COUNT_UNSIZED
    assert "size=medium" in got.provenance.source_id   # the assumption is visible


def test_a_size_the_dataset_does_not_publish_is_refused(dataset):
    got = convert(1, "piece", "g", food=rec(dataset, ONION), dataset=dataset,
                  size="jumbo")
    assert isinstance(got, Unresolved)
    assert got.reason == "no_portion_record"
    assert "large" in got.detail        # tells the caller what IS available


def test_user_case_1_5_pounds_oranges_gives_an_approximate_count(dataset):
    """680.4 g at 131 g per orange is about 5 oranges. Not rounded here — the
    caller decides whether that reads as '5' or '5-6' — but it is flagged as
    the weakest method in the module."""
    got = convert_text("1.5 pounds oranges", "piece", dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 5.194, tol=0.01)
    assert round(got.value) == 5
    assert got.unit == "piece"
    assert got.provenance.method == "estimated"
    assert got.provenance.confidence <= 0.4


def test_mass_to_count_for_egg_whites(dataset):
    """240 g of egg white is about 7 large whites (33 g each)."""
    got = convert(240, "g", "piece", food=rec(dataset, EGG_WHITE),
                  dataset=dataset, size="large")
    assert isinstance(got, Resolved)
    approx(got.value, 7.27, tol=0.01)
    assert got.provenance.method == "estimated"


def test_count_to_count_in_the_same_unit_is_measured(dataset):
    got = convert(3, "clove", "clove", food=rec(dataset, GARLIC), dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 3.0)
    assert got.provenance.method == "measured"


def test_a_count_with_no_portion_record_is_refused(dataset):
    got = convert(1, "fillet", "g", food=rec(dataset, FLOUR), dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "no_portion_record"


# =========================================================================
# The four kinds are distinguishable from the outside
# =========================================================================

def test_each_kind_reports_its_own_method(dataset):
    kinds = {
        "physical": convert(1, "lb", "g"),
        "ingredient": convert_text("1 cup flour", "g", dataset=dataset),
        "package": convert(1, "can", "g", food=rec(dataset, TOMATO_CAN),
                           dataset=dataset,
                           package=PackageSize(net_g=400.0, source_id="x")),
        "count": convert_text("1 medium onion", "g", dataset=dataset),
    }
    assert kinds["physical"].provenance.method == "measured"
    assert kinds["ingredient"].provenance.method == "calculated"
    assert kinds["package"].provenance.method == "declared"
    assert kinds["count"].provenance.method == "estimated"
    confidences = [kinds[k].provenance.confidence
                   for k in ("physical", "package", "ingredient", "count")]
    assert confidences == sorted(confidences, reverse=True), (
        "confidence must fall as the evidence weakens"
    )


def test_every_resolution_carries_full_provenance(dataset):
    got = convert_text("2 cups flour", "g", dataset=dataset)
    p = got.provenance
    assert isinstance(p, Provenance)
    assert all([p.source, p.source_id, p.retrieved, p.method, p.version,
                p.license])
    assert 0.0 < p.confidence <= 1.0


def test_a_two_step_conversion_is_only_as_good_as_its_weaker_half(dataset):
    """mass -> count chains a measured step onto an estimated one; the result
    must not advertise the measured half's confidence."""
    got = convert_text("1.5 pounds oranges", "piece", dataset=dataset)
    assert got.provenance.method == "estimated"
    assert got.provenance.confidence < CONF_PHYSICAL


# =========================================================================
# Raw vs cooked must not merge (spec FR-01)
# =========================================================================

def test_one_cup_of_rice_takes_the_household_default_and_says_so(dataset):
    """This test previously asserted a REFUSAL, and the change is deliberate.

    The rule FR-01 states is that raw and cooked must not be MERGED — treated
    as one food. That still holds: "rice" and "cooked rice" resolve to two
    different FDC rows weighing 185 g and 158 g per cup (the test below proves
    it). What changed is what happens to an UNQUALIFIED word.

    Refusing was defensible in isolation and useless in practice: a recipe
    measuring rice measures it dry, and refusing left the caller with nothing
    at all rather than with a labelled default. So an unqualified word now
    takes the household convention — at `inferred` and a confidence of 0.6,
    materially below a named food's 0.9, with the rule version in its
    provenance so the assumption is traceable.

    Defaulting is not merging. The distinction is the whole argument, and if a
    future change blurs it, this comment is where to start.
    """
    got = convert_text("1 cup rice", "g", dataset=dataset)

    assert getattr(got, "resolved", False), f"{got.reason}: {got.detail}"
    approx(got.value, 185.0)                       # raw, as a recipe measures it
    assert got.provenance.method == "inferred"     # not presented as measured
    assert got.provenance.confidence <= 0.6
    assert "household/" in got.provenance.version


def test_raw_and_cooked_rice_convert_to_different_weights(dataset):
    raw = convert_text("1 cup raw rice", "g", dataset=dataset)
    cooked = convert_text("1 cup cooked rice", "g", dataset=dataset)
    approx(raw.value, 185.0)
    approx(cooked.value, 158.0)
    assert raw.value != cooked.value
    assert raw.provenance.source_id.startswith(RICE_RAW + "#")
    assert cooked.provenance.source_id.startswith(RICE_COOKED + "#")


def test_dry_and_cooked_oats_also_differ(dataset):
    dry = convert_text("1 cup dry oats", "g", dataset=dataset)
    cooked = convert_text("1 cup cooked oats", "g", dataset=dataset,
                          food_key=dataset.resolve_food("cooked oats")
                          .candidates[0][0].key)
    approx(dry.value, 81.0)
    approx(cooked.value, 234.0)


# =========================================================================
# Refusals, enumerated
# =========================================================================

@pytest.mark.parametrize(("call", "reason"), [
    (lambda d: convert(0, "cup", "ml"), "nonpositive_amount"),
    (lambda d: convert(-1, "cup", "ml"), "nonpositive_amount"),
    (lambda d: convert(1, "furlong", "g"), "unknown_unit"),
    (lambda d: convert(1, "cup", "parsec"), "unknown_unit"),
    # A bare cup with no food and no region hint is asked about its REGION
    # before anything else (the gate runs before the food/grams branch).
    (lambda d: convert(1, "cup", "g"), "region_required"),
    (lambda d: convert_text("1 can tomatoes", "g", dataset=d), "no_package_size"),
    # "rice" now takes the household default; a word with NO convention and
    # several genuine matches is still the refusal this case exists to pin.
    (lambda d: convert_text("1 cup grain", "g", dataset=d), "ambiguous_food"),
    (lambda d: convert_text("2 cups unobtainium", "g", dataset=d), "unknown_food"),
    (lambda d: convert_text("flour", "g", dataset=d), "no_quantity"),
    (lambda d: convert_text("1 cup onions", "g", dataset=d), "qualifier_required"),
    (lambda d: convert(1, "piece", "g", food=rec(d, ONION), dataset=d,
                       size="jumbo"), "no_portion_record"),
])
def test_refusal_reasons(dataset, call, reason):
    got = call(dataset)
    assert isinstance(got, Unresolved), f"expected a refusal, got {got}"
    assert got.reason == reason
    assert got.detail, "a refusal must say what was missing"


def test_a_refusal_never_carries_a_number(dataset):
    got = convert_text("1 can tomatoes", "g", dataset=dataset)
    assert not hasattr(got, "value")


# =========================================================================
# The re-ask contract: options on the 'say which' refusals
# =========================================================================

def test_a_qualifier_refusal_carries_the_published_qualifiers_as_options(dataset):
    got = convert_text("1 cup onions", "g", dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "qualifier_required"
    # The choices are data, not just prose: each value is the exact argument
    # that re-asks through the same entry point that refused.
    assert got.options == (
        ReaskOption("qualifier", "chopped", "chopped"),
        ReaskOption("qualifier", "sliced", "sliced"),
    )


def test_naming_the_qualifier_resolves_through_convert_text(dataset):
    got = convert_text("1 cup onions", "g", dataset=dataset, qualifier="chopped")
    assert isinstance(got, Resolved)
    approx(got.value, 160.0)
    # Provenance is stamped from the row the caller's choice selected — the
    # re-ask loses nothing a direct portion answer would carry.
    assert got.provenance.method == "calculated"
    assert got.provenance.confidence == CONF_PORTION_DIRECT
    assert got.provenance.source_id.startswith(ONION + "#")
    # The record-level entry point takes the same choice.
    direct = convert(1, "cup", "g", food=rec(dataset, ONION), dataset=dataset,
                     qualifier="chopped")
    assert isinstance(direct, Resolved)
    approx(direct.value, 160.0)


def test_an_unknown_qualifier_still_refuses_with_the_same_options(dataset):
    got = convert_text("1 cup onions", "g", dataset=dataset, qualifier="diced")
    assert isinstance(got, Unresolved)
    assert got.reason == "qualifier_required"
    # No guessing, no crash: a choice the dataset does not publish changes
    # nothing about the refusal.
    assert got.options == (
        ReaskOption("qualifier", "chopped", "chopped"),
        ReaskOption("qualifier", "sliced", "sliced"),
    )


def test_a_named_qualifier_never_falls_back_to_density(dataset):
    """Cream HAS a density (its unqualified tbsp row), so without the
    skip-rule an unknown qualifier would silently answer ~240 g. Deriving from
    density would answer a preparation the dataset does not publish; a named
    qualifier that misses must refuse, not approximate."""
    got = convert_text("1 cup cream", "g", dataset=dataset, qualifier="cubed")
    assert isinstance(got, Unresolved)
    assert got.reason == "qualifier_required"
    assert got.options == (
        ReaskOption("qualifier", "fluid", "fluid"),
        ReaskOption("qualifier", "whipped", "whipped"),
    )


def write_sized_only_dataset(path):
    """A food with sized rows but no medium and no sizeless row, so a bare
    count has no convention to stand in and must ask which size."""
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:900001", "name": "Turnips, raw", "provider": "usda",
                "source_id": "900001"}],
        portions=[
            {"food_key": "usda:900001", "measure": "piece", "size": "small",
             "grams": 80.0, "method": "measured", "confidence": 0.95,
             "source_id": "t1"},
            {"food_key": "usda:900001", "measure": "piece", "size": "large",
             "grams": 200.0, "method": "measured", "confidence": 0.95,
             "source_id": "t2"},
        ],
        nutrients=[],
    )
    return path


def test_size_required_carries_the_published_sizes_as_options(tmp_path):
    dataset = load_dataset(write_sized_only_dataset(str(tmp_path / "fc.sqlite")))

    got = convert_text("3 turnips", "g", dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "size_required"
    # Only rows a re-ask can resolve become options — sorted, unqualified,
    # sized — and the same list the detail sentence names.
    assert got.options == (
        ReaskOption("size", "large", "large"),
        ReaskOption("size", "small", "small"),
    )
    assert "large" in got.detail and "small" in got.detail

    # The text re-ask with the size word resolves through the same entry.
    reask = convert_text("3 small turnips", "g", dataset=dataset)
    assert isinstance(reask, Resolved)
    approx(reask.value, 240.0)
    assert reask.provenance.method == "estimated"
    assert reask.provenance.confidence == CONF_COUNT_SIZED


def test_a_named_size_the_dataset_does_not_publish_carries_no_options(tmp_path):
    """Options accompany the 'say which' refusals only: when the caller NAMED
    a size and the row is missing, the prose list stays prose, so a host can
    pair reason with options cleanly."""
    dataset = load_dataset(write_sized_only_dataset(str(tmp_path / "fc.sqlite")))

    got = convert_text("3 jumbo turnips", "g", dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "no_portion_record"
    assert "large" in got.detail and "small" in got.detail
    assert got.options == ()


def test_ambiguous_food_carries_the_candidates_as_food_options(dataset):
    match = dataset.resolve_food("grain")
    assert not match.confident and len(match.candidates) > 1

    got = convert_text("1 cup grain", "g", dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "ambiguous_food"
    # The options mirror the matcher's candidates — same order — and the VALUE
    # is the food KEY, not the source_id, because portion_grams, food_record
    # and food all take the key.
    assert got.options == tuple(
        ReaskOption("food", record.description, record.key)
        for record, _ in match.candidates
    )

    # The re-ask loop, with no prose parsing: each option value goes straight
    # back into the dataset and resolves.
    for opt in got.options:
        record = dataset.food_record(opt.value)
        assert record is not None
        assert record.key == opt.value
        outcome = dataset.portion_grams(opt.value, "cup",
                                        version=rule_version("convert"))
        assert outcome.resolved is True
        assert outcome.value > 0


# =========================================================================
# The one-tap path: food_key takes an ambiguous_food option's value back
# =========================================================================

def test_a_tapped_food_key_round_trips_and_splits_raw_from_cooked(dataset):
    """The option VALUE fed straight back is an explicit human choice: the
    keyed answer carries named-food provenance, and the matcher and the
    household convention are both bypassed."""
    cooked_key = rec(dataset, RICE_COOKED).key
    raw_key = rec(dataset, RICE_RAW).key

    cooked = convert_text("1 cup rice", "g", dataset=dataset, food_key=cooked_key)
    raw = convert_text("1 cup rice", "g", dataset=dataset, food_key=raw_key)

    assert isinstance(cooked, Resolved)
    assert isinstance(raw, Resolved)
    # The state split is decided by the KEY, not the sentence: bare '1 cup
    # rice' takes the 185 g household default, so the cooked-key answer is
    # not the convention's number...
    approx(cooked.value, 158.0)
    approx(raw.value, 185.0)
    assert cooked.value != raw.value
    assert cooked.value != 185.0
    # ...it is named-food provenance stamped from the row the key selected:
    # the method and confidence a direct portion answer carries, with none
    # of the convention's stamps (method 'inferred', conf <= 0.6, 'household/'
    # in the version).
    assert cooked.provenance.method == "calculated"
    assert cooked.provenance.confidence == CONF_PORTION_DIRECT
    assert cooked.provenance.source_id.startswith(RICE_COOKED + "#")
    assert raw.provenance.source_id.startswith(RICE_RAW + "#")
    assert "household/" not in cooked.provenance.version


def test_an_unknown_food_key_refuses_instead_of_falling_back(dataset):
    """A key in no dataset is a refusal naming the key, never a silent
    re-route to the text: the same sentence without the key resolves."""
    got = convert_text("1 cup rice", "g", dataset=dataset,
                       food_key="usda:does-not-exist")
    assert isinstance(got, Unresolved)
    assert got.reason == "unknown_food"
    assert "usda:does-not-exist" in got.detail
    # No silent fallback: the bare text would have taken the 185 g default.
    default = convert_text("1 cup rice", "g", dataset=dataset)
    assert isinstance(default, Resolved)
    approx(default.value, 185.0)


def test_one_tap_finishes_an_ambiguous_food_refusal(dataset):
    """End to end from a real refusal: the first option's value, fed straight
    back, completes the conversion in one call — no prose parsing."""
    got = convert_text("1 cup grain", "g", dataset=dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "ambiguous_food"
    assert got.options, "the refusal must offer the candidates"

    opt = got.options[0]
    done = convert_text("1 cup grain", "g", dataset=dataset, food_key=opt.value)
    assert isinstance(done, Resolved), f"expected a resolved answer: {done}"
    assert done.unit == "g"
    # The same number the dataset's own portion answer gives for that key.
    expected = dataset.portion_grams(opt.value, "cup",
                                     version=rule_version("convert"))
    assert expected.resolved is True
    approx(done.value, expected.value)


# =========================================================================
# Free-text parsing
# =========================================================================

@pytest.mark.parametrize(("text", "amount", "unit", "size", "food"), [
    ("2 cups flour", 2.0, "cup", None, "flour"),
    ("1 1/2 cups milk", 1.5, "cup", None, "milk"),
    ("1/2 cup sugar", 0.5, "cup", None, "sugar"),
    ("1½ cups milk", 1.5, "cup", None, "milk"),
    ("½ cup milk", 0.5, "cup", None, "milk"),
    ("3 medium onions", 3.0, "piece", "medium", "onions"),
    ("3 onions", 3.0, None, None, "onions"),
    ("1 can tomatoes", 1.0, "can", None, "tomatoes"),
    ("1.5 pounds oranges", 1.5, "lb", None, "oranges"),
    ("240 g egg whites", 240.0, "g", None, "egg whites"),
    ("4 cloves garlic", 4.0, "clove", None, "garlic"),
    ("2 fl oz lemon juice", 2.0, "fl oz", None, "lemon juice"),
    ("about 2 cups milk", 2.0, "cup", None, "milk"),
    ("1 slice, large bread", 1.0, "slice", "large", "bread"),
])
def test_parse_quantity(text, amount, unit, size, food):
    p = parse_quantity(text)
    assert (p.amount, p.unit, p.size) == (amount, unit, size)
    assert p.food_text == food


def test_a_bare_count_assumes_a_whole_piece(dataset):
    """'3 onions' has no unit word; the unit is 'one whole onion'."""
    got = convert_text("3 onions", "g", dataset=dataset)
    assert isinstance(got, Resolved)
    approx(got.value, 330.0)
    assert got.provenance.confidence == CONF_COUNT_UNSIZED


# --- the food only matters when the units cross dimensions ------------------

def test_a_mass_to_mass_conversion_does_not_need_to_identify_the_food(dataset):
    """REGRESSION, found by running a REAL USDA import rather than the fixture.

    Pounds to grams is the 1959 yard-and-pound agreement — true of flour and of
    feathers. Resolving the food first made '2 lb flour' refuse as
    `ambiguous_food`, because against 7,793 real foods "flour" legitimately
    matches arrowroot, carob, millet and potato flour. That is a REGRESSION
    against a plain unit table, and it is invisible against a 37-food fixture
    where nothing collides — which is exactly why it shipped.
    """
    for text, expected in (("2 lb flour", 907.18474),
                           ("240 g egg whites", 240.0),
                           ("1 kg rice", 1000.0)):
        got = convert_text(text, "g", dataset=dataset)
        assert getattr(got, "resolved", False), f"{text}: {got.reason} {got.detail}"
        assert got.value == pytest.approx(expected, rel=1e-6)
        # And it is definitional, not a lookup.
        assert got.provenance.method == "measured"


def test_like_unit_conversions_work_with_no_dataset_at_all():
    """They are physics; a host app with no reference data imported must still
    get them. Previously this raised AttributeError on `dataset.resolve_food`,
    which also broke the module's never-raises contract."""
    got = convert_text("2 lb flour", "g")

    assert getattr(got, "resolved", False)
    assert got.value == pytest.approx(907.18474, rel=1e-6)


def test_a_cross_dimension_conversion_without_a_dataset_refuses_cleanly():
    """Volume to mass needs a density, which needs the food. With no dataset
    that is an honest Unresolved — not an exception."""
    got = convert_text("2 cups flour", "g")

    assert not getattr(got, "resolved", False)
    assert got.reason == "no_dataset"


# --- ids the engine composes are never why a conversion raises --------------
# convert() promises Resolved | Unresolved. It builds provenance ids out of a
# package's label, a dataset's row ids, two ids joined, an id plus the
# household convention — none of them a value the caller passed as provenance,
# all of them able to break Provenance's 128-character / no-control-character
# rule. Each test below resolved on v0.2.4, and raised ValueError before the
# ids went through provenance.bounded_ref (mutation-checked 2026-12-25, site
# by site).

LONG_LABEL = "Chopped tomatoes in rich tomato juice, " * 4


@pytest.mark.parametrize("package", [
    PackageSize(net_g=400, label=LONG_LABEL),            # 156 characters
    PackageSize(net_g=400, label="Chopped\ttomatoes"),   # a tab off a spreadsheet
    PackageSize(net_g=400, source_id="0001234\n"),       # a barcode with its newline
])
def test_a_package_whose_label_or_id_provenance_would_refuse_still_converts(package):
    got = convert(1, "can", "g", package=package)
    assert isinstance(got, Resolved) and got.value == 400.0
    assert re.fullmatch(r"package\(1:[0-9a-f]{12}\)", got.provenance.source_id)

    same = convert(2, "can", "can", package=package)
    assert isinstance(same, Resolved) and same.value == 2
    assert same.provenance.source_id == got.provenance.source_id


def test_a_long_package_label_still_converts_to_a_volume(dataset):
    got = convert(1, "can", "cup", package=PackageSize(net_g=400, label=LONG_LABEL),
                  food=rec(dataset, FLOUR), dataset=dataset)
    assert isinstance(got, Resolved)
    assert re.fullmatch(r"package\(1:[0-9a-f]{12}\)", got.provenance.source_id)
    assert len(got.provenance.version) <= 128


def test_a_package_with_no_label_still_converts_to_a_volume(dataset):
    """Raised "provenance version is required" on v0.2.4 and since: this one
    path stamped the label as the version, and an unlabelled package has none.
    Mutation-checked 2026-12-25 (`or CONVERT_VERSION` removed -> ValueError)."""
    flour = rec(dataset, FLOUR)
    per_cup = convert(1, "cup", "g", food=flour, dataset=dataset).value

    got = convert(1, "can", "cup", package=PackageSize(net_g=400),
                  food=flour, dataset=dataset)

    assert isinstance(got, Resolved)
    assert got.value == pytest.approx(400.0 / per_cup)
    assert got.provenance.version == rule_version("convert")
    assert got.provenance.source_id == "caller-declared"


def test_a_package_id_that_fits_is_cited_verbatim():
    assert convert(1, "can", "g", package=PackageSize(
        net_g=400, label="400 g tin")).provenance.source_id == "400 g tin"
    assert convert(1, "can", "g", package=PackageSize(
        net_g=400, source_id="0001234")).provenance.source_id == "0001234"


def write_flours(path, food_id="168894", cup_id="p1", piece_id="p2"):
    """Three flours, so a bare "flour" is ambiguous and the household
    convention decides; the all-purpose one carries the ids under test."""
    foods = [(food_id, "Wheat flour, white, all-purpose, enriched, bleached"),
             ("170684", "Arrowroot flour"), ("169999", "Carob flour")]
    build_dataset(
        path,
        sources=[SourceRecord("usda", "x", "2025-04-01", "CC0-1.0")],
        foods=[{"key": f"usda:{fid}", "name": name, "provider": "usda",
                "source_id": fid} for fid, name in foods],
        portions=[
            {"food_key": f"usda:{fid}", "measure": measure, "grams": g,
             "method": "measured", "confidence": 0.95,
             "source_id": pid if fid == food_id else "p9"}
            for fid, _ in foods
            for measure, g, pid in (("Cup", 125.0, cup_id), ("piece", 30.0, piece_id))
        ],
        nutrients=[],
    )
    dataset = load_dataset(str(path))
    return dataset, dataset.food_record(f"usda:{food_id}")


@pytest.mark.parametrize("food_id, cup_id", [
    ("sku-" + "9" * 66, "row-" + "7" * 66),
    ("0123456789012", "portion-" + "a" * 120),
])
def test_a_dataset_with_long_ids_still_converts(tmp_path, food_id, cup_id):
    dataset, flour = write_flours(tmp_path / "fc.sqlite", food_id, cup_id)

    to_grams = convert(1.0, "cup", "g", food=flour, dataset=dataset)
    assert isinstance(to_grams, Resolved) and to_grams.value == 125.0
    assert re.fullmatch(r"row\(2:[0-9a-f]{12}\)", to_grams.provenance.source_id)

    to_cups = convert(250.0, "g", "cup", food=flour, dataset=dataset)
    assert isinstance(to_cups, Resolved) and to_cups.value == pytest.approx(2.0)
    assert to_cups.provenance.source_id == to_grams.provenance.source_id


def test_a_two_step_conversion_with_long_ids_still_converts(tmp_path):
    # Each half fits (81 characters); joined as "a+b" they do not.
    dataset, flour = write_flours(tmp_path / "fc.sqlite", "f" * 40, "a" * 40, "b" * 40)

    got = convert(1.0, "cup", "piece", food=flour, dataset=dataset)

    assert isinstance(got, Resolved) and got.value == pytest.approx(125.0 / 30.0)
    assert re.fullmatch(r"combined\(2:[0-9a-f]{12}\)", got.provenance.source_id)


def test_a_two_step_conversion_cites_both_halves_while_they_fit(tmp_path):
    dataset, flour = write_flours(tmp_path / "fc.sqlite")
    assert convert(1.0, "cup", "piece", food=flour, dataset=dataset
                   ).provenance.source_id == "168894#p1+168894#p2"


def test_the_household_convention_with_a_long_id_still_converts(tmp_path):
    from foodcore.rules.household_v1 import VERSION as HOUSEHOLD

    # "168894#<110 chars>" fits on its own; " via household/..." pushes it over.
    dataset, _ = write_flours(tmp_path / "fc.sqlite", cup_id="p" * 110)

    got = convert_text("2 cups flour", "g", dataset=dataset)

    assert isinstance(got, Resolved) and got.value == 250.0
    # What was appended stays readable; what it was appended to is shortened.
    assert re.fullmatch(rf"id\(1:[0-9a-f]{{12}}\) via {re.escape(HOUSEHOLD)}",
                        got.provenance.source_id)
    assert got.provenance.version == f"{rule_version('convert')}+{HOUSEHOLD}"


def test_the_household_convention_with_a_long_version_still_converts(tmp_path):
    from foodcore.rules.household_v1 import VERSION as HOUSEHOLD

    dataset, _ = write_flours(tmp_path / "fc.sqlite")
    label = ("Strong white bread flour, " * 5)[:115]

    got = convert_text("1 bag flour", "cup", dataset=dataset,
                       package=PackageSize(net_g=1000, label=label))

    assert isinstance(got, Resolved) and got.value == pytest.approx(8.0)
    assert got.provenance.version.endswith(f"+{HOUSEHOLD}")
    assert len(got.provenance.version) <= 128
    assert len(got.provenance.source_id) <= 128


def test_the_household_convention_is_cited_in_full_while_it_fits(tmp_path):
    from foodcore.rules.household_v1 import VERSION as HOUSEHOLD

    dataset, _ = write_flours(tmp_path / "fc.sqlite")
    got = convert_text("2 cups flour", "g", dataset=dataset)
    assert got.provenance.source_id == f"168894#p1 via {HOUSEHOLD}"
    assert got.provenance.version == f"{rule_version('convert')}+{HOUSEHOLD}"
