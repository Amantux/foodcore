"""The diary storage seam (``foodcore.diary.db``) driven against a temp DB.

Provenance: idea 418's one-tap day move (card t_ab8d1d5e). The seam itself is
restored from the preserved diary lineage (``e299905``, byte-identical to the
plan's base ``d879d11f``) after PR #54 removed it from the engine; these tests
are new because the preserved full-product ``tests/test_diary.py`` rides on
modules that removal took with it (``foodcore.store``, the UI and contract
seams), so it cannot come back as-is.

The style follows ``tests/test_roundtrip.py``'s add/edit/delete cycle: a
temp-DB ``conn`` fixture, ``db.<op>(..., db=conn)`` calls, and ``day_totals``
asserted against the rows it is summed from.

The UI section (card t_8ce64f42) drives the one-tap move surface -- control,
outcome sentence, live-region announcement, undo, and the refresh hook -- in
the preserved product's test style: concrete labels and sentences asserted
verbatim, the focus trap walked with ``next_focus``, and the handlers minted
against the same temp-DB seam the storage tests use.
"""

import sqlite3

import pytest

from foodcore.diary import db
from foodcore.diary.ui import (
    MOVE_OUTCOME_FOCUS_TARGET,
    MOVE_OUTCOME_LIVE_REGION_ID,
    MOVE_OUTCOME_LIVE_REGION_ROLE,
    MOVE_UNDO_OUTCOME_MESSAGE,
    EditSheet,
    LogEntry,
    MoveConfirmation,
    human_day_label,
    move_handler_for,
    move_outcome_message,
    move_undo_handler_for,
    next_focus,
)


@pytest.fixture()
def conn(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "diary.db"))
    db.init_db(conn)
    yield conn
    conn.close()


def _seed(conn):
    """One fully-populated entry on 2026-11-25, every column set.

    ``source="imported"`` on purpose: a move that re-stamped provenance would
    be caught by the tests below.
    """
    return db.add_entry(
        "2026-11-25",
        "Grilled salmon with vegetables",
        kind="meal",
        note="leftovers, reheated",
        kcal=610.0,
        tags="fish,dinner",
        source="imported",
        db=conn,
    )


def test_moving_changes_when_and_only_when(conn):
    """The move writes one column: the row read back is the original except ``when``."""
    entry_id = _seed(conn)
    before = db.get_entry(entry_id, db=conn)

    moved = db.move_entry(entry_id, "2026-11-26", db=conn)

    after = db.get_entry(entry_id, db=conn)
    assert moved == after
    assert after["when"] == "2026-11-26"
    assert {k: v for k, v in after.items() if k != "when"} == {
        k: v for k, v in before.items() if k != "when"
    }
    # Spelled out because it is the acceptance criterion: the provenance of an
    # entry is never re-stamped by moving it.
    assert after["source"] == "imported"
    assert after["id"] == entry_id


def test_an_unresolved_entry_moves_exactly_like_a_resolved_one(conn):
    """``kcal = NULL`` moves like any other value, and the totals stay honest."""
    unknown = db.add_entry("2026-11-25", "Herbal tea", kcal=None, db=conn)
    known = db.add_entry("2026-11-25", "Turkey sandwich", kcal=540.0, db=conn)

    moved_unknown = db.move_entry(unknown, "2026-11-26", db=conn)

    # The unknown stays unknown: NULL in, NULL out, never a zero substituted
    # for the unmeasured row.
    assert db.get_entry(unknown, db=conn)["kcal"] is None
    assert moved_unknown["kcal"] is None
    assert moved_unknown["when"] == "2026-11-26"
    # The resolved entry is untouched by its neighbour's move ...
    assert db.get_entry(known, db=conn)["when"] == "2026-11-25"
    # ... and the totals stay honest: the measured 540 stays on the day it was
    # measured, and the new day's 0.0 is the SUM-over-nothing the store
    # documents -- not a guessed value standing in for the unknown entry.
    assert db.day_totals(db=conn) == {"2026-11-25": 540.0, "2026-11-26": 0.0}


def test_moving_to_the_same_day_writes_nothing(conn):
    """A same-day move is a no-op: the row and the change counter do not budge."""
    entry_id = _seed(conn)
    before = db.get_entry(entry_id, db=conn)
    changes_before = conn.total_changes

    result = db.move_entry(entry_id, "2026-11-25", db=conn)

    assert result == before
    assert db.get_entry(entry_id, db=conn) == before
    # No INSERT/UPDATE/DELETE ran at all, not even a write of the same value.
    assert conn.total_changes == changes_before


def test_a_same_day_move_is_returned_unchanged_even_when_the_store_has_other_rows(conn):
    """The no-op compares against THIS entry's day, not against the store's."""
    _seed(conn)
    other = db.add_entry("2026-11-26", "Oats with banana", kcal=420.0, db=conn)
    target = db.get_entry(other, db=conn)

    result = db.move_entry(other, "2026-11-26", db=conn)

    assert result == target
    assert db.get_entry(other, db=conn) == target


