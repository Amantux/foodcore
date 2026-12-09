"""Regression tests for the diary's version reconciliation.

The diary carries two version axes that must never drift into one another:

* the ENTRY-SHAPE axis — :data:`foodcore.diary.contract.ENTRY_CONTRACT_VERSION`,
  the shape a diary entry must have to be accepted, bumped only when the shape
  changes incompatibly;
* the ON-DISK LAYOUT axis — :data:`foodcore.diary.persistence.DIARY_SCHEMA_VERSION`,
  the schema version a stored diary file is stamped with.

They are distinct by design and reconciled in the store init path. These tests
pin down the behaviour that reconciliation must have:

* (a) a fresh diary database is stamped with the current schema version exactly once;
* (b) a diary database already at the current version is left untouched;
* (c) a diary database at any other version is refused with the typed
      :class:`foodcore.diary.persistence.SchemaVersionError`, never silently re-stamped;
* (d) the store refuses a diary entry whose contract version does not match the
      entry contract this build validates against, and nothing is persisted;
* (e) both version constants are referenced, and the store validates through the
      one shared contract gate rather than bypassing it.
"""
import sqlite3

import pytest

import foodcore.diary.contract as contract_module
import foodcore.diary.persistence as persistence_module
import foodcore.diary.store as store_module
from foodcore.diary.contract import (
    ENTRY_CONTRACT_VERSION,
    ENTRY_CONTRACT_VERSIONS,
    UnknownEntryVersion,
    is_supported_entry_version,
)
from foodcore.diary.persistence import (
    DIARY_SCHEMA_VERSION,
    SchemaVersionError,
    Entry,
    init,
    insert_entry,
)
from foodcore.diary.store import DiaryStore
from foodcore.provenance import Provenance


def make_provenance(**overrides) -> Provenance:
    base = {
        "source": "usda",
        "source_id": "168893",
        "retrieved": "2025-04-01",
        "method": "measured",
        "version": "convert/1",
        "confidence": 0.95,
        "license": "CC0-1.0",
    }
    base.update(overrides)
    return Provenance(**base)


def make_entry(**overrides) -> dict:
    """A diary entry written against the current entry contract version."""
    entry = {
        "version": ENTRY_CONTRACT_VERSION,
        "id": None,
        "timestamp": "2026-12-02T12:00:00+00:00",
        "payload": {"food_key": "usda:168893", "measure": "cup", "grams": 125.0, "note": ""},
        "provenance": {
            "source": "usda",
            "source_id": "168893",
            "retrieved": "2025-04-01",
            "method": "measured",
            "version": "convert/1",
            "confidence": 0.95,
            "license": "CC0-1.0",
        },
    }
    for key, value in overrides.items():
        entry[key] = value
    return entry


@pytest.fixture
def store(tmp_path):
    return DiaryStore(tmp_path / "diary.sqlite")


def _stored_schema_version(conn) -> str:
    row = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()
    assert row is not None, "the diary database was never stamped with a schema_version"
    return str(row["value"]).strip()


def _stamp_schema_version(path, value: str) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (value,))
        conn.commit()
    finally:
        conn.close()


def _put_one_entry(path) -> None:
    conn = init(path)
    try:
        insert_entry(
            conn,
            Entry(
                food_key="usda:168893",
                measure="cup",
                grams=125.0,
                created_at="2026-12-02T12:00:00+00:00",
                provenance=make_provenance(),
            ),
        )
    finally:
        conn.close()


# --- (a) fresh database: stamped once, with the current schema version --------


def test_fresh_diary_is_stamped_once_with_the_current_schema_version(tmp_path):
    path = tmp_path / "diary.sqlite"

    conn = init(path)
    try:
        assert int(_stored_schema_version(conn)) == DIARY_SCHEMA_VERSION
    finally:
        conn.close()

    # Re-opening the just-stamped database must read the stamp back — not stamp
    # again (a second INSERT would trip the primary key) and not refuse it.
    reopened = init(path)
    try:
        assert int(_stored_schema_version(reopened)) == DIARY_SCHEMA_VERSION
    finally:
        reopened.close()


