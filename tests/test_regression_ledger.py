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
``app/rules/allergens_v1.py``: module-level constants, no logic. The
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
    # The Unicode-matching card (forge idea 342; no GitHub PR exists for this
    # unmerged work, so the rows reference the commit that carries the guards
    # and schema bump, as repo history identifies it).
    Regression(
        pr="18eff3a",
        idea="idea 342",
        invariant=(
            "a stored accented name ('Café') is found by an unaccented query "
            "('cafe'): search_foods returns its key and resolve_food is "
            "confident on that one candidate — the fold happens before either "
            "comparison, never inside SQLite's ASCII-only lower()"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_an_accented_stored_name_is_found_by_an_unaccented_query"
        ),
    ),
    Regression(
        pr="18eff3a",
        idea="idea 342",
        invariant=(
            "the fold runs in both directions: the query folds too, so an "
            "accented query ('café') finds and confidently resolves an "
            "unaccented stored name ('Cafe') through both entry points"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_an_unaccented_stored_name_is_found_by_an_accented_query"
        ),
    ),
    Regression(
        pr="18eff3a",
        idea="idea 342",
        invariant=(
            "two spellings of one name — 'Cafe' with a combining acute and "
            "precomposed 'Café' — are the same name to the matcher: each "
            "spelling finds and confidently resolves the other through "
            "search_foods and resolve_food"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_a_decomposed_name_matches_its_precomposed_form"
        ),
    ),
    Regression(
        pr="18eff3a",
        idea="idea 342",
        invariant=(
            "a stored non-ASCII upper-case name ('CRÈME', 'JALAPEÑO') is "
            "found by a plain lower-case query: needle and stored name fold "
            "through the one normaliser, so SQLite's lower() never decides"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_uppercase_accented_names_are_found_by_lower_case_queries"
        ),
    ),
    Regression(
        pr="18eff3a",
        idea="idea 342",
        invariant=(
            "a name with no ASCII letters at all ('ÄÖÜ') is findable by its "
            "own name: search_foods returns it and resolve_food is confident "
            "on it"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_a_fully_non_ascii_name_is_findable_by_its_own_name"
        ),
    ),
    Regression(
        pr="18eff3a",
        idea="idea 342",
        invariant=(
            "FoodRecord.tokens and head fold exactly like the token index the "
            "writer stored, so the record an engine reasons over and the "
            "prefilter that found it describe the same food"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_food_record_tokens_are_normalised_like_the_stored_index"
        ),
    ),
    Regression(
        pr="18eff3a",
        idea="idea 342",
        invariant=(
            "a dataset file stamped with the pre-normaliser schema version is "
            "refused with DatasetError at load — never silently loaded and "
            "under-matched"
        ),
        guard=(
            "tests/test_datasets.py::"
            "test_a_dataset_stamped_with_the_previous_schema_is_refused"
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