def test_an_invalid_target_day_raises_before_any_write(conn):
    """Bad days are refused before the store is touched, whatever they look like."""
    entry_id = _seed(conn)
    before = db.get_entry(entry_id, db=conn)
    changes_before = conn.total_changes

    for bad in ("", "   ", "2026-13-45", "2026-02-30", "25-11-2026",
                "2026-11-25T12:00:00", None):
        with pytest.raises(ValueError):
            db.move_entry(entry_id, bad, db=conn)

    assert db.get_entry(entry_id, db=conn) == before
    assert conn.total_changes == changes_before


def test_moving_a_missing_entry_returns_none_and_writes_nothing(conn):
    """An unknown id is answered with ``None``; the store does not change."""
    _seed(conn)
    changes_before = conn.total_changes

    assert db.move_entry(9999, "2026-11-26", db=conn) is None

    assert db.get_entry(9999, db=conn) is None
    assert len(db.list_entries(db=conn)) == 1
    assert conn.total_changes == changes_before


def test_day_totals_follow_the_entry_between_days(conn):
    """The add -> move cycle: the kcal leaves the old day and joins the new one."""
    entry_id = _seed(conn)  # 610.0 on 2026-11-25
    db.add_entry("2026-11-26", "Oats with banana and peanut butter", kcal=420.0, db=conn)
    assert db.day_totals(db=conn) == {"2026-11-25": 610.0, "2026-11-26": 420.0}

    moved = db.move_entry(entry_id, "2026-11-26", db=conn)

    assert moved["when"] == "2026-11-26"
    # The old day has no rows left, so it leaves the totals entirely; the new
    # day gains exactly what the old day lost. Totals are summed on demand, so
    # they can never disagree with the move.
    assert db.day_totals(db=conn) == {"2026-11-26": 1030.0}


# --- the one-tap move UI: control, outcome, announcement, undo -------------------


def test_human_day_label_speaks_the_day_and_refuses_a_bad_one():
    """'Tue 22 Dec' — the same words in every locale, and a day the storage seam
    would refuse never reaches UI text."""
    assert human_day_label("2026-12-22") == "Tue 22 Dec"
    assert human_day_label("2026-11-25") == "Wed 25 Nov"
    assert human_day_label("2026-11-26") == "Thu 26 Nov"
    for bad in ("", "2026-13-45", "2026-02-30", "25-11-2026", "20261126", None):
        with pytest.raises(ValueError):
            human_day_label(bad)


def test_the_move_control_offers_yesterday_tomorrow_and_a_day_picker():
    """The modal offers the two one-tap days and the day picker, and it is not
    destructive: every option moves, cancel moves nowhere."""
    dialog = MoveConfirmation(target_day="2026-11-26")
    assert dialog.destructive is False
    assert dialog.cancel_key == "Escape"
    assert "Move to yesterday" in dialog.focus_order
    assert "Move to tomorrow" in dialog.focus_order
    assert "Choose a day" in dialog.focus_order
    # The safe choice comes first, where the delete dialog puts its cancel,
    # and focus opens inside the modal on it.
    assert dialog.focus_order[0] == "Cancel"
    assert dialog.initial_focus == "Cancel"


def test_the_outcome_sentence_carries_the_day_and_no_machine_artifact():
    """'Moved to Thu 26 Nov.' — the day in human words; no ISO date, id, or enum
    value anywhere in the announced sentence."""
    sentence = move_outcome_message(human_day_label("2026-11-26"))
    assert sentence == "Moved to Thu 26 Nov."
    dialog = MoveConfirmation(target_day="2026-11-26")
    assert dialog.outcome_message == "Moved to Thu 26 Nov."
    for artifact in ("2026-11-26", "2026", "meal", "food", "manual", "imported",
                     "dinner", "kcal", "note", "when", "id"):
        assert artifact not in sentence


def test_the_undo_announcement_is_plain_language():
    """'Move undone.' — the undo's outcome carries no day, id, or enum value."""
    assert MOVE_UNDO_OUTCOME_MESSAGE == "Move undone."
    for artifact in ("2026", "meal", "food", "manual", "imported", "id", "when"):
        assert artifact not in MOVE_UNDO_OUTCOME_MESSAGE


def test_the_announcement_goes_through_the_live_region_and_focus_cycles_inside_the_modal():
    """The outcome is announced through the polite status region, and focus is
    trapped: Tab and Shift+Tab cycle within the modal's order and wrap, never
    escaping it."""
    dialog = MoveConfirmation(target_day="2026-11-26")
    order = dialog.focus_order
    assert dialog.initial_focus in order

    # The focus trap cycles the modal's order, in both directions, and wraps at
    # the ends -- the same walk the preserved delete dialog is held to.
    assert next_focus(dialog.initial_focus, order, forward=True) in order
    assert next_focus(dialog.initial_focus, order, forward=False) in order
    assert next_focus(order[-1], order, forward=True) == order[0]
    assert next_focus(order[0], order, forward=False) == order[-1]

    # The announcement goes through the live region; focus lands on a focusable
    # control -- the entry list, where the moved entry now appears -- never on
    # the region itself.
    assert MOVE_OUTCOME_LIVE_REGION_ID == "move-outcome"
    assert MOVE_OUTCOME_LIVE_REGION_ROLE == "status"
    assert dialog.post_move_focus == MOVE_OUTCOME_FOCUS_TARGET
    assert dialog.post_move_focus != MOVE_OUTCOME_LIVE_REGION_ID


