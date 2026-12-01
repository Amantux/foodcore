"""Behavioural tests for the diary contract and its upsert seam."""
import json
import logging
import sqlite3

import pytest

from foodcore.diary import (
    DIARY_EXPORT_DOCUMENT_KEYS,
    DIARY_REDACTED_KEYS,
    DIARY_SCHEMA_VERSION,
    PROVENANCE_IMPORT,
    PROVENANCE_MANUAL,
    DiaryContractError,
    DiaryDeleteError,
    DiaryStore,
    DiaryStoreError,
    delete_all,
    export_diary,
    redact,
    validate,
)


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


# --- the privacy gate: no diary content crosses outward ---------------------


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


# --- the one-tap export: read-only view over the diary store -----------------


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
