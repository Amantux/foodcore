"""The regression ledger — one row per recurring fix PR, DATA ONLY plus enforcement.

Every recurring fix PR maps to the invariant it protects and the named
mutation-checked guard test that proves it, so a fix card closes only when
its row's guard passes on revert of the fix.

Process rule (also stated in the README's Development section, next to the
pytest command):

    A fix card for an existing PR closes only when its row's guard in
    tests/test_regression_ledger.py passes on revert; a missing row is added
    as part of the fix, not as a follow-up.

The DATA section below mirrors the rules-as-data idiom of
``foodcore/rules/allergens_v1.py``: module-level constants, no logic. The
ENFORCEMENT section resolves every repo-side guard at collection time, so a
renamed or deleted guard fails collection of this module loudly instead of
silently skipping its row.

Run the suite with ``python3 -m pytest -q`` from the checkout.
"""

from __future__ import annotations

import importlib.util
import inspect
import linecache
from collections import namedtuple
from pathlib import Path

# ---------------------------------------------------------------------------
# DATA — DATA ONLY, no logic.
#
# Each row is (pr, idea, invariant, guard). ``invariant`` is stated in the
# project's own words, verified in the current tree (code or README), not the
# idea's paraphrase. ``guard`` is text: repo-side guards are
# 'tests/test_x.py::test_name' and are resolved at collection time; where a
# fix was purely host-side (myMeal/Edibl), the guard is the host guard's
# qualified name as text and is exempt from resolution (non-empty only).
# ---------------------------------------------------------------------------

Regression = namedtuple('Regression', 'pr idea invariant guard')

LEDGER = [
    Regression(
        pr="#40",
        idea="idea 316",
        invariant=(
            "every human-readable string foodcore returns — the "
            "Unresolved.detail of a refusal and the describe()/explain()/"
            "reasons() prose of the evidence and verdict types — is one "
            "plain sentence a screen reader can read aloud cleanly; machine "
            "identifiers (source keys, rule ids, rule versions, scores, "
            "bracketed states, repr quotes, arrows) live only in data fields"
        ),
        guard=(
            "tests/test_refusal_strings.py::"
            "test_no_detail_contains_a_machine_artifact"
        ),
    ),
    Regression(
        pr="#56",
        idea="lone-candidate floor",
        invariant=(
            "resolve_food is confident only on evidence that the words NAME "
            "the food; being the only row to contain them is not evidence"
        ),
        guard=(
            "tests/test_match_floor_and_density.py::"
            "test_a_lone_candidate_still_needs_evidence"
        ),
    ),
    Regression(
        pr="#56",
        idea="reviewed traps",
        invariant=(
            "a phrase whose only confident match was read by hand and found to "
            "be another food is never confident again"
        ),
        guard=(
            "tests/test_match_floor_and_density.py::"
            "test_a_reviewed_trap_is_refused_with_choices"
        ),
    ),
    Regression(
        pr="#56",
        idea="an assumed state says so",
        invariant=(
            "a plain name answered in its as-is state names the assumption in "
            "provenance, at lowered confidence, and a stated one wins"
        ),
        guard=(
            "tests/test_match_floor_and_density.py::"
            "test_a_plain_name_takes_the_as_is_state_and_says_so"
        ),
    ),
    Regression(
        pr="#56",
        idea="convert and portion_grams agree",
        invariant=(
            "a measure published only prepared is refused with its choices by "
            "every entry point and in both directions, never derived from "
            "another measure"
        ),
        guard=(
            "tests/test_match_floor_and_density.py::"
            "test_convert_and_portion_grams_agree_on_every_food"
        ),
    ),
    Regression(
        pr="#44",
        idea="idea 409",
        invariant=(
            "nutrient_for_portion is pure composition: its value is "
            "portion_grams × nutrient_per_100g ÷ 100 — the same "
            "(edible_grams / 100) × nutrient_per_100g arithmetic "
            "compute_recipe applies — in the nutrient row's unit, and its "
            "provenance cites both rows (compound source_id), the nutrient "
            "row's method, the weaker of the two confidences, and the "
            "caller's version"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_nutrient_for_portion_composes_the_two_lookups"
        ),
    ),
    Regression(
        pr="#44",
        idea="idea 409",
        invariant=(
            "a refusal from portion_grams comes back through "
            "nutrient_for_portion unchanged — the same reason, detail and "
            "ReaskOption list — so the host's existing re-ask loop keeps "
            "working and no new refusal reason exists"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_nutrient_for_portion_propagates_portion_refusals_unchanged"
        ),
    ),
    Regression(
        pr="#44",
        idea="idea 409",
        invariant=(
            "missing is never zero: a nutrient the dataset does not record "
            "refuses through nutrient_for_portion with the same "
            "no_nutrient_data the nutrient lookup gives, never a computed 0"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_nutrient_for_portion_never_fabricates_zero_for_a_missing_nutrient"
        ),
    ),
    Regression(
        pr="#44",
        idea="idea 409",
        invariant=(
            "an unknown food or measure refuses through "
            "nutrient_for_portion with the same no_portion_data the portion "
            "lookup gives — no crash, no exception leakage, and no nutrient "
            "rate invented for a food that never resolved"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_nutrient_for_portion_refuses_unknown_food_and_measure_as_today"
        ),
    ),
]

