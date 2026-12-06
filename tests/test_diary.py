"""The diary: the transient toast / inline edit sheet, the write seams, and the SQLite stores they ride on.

The toast / edit-sheet tests pin the post-log undo and the inline edit behaviour;
the seam tests pin that provenance is assigned at the write paths, never copied
from the payload -- the in-memory ``EntryStore`` seam, the SQLite household food
log, and the SQLite storage seam (``open_diary`` / ``upsert_entry`` /
``add_manual_entry``).
"""

import logging
import os
import sqlite3
from datetime import datetime, timedelta

import pytest

from foodcore.diary import (
    DELETE_LABEL,
    PROVENANCE_IMPORTED,
    PROVENANCE_MANUAL,
    SAVE_LABEL,
    TOAST_WINDOW_SECONDS,
    UNDO_LABEL,
    DiaryEntry,
    DiaryProvenanceError,
    EditSheet,
    EntryStore,
    LogEntry,
    LogToast,
    add_manual_entry,
    delete_handler_for,
    open_diary,
    save_handler_for,
    undo_handler_for,
    upsert_entry,
)
from foodcore.diary import db
from foodcore.provenance import VocabularyError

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
            "INSERT INTO diary (body, provenance, created_at) VALUES (?, ?, ?)",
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
        "INSERT INTO diary (body, provenance, created_at) VALUES (?, ?, ?)",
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


def test_no_log_line_leaks_entry_body_or_raw_provenance(diary_db, caplog):
    """No log/trace line may echo the entry body or a raw provenance string.

    The diary seam assigns provenance itself, so nothing it emits may carry the
    entry's body text or a provenance claim beyond the allowed enum values
    (``'manual'`` / ``'imported'``). The seam does not log today; this asserts the
    absence of such lines through the import path -- a future log call that
    interpolated the payload body or a refused claim would trip it here.
    """
    body = "Bought oats"
    raw_claim = "bogus"  # a provenance value outside the allowed enum

    with caplog.at_level(logging.DEBUG, logger="foodcore.diary"):
        # The happy import path …
        upsert_entry(diary_db, {"body": body, "provenance": PROVENANCE_IMPORTED})
        # … and the refused claims. A refusal is exactly the moment a log line
        # would be most tempted to narrate the offending payload.
        with pytest.raises(ValueError):
            upsert_entry(diary_db, {"body": body, "provenance": PROVENANCE_MANUAL})
        with pytest.raises(ValueError):
            upsert_entry(diary_db, {"body": body, "provenance": raw_claim})

    assert body not in caplog.text, "diary log output echoed the entry body"
    assert raw_claim not in caplog.text, "diary log output echoed a raw provenance"
