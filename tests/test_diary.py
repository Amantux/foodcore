"""The diary: the transient toast / inline edit sheet, the write seams, the
SQLite stores they ride on, the 'Log again' row and 'Logged' confirmation, and
the full-delete flow.

The diary's user-facing behaviors are contracts, so the tests drive them: the
post-log toast and its undo window, the inline edit sheet's save and delete,
the 'Log again' row's one-tap re-log and 'Logged' confirmation, and the
full-delete control's named trigger, confirmation dialog, outcome announcement
and post-delete focus.

The toast / edit-sheet tests pin the post-log undo and the inline edit behaviour;
the seam tests pin that provenance is assigned at the write paths, never copied
from the payload -- the in-memory ``EntryStore`` seam, the SQLite household food
log, and the SQLite storage seam (``open_diary`` / ``upsert_entry`` /
``add_manual_entry``).

They assert concrete behavior — the names the user hears, the copy they read, the
order focus moves through — rather than restating module constants against
themselves.
"""

import dataclasses
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta

import pytest

from foodcore.allergens import (
    AllergenScreening,
    SensitivityProfile,
    screen,
    screen_text,
)
from foodcore.cli import main
from foodcore.diary import (
    DELETE_CONFIRM_VARIANT,
    DELETE_CANCEL_VARIANT,
    DELETE_LABEL,
    DELETE_OUTCOME_FOCUS_TARGET,
    DELETE_OUTCOME_LIVE_REGION_ID,
    DELETE_OUTCOME_LIVE_REGION_ROLE,
    LOG_AGAIN_LIMIT,
    LOG_OUTCOME_LIVE_REGION_ID,
    LOG_OUTCOME_LIVE_REGION_ROLE,
    PROVENANCE_IMPORTED,
    PROVENANCE_MANUAL,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    DeleteButton,
    DeleteConfirmation,
    DiaryEntry,
    DiaryProvenanceError,
    EditSheet,
    EntryStore,
    LogAgainRow,
    LogEntry,
    LogToast,
    add_manual_entry,
    delete_handler_for,
    log_again_write,
    logged_after_write,
    next_focus,
    open_diary,
    save_handler_for,
    undo_handler_for,
    upsert_entry,
)
from foodcore.diary import db
from foodcore.provenance import VocabularyError
from foodcore.store import (
    add_entry,
    daily_total,
    get_entries,
    get_top_used,
    init_db,
    record_use,
)
from foodcore.summary import render_summary_card

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sample.csv")

USER = "user-a"
TODAY = "2026-01-01"
_NOW = datetime(2026, 1, 1, 12, 0, 0)


class _Undo:
    """A stand-in for the handler that takes back the just-logged entry."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> bool:
        self.calls += 1
        return True


def _row(*entries: tuple[str, str, float], today: str = TODAY) -> LogAgainRow:
    """A row built from ``(entry, meal, kcal)`` triples — the task-1 ranking shape."""
    top_used = [
        {"entry": entry, "meal": meal, "kcal": kcal}
        for (entry, meal, kcal) in entries
    ]
    return LogAgainRow.for_top_used(top_used, today=today)


# --- the post-log toast: summary, undo, auto-expiry, recent-entry pointer ------


def test_after_log_mints_a_transient_toast_with_the_logged_summary_and_undo():
    undo = _Undo()
    toast = LogToast.after_log("Logged: 2 eggs + toast", undo=undo, now=_NOW)

    assert toast.summary == "Logged: 2 eggs + toast"
    assert toast.undo is undo
    assert toast.expires_at == _NOW + timedelta(seconds=TOAST_WINDOW_SECONDS)


def test_the_auto_expire_window_defaults_to_ten_seconds():
    toast = LogToast.after_log("Logged: 2 eggs + toast", undo=_Undo(), now=_NOW)

    assert toast.expires_at - _NOW == timedelta(seconds=TOAST_WINDOW_SECONDS)


def test_the_toast_auto_expires_after_the_window():
    undo = _Undo()
    toast = LogToast.after_log("Logged: 2 eggs + toast", undo=undo, now=_NOW)

    assert not toast.is_expired(_NOW)
    assert toast.is_expired(_NOW + timedelta(seconds=TOAST_WINDOW_SECONDS))
    assert toast.is_expired(_NOW + timedelta(seconds=TOAST_WINDOW_SECONDS + 1))


def test_undo_inside_the_window_takes_the_entry_back():
    undo = _Undo()
    toast = LogToast.after_log("Logged: 2 eggs + toast", undo=undo, now=_NOW)

    assert toast.confirm(_NOW) is True
    assert undo.calls == 1


def test_undo_after_the_window_keeps_the_entry_in_place():
    undo = _Undo()
    toast = LogToast.after_log("Logged: 2 eggs + toast", undo=undo, now=_NOW)

    assert toast.confirm(_NOW + timedelta(seconds=TOAST_WINDOW_SECONDS + 1)) is False
    assert undo.calls == 0


def test_an_undo_with_no_handler_keeps_the_entry_in_place():
    toast = LogToast.after_log("Logged: 2 eggs + toast", now=_NOW)

    assert toast.confirm(_NOW) is False


def test_after_log_records_the_just_logged_entry_as_the_recent_entry_pointer():
    """The just-logged entry is the toast's recent-entry pointer for the undo."""
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")
    toast = LogToast.after_log("Logged: pizza", entry=entry, now=_NOW)

    assert toast.entry is entry
    assert toast.undo is None


def test_the_toast_carries_the_undo_control_it_renders():
    plain = LogToast.after_log("Logged: 2 eggs + toast", now=_NOW)
    assert plain.undo_label == UNDO_LABEL
    assert plain.entry is None

    custom = LogToast.after_log(
        "Logged: 2 eggs + toast", undo=_Undo(), now=_NOW, undo_label="Not now"
    )
    assert custom.undo_label == "Not now"


def test_the_undo_handler_minted_for_a_log_takes_back_that_logs_just_logged_entry():
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")
    taken: list[LogEntry] = []

    def remove(target: LogEntry) -> bool:
        taken.append(target)
        return True

    toast = LogToast.after_log(
        "Logged: pizza",
        entry=entry,
        undo=undo_handler_for(entry, remove=remove),
        now=_NOW,
    )

    assert toast.confirm(_NOW) is True
    assert taken == [entry]


