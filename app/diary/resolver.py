"""The diary's join: one logged food, one dataset, honest amounts.

:func:`resolve_logged_food` is pure computation in the sense this package
means it: it reads the dataset it is handed and writes nothing — no store,
no cache, no stored totals. A re-log recomputes from the dataset instead of
inheriting the previous entry's numbers.

The failure rule is the one the whole package runs on: every nutrient is
either a :class:`~foodcore.provenance.Resolved` carrying its own
:class:`~foodcore.provenance.Provenance`, or an explicit
:class:`~foodcore.provenance.Unresolved` saying why — never a guessed value,
never a silent zero. An absent nutrient is "this source does not say", which
is not zero; a zero quantity is not 0 kcal; a bare "1 cup onion" is not
chopped OR sliced.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from foodcore import rule_version, units
from foodcore.datasets import Dataset, FoodRecord
from foodcore.nutrition import (
    BASIS_COOKED,
    BASIS_RAW,
    BASIS_UNSPECIFIED,
    Composition,
    NutrientAmount,
    RecipeLine,
    evaluate_line,
)
from foodcore.provenance import Provenance, Resolved, ReaskOption, Unresolved
from foodcore.store import DAILY_NUTRIENTS

__all__ = ["LoggedFood", "resolve_logged_food"]

#: The rule version this engine stamps into the provenance it asks for, so a
#: stored value can be matched against the rules that produced it.
VERSION = rule_version("diary")


@dataclass(frozen=True)
class LoggedFood:
    """One food as logged, before any dataset lookup.

    The resolver's input: what a host captured when the user logged a food —
    either the dataset key it picked (``food_key``) or the name it typed
    (``name``), plus how much (``quantity`` of ``measure``) and the
    ``qualifier``/``size`` a previous refusal's re-ask offered back.
    """

    food_key: str = ""
    name: str = ""
    measure: str = ""
    quantity: float = 0.0
    qualifier: str | None = None
    size: str | None = None

    def __post_init__(self) -> None:
        if not str(self.food_key).strip() and not str(self.name).strip():
            raise ValueError(
                "a logged food needs a food_key or a name — an entry that "
                "names nothing cannot be resolved to anything"
            )
        quantity = self.quantity
        if (
            isinstance(quantity, bool)
            or not isinstance(quantity, (int, float))
            or not math.isfinite(quantity)
            or quantity < 0
        ):
            raise ValueError(
                f"logged quantity must be a finite non-negative number, got {quantity!r}"
            )


def resolve_logged_food(
    dataset: Dataset, entry: LoggedFood
) -> tuple[dict[str, Resolved], list[Unresolved]]:
    """Resolve one logged food to diary amounts, honestly.

    Returns ``(amounts, unresolved)``. ``amounts`` maps each nutrient id to
    the :class:`Resolved` the dataset supports — each carrying its own
    :class:`Provenance`, in the shape ``foodcore.store.Entry`` carries — and
    ``unresolved`` lists every refusal this entry produced, each with a
    machine-readable reason code. The two lists never disagree about a
    nutrient: it is either a value or a reason, and the two are never both
    empty.

    The evaluated set is :data:`foodcore.store.DAILY_NUTRIENTS`, the diary's
    reporting set — a food that does not report one of them says so
    (``nutrient_not_reported``) instead of contributing a zero.

    Nothing is written anywhere: the dataset is read, never modified.
    """
    record, food_problem = _identify(dataset, entry)
    if food_problem is not None:
        return {}, [food_problem]

    grams = _edible_grams(dataset, record, entry)
    composition = _composition(dataset, record)
    outcome = evaluate_line(
        RecipeLine(
            label=record.description,
            edible_grams=grams,
            composition=composition,
        ),
        nutrients=DAILY_NUTRIENTS,
    )
    if outcome.blocked is not None:
        # A whole-line failure (no grams, no composition, unbridgeable
        # basis) yields no values — the block IS the answer, propagated.
        return {}, [outcome.blocked]
    return dict(outcome.values), list(outcome.unresolved.values())


def _identify(
    dataset: Dataset, entry: LoggedFood
) -> tuple[FoodRecord | None, Unresolved | None]:
    """The food this entry names, or the refusal saying why it does not.

    A ``food_key`` is always confident — it is the dataset's own primary key,
    and its absence is a fact about the dataset, not a guess. A name goes
    through :meth:`Dataset.resolve_food`, whose refuse-rather-than-guess rule
    this mirrors: only a confident single match proceeds.
    """
    key = str(entry.food_key).strip()
    if key:
        record = dataset.food_record(key)
        if record is None:
            return None, Unresolved(
                reason="unknown_food_key",
                detail=(
                    f"The dataset has no food keyed {key!r}. Check the key, or "
                    "log the food by name instead."
                ),
            )
        return record, None

    query = str(entry.name).strip()
    match = dataset.resolve_food(query)
    if match.confident and match.food is not None:
        return match.food, None
    if match.candidates:
        return None, Unresolved(
            reason="ambiguous_food",
            detail=(
                f"{len(match.candidates)} foods match {query!r} and none wins "
                f"outright ({match.describe()}) — say which one, or log its food_key"
            ),
            # The candidates are named as DATA, the way convert() names them:
            # a host re-asks with an option's value — the food key — and never
            # parses the sentence. The keys stay out of the detail prose, which
            # must read aloud cleanly (idea 316).
            options=tuple(ReaskOption("food", rec.description, rec.key)
                          for rec, _ in match.candidates),
        )
    return None, Unresolved(
        reason="no_food_match",
        detail=(
            f"The dataset has no food matching {query!r}. Import a dataset "
            "that covers it, or log the food by its food_key."
        ),
    )


def _edible_grams(
    dataset: Dataset, record: FoodRecord, entry: LoggedFood
) -> Resolved | Unresolved:
    """Grams for the logged quantity, or the refusal saying why not.

    A mass measure ("150 g") is definitional — the unit table already knows
    it and no portion row is needed. Every other measure is a claim about a
    household portion, and only the dataset can weigh it:
    :meth:`Dataset.portion_grams` returns grams per ONE unit (multiplied here
    by the logged quantity) and refuses the under-specified cases — a bare
    "1 cup onion" when only chopped and sliced are published — with the
    re-ask options attached. A refusal is passed through untouched, never
    answered with a guess.
    """
    if entry.quantity <= 0:
        return Unresolved(
            reason="zero_quantity",
            detail=(
                f"The logged quantity for {record.description} is zero — that "
                "is an unknown amount, not 0 kcal; log how much was eaten."
            ),
        )
    measure = str(entry.measure).strip()
    if not measure:
        return Unresolved(
            reason="measure_missing",
            detail=(
                f"{entry.quantity} of {record.description} names no measure — "
                "say which one (for example 'cup', 'slice' or 'g')."
            ),
        )
    unit = units.normalise_unit(measure)
    if unit is not None and units.unit_kind(unit) == "mass":
        return Resolved(
            value=float(entry.quantity) * units.MASS_G[unit],
            unit="g",
            provenance=Provenance(
                source="internal",
                source_id="units-mass",
                retrieved="",
                method="calculated",
                version=VERSION,
                confidence=1.0,
                license="internal",
            ),
        )
    outcome = dataset.portion_grams(
        record.key, measure, version=VERSION,
        qualifier=entry.qualifier, size=entry.size,
    )
    if isinstance(outcome, Unresolved):
        return outcome
    assert isinstance(outcome, Resolved)
    # portion_grams answers per ONE unit; the entry says how many.
    return Resolved(
        value=outcome.value * float(entry.quantity),
        unit="g",
        provenance=outcome.provenance,
    )


def _composition(
    dataset: Dataset, record: FoodRecord
) -> Composition | Unresolved:
    """The food's published nutrients as a ``Composition``, or why not.

    Values come from :meth:`Dataset.nutrient_per_100g` one nutrient at a time
    so each carries the row's own method and confidence; the composition
    cites the weakest of those rows — a real row's provenance, never an
    invented one. A nutrient the dataset does not report is simply absent
    from ``per_100g``, which :func:`evaluate_line` reports as
    ``nutrient_not_reported`` — not zero.
    """
    per_100g: dict[str, NutrientAmount] = {}
    provs: list[Provenance] = []
    missing: list[Unresolved] = []
    for nid in DAILY_NUTRIENTS:
        outcome = dataset.nutrient_per_100g(record.key, nid, version=VERSION)
        if isinstance(outcome, Unresolved):
            missing.append(outcome)
            continue
        assert isinstance(outcome, Resolved)
        per_100g[nid] = NutrientAmount(outcome.value, outcome.unit)
        provs.append(outcome.provenance)
    if not per_100g:
        if not missing:
            missing.append(
                Unresolved(
                    reason="no_nutrient_data",
                    detail=(
                        f"The dataset records no nutrients for {record.description}."
                    ),
                )
            )
        return missing[0] if len(missing) == 1 else Unresolved(
            reason="no_nutrient_data",
            detail=(
                f"The dataset records none of the diary's reporting nutrients "
                f"({', '.join(DAILY_NUTRIENTS)}) for {record.description}."
            ),
        )
    recognized = record.states & {BASIS_RAW, BASIS_COOKED}
    basis = sorted(recognized)[0] if len(recognized) == 1 else BASIS_UNSPECIFIED
    return Composition(
        food_id=record.key,
        description=record.description,
        basis=basis,
        per_100g=per_100g,
        provenance=min(provs, key=lambda p: p.confidence),
    )