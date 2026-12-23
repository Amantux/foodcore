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


# --- edit undo: the pre-edit snapshot, captured on the edit path ----------------


# Mutation-checked 2026-12-23: ledger row #52 (idea 403) -- drop the edit-path snapshot capture or undo_last_edit and the pre-edit entry is not restored under the same id; this goes red.
def test_undo_last_edit_restores_the_pre_edit_entry_under_the_same_id(store):
    """One tap of undo after an edit save takes the entry back to the state it
    was in before the edit — under the same id, with the pre-edit provenance."""
    original = store.upsert_entry(make_entry(), make_provenance())
    store.upsert_entry(
        make_entry(
            id=original.id,
            timestamp="2026-12-02T13:00:00+00:00",
            payload={
                "food_key": "usda:168894",
                "measure": "tbsp",
                "grams": 200.0,
                "note": "more",
            },
        ),
        make_provenance(source_id="168894"),
    )

    restored = store.undo_last_edit()

    assert restored is not None
    assert restored.id == original.id
    assert restored.food_key == "usda:168893"
    assert restored.measure == "cup"
    assert restored.grams == 125.0
    assert restored.note == ""
    assert restored.created_at == "2026-12-02T12:00:00+00:00"
    # The snapshot's own provenance is authoritative: the restored entry keeps
    # the provenance the pre-edit entry carried, not the edit's.
    assert restored.provenance == make_provenance()
    # The edit is gone from the log: one row, back at its pre-edit state.
    assert [entry.id for entry in store.list_recent()] == [original.id]
    assert store.list_recent()[0].grams == 125.0


def test_undo_last_edit_returns_none_when_no_edit_snapshot_is_pending(store):
    # A fresh store has nothing pending.
    assert store.undo_last_edit() is None
    # A create is not an edit: it captures no snapshot.
    store.upsert_entry(make_entry(), make_provenance())
    assert store.undo_last_edit() is None
    # An id that names no existing row is a create too.
    store.upsert_entry(make_entry(id=999), make_provenance())
    assert store.undo_last_edit() is None


def test_undo_last_edit_takes_back_only_the_latest_edit(store):
    first = store.upsert_entry(make_entry(), make_provenance())
    store.upsert_entry(
        make_entry(
            id=first.id,
            payload={"food_key": "usda:168893", "measure": "cup", "grams": 200.0},
        ),
        make_provenance(),
    )
    store.upsert_entry(
        make_entry(
            id=first.id,
            payload={"food_key": "usda:168893", "measure": "cup", "grams": 300.0},
        ),
        make_provenance(),
    )

    restored = store.undo_last_edit()

    # The latest edit (200 -> 300) is taken back; the earlier one (125 -> 200)
    # stays in effect — its snapshot was replaced when the second edit landed.
    assert restored is not None
    assert restored.grams == 200.0
    assert store.list_recent()[0].grams == 200.0


@pytest.mark.parametrize("version", ["missing", "2", None, 1])
def test_undo_last_edit_refuses_a_snapshot_with_an_unreadable_schema_version(store, version):
    entry = store.upsert_entry(make_entry(), make_provenance())
    store.upsert_entry(
        make_entry(
            id=entry.id,
            payload={"food_key": "usda:168893", "measure": "cup", "grams": 200.0},
        ),
        make_provenance(),
    )
    snapshot = store._edit_snapshots[entry.id]
    if version == "missing":
        del snapshot["version"]
    else:
        snapshot["version"] = version

    with pytest.raises(ValueError):
        store.undo_last_edit()

    # The entry is left untouched — still the edited state — and the malformed
    # snapshot is discarded, so it cannot poison the undo after it.
    assert store.list_recent()[0].grams == 200.0
    assert store._edit_snapshots == {}
    assert store.undo_last_edit() is None


def test_undo_last_discards_the_edit_snapshot_of_the_entry_it_removes(store):
    entry = store.upsert_entry(make_entry(), make_provenance())
    store.upsert_entry(
        make_entry(
            id=entry.id,
            payload={"food_key": "usda:168893", "measure": "cup", "grams": 200.0},
        ),
        make_provenance(),
    )
    assert store._edit_snapshots  # an edit snapshot is pending

    assert store.undo_last() is not None

    # The row is gone for good: its edit snapshot went with it, so the edit
    # undo can never resurrect the deleted row.
    assert store._edit_snapshots == {}
    assert store.undo_last_edit() is None
    assert store.list_recent() == []


def test_purge_all_clears_the_pending_edit_snapshots(store):
    entry = store.upsert_entry(make_entry(), make_provenance())
    store.upsert_entry(
        make_entry(
            id=entry.id,
            payload={"food_key": "usda:168893", "measure": "cup", "grams": 200.0},
        ),
        make_provenance(),
    )

    assert store.purge_all() == 1

    assert store._edit_snapshots == {}
    assert store.undo_last_edit() is None
    assert store.list_recent() == []


def test_the_edit_snapshot_never_leaves_the_device(store):
    entry = store.upsert_entry(make_entry(), make_provenance())
    store.upsert_entry(
        make_entry(
            id=entry.id,
            payload={"food_key": "usda:168893", "measure": "cup", "grams": 200.0},
        ),
        make_provenance(),
    )

    # The snapshot is not an exported row: the export carries the edited
    # state only, never the pre-edit one.
    exported = store.export()
    assert len(exported) == 1
    assert exported[0]["grams"] == 200.0

    # A fresh store on the same file reads the edit back — but the undo
    # snapshot is device-local and in-memory, so it does not survive.
    reopened = DiaryStore(store.path)
    assert [row.grams for row in reopened.list_recent()] == [200.0]
    assert reopened.undo_last_edit() is None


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