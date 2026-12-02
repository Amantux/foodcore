"""The versioned diary-entry contract — the shape the store validates against.

The rejections here are written to fail loudly: each malformed entry must raise,
so a guard that quietly accepts would not be caught by accident.
"""
import pytest

from foodcore.diary.contract import (
    ENTRY_CONTRACT_VERSION,
    ENTRY_CONTRACT_VERSIONS,
    EntryContractError,
    UnknownEntryVersion,
    validate_entry,
)
from foodcore.provenance import Provenance


def make_entry(**overrides):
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


def _without(entry: dict, key: str) -> dict:
    stripped = dict(entry)
    del stripped[key]
    return stripped


# --- the happy path ---------------------------------------------------------


def test_valid_entry_is_accepted_and_canonicalised():
    validated = validate_entry(make_entry())
    assert validated["version"] == ENTRY_CONTRACT_VERSION
    assert validated["id"] is None
    assert validated["timestamp"] == "2026-12-02T12:00:00+00:00"
    assert validated["payload"] == {
        "food_key": "usda:168893",
        "measure": "cup",
        "grams": 125.0,
        "note": "",
    }
    assert validated["provenance"]["source"] == "usda"
    assert validated["provenance"]["source_id"] == "168893"


def test_valid_entry_defaults_the_optional_payload_fields():
    validated = validate_entry(make_entry(payload={"food_key": "usda:168893", "grams": 125.0}))
    assert validated["payload"]["measure"] == ""
    assert validated["payload"]["note"] == ""


def test_valid_entry_accepts_a_provenance_object():
    entry = make_entry()
    entry["provenance"] = Provenance(
        source="usda",
        source_id="168893",
        retrieved="2025-04-01",
        method="measured",
        version="convert/1",
        confidence=0.95,
        license="CC0-1.0",
    )
    validated = validate_entry(entry)
    assert validated["provenance"]["source"] == "usda"
    assert validated["provenance"]["confidence"] == 0.95


# --- the version axis --------------------------------------------------------


@pytest.mark.parametrize("version", [0, 2, 99])
def test_unknown_entry_version_is_rejected(version):
    with pytest.raises(UnknownEntryVersion):
        validate_entry(make_entry(version=version))


def test_the_current_contract_version_is_the_known_one():
    assert ENTRY_CONTRACT_VERSION in ENTRY_CONTRACT_VERSIONS
    assert ENTRY_CONTRACT_VERSION == 1


def test_an_unknown_version_is_still_an_entry_contract_error():
    with pytest.raises(EntryContractError):
        validate_entry(make_entry(version=7))


# --- the shape axis ---------------------------------------------------------


@pytest.mark.parametrize(
    "entry",
    [
        "not-a-mapping",
        ["not", "a", "mapping"],
        make_entry(version="1"),
        make_entry(id="abc"),
        make_entry(timestamp="yesterday"),
        make_entry(payload="usda:168893"),
        make_entry(payload={"food_key": ""}),
        make_entry(payload={"food_key": "usda:168893", "grams": 0}),
        make_entry(
            provenance={
                "source": "USDA",
                "source_id": "168893",
                "retrieved": "2025-04-01",
                "method": "measured",
                "version": "convert/1",
                "confidence": 0.95,
                "license": "CC0-1.0",
            }
        ),
    ],
)
def test_malformed_entry_is_rejected(entry):
    with pytest.raises(EntryContractError):
        validate_entry(entry)


def test_missing_required_fields_are_malformed():
    base = make_entry()
    for key in ("version", "id", "timestamp", "payload", "provenance"):
        with pytest.raises(EntryContractError):
            validate_entry(_without(base, key))