def test_the_mutation_hook_refreshes_the_summary_card_after_a_move(conn):
    """A successful move refreshes the card, and the refresh sees both days the
    entry touched: the kcal has left the old day and joined the new one."""
    entry_id = _seed(conn)  # 610.0 on 2026-11-25
    db.add_entry("2026-11-26", "Oats with banana and peanut butter", kcal=420.0, db=conn)
    entry = LogEntry(day="2026-11-25", meal="dinner", kcal=610.0, note="leftovers, reheated")

    def move(target, target_day):
        # The host applies the move through the storage seam and reports it.
        return db.move_entry(entry_id, target_day, db=conn) is not None

    seen_totals = []

    def refresh():
        # The card recomputes from the store when the hook runs.
        seen_totals.append(db.day_totals(db=conn))

    handler = move_handler_for(entry, move=move, refresh=refresh)

    assert handler("2026-11-26") is True
    # The refresh ran after the move, and at that moment both days the entry
    # touched were already recomputed: the old day left the totals, the new day
    # gained exactly what the old day lost.
    assert seen_totals == [{"2026-11-26": 1030.0}]


def test_a_failed_move_still_refreshes_so_the_card_does_not_stay_stale(conn):
    """A move that did not go through refreshes too: the card rolls back to what
    the store holds instead of claiming a move that did not happen."""
    _seed(conn)
    entry = LogEntry(day="2026-11-25", meal="dinner", kcal=610.0)

    def move(target, target_day):
        return False  # the host refuses the move

    seen_totals = []

    def refresh():
        seen_totals.append(db.day_totals(db=conn))

    handler = move_handler_for(entry, move=move, refresh=refresh)

    assert handler("2026-11-26") is False
    # The card was refreshed anyway, and the store it recomputed from is
    # unchanged: the entry is still on its original day.
    assert seen_totals == [{"2026-11-25": 610.0}]


def test_undo_reverts_only_the_day_and_announces_move_undone(conn):
    """The one-tap undo puts the entry back on its original day: the host
    applies ``when = from_day`` and every other column is exactly as the move
    left it, and the announcement says 'Move undone.'"""
    entry_id = _seed(conn)  # 610.0 on 2026-11-25, source="imported"
    db.move_entry(entry_id, "2026-11-26", db=conn)  # the move being undone
    moved = db.get_entry(entry_id, db=conn)
    entry = LogEntry(day=moved["when"], meal="dinner", kcal=610.0, note="leftovers, reheated")

    seen = []

    def move(target, target_day):
        seen.append((target, target_day))
        # The host applies the day -- and only the day -- through the seam.
        return db.move_entry(entry_id, target_day, db=conn) is not None

    refreshes = []

    def refresh():
        refreshes.append(True)

    undo = move_undo_handler_for(entry, from_day="2026-11-25", move=move, refresh=refresh)

    assert undo() is True
    # The undo moved the very entry it was minted for, back to the day it came
    # from -- and only that day.
    assert seen == [(entry, "2026-11-25")]
    after = db.get_entry(entry_id, db=conn)
    assert after["when"] == "2026-11-25"
    # Only the day reverted: every other column is exactly as the move left it,
    # provenance included.
    assert {k: v for k, v in after.items() if k != "when"} == {
        k: v for k, v in moved.items() if k != "when"
    }
    assert after["source"] == "imported"
    assert refreshes == [True]
    # The undo announces itself in plain language.
    assert MOVE_UNDO_OUTCOME_MESSAGE == "Move undone."


def test_the_edit_sheet_offers_the_move_control_alongside_save_and_delete(conn):
    """The sheet carries move the way it carries save and delete: the same
    entry-owning component mints the handlers, and the sheet itself owns no
    state -- a sheet built without a control reports ``False`` instead of
    raising."""
    entry_id = _seed(conn)
    entry = LogEntry(day="2026-11-25", meal="dinner", kcal=610.0, note="leftovers, reheated")

    def move(target, target_day):
        return db.move_entry(entry_id, target_day, db=conn) is not None

    refreshes = []

    def refresh():
        refreshes.append(True)

    sheet = EditSheet.for_editing(entry, move=move_handler_for(entry, move=move, refresh=refresh))
    assert sheet.move_label == "Move"
    assert sheet.save_label == "Save"
    assert sheet.delete_label == "Delete"
    assert sheet.move_to("2026-11-26") is True
    assert db.get_entry(entry_id, db=conn)["when"] == "2026-11-26"
    assert refreshes == [True]

    # Without a move control the sheet says so: nothing moved, no handler ran.
    bare = EditSheet.for_editing(entry)
    assert bare.move_to("2026-11-26") is False
    assert db.get_entry(entry_id, db=conn)["when"] == "2026-11-26"
    assert refreshes == [True]
