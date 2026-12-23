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

Idea 98's mutation/undo sequence fuzzer will later append rows to ``LEDGER``
as it discovers new invariants; building the fuzzer is out of scope here.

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
        pr="#13",
        idea="idea 9",
        invariant=(
            "the one-tap re-log write lands through the store's single writer "
            "path — the upsert on the log slot — so the re-log replaces the "
            "slot rather than duplicating it"
        ),
        guard=(
            "tests/test_diary.py::"
            "test_one_tap_write_writes_todays_entry_through_the_upsert_path"
        ),
    ),
    Regression(
        pr="#22",
        idea="idea 47",
        invariant=(
            "the synced store receives only final entries with valid provenance; "
            "snapshots never cross"
        ),
        guard=(
            "tests/test_diary.py::"
            "test_device_local_write_writes_a_snapshot_and_not_the_synced_store"
        ),
    ),
    Regression(
        pr="#26",
        idea="idea 51",
        invariant=(
            "the full-delete control's named triggers, confirmation dialogs, "
            "outcome announcements and focus after delete"
        ),
        guard=(
            "tests/test_diary.py::"
            "test_the_confirmed_delete_announces_its_outcome_and_lands_focus_"
            "on_the_export_control"
        ),
    ),
    Regression(
        pr="#27",
        idea="idea 48",
        invariant=(
            "the export is the write path by which diary content leaves the "
            "device, and the only one; the document it writes is versioned and "
            "closed"
        ),
        guard=(
            "tests/test_diary_export.py::"
            "test_the_export_document_is_closed_against_unknown_keys"
        ),
    ),
    Regression(
        pr="#21",
        idea="idea 46",
        invariant=(
            "nothing but the contract may hand-write the entry shape, so no "
            "module can build an Entry dict by hand and drift from it"
        ),
        guard=(
            "tests/test_diary_contract.py::"
            "test_no_module_outside_the_contract_builds_an_entry_dict_by_hand"
        ),
    ),
    Regression(
        pr="#24",
        idea="idea 77",
        invariant=(
            "every write is serialized through the contract's own serializer "
            "before it lands, so a later process reads back what an earlier "
            "one wrote"
        ),
        guard=(
            "tests/test_diary_store.py::"
            "test_a_fresh_store_reads_back_an_entry_written_by_a_previous_store"
        ),
    ),
    Regression(
        pr="#11",
        idea="idea 7",
        invariant=(
            "one SQLite file, one table, no stored totals: the per-day kcal "
            "total is summed on demand from the rows themselves, so it can "
            "never disagree with the data it was computed from"
        ),
        guard=(
            "tests/test_roundtrip.py::"
            "test_add_edit_delete_cycle_totals_reflect_the_remaining_rows"
        ),
    ),
    Regression(
        pr="#18",
        idea="idea 38",
        invariant=(
            "the mutation hook recomputes the summary card after the undo "
            "attempt, so the card never lags a mutation and — on a failed "
            "undo — rolls the display back rather than leaving a stale card "
            "behind"
        ),
        guard=(
            "tests/test_diary.py::"
            "test_a_failed_mutation_still_refreshes_so_the_card_does_not_stay_stale"
        ),
    ),
    Regression(
        pr="#20",
        idea="idea 42",
        invariant=(
            "the release gates are owner-attested, not CI-enforced; the "
            "checklist is the single source of truth for the three "
            "pre-release gates"
        ),
        guard=(
            "tests/test_package.py::"
            "test_the_release_checklist_is_the_single_source_of_truth_for_the_"
            "three_gates"
        ),
    ),
    Regression(
        pr="#12",
        idea="idea 8",
        invariant=(
            "re-importing the same CSV must not duplicate or write a source "
            "outside the vocabulary: the slot collision is absorbed as a "
            "no-op rather than an overwrite"
        ),
        guard=(
            "tests/test_import.py::"
            "test_importing_the_same_csv_twice_is_a_safe_noop"
        ),
    ),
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
        pr="idea 324",
        idea="idea 324",
        invariant=(
            "an ambiguous food name yields unresolved with its candidates "
            "named — never a guessed match"
        ),
        guard="tests/test_diary_resolver.py::test_ambiguous_name_is_unresolved",
    ),
    Regression(
        pr="idea 324",
        idea="idea 324",
        invariant=(
            "an unknown food_key yields unresolved — never a value built "
            "from a key the dataset does not hold"
        ),
        guard="tests/test_diary_resolver.py::test_unknown_food_key_is_unresolved",
    ),
    Regression(
        pr="idea 324",
        idea="idea 324",
        invariant=(
            "a nutrient the source does not report renders unknown "
            "(nutrient_not_reported) — never a silent zero"
        ),
        guard=(
            "tests/test_diary_resolver.py::"
            "test_unreported_nutrient_is_unknown_never_zero"
        ),
    ),
    Regression(
        pr="idea 324",
        idea="idea 324",
        invariant=(
            "a zero or under-specified quantity persists unresolved — never "
            "stored as a resolved zero"
        ),
        guard=(
            "tests/test_diary_resolver.py::"
            "test_zero_or_under_specified_quantity_stays_unresolved"
        ),
    ),
    Regression(
        pr="idea 324",
        idea="idea 324",
        invariant=(
            "a measure the dataset publishes no portion for yields "
            "unresolved (no_portion_data) — never a guessed weight"
        ),
        guard=(
            "tests/test_diary_resolver.py::"
            "test_measure_without_a_published_portion_is_unresolved"
        ),
    ),
    Regression(
        pr="idea 324",
        idea="idea 324",
        invariant=(
            "an entry with resolved amounts survives the contract serializer, "
            "the diary export document and the undo snapshot unchanged — each "
            "reconstructed from its serialized form compares equal"
        ),
        guard=(
            "tests/test_diary_resolver.py::"
            "test_a_resolved_entry_survives_every_serialization_path_unchanged"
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