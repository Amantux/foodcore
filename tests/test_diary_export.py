"""The diary export — the tombstoned, zero-entry document after a purge — and
its backup reader, ``restore_diary``, fail-closed against every shape the
export format does not carry."""
import json
import sqlite3

import pytest

from foodcore.diary_export import (
    DIARY_EXPORT_DOCUMENT_KEYS,
    DIARY_EXPORT_EMPTY_STATE,
    DIARY_EXPORT_ENTRY_KEYS,
    DIARY_EXPORT_SCHEMA_VERSION,
    DIARY_EXPORT_TOMBSTONE_KEY,
    DiaryExportError,
    export_diary,
    restore_diary,
)
from foodcore.purge import full_delete

_ENTRIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries (
    entry_id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    food TEXT NOT NULL,
    portion TEXT NOT NULL,
    slot TEXT NOT NULL,
    notes TEXT NOT NULL,
    provenance TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    schema_version TEXT NOT NULL
);
"""

_ENTRY = (
    "INSERT INTO entries (entry_id, day, food, portion, slot, notes, provenance, "
    "created_at, updated_at, schema_version) VALUES "
    "('e1', '2026-11-26', 'rice, cooked', '1 cup', 'dinner', '', 'manual', "
    "'2026-11-26T10:00:00', '2026-11-26T10:00:00', '1')"
)


def _seed_diary(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.executescript(_ENTRIES_SCHEMA)
    conn.execute(_ENTRY)
    conn.commit()
    conn.close()


def _valid_entry(**overrides) -> dict:
    """One well-formed backup entry, in the shape ``export_diary`` writes."""
    entry = {
        "entryId": "e1",
        "day": "2026-11-26",
        "food": "rice, cooked",
        "portion": "1 cup",
        "slot": "dinner",
        "notes": "",
        "provenance": "manual",
        "createdAt": "2026-11-26T10:00:00",
        "updatedAt": "2026-11-26T10:00:00",
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
    }
    entry.update(overrides)
    return entry


def _backup_document(entries=None) -> dict:
    """A well-formed backup document holding one entry, or the given ones."""
    return {
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
        "entries": [_valid_entry()] if entries is None else entries,
    }


def _write_backup(path, document) -> None:
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _rows(db_path: str) -> list[tuple]:
    """Every stored entry row, in column order."""
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT entry_id, day, food, portion, slot, notes, provenance, "
            "created_at, updated_at, schema_version FROM entries ORDER BY entry_id"
        ).fetchall()
    finally:
        conn.close()


def _table_info(db_path: str) -> list[tuple]:
    """The entries table's column shape: name, type, not-null, in order."""
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("PRAGMA table_info(entries)").fetchall()
    finally:
        conn.close()


def _assert_plain_language(message: str) -> None:
    """A refusal reason is one plain sentence, with no machine artifacts."""
    assert message
    assert "\n" not in message
    for artifact in ("sqlite", "SELECT", "INSERT", "UPDATE", "Traceback", "\\"):
        assert artifact not in message, message


def test_export_before_the_purge_writes_the_entries(tmp_path):
    db_path = str(tmp_path / "diary.db")
    dest = tmp_path / "diary-export.json"
    _seed_diary(db_path)

    document = export_diary(db_path, dest)
    loaded = json.loads(dest.read_text(encoding="utf-8"))

    assert loaded == document
    assert set(loaded) == {"schemaVersion", "entries"}
    assert loaded["schemaVersion"] == DIARY_EXPORT_SCHEMA_VERSION
    assert len(loaded["entries"]) == 1
    assert loaded["entries"][0]["entryId"] == "e1"
    assert loaded["entries"][0]["food"] == "rice, cooked"
    assert loaded["entries"][0]["schemaVersion"] == DIARY_EXPORT_SCHEMA_VERSION
    assert DIARY_EXPORT_TOMBSTONE_KEY not in loaded


