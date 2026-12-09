"""The diary write seam and the store facade — both hold.

The write seam goes through the contract: the upsert path builds entries
through it. The store facade is the public surface of the diary: it validates
through the versioned entry contract and persists through the private
persistence layer, and every operation below is written against that boundary.
"""
from pathlib import Path

import pytest

from foodcore.diary import Entry, EntryStore, PROVENANCE_VOCABULARY
from foodcore.diary.contract import ENTRY_CONTRACT_VERSION, EntryContractError
from foodcore.diary.persistence import Entry as StoredEntry
from foodcore.diary.store import DiaryStore
from foodcore.provenance import Provenance, VocabularyError


#: The minimal sample entry the upsert path is checked against.
SAMPLE = {
    "id": "e-2026-01-01-0001",
    "createdAt": "2026-01-01T09:00:00",
    "updatedAt": "2026-01-01T09:00:00",
    "foods": [{"food": "eggs", "quantity": 2}],
    "provenance": "manual",
}


def test_the_store_reads_the_contract_vocabulary() -> None:
    assert EntryStore().provenance_vocabulary == PROVENANCE_VOCABULARY
    assert frozenset({"manual", "imported"}) == PROVENANCE_VOCABULARY


def test_upsert_builds_the_entry_through_the_contract() -> None:
    entry = EntryStore().upsert(SAMPLE)

    assert entry.id == "e-2026-01-01-0001"
    assert entry.created_at == "2026-01-01T09:00:00"
    assert entry.updated_at == "2026-01-01T09:00:00"
    assert entry.provenance == "manual"
    assert len(entry.foods) == 1
    assert entry.foods[0].food == "eggs"
    assert entry.foods[0].quantity == 2


def test_upsert_refuses_an_entry_outside_the_contract_vocabulary() -> None:
    store = EntryStore()

    with pytest.raises(VocabularyError):
        store.upsert({**SAMPLE, "provenance": "guessed"})


# Mutation-checked 2026-12-08: ledger row #24 (idea 77) -- keep a write off the persisted contract path and a fresh store reads nothing back; this goes red.
def test_a_fresh_store_reads_back_an_entry_written_by_a_previous_store(tmp_path: Path) -> None:
    """The store is durable: a fresh instance opened on the same backing file
    reads back what the previous instance wrote, through the contract schema."""
    first = EntryStore(tmp_path / "diary.sqlite")
    entry = first.upsert(SAMPLE)

    second = EntryStore(tmp_path / "diary.sqlite")
    stored = second.get(entry.id)

    assert stored is not None
    assert stored == entry
    assert stored.to_dict() == entry.to_dict()
    assert Entry.from_dict(stored.to_dict()) == stored


# --- the versioned-entry facade: the five operations, end to end -------------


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
    """A version-1 diary entry, with one level of overrides merged where given."""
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


# --- upsert -----------------------------------------------------------------


def test_upsert_entry_stamps_the_provenance_and_stores_the_entry(store):
    stored = store.upsert_entry(make_entry(), make_provenance())

    assert stored.id is not None
    assert stored.provenance is not None
    assert stored.provenance.source == "usda"
    assert stored.provenance.source_id == "168893"
    assert stored.created_at == "2026-12-02T12:00:00+00:00"

    assert store.list_recent() == [
        StoredEntry(
            id=1,
            food_key="usda:168893",
            measure="cup",
            grams=125.0,
            note="",
            created_at="2026-12-02T12:00:00+00:00",
            provenance=make_provenance(),
        )
    ]


def test_upsert_entry_stamps_the_provenance_the_caller_passed(store):
    stored = store.upsert_entry(
        make_entry(), make_provenance(source="internal", source_id="", method="inferred")
    )
    assert stored.provenance is not None
    assert stored.provenance.source == "internal"
    assert stored.provenance.method == "inferred"


def test_upsert_entry_rejects_before_storing(store):
    with pytest.raises(EntryContractError):
        store.upsert_entry(make_entry(version=2), make_provenance())

    with pytest.raises(EntryContractError):
        store.upsert_entry(make_entry(), {"source": "USDA", "source_id": "168893"})

    assert store.list_recent() == []


# --- undo -------------------------------------------------------------------


def test_undo_last_reverts_the_most_recent_entry(store):
    first = store.upsert_entry(make_entry(), make_provenance())
    second = store.upsert_entry(
        make_entry(timestamp="2026-12-02T13:00:00+00:00", payload={"food_key": "usda:168893", "grams": 200.0}),
        make_provenance(source_id="168893"),
    )

    reverted = store.undo_last()

    assert reverted is not None
    assert reverted.id == second.id
    assert [entry.id for entry in store.list_recent()] == [first.id]


def test_undo_last_on_an_empty_diary_is_a_noop(store):
    assert store.undo_last() is None


# --- export -----------------------------------------------------------------


def test_export_serialises_the_stored_entries(store):
    store.upsert_entry(make_entry(), make_provenance())

    assert store.export() == [
        {
            "id": 1,
            "food_key": "usda:168893",
            "measure": "cup",
            "grams": 125.0,
            "note": "",
            "created_at": "2026-12-02T12:00:00+00:00",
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
    ]


def test_export_accepts_entries(store):
    entry = store.upsert_entry(make_entry(), make_provenance())

    exported = store.export([entry])

    assert exported[0]["id"] == entry.id
    assert exported[0]["food_key"] == "usda:168893"


# --- purge -----------------------------------------------------------------


def test_purge_all_deletes_every_entry(store):
    store.upsert_entry(make_entry(), make_provenance())
    store.upsert_entry(make_entry(timestamp="2026-12-02T13:00:00+00:00"), make_provenance())

    assert store.purge_all() == 2
    assert store.list_recent() == []


# --- list_recent ------------------------------------------------------------


def test_list_recent_returns_the_most_recent_first(store):
    first = store.upsert_entry(make_entry(), make_provenance())
    second = store.upsert_entry(make_entry(timestamp="2026-12-02T13:00:00+00:00"), make_provenance())

    assert [entry.id for entry in store.list_recent()] == [second.id, first.id]
    assert store.list_recent(limit=1)[0].id == second.id