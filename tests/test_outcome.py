"""Tests for the pure ``describe_outcome`` outcome-sentence helper."""
import pytest

from foodcore.outcome import describe_outcome, flag_marker


def test_log_states_the_consequence_and_the_count():
    assert describe_outcome("log", remaining=5) == "Entry logged. 5 entries today."


def test_edit_singular_entry():
    assert describe_outcome("edit", remaining=1) == "Entry edited. 1 entry today."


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


def test_the_detail_appends_verbatim_after_the_outcome_sentence():
    """An entry carrying an allergen flag appends the flag's own sentence to the
    post-log outcome -- the engine's wording verbatim, reworded by nothing."""
    sentence = 'the ingredient "Paneer tikka" contains paneer'

    assert describe_outcome("log", 5, sentence) == (
        f"Entry logged. 5 entries today. {sentence}"
    )


def test_an_outcome_without_a_detail_is_unchanged():
    assert describe_outcome("log", 5) == "Entry logged. 5 entries today."
    assert describe_outcome("log", 5, None) == "Entry logged. 5 entries today."
    assert describe_outcome("log", 5, "") == "Entry logged. 5 entries today."


def test_the_flag_marker_names_the_allergen_and_stamps_the_ruleset_version():
    marker = flag_marker(
        {
            "kind": "hit",
            "allergen": "Milk",
            "sentence": 'the ingredient "Paneer tikka" contains paneer',
            "ruleset_version": "allergens/2026.10.1",
        }
    )

    assert marker == "allergen warning: Milk (allergens/2026.10.1)"


def test_the_unscreened_marker_speaks_the_engine_could_not_be_screened_wording():
    marker = flag_marker(
        {
            "kind": "unscreened",
            "allergen": "Milk",
            "sentence": (
                'the ingredient "Mystery glop" could not be screened. '
                "unrecognised: glop, mystery"
            ),
            "ruleset_version": "allergens/2026.10.1",
        }
    )

    assert marker == (
        "allergen warning: could not be screened for Milk (allergens/2026.10.1)"
    )