# --- (b) existing database at the current version: left untouched ------------


def test_existing_diary_at_the_current_version_is_left_untouched(tmp_path):
    path = tmp_path / "diary.sqlite"

    first = init(path)
    first.close()
    second = init(path)
    try:
        # Read, not rewritten: the value holds, and no write was performed to
        # "bring the database up to date" — which is exactly what re-stamping an
        # already-current database would look like from the outside.
        assert int(_stored_schema_version(second)) == DIARY_SCHEMA_VERSION
        assert second.total_changes == 0
    finally:
        second.close()


# --- (c) existing database at another version: refused, not re-stamped --------


@pytest.mark.parametrize("stored_value", ["99", "0", "two"])
def test_diary_at_a_different_version_is_refused_not_re_stamped(tmp_path, stored_value):
    path = tmp_path / "diary.sqlite"
    _put_one_entry(path)
    _stamp_schema_version(path, stored_value)

    # Refusal is deliberate and typed: the operator gets the curated error, and
    # the stored version is never silently moved forward to the current one.
    with pytest.raises(SchemaVersionError) as excinfo:
        init(path)
    assert stored_value in str(excinfo.value)

    check = sqlite3.connect(str(path))
    try:
        assert str(check.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()[0]).strip() == stored_value
        # No data loss: the entry this database already held is still there.
        assert check.execute("SELECT COUNT(*) FROM diary_entry").fetchone()[0] == 1
    finally:
        check.close()


# --- (d) the store refuses entries whose contract version does not match -----


def test_store_refuses_an_entry_whose_contract_version_is_not_the_current_one(store):
    mismatched = ENTRY_CONTRACT_VERSION + 1  # 2 today: a version this build does not write
    with pytest.raises(UnknownEntryVersion):
        store.upsert_entry(make_entry(version=mismatched), make_provenance())
    assert store.list_recent() == []


def test_store_refuses_a_supported_but_mismatched_contract_version(tmp_path, monkeypatch):
    # Simulate a build whose entry-contract axis moved on while the shape it
    # moved past stayed additive: the store must refuse entries naming the
    # older axis it now stands for, and accept the one it now stands for.
    monkeypatch.setattr(store_module, "ENTRY_CONTRACT_VERSION", 2)
    monkeypatch.setattr(contract_module, "ENTRY_CONTRACT_VERSIONS", frozenset({1, 2}))

    moved_store = DiaryStore(tmp_path / "diary.sqlite")
    accepted = moved_store.upsert_entry(make_entry(version=2), make_provenance())
    with pytest.raises(UnknownEntryVersion):
        moved_store.upsert_entry(make_entry(version=1), make_provenance())
    assert moved_store.list_recent() == [accepted]


# --- (e) both constants are referenced; the store does not bypass validation --


def test_the_store_resolves_its_entry_axis_from_the_contract_module():
    assert ENTRY_CONTRACT_VERSION in ENTRY_CONTRACT_VERSIONS
    assert is_supported_entry_version(ENTRY_CONTRACT_VERSION)
    assert store_module.ENTRY_CONTRACT_VERSION is contract_module.ENTRY_CONTRACT_VERSION
    # The store must validate through the one shared gate, not hold its own copy
    # of (or bypass) the contract.
    assert store_module.validate_entry is contract_module.validate_entry


def test_the_two_version_constants_are_distinct_axes():
    assert isinstance(ENTRY_CONTRACT_VERSION, int)
    assert isinstance(DIARY_SCHEMA_VERSION, int)
    # The entry-shape axis and the on-disk layout axis are distinct constants on
    # distinct modules; the store init path reconciles them rather than merging.
    assert ENTRY_CONTRACT_VERSION != DIARY_SCHEMA_VERSION
    assert contract_module.ENTRY_CONTRACT_VERSION is not persistence_module.DIARY_SCHEMA_VERSION
