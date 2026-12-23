"""Sanity checks for ``tests/diary_model.py`` (task t_ae67244b).

Three things: the seeded generator reproduces the identical operation list for
the same seed; the reference model matches the real seam on hand-written
sequences, including the degenerate ops (undo with nothing to undo, edit of a
deleted entry, re-log after undo); and generated sequences agree across both
sides for a spread of seeds.
"""
import random

from tests.diary_model import (
    Operation,
    ReferenceModel,
    DiarySeamHarness,
    _WINDOW_ENDS,
    compare,
    generate_sequence,
    run_on_real,
    run_on_reference,
)


def test_the_generator_reproduces_the_identical_operation_list_for_the_same_seed():
    for seed in (0, 1, 42, 12345):
        first = generate_sequence(random.Random(seed))
        second = generate_sequence(random.Random(seed))
        assert first == second
        assert 1 <= len(first) <= 50


def _assert_agrees(ops: list[Operation]):
    real = run_on_real(ops)
    ref = run_on_reference(ops)
    mismatch = compare(real, ref)
    assert mismatch is None, mismatch
    return real


def test_the_reference_model_matches_the_store_on_a_log_edit_undo_relog_sequence():
    ops = [
        Operation(op="log", day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
        Operation(op="log", day="2026-01-01", meal="dinner", kcal=500.0, note="pizza"),
        Operation(op="undo"),  # takes back the dinner entry inside the window
        Operation(op="re-log", day="2026-01-01", meal="dinner", kcal=500.0, note="pizza"),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="dinner",
            kcal=550.0,
            note="pizza, extra cheese",
        ),
        Operation(op="delete"),  # the Delete control on the most recent entry
        Operation(op="undo"),  # inside the window: the delete toast puts it back
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, True, True, True, True)
    assert real.entries == (
        ("2026-01-01", "lunch", 300.0, "mom cooked"),
        ("2026-01-01", "dinner", 550.0, "pizza, extra cheese"),
    )
    assert real.receipt.endswith("#idle")


def test_the_reference_model_matches_the_store_on_degenerate_first_operations():
    ops = [
        Operation(op="undo"),  # nothing to undo on an empty diary
        Operation(op="edit", day="2026-01-01", meal="lunch", kcal=300.0),  # deleted/missing entry
        Operation(op="delete"),  # nothing to delete
        Operation(op="re-log", day="2026-01-01", meal="breakfast", kcal=200.0, note=None),
        Operation(op="undo"),  # takes the re-logged entry back
    ]
    real = _assert_agrees(ops)
    assert real.results == (False, False, False, True, True)
    assert real.entries == ()
    assert real.receipt == "#idle"


def test_the_reference_model_matches_the_store_when_undo_restores_a_deleted_entry():
    ops = [
        Operation(op="log", day="2026-01-02", meal="breakfast", kcal=250.0, note="salad"),
        Operation(op="log", day="2026-01-02", meal="lunch", kcal=600.0, note=None),
        Operation(op="delete"),  # removes the lunch entry the pointer names
        Operation(op="undo"),  # inside the window: the delete toast puts it back
        Operation(op="log", day="2026-01-03", meal="dinner", kcal=700.0, note="pizza"),
        Operation(op="undo"),  # the fresh pointer works again
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, True, True, True)
    assert real.entries == (
        ("2026-01-02", "breakfast", 250.0, "salad"),
        ("2026-01-02", "lunch", 600.0, None),
    )


# Mutation-checked 2026-12-23: idea 393 windowed delete->undo.
def test_delete_then_undo_restores_the_entry_inside_the_window():
    """Ledger guard: a delete inside the window is undoable. The delete toast
    re-inserts the one entry it holds (field for field, in log order), and the
    tap is spent -- a second undo is a no-op on both sides."""
    ops = [
        Operation(op="log", day="2026-01-04", meal="breakfast", kcal=250.0, note="salad"),
        Operation(op="log", day="2026-01-04", meal="lunch", kcal=600.0, note="pizza"),
        Operation(op="delete"),
        Operation(op="undo"),
        Operation(op="undo"),  # consumed: nothing left to restore
    ]
    real = run_on_real(ops)
    assert compare(real, run_on_reference(ops)) is None
    assert real.results == (True, True, True, True, False)
    assert real.entries == (
        ("2026-01-04", "breakfast", 250.0, "salad"),
        ("2026-01-04", "lunch", 600.0, "pizza"),
    )


# Mutation-checked 2026-12-23: idea 393 windowed delete->undo.
def test_delete_then_a_late_undo_is_a_noop_and_the_entry_stays_deleted():
    """Ledger guard: an undo that lands after the window shuts is a no-op. The
    entry stays deleted, the tap is spent, and the seam keeps no history beyond
    the one ephemeral entry."""
    late = _WINDOW_ENDS  # the instant the real toast's window shuts
    for store in (DiarySeamHarness(), ReferenceModel()):
        which = type(store).__name__
        assert store.log("2026-01-05", "lunch", 300.0, "pizza") is True
        assert store.delete() is True
        assert store.undoable() is True, f"{which}: the delete toast is live"
        assert store.undo(now=late) is False, f"{which}: a late tap must no-op"
        assert not store.entries(), f"{which}: the entry must stay deleted"
        assert store.undoable() is False, f"{which}: the late tap spent the pointer"
        assert store.undo() is False, f"{which}: a second tap is still nothing"


def test_generated_sequences_agree_with_the_real_seam_across_seeds():
    for seed in range(25):
        ops = generate_sequence(random.Random(seed))
        mismatch = compare(run_on_real(ops), run_on_reference(ops))
        assert mismatch is None, f"seed {seed}: {mismatch}"