def test_tapping_undo_removes_the_just_logged_entry_from_the_diary():
    """Log -> tap Undo -> the just-logged entry is gone from the diary."""
    diary: list[LogEntry] = [
        LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
    ]
    just_logged = LogEntry(day="2026-01-01", meal="lunch", kcal=500.0, note="pizza")
    diary.append(just_logged)

    def remove(target: LogEntry) -> bool:
        diary.remove(target)
        return True

    toast = LogToast.after_log(
        "Logged: pizza",
        entry=just_logged,
        undo=undo_handler_for(just_logged, remove=remove),
        now=_NOW,
    )

    assert toast.confirm(_NOW) is True
    assert just_logged not in diary
    assert diary == [LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")]


def test_only_the_last_logged_entry_is_undoable():
    """The undo covers the just-logged entry; there is no deeper history to walk."""
    diary: list[LogEntry] = [LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")]
    just_logged = LogEntry(day="2026-01-01", meal="dinner", kcal=500.0, note="pizza")
    diary.append(just_logged)

    def remove(target: LogEntry) -> bool:
        diary.remove(target)
        return True

    toast = LogToast.after_log(
        "Logged: pizza",
        entry=just_logged,
        undo=undo_handler_for(just_logged, remove=remove),
        now=_NOW,
    )

    assert toast.confirm(_NOW) is True
    assert just_logged not in diary
    # An earlier entry, if any, is left exactly as it was written.
    assert diary[0].note == "mom cooked"


def test_a_flagged_log_toast_carries_summary_undo_and_the_flag_sentence():
    """The flagged log's toast is the logged summary plus one-tap undo plus the
    flag sentence, and the announced outcome is the summary with the flag
    sentence appended verbatim -- the engine's wording, reworded by nothing."""
    undo = _Undo()
    sentence = 'the ingredient "Paneer tikka" contains paneer'

    toast = LogToast.after_log(
        "Logged: Paneer tikka", undo=undo, now=_NOW, flag_sentence=sentence
    )

    assert toast.summary == "Logged: Paneer tikka"
    assert toast.undo is undo
    assert toast.flag_sentence == sentence
    assert toast.announcement == f"Logged: Paneer tikka {sentence}"


def test_an_unflagged_log_toast_renders_exactly_as_it_does_today():
    toast = LogToast.after_log("Logged: 2 eggs + toast", undo=_Undo(), now=_NOW)

    assert toast.flag_sentence is None
    assert toast.announcement == toast.summary == "Logged: 2 eggs + toast"


def test_the_flagged_outcome_is_announced_through_a_polite_status_live_region():
    """The warning is part of the announced outcome, following the delete
    flow's live-region precedent: a polite status region carries it, and the
    announced text is plain language -- no dict repr, no engine type names, no
    machine artifacts."""
    sentence = 'the ingredient "Paneer tikka" contains paneer'
    toast = LogToast.after_log(
        "Logged: Paneer tikka", undo=_Undo(), now=_NOW, flag_sentence=sentence
    )

    assert LOG_OUTCOME_LIVE_REGION_ID.strip()
    assert LOG_OUTCOME_LIVE_REGION_ROLE == "status"

    announced = toast.announcement
    assert announced == f"Logged: Paneer tikka {sentence}"
    assert "AllergenScreening" not in announced
    assert "SensitivityProfile" not in announced
    assert "{" not in announced and "}" not in announced
    assert "\n" not in announced


# --- the inline edit sheet: draft, save, delete ---------------------------------


def test_tapping_an_entry_opens_the_inline_edit_sheet_with_the_entry_as_draft():
    """Tap an entry -> the edit sheet opens carrying that entry as its draft."""
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")
    saved: list[LogEntry] = []

    def save(edited: LogEntry) -> bool:
        saved.append(edited)
        return True

    def remove(target: LogEntry) -> bool:
        return True

    sheet = EditSheet.for_editing(
        entry,
        save=save_handler_for(save=save),
        delete=delete_handler_for(entry, remove=remove),
    )

    assert sheet.entry is entry
    assert sheet.edited_entry() == entry
    assert sheet.save_label == SAVE_LABEL
    assert sheet.delete_label == DELETE_LABEL


def test_the_edit_sheet_draft_reflects_the_edited_quantity_meal_slot_and_time():
    """Changing quantity, meal slot or time shows up in the sheet's draft."""
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")
    edited = LogEntry(day="2026-01-02", meal="dinner", kcal=500.0, note=None)
    sheet = EditSheet(entry=entry, draft=edited)

    assert sheet.edited_entry() == edited


def test_saving_the_edit_sheet_persists_the_edited_entry():
    """Save -> the edited entry the user saved is what gets persisted."""
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")
    saved: list[LogEntry] = []

    def save(edited: LogEntry) -> bool:
        saved.append(edited)
        return True

    edited = LogEntry(day="2026-01-01", meal="dinner", kcal=500.0, note="pizza")
    sheet = EditSheet(entry=entry, draft=edited, save=save_handler_for(save=save))

    assert sheet.save_edits() is True
    assert saved == [edited]


def test_saving_without_a_save_control_keeps_the_entry_in_place():
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note=None)
    sheet = EditSheet(entry=entry, draft=entry)

    assert sheet.save_edits() is False


def test_deleting_the_entry_being_edited_removes_it():
    """Delete -> the entry being edited is taken back."""
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")
    removed: list[LogEntry] = []

    def remove(target: LogEntry) -> bool:
        removed.append(target)
        return True

    sheet = EditSheet(
        entry=entry,
        draft=entry,
        delete=delete_handler_for(entry, remove=remove),
    )

    assert sheet.delete_entry() is True
    assert removed == [entry]


def test_deleting_without_a_delete_control_keeps_the_entry_in_place():
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note=None)
    sheet = EditSheet(entry=entry, draft=entry)

    assert sheet.delete_entry() is False


