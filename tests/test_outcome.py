"""Tests for the pure ``describe_outcome`` outcome-sentence helper."""
import pytest

from foodcore.outcome import describe_outcome


def test_log_states_the_consequence_and_the_count():
    assert describe_outcome("log", remaining=5) == "Entry logged. 5 entries today."


def test_edit_singular_entry():
    assert describe_outcome("edit", remaining=1) == "Entry edited. 1 entry today."


def test_edit_undone_singular_entry():
    assert describe_outcome("edit-undone", remaining=1) == "Edit undone. 1 entry today."


def test_edit_undone_plural_entries():
    assert describe_outcome("edit-undone", remaining=3) == "Edit undone. 3 entries today."


def test_undo_counts_the_entries_left():
    assert describe_outcome("undo", remaining=4) == "Last entry undone. 4 entries today."


def test_re_log_plural_entries():
    assert describe_outcome("re-log", remaining=2) == "Entry re-logged. 2 entries today."


def test_export_only_names_the_consequence():
    assert describe_outcome("export") == "Diary exported."


def test_full_delete_always_leaves_no_entry():
    assert describe_outcome("full-delete") == "Diary deleted. 0 entries remain."


def test_counts_are_pluralised_and_the_empty_state_is_zero():
    assert describe_outcome("log", remaining=2) == "Entry logged. 2 entries today."
    assert describe_outcome("log", remaining=0) == "Entry logged. 0 entries today."


def test_unknown_action_raises_value_error():
    with pytest.raises(ValueError):
        describe_outcome("not-an-action")
