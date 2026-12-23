"""Sanity checks for ``tests/diary_model.py`` (task t_ae67244b).

Three things: the seeded generator reproduces the identical operation list for
the same seed; the reference model matches the real seam on hand-written
sequences, including the degenerate ops (undo with nothing to undo, edit of a
deleted entry, re-log after undo) and the edit-undo flow (the Saved toast's
one-tap restore, latest-wins snapshots, and the ops around them); and generated
sequences agree across both sides for a spread of seeds.
"""
import random

from tests.diary_model import (
    Operation,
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
        Operation(op="delete"),  # the sheet's Delete on the most recent entry
        Operation(op="undo"),  # nothing to undo: that tap's toast is gone
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, True, True, True, False)
    assert real.entries == (("2026-01-01", "lunch", 300.0, "mom cooked"),)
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


def test_the_reference_model_matches_the_store_when_undo_points_at_a_deleted_entry():
    ops = [
        Operation(op="log", day="2026-01-02", meal="breakfast", kcal=250.0, note="salad"),
        Operation(op="log", day="2026-01-02", meal="lunch", kcal=600.0, note=None),
        Operation(op="delete"),  # removes the lunch entry the pointer names
        Operation(op="undo"),  # the pointed entry is gone: False, nothing changes
        Operation(op="log", day="2026-01-03", meal="dinner", kcal=700.0, note="pizza"),
        Operation(op="undo"),  # the fresh pointer works again
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, False, True, True)
    assert real.entries == (("2026-01-02", "breakfast", 250.0, "salad"),)


def test_an_edit_moves_the_undo_pointer_so_the_saved_toast_is_undoable():
    ops = [
        Operation(op="log", day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="lunch",
            kcal=350.0,
            note="mom cooked, extra portion",
        ),
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True)
    assert real.entries == (("2026-01-01", "lunch", 350.0, "mom cooked, extra portion"),)
    # The edit arms the Saved toast: an undo is available on both sides.
    assert real.receipt.endswith("#undo")


def test_the_reference_model_matches_the_store_when_edit_undo_restores_the_pre_edit_entry():
    ops = [
        Operation(op="log", day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="lunch",
            kcal=350.0,
            note="mom cooked, extra portion",
        ),
        Operation(op="undo"),  # the Saved toast's tap: restores the pre-edit entry
        Operation(op="undo"),  # the tap consumed the toast: nothing left to undo
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, False)
    assert real.entries == (("2026-01-01", "lunch", 300.0, "mom cooked"),)
    assert real.receipt.endswith("#idle")


def test_the_reference_model_matches_the_store_when_a_second_edit_undoes_only_the_latest():
    ops = [
        Operation(op="log", day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="lunch",
            kcal=350.0,
            note="mom cooked, extra portion",
        ),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="lunch",
            kcal=400.0,
            note="mom cooked, extra portion, salad",
        ),
        # The snapshot is pop-then-set: the latest edit wins, so the undo
        # takes back the second edit only -- back to the first edit's fields.
        Operation(op="undo"),
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, True)
    assert real.entries == (("2026-01-01", "lunch", 350.0, "mom cooked, extra portion"),)
    assert real.receipt.endswith("#idle")


def test_the_reference_model_matches_the_store_when_a_fresh_log_disarms_an_armed_edit_undo():
    ops = [
        Operation(op="log", day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="lunch",
            kcal=350.0,
            note="mom cooked, extra portion",
        ),
        Operation(op="log", day="2026-01-01", meal="dinner", kcal=500.0, note="pizza"),
        # The fresh log replaced the armed Saved toast: the undo takes back
        # the dinner entry, and the edited entry survives untouched.
        Operation(op="undo"),
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, True)
    assert real.entries == (("2026-01-01", "lunch", 350.0, "mom cooked, extra portion"),)
    assert real.receipt.endswith("#idle")


def test_the_reference_model_matches_the_store_when_the_edited_entry_was_deleted_before_the_undo():
    ops = [
        Operation(op="log", day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="lunch",
            kcal=350.0,
            note="mom cooked, extra portion",
        ),
        Operation(op="delete"),  # removes the edited entry
        Operation(op="undo"),  # the edited entry is gone: False, never resurrect
    ]
    real = _assert_agrees(ops)
    assert real.results == (True, True, True, False)
    assert real.entries == ()
    assert real.receipt == "#idle"


def test_generated_sequences_agree_with_the_real_seam_across_seeds():
    for seed in range(25):
        ops = generate_sequence(random.Random(seed))
        mismatch = compare(run_on_real(ops), run_on_reference(ops))
        assert mismatch is None, f"seed {seed}: {mismatch}"