# Mutation-checked 2026-12-08: ledger row #27 (idea 48) -- widen either key set and the closed document opens; this goes red.
def test_the_export_document_is_closed_against_unknown_keys():
    assert set(DIARY_EXPORT_DOCUMENT_KEYS) == {
        "schemaVersion",
        "entries",
        DIARY_EXPORT_TOMBSTONE_KEY,
    }
    assert set(DIARY_EXPORT_ENTRY_KEYS) == {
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


def test_the_export_of_an_absent_entries_table_is_the_tombstoned_empty_document(tmp_path):
    db_path = str(tmp_path / "diary.db")
    dest = tmp_path / "diary-export.json"

    document = export_diary(db_path, dest)

    assert document["entries"] == []
    assert set(document) == {"schemaVersion", "entries", DIARY_EXPORT_TOMBSTONE_KEY}
    assert document[DIARY_EXPORT_TOMBSTONE_KEY] == {"state": DIARY_EXPORT_EMPTY_STATE}


def test_export_after_the_purge_is_tombstoned_and_empty(tmp_path):
    db_path = str(tmp_path / "diary.db")
    dest = tmp_path / "diary-export.json"
    _seed_diary(db_path)

    before = export_diary(db_path, dest)
    assert before["entries"]

    result = full_delete(db_path)
    assert result.ok is True

    document = export_diary(db_path, dest)
    loaded = json.loads(dest.read_text(encoding="utf-8"))

    assert loaded == document
    assert loaded["schemaVersion"] == DIARY_EXPORT_SCHEMA_VERSION
    assert loaded["entries"] == []
    # the tombstone marker is explicit, and the diary is clearly empty
    assert set(loaded) == {"schemaVersion", "entries", DIARY_EXPORT_TOMBSTONE_KEY}
    assert loaded[DIARY_EXPORT_TOMBSTONE_KEY] == {"state": DIARY_EXPORT_EMPTY_STATE}
    # no stale content survives into the purged export
    assert "rice" not in dest.read_text(encoding="utf-8")


def test_no_stale_snapshot_or_cache_can_resurrect_a_purged_record(tmp_path):
    db_path = str(tmp_path / "diary.db")
    dest = tmp_path / "diary-export.json"
    _seed_diary(db_path)
    full_delete(db_path)

    # A stale derived store — an undo snapshot, a cache — must not be read back
    # as if it were the diary's live content.
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS undo_snapshots (entry_id TEXT PRIMARY KEY)"
    )
    conn.execute("INSERT INTO undo_snapshots (entry_id) VALUES ('e1')")
    conn.commit()
    conn.close()

    document = export_diary(db_path, dest)

    assert document["entries"] == []
    assert DIARY_EXPORT_TOMBSTONE_KEY in document
    assert "rice" not in dest.read_text(encoding="utf-8")


def test_restore_round_trips_a_backup_back_into_an_identical_document(tmp_path):
    source_db = str(tmp_path / "diary.db")
    _seed_diary(source_db)
    first_backup = tmp_path / "first-export.json"
    first_document = export_diary(source_db, first_backup)

    target_db = str(tmp_path / "restored.db")
    summary = restore_diary(target_db, first_backup)

    assert summary == {
        "restored": 1,
        "skipped": 0,
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
    }
    second_backup = tmp_path / "second-export.json"
    second_document = export_diary(target_db, second_backup)

    # The second export is the first document, byte for byte.
    assert second_document == first_document
    assert second_backup.read_text(encoding="utf-8") == first_backup.read_text(
        encoding="utf-8"
    )
    # The restored rows equal the source rows field for field. The export
    # table is NOT NULL end to end, so preservation means the restored rows
    # carry exactly the exported values — the empty notes field stays empty,
    # nothing is invented, nothing is nulled out — into a table of exactly the
    # source table's shape.
    assert _rows(target_db) == _rows(source_db)
    assert _table_info(target_db) == _table_info(source_db)


def test_restore_refuses_a_malformed_json_backup(tmp_path):
    source = tmp_path / "backup.json"
    source.write_text("{not valid json", encoding="utf-8")
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    # The refusal happens before the database is opened: the store is untouched.
    assert not target.exists()