def test_saving_the_edit_updates_the_diary_entry_and_deleting_removes_it():
    """The diary reflects an edit save, and a delete takes the entry back out."""
    diary: list[LogEntry] = [LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")]

    edited = LogEntry(day="2026-01-01", meal="dinner", kcal=500.0, note="pizza")
    saved: list[LogEntry] = []
    removed: list[LogEntry] = []

    def save(target: LogEntry) -> bool:
        saved.append(target)
        diary[0] = target
        return True

    def remove(target: LogEntry) -> bool:
        removed.append(target)
        diary.remove(target)
        return True

    sheet = EditSheet(
        entry=diary[0],
        draft=edited,
        save=save_handler_for(save=save),
        delete=delete_handler_for(diary[0], remove=remove),
    )

    assert sheet.save_edits() is True
    assert saved == [edited]
    assert diary[0] == edited

    # After the save the stored entry is the edited one, so the delete takes that back.
    delete_sheet = EditSheet(
        entry=diary[0],
        draft=diary[0],
        delete=delete_handler_for(diary[0], remove=remove),
    )
    assert delete_sheet.delete_entry() is True
    assert removed == [edited]
    assert diary == []


def test_the_mutation_hook_refreshes_the_summary_card_after_a_successful_undo():
    """After a log mutation the summary card refresh recomputes from the store."""
    diary: list[LogEntry] = [
        LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
    ]
    just_logged = LogEntry(day="2026-01-01", meal="lunch", kcal=500.0, note="pizza")
    diary.append(just_logged)

    def remove(target: LogEntry) -> bool:
        diary.remove(target)
        return True

    refreshes: list[bool] = []

    def refresh() -> None:
        refreshes.append(True)

    toast = LogToast.after_log(
        "Logged: pizza",
        entry=just_logged,
        undo=undo_handler_for(just_logged, remove=remove, refresh=refresh),
        now=_NOW,
    )

    assert toast.confirm(_NOW) is True
    assert just_logged not in diary
    assert refreshes == [True]


def test_the_mutation_hook_refreshes_the_summary_card_after_a_successful_save():
    """After an edit mutation the summary card refresh recomputes from the store."""
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note=None)
    diary: list[LogEntry] = [entry]
    edited = LogEntry(day="2026-01-01", meal="dinner", kcal=500.0, note="pizza")

    def save(target: LogEntry) -> bool:
        diary[0] = target
        return True

    refreshes: list[bool] = []

    def refresh() -> None:
        refreshes.append(True)

    sheet = EditSheet(
        entry=entry,
        draft=edited,
        save=save_handler_for(save=save, refresh=refresh),
    )

    assert sheet.save_edits() is True
    assert diary[0] == edited
    assert refreshes == [True]


def test_the_mutation_hook_refreshes_the_summary_card_after_a_successful_delete():
    """After a delete mutation the summary card refresh recomputes from the store."""
    entry = LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked")
    diary: list[LogEntry] = [entry]

    def remove(target: LogEntry) -> bool:
        diary.remove(target)
        return True

    refreshes: list[bool] = []

    def refresh() -> None:
        refreshes.append(True)

    sheet = EditSheet(
        entry=entry,
        draft=entry,
        delete=delete_handler_for(entry, remove=remove, refresh=refresh),
    )

    assert sheet.delete_entry() is True
    assert diary == []
    assert refreshes == [True]


# Mutation-checked 2026-12-08: ledger row #18 (idea 38) -- skip the refresh hook on a failed undo and the stale card stays; this goes red.
def test_a_failed_mutation_still_refreshes_so_the_card_does_not_stay_stale():
    """A failed mutation rolls the card back: the hook recomputes the unchanged store."""
    diary: list[LogEntry] = [
        LogEntry(day="2026-01-01", meal="lunch", kcal=300.0, note="mom cooked"),
    ]
    just_logged = LogEntry(day="2026-01-01", meal="lunch", kcal=500.0, note="pizza")
    diary.append(just_logged)

    def remove(target: LogEntry) -> bool:
        return False

    refreshes: list[bool] = []

    def refresh() -> None:
        refreshes.append(True)

    toast = LogToast.after_log(
        "Logged: pizza",
        entry=just_logged,
        undo=undo_handler_for(just_logged, remove=remove, refresh=refresh),
        now=_NOW,
    )

    assert toast.confirm(_NOW) is False
    # The undo did not go through, so the diary kept the just-logged entry; the
    # mutation hook recomputed anyway, and the card rolled back to that truth
    # instead of keeping a stale value.
    assert len(diary) == 2
    assert refreshes == [True]


# --- the diary write seam — the only way an entry is created or updated ------


def _entry(eid: str, text: str) -> DiaryEntry:
    return DiaryEntry(id=eid, text=text, provenance="manual")


# --- provenance: the diary's closed CHECK enum ---------------------------

@pytest.mark.parametrize("ok", ["manual", "imported"])
def test_provenance_within_the_check_enum_is_accepted(ok):
    store = EntryStore()
    entry = DiaryEntry(id="d1", text="ate the rice", provenance=ok)
    store.upsert(entry, ok, origin="synced")
    assert store.get("d1") is not None
    assert store.get("d1").provenance == ok


@pytest.mark.parametrize(
    "bad",
    ["", "Manual", "IMPORTED", "manual ", "guessed", "derived", None, 3],
)
def test_provenance_outside_the_check_enum_is_refused(bad):
    store = EntryStore()
    with pytest.raises(ValueError):
        store.upsert(_entry("d1", "note"), bad, origin="synced")


def test_provenance_error_names_the_accepted_values():
    with pytest.raises(DiaryProvenanceError) as exc:
        EntryStore().upsert(_entry("d1", "note"), "guessed", origin="synced")
    message = str(exc.value)
    assert "guessed" in message
    for ok in ("manual", "imported"):
        assert ok in message


# --- the synced store only ever receives final entries -------------------

def test_synced_store_row_is_written_with_the_provenance_stamped():
    store = EntryStore()
    store.upsert(_entry("d1", "ate the rice"), "manual", origin="synced")
    assert store.get("d1") == DiaryEntry(
        id="d1", text="ate the rice", provenance="manual"
    )


# Mutation-checked 2026-12-08: ledger row #22 (idea 47) -- let a device-local write cross into the synced store and this goes red.
def test_device_local_write_writes_a_snapshot_and_not_the_synced_store():
    store = EntryStore()
    store.upsert(_entry("d1", "ate the rice"), "manual", origin="device-local")
    assert store.snapshot("d1") is not None  # undo snapshot written...
    assert store.get("d1") is None  # ...and never entered the synced store.


def test_synced_write_purges_the_stale_device_local_snapshot():
    store = EntryStore()
    store.upsert(
        DiaryEntry(id="d1", text="ate the rice", provenance="imported"),
        "imported",
        origin="device-local",
    )
    store.upsert(
        DiaryEntry(id="d1", text="ate the rice", provenance="imported"),
        "imported",
        origin="synced",
    )
    assert store.get("d1") is not None
    assert store.snapshot("d1") is None  # a final entry supersedes the snapshot.


# --- undo / re-log preserve the original provenance ----------------------

