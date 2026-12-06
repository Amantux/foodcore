"""The diary: the transient toast / inline edit sheet, the provenance-stamped write seam, the persisted store, and the SQLite food log."""

import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta

import pytest

from foodcore.diary import (
    DELETE_LABEL,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    DIARY_EXPORT_DOCUMENT_KEYS,
    DIARY_REDACTED_KEYS,
    DIARY_SCHEMA_VERSION,
    PROVENANCE_IMPORT,
    PROVENANCE_MANUAL,
    DiaryContractError,
    DiaryDeleteError,
    DiaryEntry,
    DiaryProvenanceError,
    DiaryStore,
    DiaryStoreError,
    delete_all,
    export_diary,
    redact,
    validate,
    EditSheet,
    EntryStore,
    LogEntry,
    LogToast,
    delete_handler_for,
    save_handler_for,
    undo_handler_for,
)
from foodcore.diary import db

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sample.csv")

_NOW = datetime(2026, 1, 1, 12, 0, 0)


class _Undo:
    """A stand-in for the handler that takes back the just-logged entry."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> bool:
        self.calls += 1
        return True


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


# --- the persisted diary: contract, store, privacy gate, export, delete ----


def entry_payload(over: dict | None = None, **overrides) -> dict:
    payload = {
        "entry_id": "e1",
        "day": "2026-11-26",
        "food": "rice, cooked",
        "portion": "1 cup",
        "slot": "dinner",
        "notes": "",
        "provenance": "manual",
    }
    if over:
        payload.update(over)
    payload.update(overrides)
    return payload


# --- the contract --------------------------------------------------------


def test_validate_accepts_a_good_entry():
    entry = validate(entry_payload())

    assert entry.entry_id == "e1"
    assert entry.day == "2026-11-26"
    assert entry.food == "rice, cooked"
    assert entry.portion == "1 cup"
    assert entry.slot == "dinner"
    assert entry.notes == ""
    assert entry.provenance == "manual"
    assert entry.schema_version == DIARY_SCHEMA_VERSION


def test_validate_accepts_the_current_schema_version_explicitly():
    assert (
        validate(entry_payload(), schema_version=DIARY_SCHEMA_VERSION).schema_version
        == DIARY_SCHEMA_VERSION
    )


def test_validate_rejects_an_unknown_field():
    # Unknown fields are not ignored: a writer must not smuggle shape in.
    with pytest.raises(DiaryContractError) as exc:
        validate(entry_payload({"surprise": "x"}))
    assert "surprise" in str(exc.value)


def test_validate_rejects_a_missing_required_field():
    payload = entry_payload()
    del payload["slot"]

    with pytest.raises(DiaryContractError) as exc:
        validate(payload)
    assert "slot" in str(exc.value)


def test_validate_rejects_a_wrong_typed_field():
    with pytest.raises(DiaryContractError):
        validate(entry_payload(day=20261126))


def test_validate_rejects_a_malformed_day():
    with pytest.raises(DiaryContractError):
        validate(entry_payload(day="26/11/2026"))


def test_validate_rejects_a_provenance_outside_the_closed_vocabulary():
    with pytest.raises(DiaryContractError) as exc:
        validate(entry_payload(provenance="gps"))
    assert "gps" in str(exc.value)


def test_validate_refuses_a_future_schema_version():
    # Fail-closed, mirroring the dataset loader's refusal of a future file.
    with pytest.raises(DiaryContractError) as exc:
        validate(entry_payload(), schema_version=DIARY_SCHEMA_VERSION + 1)
    assert "2" in str(exc.value)


# --- the store: upsert seam ----------------------------------------------


def test_upsert_stamps_provenance_and_contract_version(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    stored = store.upsert(entry_payload())

    assert stored.provenance == "manual"
    assert stored.schema_version == DIARY_SCHEMA_VERSION
    assert stored.created_at
    assert stored.updated_at


def test_upsert_stamps_an_import_provenance(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))

    stored = store.upsert(entry_payload(provenance="import"), provenance=PROVENANCE_IMPORT)

    assert stored.provenance == "import"
    assert stored.schema_version == DIARY_SCHEMA_VERSION


def test_upsert_is_an_upsert_on_entry_id(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    first = store.upsert(entry_payload())
    second = store.upsert(entry_payload(food="rice"))

    assert first.entry_id == second.entry_id == "e1"
    assert second.food == "rice"


def test_the_entries_table_allows_only_manual_or_import(tmp_path):
    DiaryStore(str(tmp_path / "diary.db"))
    conn = sqlite3.connect(str(tmp_path / "diary.db"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO entries (entry_id, day, food, portion, slot, notes, provenance, "
            "created_at, updated_at, schema_version) VALUES ('e2', '2026-11-26', 'rice', '1 cup', "
            "'dinner', '', 'gps', '2026-11-26T10:00:00', '2026-11-26T10:00:00', '1')"
        )
    conn.close()


def test_the_store_refuses_a_future_diary_schema(tmp_path):
    path = str(tmp_path / "diary.db")
    DiaryStore(path)  # creates the file + writes schema version 1
    conn = sqlite3.connect(path)
    conn.execute("UPDATE meta SET value = '99' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()

    with pytest.raises(DiaryStoreError) as exc:
        DiaryStore(path)
    assert "99" in str(exc.value)


# --- the store: fail-closed writes --------------------------------------


def test_an_invalid_payload_raises_and_writes_nothing(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))

    with pytest.raises(DiaryContractError):
        store.upsert(entry_payload(day="not-a-date"))

    with pytest.raises(DiaryContractError):
        store.upsert(entry_payload(provenance="gps"))

    with pytest.raises(DiaryContractError):
        store.upsert(entry_payload({"surprise": "x"}))

    conn = sqlite3.connect(str(tmp_path / "diary.db"))
    assert conn.execute("SELECT count(*) FROM entries").fetchone()[0] == 0
    conn.close()


# --- the privacy gate: no diary content crosses outward -------------------


def test_redact_emits_only_the_allowed_keys(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    entry = store.upsert(entry_payload())

    redacted = redact(entry)

    assert set(redacted) == set(DIARY_REDACTED_KEYS)
    assert set(redacted) == {"entryId", "day", "provenance", "schemaVersion"}


def test_redact_keeps_only_identifiers_and_drops_the_content(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    entry = store.upsert(
        entry_payload(
            food="banana, ripe", portion="1 piece", slot="snack", notes="ate in secret"
        )
    )

    redacted = redact(entry)

    # Only identifiers + the redacted shape cross; the content never does.
    assert redacted["entryId"] == "e1"
    assert redacted["day"] == "2026-11-26"
    assert redacted["provenance"] == "manual"
    assert redacted["schemaVersion"] == DIARY_SCHEMA_VERSION
    content_keys = {"food", "portion", "slot", "notes", "createdAt", "updatedAt"}
    assert set(redacted) & content_keys == set()
    assert "banana" not in str(redacted)
    assert "ate in secret" not in str(redacted)


def test_no_diary_content_crosses_an_emitted_event_or_log_line(tmp_path, caplog):
    """The privacy gate is the only path: nothing emitted may carry content."""
    store = DiaryStore(str(tmp_path / "diary.db"))
    food = "rice, cooked"
    notes = "ate it quietly"

    with caplog.at_level(logging.DEBUG, logger="foodcore.diary"):
        entry = store.upsert(entry_payload(food=food, notes=notes))
        redacted = redact(entry)
        with pytest.raises(DiaryContractError):
            store.upsert(entry_payload(provenance="bogus"))

    # The emitted redacted event carries only the allowlist …
    assert set(redacted) == set(DIARY_REDACTED_KEYS)
    # … and no log line may echo any diary content.
    assert food not in caplog.text, "diary content crossed a log boundary"
    assert notes not in caplog.text, "diary content crossed a log boundary"
    assert "bogus" not in caplog.text, "diary content crossed a log boundary"


# --- the one-tap export: read-only view over the diary store ----------------


def test_export_writes_a_parseable_versioned_json_file(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    store.upsert(entry_payload())
    store.upsert(
        entry_payload(
            entry_id="e2",
            day="2026-11-27",
            food="beans, cooked",
            slot="dinner",
            provenance=PROVENANCE_IMPORT,
        )
    )

    dest = tmp_path / "diary-export.json"
    document = export_diary(store, dest)

    assert dest.is_file()
    loaded = json.loads(dest.read_text(encoding="utf-8"))
    assert loaded == document
    assert set(loaded) == set(DIARY_EXPORT_DOCUMENT_KEYS)
    assert loaded["schemaVersion"] == DIARY_SCHEMA_VERSION
    assert len(loaded["entries"]) == 2
    for entry in loaded["entries"]:
        assert set(entry) == {
            "entryId",
            "day",
            "food",
            "portion",
            "slot",
            "notes",
            "provenance",
            "createdAt",
            "updatedAt",
            "schemaVersion",
        }
        assert entry["schemaVersion"] == DIARY_SCHEMA_VERSION
        assert entry["provenance"] in {PROVENANCE_MANUAL, PROVENANCE_IMPORT}


def test_export_contains_no_host_account_or_third_party_bound_fields(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    store.upsert(
        entry_payload(
            food="rice, cooked",
            portion="1 cup",
            slot="dinner",
            notes="ate it quietly",
        )
    )

    dest = tmp_path / "diary-export.json"
    export_diary(store, dest)
    document = json.loads(dest.read_text(encoding="utf-8"))

    third_party_bound_keys = frozenset(
        {
            "accountId",
            "account_id",
            "userId",
            "user_id",
            "customerId",
            "customer_id",
            "deviceId",
            "device_id",
            "installId",
            "install_id",
            "accountEmail",
            "account_email",
            "accountName",
            "account_name",
            "userEmail",
            "user_name",
            "email",
            "name",
        }
    )

    def assert_no_third_party_bound(node: object, where: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                assert key not in third_party_bound_keys, (
                    f"third-party-bound field {key!r} reached the export at {where}"
                )
                assert_no_third_party_bound(value, f"{where}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                assert_no_third_party_bound(value, f"{where}[{index}]")

    assert_no_third_party_bound(document, "export")

    # …and no account-bound value (email / identifier) ever reached the file.
    raw = dest.read_text(encoding="utf-8")
    assert "someone@example.com" not in raw
    assert "acct-77" not in raw


def test_export_does_not_modify_the_store(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    store.upsert(entry_payload())
    store.upsert(
        entry_payload(
            entry_id="e2",
            day="2026-11-27",
            food="beans, cooked",
            slot="dinner",
            provenance=PROVENANCE_IMPORT,
        )
    )

    before = store.list_entries()
    db_before = (tmp_path / "diary.db").read_bytes()

    dest = tmp_path / "diary-export.json"
    export_diary(store, dest)

    assert store.list_entries() == before
    assert (tmp_path / "diary.db").read_bytes() == db_before


# --- the full delete-all control -------------------------------------------


def test_delete_all_without_confirmation_is_rejected_and_leaves_the_store_untouched(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    store.upsert(entry_payload())

    with pytest.raises(DiaryDeleteError):
        delete_all(store)

    with pytest.raises(DiaryDeleteError):
        delete_all(store, confirm=False)

    assert len(store.list_entries()) == 1


def test_delete_all_with_confirmation_purges_entries_and_derived_tables(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    store.upsert(entry_payload())
    store.upsert(
        entry_payload(
            entry_id="e2",
            day="2026-11-27",
            food="beans, cooked",
            slot="dinner",
            provenance=PROVENANCE_IMPORT,
        )
    )
    conn = sqlite3.connect(str(tmp_path / "diary.db"))
    for table in ("undo_snapshots", "favorites", "last_used"):
        conn.execute(f"CREATE TABLE IF NOT EXISTS {table} (entry_id TEXT PRIMARY KEY)")
        conn.execute(f"INSERT INTO {table} (entry_id) VALUES ('e1')")
    conn.commit()
    conn.close()

    assert delete_all(store, confirm=True) == 2

    assert store.list_entries() == []
    conn = sqlite3.connect(str(tmp_path / "diary.db"))
    for table in ("entries", "undo_snapshots", "favorites", "last_used"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    conn.close()


def test_delete_all_accepts_an_explicit_confirm_token(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    store.upsert(entry_payload())

    assert delete_all(store, confirm="yes") == 1
    assert store.list_entries() == []


def test_delete_all_emits_exactly_one_fact_only_audit_line(tmp_path, caplog):
    store = DiaryStore(str(tmp_path / "diary.db"))
    food = "rice, cooked"
    notes = "ate it quietly"
    store.upsert(entry_payload(food=food, notes=notes))

    with caplog.at_level(logging.INFO, logger="foodcore.diary"):
        assert delete_all(store, confirm=True) == 1

    audit_lines = [r.getMessage() for r in caplog.records if r.name == "foodcore.diary"]
    assert len(audit_lines) == 1
    line = audit_lines[0]
    assert line.startswith("diary deleted: entries=1 at ")
    assert food not in line
    assert notes not in line
    assert "e1" not in line


def test_export_after_delete_writes_an_empty_file_with_schema_version(tmp_path):
    store = DiaryStore(str(tmp_path / "diary.db"))
    store.upsert(entry_payload())

    delete_all(store, confirm=True)

    dest = tmp_path / "diary-export.json"
    document = export_diary(store, dest)
    loaded = json.loads(dest.read_text(encoding="utf-8"))
    assert loaded == document
    assert loaded["schemaVersion"] == DIARY_SCHEMA_VERSION
    assert loaded["entries"] == []