def test_restore_refuses_a_backup_that_is_not_a_json_object(tmp_path):
    source = tmp_path / "backup.json"
    source.write_text("[1, 2, 3]", encoding="utf-8")
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_a_backup_missing_a_document_key(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(source, {"schemaVersion": DIARY_EXPORT_SCHEMA_VERSION})
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_a_backup_with_an_unknown_document_key(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(
        source,
        {
            "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
            "entries": [],
            "kcal": 500,
        },
    )
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_a_document_from_another_schema_version(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(
        source,
        {"schemaVersion": DIARY_EXPORT_SCHEMA_VERSION + 1, "entries": []},
    )
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_an_entries_that_is_not_a_list(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(
        source,
        {"schemaVersion": DIARY_EXPORT_SCHEMA_VERSION, "entries": "rice, cooked"},
    )
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_an_entry_that_is_not_a_json_object(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(source, _backup_document(["rice, cooked"]))
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_an_entry_missing_a_key(tmp_path):
    entry = _valid_entry()
    del entry["notes"]
    source = tmp_path / "backup.json"
    _write_backup(source, _backup_document([entry]))
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_an_entry_carrying_an_unknown_key(tmp_path):
    # kcal is not a key the export format carries: it is refused as unknown,
    # never read as data and never invented into the store.
    source = tmp_path / "backup.json"
    _write_backup(source, _backup_document([_valid_entry(kcal=500)]))
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_an_entry_with_a_provenance_outside_the_vocabulary(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(source, _backup_document([_valid_entry(provenance="guessed")]))
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


def test_restore_refuses_an_entry_from_another_schema_version(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(
        source,
        _backup_document([_valid_entry(schemaVersion=DIARY_EXPORT_SCHEMA_VERSION + 1)]),
    )
    target = tmp_path / "restored.db"

    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(target), source)

    _assert_plain_language(str(refused.value))
    assert not target.exists()


# Mutation-checked 2026-12-23: ledger row #46 (idea 397) -- let the tombstone key pass the restore and the document a purge left behind writes entries back; this goes red.
def test_a_tombstoned_backup_is_refused_and_restores_nothing(tmp_path):
    # A backup exported after a purge is the tombstoned document: it records
    # that the diary was cleared. Restoring it must resurrect nothing.
    source_db = str(tmp_path / "diary.db")
    _seed_diary(source_db)
    backup = tmp_path / "purged-export.json"
    full_delete(source_db)
    document = export_diary(source_db, backup)
    assert DIARY_EXPORT_TOMBSTONE_KEY in document

    # Into a store that does not exist yet: the refusal leaves no file behind.
    fresh = tmp_path / "fresh-restored.db"
    with pytest.raises(DiaryExportError) as refused:
        restore_diary(str(fresh), backup)
    _assert_plain_language(str(refused.value))
    assert not fresh.exists()

    # Into a store that holds its own entries: the refusal changes nothing.
    seeded_db = str(tmp_path / "seeded.db")
    _seed_diary(seeded_db)
    before = _rows(seeded_db)
    with pytest.raises(DiaryExportError):
        restore_diary(seeded_db, backup)
    assert _rows(seeded_db) == before


def test_restoring_the_same_backup_twice_writes_the_rows_once(tmp_path):
    source = tmp_path / "backup.json"
    _write_backup(
        source,
        _backup_document(
            [
                _valid_entry(),
                _valid_entry(
                    entryId="e2",
                    day="2026-11-27",
                    food="eggs, cooked",
                    slot="breakfast",
                    provenance="imported",
                ),
            ]
        ),
    )
    target = str(tmp_path / "restored.db")

    first = restore_diary(target, source)
    second = restore_diary(target, source)

    assert first == {
        "restored": 2,
        "skipped": 0,
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
    }
    assert second == {
        "restored": 0,
        "skipped": 2,
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
    }
    assert len(_rows(target)) == 2


def test_the_restore_summary_carries_only_counts_and_the_schema_version(tmp_path):
    source_db = str(tmp_path / "diary.db")
    _seed_diary(source_db)
    backup = tmp_path / "backup.json"
    export_diary(source_db, backup)
    target = tmp_path / "restored.db"

    summary = restore_diary(str(target), backup)

    assert set(summary) == {"restored", "skipped", "schemaVersion"}
    assert all(isinstance(value, int) for value in summary.values())
    # No paths, no machine artifacts anywhere in the summary.
    assert str(source_db) not in str(summary)
    assert str(target) not in str(summary)


def test_a_backup_with_no_entries_is_a_valid_no_op(tmp_path):
    source = tmp_path / "empty.json"
    _write_backup(source, _backup_document([]))
    target = str(tmp_path / "restored.db")

    summary = restore_diary(target, source)

    assert summary == {
        "restored": 0,
        "skipped": 0,
        "schemaVersion": DIARY_EXPORT_SCHEMA_VERSION,
    }
    # The table exists and holds nothing: the empty document is a no-op, not
    # an error — the export only tombstones a diary that holds no entries.
    assert _rows(target) == []


def test_the_entry_id_is_the_idempotency_key_and_day_slot_follow_the_backup(tmp_path):
    source = tmp_path / "backup.json"
    target = str(tmp_path / "restored.db")
    _write_backup(source, _backup_document([_valid_entry()]))
    restore_diary(target, source)

    # The same entry id, re-dated and re-slotted: it updates the stored row in
    # place rather than writing a second one — entry_id keys the row, and the
    # day and slot are written exactly as the backup carries them.
    _write_backup(
        source,
        _backup_document(
            [_valid_entry(day="2026-11-27", slot="breakfast", food="oats, cooked")]
        ),
    )
    summary = restore_diary(target, source)

    assert summary["restored"] == 1
    assert summary["skipped"] == 0
    rows = _rows(target)
    assert len(rows) == 1
    assert rows[0][0] == "e1"
    assert rows[0][1] == "2026-11-27"
    assert rows[0][2] == "oats, cooked"
    assert rows[0][4] == "breakfast"