def test_relog_preserves_the_original_provenance():
    store = EntryStore()
    store.upsert(
        DiaryEntry(id="d1", text="ate the rice", provenance="imported"),
        "imported",
        origin="device-local",
    )
    snap = store.snapshot("d1")
    assert snap is not None
    assert snap.provenance == "imported"

    # Undo + re-log: the re-logged entry re-carries the ORIGINAL provenance
    # through the seam, never a default to manual.
    store.upsert(
        DiaryEntry(id="d1", text="ate the rice", provenance=snap.provenance),
        snap.provenance,
        origin="synced",
    )
    assert store.get("d1").provenance == "imported"


def test_origin_outside_the_known_set_is_refused():
    with pytest.raises(ValueError):
        EntryStore().upsert(_entry("d1", "note"), "manual", origin="who-knows")


# --- the entry's carried provenance is authoritative ------------------------

def test_caller_arg_provenance_disagreeing_with_the_entry_is_refused():
    store = EntryStore()
    entry = DiaryEntry(id="d1", text="ate the rice", provenance="imported")
    with pytest.raises(DiaryProvenanceError):
        store.upsert(entry, "manual", origin="synced")
    with pytest.raises(DiaryProvenanceError):
        store.upsert(entry, "manual", origin="device-local")


def test_relog_of_an_imported_entry_keeps_imported_provenance():
    store = EntryStore()
    entry = DiaryEntry(id="d1", text="ate the rice", provenance="imported")

    # Device-local write / re-save keeps the imported provenance in the snapshot.
    store.upsert(entry, "imported", origin="device-local")
    store.upsert(entry, "imported", origin="device-local")
    assert store.snapshot("d1") is not None
    assert store.snapshot("d1").provenance == "imported"

    # Synced re-log keeps the imported provenance and never flips to manual.
    store.upsert(entry, "imported", origin="synced")
    assert store.get("d1") is not None
    assert store.get("d1") == DiaryEntry(
        id="d1", text="ate the rice", provenance="imported"
    )


def test_overwrite_of_a_synced_entry_with_a_different_provenance_is_refused():
    store = EntryStore()
    store.upsert(
        DiaryEntry(id="d1", text="ate the rice", provenance="imported"),
        "imported",
        origin="synced",
    )
    with pytest.raises(DiaryProvenanceError):
        store.upsert(
            DiaryEntry(id="d1", text="ate the rice", provenance="manual"),
            "manual",
            origin="synced",
        )
    # The refused write left the final entry untouched.
    assert store.get("d1") == DiaryEntry(
        id="d1", text="ate the rice", provenance="imported"
    )


def test_valid_same_provenance_upsert_still_passes():
    store = EntryStore()
    store.upsert(
        DiaryEntry(id="d1", text="ate the rice", provenance="imported"),
        "imported",
        origin="synced",
    )
    store.upsert(
        DiaryEntry(id="d1", text="cooked the rice", provenance="imported"),
        "imported",
        origin="synced",
    )
    assert store.get("d1") is not None
    assert store.get("d1").text == "cooked the rice"
    assert store.get("d1").provenance == "imported"


# --- the SQLite household food log — one file, one table, no stored totals --


@pytest.fixture()
def conn(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "diary.db"))
    db.init_db(conn)
    yield conn
    conn.close()


def _table_names(conn) -> "set[str]":
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }


def test_init_db_creates_only_the_entries_table(conn):
    assert _table_names(conn) == {"entries"}


def test_add_get_and_list_roundtrip(conn):
    entry_id = db.add_entry("2026-11-25", "Dinner", kind="meal", kcal=600.0, db=conn)

    row = db.get_entry(entry_id, db=conn)
    assert row is not None
    assert row["title"] == "Dinner"
    assert row["kind"] == "meal"
    assert row["kcal"] == 600.0

    entries = db.list_entries(db=conn)
    assert [entry["id"] for entry in entries] == [entry_id]


def test_list_entries_are_newest_first(conn):
    older = db.add_entry("2026-11-24", "Lunch", kcal=500.0, db=conn)
    newer = db.add_entry("2026-11-25", "Dinner", kcal=700.0, db=conn)

    entries = db.list_entries(db=conn)
    assert [entry["id"] for entry in entries] == [newer, older]


def test_update_entry_writes_only_the_given_fields(conn):
    entry_id = db.add_entry("2026-11-25", "Dinner", kcal=600.0, db=conn)

    updated = db.update_entry(entry_id, {"kcal": 650.0, "title": "Feast"}, db=conn)
    assert updated is not None
    assert updated["kcal"] == 650.0
    assert updated["title"] == "Feast"
    assert updated["when"] == "2026-11-25"


def test_delete_entry_removes_the_row(conn):
    entry_id = db.add_entry("2026-11-25", "Dinner", db=conn)

    assert db.delete_entry(entry_id, db=conn) is True
    assert db.get_entry(entry_id, db=conn) is None
    assert db.delete_entry(entry_id, db=conn) is False


def test_day_totals_sum_kcal_per_day_ignoring_nulls(conn):
    db.add_entry("2026-11-25", "Breakfast", kcal=300.0, db=conn)
    db.add_entry("2026-11-25", "Lunch", kcal=400.0, db=conn)
    db.add_entry("2026-11-26", "Dinner", kcal=500.0, db=conn)
    db.add_entry("2026-11-26", "Snack", kcal=None, db=conn)

    assert db.day_totals(db=conn) == {"2026-11-25": 700.0, "2026-11-26": 500.0}


def test_day_totals_counts_an_all_null_day_as_zero(conn):
    db.add_entry("2026-11-27", "Tea", kcal=None, db=conn)

    assert db.day_totals(db=conn) == {"2026-11-27": 0.0}


def test_kind_must_be_meal_or_food(conn):
    with pytest.raises(sqlite3.IntegrityError):
        db.add_entry("2026-11-25", "Snack", kind="bogus", db=conn)


def test_source_must_be_manual_or_imported(conn):
    with pytest.raises(sqlite3.IntegrityError):
        db.add_entry("2026-11-25", "Snack", source="gps", db=conn)


def test_import_csv_loads_the_committed_fixture(conn):
    """The committed sample fixture imports cleanly and lands as source='imported'."""
    assert db.import_csv(FIXTURE, db=conn) == 4

    entries = db.list_entries(db=conn)
    assert len(entries) == 4
    assert all(entry["source"] == "imported" for entry in entries)
    assert all(entry["kind"] == "food" for entry in entries)

    # The row with an empty kcal cell lands as NULL, not as a guess.
    unmeasured = [entry for entry in entries if entry["title"] == "Herbal tea"]
    assert len(unmeasured) == 1
    assert unmeasured[0]["kcal"] is None