# ---------------------------------------------------------------------------
# ENFORCEMENT — collection-time resolution, then two checks.
# ---------------------------------------------------------------------------

_ROOT = Path(__file__).resolve().parents[1]
_MARKERS = ("mutation-checked", "mutation guard")
_RESOLVED: dict[str, tuple] = {}


def _load_guard(guard_text: str) -> tuple:
    """Resolve one repo-side guard, raising so pytest fails collection.

    The module is loaded from the repo root via
    ``importlib.util.spec_from_file_location``; a missing attribute, a
    non-callable attribute, or an attribute not named ``test_*`` all raise at
    import time of this module, which makes pytest fail collection for it.
    """
    relative, _, attribute = guard_text.partition("::")
    path = _ROOT / relative
    module_name = "_ledger_guard_" + relative.replace("/", "_").replace(".", "_")
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"ledger guard {guard_text!r}: cannot load {relative}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    func = getattr(module, attribute, None)
    if func is None:
        raise RuntimeError(
            f"ledger guard {guard_text!r}: {relative} defines no {attribute!r}"
        )
    if not callable(func):
        raise RuntimeError(f"ledger guard {guard_text!r}: {attribute!r} is not callable")
    if not attribute.startswith("test_"):
        raise RuntimeError(f"ledger guard {guard_text!r}: {attribute!r} is not a test_* name")
    return func, path


# Collection-time resolution: every repo-side guard is loaded when this module
# is imported. Host-side guard text (not starting with 'tests/') is exempt
# from resolution — an empty one is still a bug, so it raises here.
for _row in LEDGER:
    if _row.guard.startswith("tests/"):
        _RESOLVED[_row.guard] = _load_guard(_row.guard)
    elif not _row.guard.strip():
        raise RuntimeError(f"ledger row {__name__}: empty guard text is not a guard")


def test_every_guard_is_mutation_checked():
    """Every repo-side guard carries a mutation marker, per the repo conventions.

    The marker lives in the guard's source, its docstring, or the comment
    lines immediately above its ``def``: 'MUTATION GUARD for ...' or
    '# Mutation-checked <date>:' (case-insensitive). A guard without one is
    not a guard — it has never been shown to go red on revert.
    """
    for row in LEDGER:
        if not row.guard.startswith("tests/"):
            # Host-side guard: text-only, exempt from resolution and markers.
            assert row.guard.strip(), f"row {row.pr} ({row.idea}): empty host guard text"
            continue
        func, path = _RESOLVED[row.guard]
        source, lineno = inspect.getsourcelines(func)
        above: list[str] = []
        line_no = lineno - 1
        while line_no >= 1:
            text = linecache.getline(str(path), line_no).strip()
            if text.startswith("#"):
                above.append(text)
            elif text:
                break
            line_no -= 1
        blob = ("\n".join(source) + "\n" + "\n".join(above)).lower()
        assert any(marker in blob for marker in _MARKERS), (
            f"{row.guard} (row {row.pr}, {row.idea}) carries no mutation marker: "
            f"add a 'MUTATION GUARD for {row.pr}' docstring or a "
            "'# Mutation-checked <date>:' comment above its def"
        )


def test_no_guard_is_named_twice():
    """A guard proves one row; naming it twice would let one revert close two cards."""
    guards = [row.guard for row in LEDGER]
    duplicates = sorted({guard for guard in guards if guards.count(guard) > 1})
    assert not duplicates, f"guards named in more than one ledger row: {duplicates}"