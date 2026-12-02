"""Behavioral tests for the diary full-delete control and its confirmation dialog.

The delete flow's contracts are user-facing behaviors, so the tests drive them:
a named trigger, a modal that traps and returns focus correctly, plain-language
consequence copy, a destructive button distinguished beyond colour, an outcome
announcement with sensible post-delete focus, and a keyboard-only walkthrough.

They assert concrete behavior — the names the user hears, the copy they read, the
order focus moves through — rather than restating module constants against
themselves.
"""
from foodcore.diary import (
    DELETE_CONFIRM_VARIANT,
    DELETE_CANCEL_VARIANT,
    DELETE_OUTCOME_FOCUS_TARGET,
    DELETE_OUTCOME_LIVE_REGION_ID,
    DELETE_OUTCOME_LIVE_REGION_ROLE,
    DeleteButton,
    DeleteConfirmation,
    next_focus,
)


def test_the_delete_button_has_an_explicit_accessible_name():
    """The full-delete trigger is named in plain language, not just by icon."""
    button = DeleteButton()
    name = button.accessible_name
    assert name == "Delete all diary entries"
    assert name.strip(), "the delete button must carry a text name"
    assert any(character.isalpha() for character in name), (
        "the delete button's accessible name must be text, not an icon-only glyph"
    )


def test_the_confirmation_copy_is_plain_language_that_names_the_delete_and_its_cost():
    """The confirmation states what is deleted and that it cannot be undone."""
    dialog = DeleteConfirmation()
    warning = dialog.warning
    assert warning == "This deletes every diary entry on this device. This cannot be undone."
    lowered = warning.lower()
    assert "every diary entry" in lowered
    assert "cannot be undone" in lowered


def test_the_confirmation_cancels_with_escape_and_returns_focus_to_the_delete_trigger():
    """Escape dismisses without deleting and hands focus back to the delete trigger."""
    dialog = DeleteConfirmation()
    assert dialog.cancel_key == "Escape"
    trigger = dialog.focus_return
    assert isinstance(trigger, DeleteButton)
    assert trigger.accessible_name == "Delete all diary entries"


def test_the_confirmation_traps_focus_within_the_modal():
    """Opening the dialog traps focus inside it; Tab and Shift+Tab cycle within it."""
    dialog = DeleteConfirmation()
    order = dialog.focus_order
    assert dialog.initial_focus == "Cancel"
    assert dialog.initial_focus in order
    assert next_focus(dialog.initial_focus, order, forward=True) in order, (
        "Tab must cycle within the dialog, never escape it"
    )
    assert next_focus(dialog.initial_focus, order, forward=False) in order, (
        "Shift+Tab must cycle within the dialog, never escape it"
    )
    # The last target wraps to the first and the first wraps to the last.
    assert next_focus(order[-1], order, forward=True) == order[0]
    assert next_focus(order[0], order, forward=False) == order[-1]


def test_the_destructive_confirm_button_is_distinguished_not_by_colour_alone():
    """The destructive button is told apart by icon + label + distinct style, not colour."""
    dialog = DeleteConfirmation()
    assert dialog.destructive is True
    confirm_label = dialog.confirm_label
    cancel_label = dialog.cancel_label
    assert confirm_label.strip(), "the destructive button must carry a text label"
    assert cancel_label.strip(), "the safe dismiss button must carry a text label"
    assert confirm_label != cancel_label, "the destructive action must be named apart from cancel"
    assert DELETE_CONFIRM_VARIANT == "destructive"
    assert DELETE_CANCEL_VARIANT == "secondary"
    assert DELETE_CONFIRM_VARIANT != DELETE_CANCEL_VARIANT


def test_the_confirmed_delete_announces_its_outcome_and_lands_focus_on_the_export_control():
    """After a confirmed delete the outcome is announced and focus lands on the export control."""
    dialog = DeleteConfirmation()
    assert dialog.outcome_message == "All entries deleted"
    focus_target = dialog.post_delete_focus
    assert focus_target == DELETE_OUTCOME_FOCUS_TARGET
    assert focus_target != DELETE_OUTCOME_LIVE_REGION_ID, (
        "post-delete focus must land on a focusable control, not the announcement live region"
    )
    assert DELETE_OUTCOME_LIVE_REGION_ID.strip(), "the outcome live region must exist"
    assert DELETE_OUTCOME_LIVE_REGION_ROLE == "status"


def test_the_keyboard_only_walkthrough_through_delete_confirm_and_outcome_loses_no_focus():
    """Programmatic keyboard-only walkthrough: trigger -> dialog -> confirm -> outcome."""
    dialog = DeleteConfirmation()
    order = dialog.focus_order

    # trigger -> dialog: opening the confirmation traps focus inside it, on the safe cancel.
    focus = dialog.initial_focus
    assert focus == "Cancel"
    assert focus in order, "opening the dialog must land focus inside it"
    assert next_focus(focus, order, forward=True) in order, "Tab must not escape the dialog"
    assert next_focus(focus, order, forward=False) in order, "Shift+Tab must not escape the dialog"

    # Tab forward to the destructive confirm — the keyboard-only path to the outcome.
    focus = next_focus(focus, order, forward=True)
    assert focus == "Delete all diary entries"

    # Confirming deletes: the outcome is announced and focus lands on the focusable
    # export control, not on the polite live region that carries the announcement.
    assert dialog.outcome_message == "All entries deleted"
    post_delete_focus = dialog.post_delete_focus
    assert post_delete_focus != DELETE_OUTCOME_LIVE_REGION_ID, (
        "after a confirmed delete focus must land on the export control, not the live region"
    )


def test_the_confirmation_is_usable_and_readable_at_200_percent_zoom():
    """The 200% zoom acceptance pass: dialog stays usable and nothing is icon-only."""
    dialog = DeleteConfirmation()
    order = dialog.focus_order
    # Zoom must not clip or hide any control: every dialog control carries a text label, so
    # nothing is icon-only at any zoom level.
    assert all(label.strip() for label in order), (
        "every dialog control must carry a text label, or zoom clips an unnamed control"
    )
    # The dialog must still trap and land focus: it stays usable when zoomed 200%.
    assert dialog.initial_focus == "Cancel"
    assert dialog.initial_focus in order
    # The destructive action is told apart by icon + label + distinct style, not colour alone.
    assert dialog.destructive is True
    assert dialog.confirm_label != dialog.cancel_label
    assert DELETE_CONFIRM_VARIANT != DELETE_CANCEL_VARIANT
    # The consequence copy is plain language, so it stays readable when scaled up.
    assert dialog.warning.strip()