def test_imported_entries_come_back_newest_first(conn):
    db.import_csv(FIXTURE, db=conn)

    entries = db.list_entries(db=conn)
    assert [entry["when"] for entry in entries] == [
        "2026-11-27T08:05:00",
        "2026-11-26T18:30:00",
        "2026-11-25T12:15:00",
        "2026-11-25T08:30:00",
    ]


def test_import_csv_requires_the_exact_header(tmp_path, conn):
    bad = tmp_path / "diary.csv"
    bad.write_text("when,title,kcal,source\n2026-11-25T08:30:00,Oats,420\n", encoding="utf-8")
    with pytest.raises(ValueError):
        db.import_csv(bad, db=conn)


# --- allergen screening at log time — advisory, engine wording, never persisted --


def test_a_dairy_conflict_at_log_time_carries_the_engine_hit_sentence(conn):
    """The paneer-tikka-style hit with a dairy allergy: the flag carries the
    engine's own hit sentence — verbatim, naming the food and the matched
    term — plus the ruleset version it was produced under, and the entry is
    stored as written.
    """
    profile = SensitivityProfile(allergens=("milk",))

    entry_id = db.add_entry("2026-11-25", "Paneer tikka", db=conn, allergen_profile=profile)

    row = db.get_entry(entry_id, db=conn)
    assert row["title"] == "Paneer tikka"
    assert row["allergen_flag"] == {
        "kind": "hit",
        "allergen": "Milk",
        "sentence": 'the ingredient "Paneer tikka" contains paneer',
        "ruleset_version": "allergens/2026.10.1",
    }

    # The sentence is the engine's, not the store's rewording of it.
    screening = screen_text("Paneer tikka", profile)
    flag = row["allergen_flag"]
    assert flag["sentence"] == screening.verdict("milk").evidence[0].describe()
    assert flag["ruleset_version"] == screening.ruleset_version

    # The flag flows through the read seams unchanged and survives an edit.
    assert db.list_entries(db=conn)[0]["allergen_flag"] == flag
    updated = db.update_entry(entry_id, {"kcal": 350.0}, db=conn)
    assert updated["allergen_flag"] == flag


def test_a_food_the_engine_cannot_screen_is_flagged_unscreened_naming_it(conn):
    """Never guessed, never silently clean: a food the engine cannot screen is
    recorded as unscreened, in the engine's own could-not-be-screened wording,
    naming that food.
    """
    profile = SensitivityProfile(allergens=("milk",))

    entry_id = db.add_entry("2026-11-25", "Mystery glop", db=conn, allergen_profile=profile)

    flag = db.get_entry(entry_id, db=conn)["allergen_flag"]
    assert flag["kind"] == "unscreened"
    assert flag["allergen"] == "Milk"
    assert flag["sentence"] == (
        'the ingredient "Mystery glop" could not be screened. '
        "unrecognised: glop, mystery"
    )
    assert flag["ruleset_version"] == screen_text("Mystery glop", profile).ruleset_version


def test_a_may_contain_warning_is_a_hit_carrying_the_engine_wording(conn):
    """A precautionary "may contain" is the engine's own may-contain verdict
    carried verbatim: the strongest signal the screening produced for the
    declared profile is the one the entry carries.
    """
    profile = SensitivityProfile(allergens=("milk",))

    entry_id = db.add_entry("2026-11-25", "Dark chocolate", db=conn, allergen_profile=profile)

    flag = db.get_entry(entry_id, db=conn)["allergen_flag"]
    assert flag["kind"] == "hit"
    assert flag["allergen"] == "Milk"
    assert flag["sentence"] == (
        'the ingredient "Dark chocolate" may contain dark chocolate. '
        "commonly made on milk-shared lines"
    )


def test_a_clean_fully_screened_entry_carries_no_flag_field_at_all(conn):
    """Clean is the absence of the field — not null, not [] — so a day of
    clean logs reads back exactly as it always has.
    """
    profile = SensitivityProfile(allergens=("milk",))

    entry_id = db.add_entry("2026-11-25", "Chicken and rice", db=conn, allergen_profile=profile)

    assert "allergen_flag" not in db.get_entry(entry_id, db=conn)
    assert "allergen_flag" not in db.list_entries(db=conn)[0]


def test_a_conflicting_log_still_commits_the_entry_as_written(conn):
    """The flag is advisory: a conflicting log is stored as written and never
    refused, failed, or rolled back — and validation is still validation: a
    bad kind is refused by the CHECK constraints even with a profile in hand.
    """
    profile = SensitivityProfile(allergens=("milk",))

    entry_id = db.add_entry("2026-11-25", "Paneer tikka", db=conn, allergen_profile=profile)

    row = db.get_entry(entry_id, db=conn)
    assert row is not None
    assert row["title"] == "Paneer tikka"
    assert row["kind"] == "food"
    assert row["source"] == "manual"

    # The store is still writable after a conflict.
    later = db.add_entry("2026-11-25", "Water", db=conn, allergen_profile=profile)
    assert db.get_entry(later, db=conn) is not None

    with pytest.raises(sqlite3.IntegrityError):
        db.add_entry(
            "2026-11-25", "Paneer tikka", kind="bogus", db=conn, allergen_profile=profile
        )


def test_no_profile_means_no_screening_and_the_shape_is_unchanged(conn):
    """With the profile omitted nothing is screened: even a conflicting title
    reads back exactly as it always has — no flag field, no new keys.
    """
    entry_id = db.add_entry("2026-11-25", "Paneer tikka", db=conn)

    assert db.get_entry(entry_id, db=conn) == {
        "id": entry_id,
        "when": "2026-11-25",
        "kind": "food",
        "title": "Paneer tikka",
        "note": None,
        "kcal": None,
        "tags": None,
        "source": "manual",
    }


def test_the_profile_itself_is_never_persisted(conn):
    """The diary stores the derived flag and nothing else: no profile, no
    allergen list, no ruleset object — the row carries the eight stored
    fields plus the flag's four keys, and no more.
    """
    profile = SensitivityProfile(allergens=("milk",))

    entry_id = db.add_entry("2026-11-25", "Paneer tikka", db=conn, allergen_profile=profile)

    row = db.get_entry(entry_id, db=conn)
    assert set(row) == {
        "id",
        "when",
        "kind",
        "title",
        "note",
        "kcal",
        "tags",
        "source",
        "allergen_flag",
    }
    assert set(row["allergen_flag"]) == {"kind", "allergen", "sentence", "ruleset_version"}


def test_screening_results_have_no_truth_value(conn):
    """The diary wiring can never truth-test a screening: screen() and
    screen_text() results raise TypeError through bool(), on purpose — and
    decide() is only ever explicit, with no default policy to fall back on.
    """
    profile = SensitivityProfile(allergens=("milk",))

    with pytest.raises(TypeError):
        bool(screen_text("Paneer tikka", profile))
    with pytest.raises(TypeError):
        bool(screen(["Paneer tikka"], profile))

    # No policy named, no decision — not even by omission: the policy argument
    # has no default, so the only route to a boolean names the policy.
    screening = screen_text("Paneer tikka", profile)
    with pytest.raises(TypeError):
        screening.decide()  # type: ignore[call-arg]


def test_the_write_path_never_calls_decide(conn, monkeypatch):
    """decide() is only ever explicit — and the write path never reaches for
    it at all: the advisory flag is derived from the screening's own evidence
    states, never from a policy decision the caller never asked for.
    """
    calls = []
    real_decide = AllergenScreening.decide

    def _spy(self, policy):
        calls.append(policy)
        return real_decide(self, policy)

    monkeypatch.setattr(AllergenScreening, "decide", _spy)

    profile = SensitivityProfile(allergens=("milk",))
    entry_id = db.add_entry("2026-11-25", "Paneer tikka", db=conn, allergen_profile=profile)

    assert calls == [], "the write path minted a policy decision nobody asked for"
    # The flag is still minted — from the evidence states, not from a decision.
    assert db.get_entry(entry_id, db=conn)["allergen_flag"]["kind"] == "hit"


def test_a_store_written_before_the_flag_stays_readable_and_writable(tmp_path):
    """CREATE TABLE IF NOT EXISTS does not evolve an existing table: init_db
    adds the column once, pre-existing rows read back clean (no flag key),
    and new logs can still be screened.
    """
    legacy = sqlite3.connect(str(tmp_path / "legacy.db"))
    legacy.execute(
        """CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            "when" TEXT NOT NULL,
            kind TEXT CHECK (kind IN ('meal', 'food')),
            title TEXT NOT NULL,
            note TEXT,
            kcal REAL,
            tags TEXT,
            source TEXT CHECK (source IN ('manual', 'imported')) NOT NULL DEFAULT 'manual'
        )"""
    )
    legacy.execute(
        'INSERT INTO entries ("when", kind, title, note, kcal, tags, source) '
        "VALUES ('2026-11-24', 'food', 'Old soup', NULL, 120.0, NULL, 'manual')"
    )
    legacy.commit()

    conn = db.init_db(legacy)
    try:
        old = db.get_entry(1, db=conn)
        assert old["title"] == "Old soup"
        assert "allergen_flag" not in old

        entry_id = db.add_entry(
            "2026-11-25",
            "Paneer tikka",
            db=conn,
            allergen_profile=SensitivityProfile(allergens=("milk",)),
        )
        assert db.get_entry(entry_id, db=conn)["allergen_flag"]["kind"] == "hit"
    finally:
        conn.close()


def test_logging_with_a_profile_announces_the_flag_sentence_in_the_toast(conn):
    """End to end: the flag the write path stamped is the sentence the post-log
    toast announces -- the host passes the stored flag's own sentence, the
    engine's wording minted at log time, and the toast rewords nothing."""
    profile = SensitivityProfile(allergens=("milk",))

    entry_id = db.add_entry(
        "2026-11-25", "Paneer tikka", db=conn, allergen_profile=profile
    )
    flag = db.get_entry(entry_id, db=conn)["allergen_flag"]

    toast = LogToast.after_log(
        "Logged: Paneer tikka", undo=_Undo(), now=_NOW, flag_sentence=flag["sentence"]
    )

    assert toast.flag_sentence == flag["sentence"]
    assert toast.announcement == f"Logged: Paneer tikka {flag['sentence']}"
    # The announced sentence is the engine's own, not a rewording of it.
    assert flag["sentence"] == (
        screen_text("Paneer tikka", profile).verdict("milk").evidence[0].describe()
    )


def test_an_old_day_keeps_its_ruleset_version_and_wording_after_the_ruleset_moves_on(
    conn, tmp_path, monkeypatch, capsys
):
    """The marker renders from the stored flag alone -- nothing re-screens a
    logged entry -- so when the ruleset moves on, re-rendering the day keeps
    the old wording and the old version stamp, in the diary list and in the
    daily card alike.
    """
    from foodcore.rules import allergen_ruleset

    profile = SensitivityProfile(allergens=("milk",))
    entry_id = db.add_entry(
        "2026-11-25", "Paneer tikka", db=conn, allergen_profile=profile
    )
    flag = db.get_entry(entry_id, db=conn)["allergen_flag"]
    assert flag["ruleset_version"] == "allergens/2026.10.1"

    # The ruleset moves on: screening the same food now stamps a new version.
    future = dataclasses.replace(allergen_ruleset(), version="allergens/2099.01.01")
    monkeypatch.setattr(
        "foodcore.allergens.allergen_ruleset", lambda version=None: future
    )
    assert (
        screen_text("Paneer tikka", profile).ruleset_version == "allergens/2099.01.01"
    )

    # Re-render the day from the store: the list and the card keep the old
    # wording and the old version, because they read the flag, not the engine.
    assert main(["diary", "list", "--db", str(tmp_path / "diary.db")]) == 0
    listed = capsys.readouterr().out
    assert "allergen warning: Milk (allergens/2026.10.1)" in listed
    assert "allergens/2099.01.01" not in listed

    card = render_summary_card(daily_total("2026-11-25", []), entries=[
        db.get_entry(entry_id, db=conn)
    ])
    assert "allergen warning: Milk (allergens/2026.10.1)" in card
    assert "allergens/2099.01.01" not in card


# --- the 'Log again' row: rendering, one-tap write, 'Logged' confirmation -------


def test_the_log_again_limit_is_the_top_five_window() -> None:
    assert LOG_AGAIN_LIMIT == 5


def test_row_renders_the_top_used_entries_best_first() -> None:
    row = _row(("oats", "breakfast", 300.0), ("toast", "breakfast", 180.0))

    assert len(row.chips) == LOG_AGAIN_LIMIT
    assert row.chip_at(0).entry == "oats"
    assert row.chip_at(0).meal == "breakfast"
    assert row.chip_at(0).kcal == 300.0
    assert row.chip_at(1).entry == "toast"
    assert row.chip_at(1).meal == "breakfast"
    assert row.chip_at(1).kcal == 180.0
    assert all(not chip.is_add for chip in row.chips if chip.entry is not None)


def test_row_fills_remaining_slots_with_the_search_first_add_chip() -> None:
    row = _row(("2 eggs + toast", "lunch", 300.0))

    assert len(row.chips) == LOG_AGAIN_LIMIT
    assert not row.chip_at(0).is_add
    assert [chip.is_add for chip in row.chips[1:]] == [True] * (LOG_AGAIN_LIMIT - 1)
    assert len(row.add_chips) == LOG_AGAIN_LIMIT - 1


def test_row_never_offers_more_than_the_limit() -> None:
    entries = [(f"entry-{index}", "meal", 100.0) for index in range(1, 9)]
    top_used = [{"entry": e, "meal": m, "kcal": k} for (e, m, k) in entries]

    row = LogAgainRow.for_top_used(top_used)

    assert len(row.chips) == LOG_AGAIN_LIMIT
    assert all(not chip.is_add for chip in row.chips)


def test_row_defaults_to_todays_entry() -> None:
    row = LogAgainRow.for_top_used([{"entry": "oats", "meal": "breakfast", "kcal": 300.0}])

    assert row.today == date.today().isoformat()


# Mutation-checked 2026-12-08: ledger row #13 (idea 9) -- keep the one-tap write off the upsert path and the slot stays empty or duplicates; this goes red.
def test_one_tap_write_writes_todays_entry_through_the_upsert_path(tmp_path) -> None:
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, TODAY, "lunch", "2 eggs + toast", 300, "mom cooked")
    record_use(conn, USER, "2 eggs + toast", "lunch", 300, at="2026-01-01T12:00:00")

    row = _row(("2 eggs + toast", "lunch", 450.0))
    chip = row.chip_at(0)

    assert not chip.is_add
    assert log_again_write(conn, USER, row, chip) is True

    rows = get_entries(conn, USER, date=TODAY, meal="lunch")
    assert len(rows) == 1  # the re-log replaced the slot rather than duplicating
    assert rows[0]["kcal"] == 450.0


def test_one_tap_write_bumps_the_last_used_roll(tmp_path) -> None:
    conn = init_db(str(tmp_path / "diary.sqlite"))
    record_use(conn, USER, "oats", "breakfast", 300, at="2026-01-01T07:00:00")

    row = _row(("oats", "breakfast", 300.0))

    assert log_again_write(conn, USER, row, row.chip_at(0)) is True
    top = get_top_used(conn, USER)
    assert len(top) == 1
    assert top[0]["use_count"] == 2


def test_one_tap_write_on_an_add_slot_is_refused(tmp_path) -> None:
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, TODAY, "lunch", "2 eggs + toast", 300, "mom cooked")

    row = _row(("2 eggs + toast", "lunch", 300.0))
    add_chip = row.chip_at(1)

    assert add_chip.is_add
    assert log_again_write(conn, USER, row, add_chip) is False
    assert len(get_entries(conn, USER, date=TODAY)) == 1


def test_the_logged_confirmation_appears_after_a_one_tap_write(tmp_path) -> None:
    """After the tap's write lands, the home shows the 'Logged' confirmation."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    row = _row(("2 eggs + toast", "lunch", 450.0))
    undo = _Undo()

    toast = logged_after_write(conn, USER, row, row.chip_at(0), undo=undo, now=_NOW)

    assert toast is not None
    assert toast.summary == "Logged: 2 eggs + toast"
    assert toast.undo is undo
    assert not toast.is_expired(_NOW)
    assert toast.confirm(_NOW) is True
    assert undo.calls == 1


def test_the_one_tap_write_covers_the_slot_so_the_confirmation_fires(tmp_path) -> None:
    """The upsert covers today's slot; the confirmation names that slot."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    row = _row(("2 eggs + toast", "lunch", 450.0))

    assert log_again_write(conn, USER, row, row.chip_at(0)) is True
    rows = get_entries(conn, USER, date=TODAY, meal="lunch")
    assert len(rows) == 1
    assert rows[0]["entry"] == "2 eggs + toast"
    assert rows[0]["kcal"] == 450.0

    toast = logged_after_write(conn, USER, row, row.chip_at(0), now=_NOW)
    assert isinstance(toast, LogToast)
    assert toast is not None
    assert toast.summary == "Logged: 2 eggs + toast"


def test_the_logged_confirmation_is_scoped_to_the_day_the_write_landed_on(tmp_path) -> None:
    """The 'Logged' confirmation is for the day the one-tap write landed on."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    row = _row(("2 eggs + toast", "lunch", 450.0), today="2026-01-02")

    toast = logged_after_write(conn, USER, row, row.chip_at(0), now=_NOW)

    assert toast is not None
    assert get_entries(conn, USER, date="2026-01-02", meal="lunch")
    assert get_entries(conn, USER, date=TODAY, meal="lunch") == []


def test_the_logged_confirmation_is_none_for_the_search_first_add_slot(tmp_path) -> None:
    """An add slot never writes, so it never gets a 'Logged' confirmation."""
    conn = init_db(str(tmp_path / "diary.sqlite"))
    add_entry(conn, USER, TODAY, "lunch", "2 eggs + toast", 300, "mom cooked")

    row = _row(("2 eggs + toast", "lunch", 300.0))
    add_chip = row.chip_at(1)

    assert add_chip.is_add
    assert logged_after_write(conn, USER, row, add_chip, now=_NOW) is None
    assert len(get_entries(conn, USER, date=TODAY)) == 1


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


# Mutation-checked 2026-12-08: ledger row #26 (idea 51) -- change the announced outcome or where focus lands after the delete and this goes red.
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


@pytest.fixture
def diary_db(tmp_path):
    """A real diary database file, opened the way a host app would open one."""
    return open_diary(tmp_path / "diary.db")


def _provenance_of(db, entry_id: int) -> str:
    row = db.execute("SELECT provenance FROM diary WHERE id = ?", (entry_id,)).fetchone()
    assert row is not None, "the entry row should exist"
    return str(row["provenance"])


def _count(db) -> int:
    return int(db.execute("SELECT COUNT(*) AS n FROM diary").fetchone()["n"])


def test_import_claiming_manual_is_rejected_and_writes_nothing(diary_db):
    # MUTATION GUARD: without the seam refusing the claim, the payload's
    # provenance would be trusted and the entry would land as a manual one.
    with pytest.raises(VocabularyError) as exc:
        upsert_entry(diary_db, {"body": "Bought oats", "provenance": PROVENANCE_MANUAL})

    assert _count(diary_db) == 0
    # The refusal names the constraint; it must not echo the claimed value.
    assert PROVENANCE_MANUAL not in str(exc.value)


def test_import_claiming_an_unknown_provenance_is_rejected(diary_db):
    # Only an allowed import provenance may pass the seam; anything else the
    # payload claims is a manual attempt in disguise. The refusal is fixed: it
    # names the constraint and never echoes the claimed value or payload text.
    body = "Bought oats"
    raw_claim = "bogus"
    with pytest.raises(VocabularyError) as exc:
        upsert_entry(diary_db, {"body": body, "provenance": raw_claim})

    assert _count(diary_db) == 0
    message = str(exc.value)
    assert raw_claim not in message
    assert body not in message
    assert message == "provenance value not permitted"


def test_import_with_absent_provenance_lands_as_imported(diary_db):
    entry_id = upsert_entry(diary_db, {"body": "Bought oats"})

    assert _provenance_of(diary_db, entry_id) == PROVENANCE_IMPORTED


def test_import_with_imported_provenance_lands_as_imported(diary_db):
    entry_id = upsert_entry(diary_db, {"body": "Bought oats", "provenance": PROVENANCE_IMPORTED})

    assert _provenance_of(diary_db, entry_id) == PROVENANCE_IMPORTED


def test_manual_entries_come_only_from_the_explicit_manual_path(diary_db, caplog):
    # The manual path assigns provenance itself; a payload that carries a
    # provenance claim is overridden, never trusted. Pin that here so a seam
    # that copies payload['provenance'] cannot quietly land a claimed string.
    claimed = "bogus"  # an untrusted provenance string, e.g. smuggled via payload

    with caplog.at_level(logging.DEBUG, logger="foodcore.diary"):
        entry_id = add_manual_entry(
            diary_db, {"body": "Wrote it in the notebook", "provenance": claimed}
        )

    assert _provenance_of(diary_db, entry_id) == PROVENANCE_MANUAL
    row = diary_db.execute(
        "SELECT body, provenance FROM diary WHERE id = ?", (entry_id,)
    ).fetchone()
    assert row is not None, "the entry row should exist"
    # The row carries the manual value the seam assigned, never the claim.
    assert str(row["provenance"]) == PROVENANCE_MANUAL
    assert claimed not in str(row["provenance"])
    # No log line may echo the payload's raw provenance string either.
    assert claimed not in caplog.text, "diary log output echoed a raw provenance"


def test_raw_sqlite_insert_with_disallowed_provenance_raises_integrity_error(diary_db):
    # The database-level CHECK is the backstop for writes that bypass the
    # import seam entirely: a provenance outside the allowed vocabulary is
    # refused by SQLite itself, against a real diary file.
    with pytest.raises(sqlite3.IntegrityError):
        diary_db.execute(
            "INSERT INTO diary (body, provenance, logged_at) VALUES (?, ?, ?)",
            ("Bought oats", "bogus", "2026-11-26T12:00:00+00:00"),
        )
    diary_db.rollback()

    assert _count(diary_db) == 0


def test_raw_sqlite_insert_of_manual_is_permitted_by_the_db_but_not_by_the_seam(diary_db):
    # 'manual' IS inside the CHECK's vocabulary, so the database itself allows a
    # raw insert of it; the import seam is what refuses it. The two layers are
    # complementary: the CHECK rejects values outside the vocabulary, while the
    # seam rejects a value from inside the vocabulary being claimed through an
    # import -- so the seam, not the raw path, is the only route to a manual entry.
    cursor = diary_db.execute(
        "INSERT INTO diary (body, provenance, logged_at) VALUES (?, ?, ?)",
        ("Bought oats", PROVENANCE_MANUAL, "2026-11-26T12:00:00+00:00"),
    )
    diary_db.commit()
    row = diary_db.execute(
        "SELECT provenance FROM diary WHERE id = ?", (cursor.lastrowid,)
    ).fetchone()
    assert row is not None, "the raw insert should have landed"
    assert str(row["provenance"]) == PROVENANCE_MANUAL
    assert _count(diary_db) == 1

    # The seam refuses the same claim, so nothing may reach the diary as a manual
    # entry through an import path -- even though the raw write was allowed here.
    with pytest.raises(ValueError):
        upsert_entry(diary_db, {"body": "Bought oats", "provenance": PROVENANCE_MANUAL})


def test_no_log_line_leaks_entry_body_or_raw_provenance(diary_db, conn, caplog):
    """No log/trace line may echo the entry body or a raw provenance string.

    The diary seam assigns provenance itself, so nothing it emits may carry the
    entry's body text or a provenance claim beyond the allowed enum values
    (``'manual'`` / ``'imported'``). The seam does not log today; this asserts the
    absence of such lines through the import path -- a future log call that
    interpolated the payload body or a refused claim would trip it here.

    The screening write path is covered too, with the profile passed AND
    without: the flag sentence the engine mints quotes the entry's own title
    verbatim, so a screened write that echoed the flag, the screening result,
    or the provenance it was screened under would leak the body through it.
    The capture is at root level, so no module's logger — the diary's, the
    engine's, or anyone else's — can emit a line past it.
    """
    body = "Bought oats"
    raw_claim = "bogus"  # a provenance value outside the allowed enum
    profile = SensitivityProfile(allergens=("milk",))
    screened_body = "Paneer tikka"  # a title the engine quotes in its hit sentence

    with caplog.at_level(logging.DEBUG):
        # The happy import path …
        upsert_entry(diary_db, {"body": body, "provenance": PROVENANCE_IMPORTED})
        # … and the refused claims. A refusal is exactly the moment a log line
        # would be most tempted to narrate the offending payload.
        with pytest.raises(ValueError):
            upsert_entry(diary_db, {"body": body, "provenance": PROVENANCE_MANUAL})
        with pytest.raises(ValueError):
            upsert_entry(diary_db, {"body": body, "provenance": raw_claim})
        # The household food log's write path, with the profile passed …
        screened_id = db.add_entry(
            "2026-11-25", screened_body, db=conn, allergen_profile=profile
        )
        # … and without it.
        db.add_entry("2026-11-25", body, db=conn)

    # The screening really ran inside the capture window — the entry carries
    # the engine's hit flag — so the leak assertions below are not vacuous.
    assert db.get_entry(screened_id, db=conn)["allergen_flag"]["kind"] == "hit"
    assert body not in caplog.text, "diary log output echoed the entry body"
    assert screened_body not in caplog.text, (
        "screening log output echoed the entry body through the flag"
    )
    assert raw_claim not in caplog.text, "diary log output echoed a raw provenance"
