"""The versioned diary-entry contract — what a diary entry must look like.

Implements idea 46: the one place the diary decides the SHAPE of an entry it will
accept, and it decides it *versioned*, so a change to what a diary entry means
ships as a new version instead of as a silent reinterpretation of every entry
already sitting in the file.

An entry is versioned, not just the schema:

* ``version`` — the contract version the entry was written against. Version 1 is
  the shape this build validates against.
* ``id`` — the row identity, ``None`` while the entry is still new.
* ``timestamp`` — the ISO-8601 moment the entry was logged.
* ``payload`` — what was eaten and how much: ``food_key`` (the catalogue key),
  ``measure`` (the human measure, e.g. ``"cup"``), ``grams`` (the resolved
  weight) and ``note`` (the user's own words).
* ``provenance`` — the evidence behind the grams, as a :class:`Provenance`.

:func:`validate_entry` is the single gate the store calls before anything
touches the private persistence layer. It raises :class:`UnknownEntryVersion`
when the entry names a version this build does not know, and
:class:`EntryContractError` when the shape is missing or malformed — including an
unattributable provenance, which is the same defect this package exists to
prevent one layer down in :mod:`foodcore.provenance`.

Export tokens, receipts, re-log and favourites are later entries in the same
versioned family; they are deliberately NOT part of version 1.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime
from typing import Any

from ..provenance import Provenance

#: The diary-entry contract version this build writes and validates against.
#: Bumped only when the entry shape changes incompatibly; an entry naming
#: another version is refused rather than mis-read.
#:
#: This is the ENTRY-SHAPE axis of the diary. The on-disk layout axis — the
#: schema version a stored file is stamped with — is named separately,
#: :data:`foodcore.diary.persistence.DIARY_SCHEMA_VERSION`, and the store init
#: path reconciles the two rather than letting them drift into one constant.
ENTRY_CONTRACT_VERSION = 1

#: Every entry contract version this build knows how to validate. Grows
#: additively as new shapes are introduced.
ENTRY_CONTRACT_VERSIONS: frozenset[int] = frozenset({1})


def is_supported_entry_version(version: int) -> bool:
    """Whether this build knows how to validate entries written against ``version``.

    The entry-contract version is the ENTRY-SHAPE axis of the diary: which shape
    a diary entry must have to be accepted, bumped only when the shape changes
    incompatibly. The on-disk layout is a separate axis —
    :data:`foodcore.diary.persistence.DIARY_SCHEMA_VERSION` — and this predicate
    answers "does this build understand this shape?", never "does this build's
    file layout match?".
    """
    return version in ENTRY_CONTRACT_VERSIONS

_VERSION_KEY = "version"
_ID_KEY = "id"
_TIMESTAMP_KEY = "timestamp"
_PAYLOAD_KEY = "payload"
_PROVENANCE_KEY = "provenance"

_PAYLOAD_FOOD_KEY = "food_key"
_PAYLOAD_MEASURE = "measure"
_PAYLOAD_GRAMS = "grams"
_PAYLOAD_NOTE = "note"

_PROVENANCE_FIELDS = (
    "source",
    "source_id",
    "retrieved",
    "method",
    "version",
    "confidence",
    "license",
)


class EntryContractError(ValueError):
    """A diary entry does not satisfy the versioned entry contract."""


class UnknownEntryVersion(EntryContractError):
    """The entry was written against a contract version this build does not know."""


def _required(entry: Mapping[str, Any], key: str) -> Any:
    if key not in entry:
        raise EntryContractError(f"diary entry is missing required field {key!r}")
    return entry[key]


def _is_iso8601(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


def _validated_provenance(value: Any) -> Provenance:
    """Accept a :class:`Provenance` or a mapping of its fields, and validate it."""
    if isinstance(value, Provenance):
        return value
    if isinstance(value, Mapping):
        fields = {name: value.get(name) for name in _PROVENANCE_FIELDS}
        try:
            return Provenance(**fields)
        except (TypeError, ValueError) as exc:
            raise EntryContractError(f"diary entry provenance is malformed: {exc}") from None
    raise EntryContractError(
        f"diary entry provenance must be a Provenance or a mapping, "
        f"not {type(value).__name__}"
    )


def validate_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one diary entry against the versioned entry contract.

    Args:
        entry: The entry as a mapping — the plain, serializable form carrying
            ``version``, ``id``, ``timestamp``, ``payload`` and ``provenance``.

    Returns:
        The canonical mapping for the entry's contract version, with the
        optional payload fields defaulted.

    Raises:
        UnknownEntryVersion: the entry names a version this build does not know.
        EntryContractError: the entry is not a mapping, is missing a required
            field, has mistyped fields, or carries an unattributable provenance.
    """
    if not isinstance(entry, Mapping):
        raise EntryContractError(f"diary entry must be a mapping, not {type(entry).__name__}")

    version = _required(entry, _VERSION_KEY)
    if isinstance(version, bool) or not isinstance(version, int):
        raise EntryContractError(f"diary entry version must be an integer, got {version!r}")
    if not is_supported_entry_version(version):
        raise UnknownEntryVersion(
            f"diary entry version {version} is not known to this build; "
            f"this build validates diary entry version(s) "
            f"{sorted(ENTRY_CONTRACT_VERSIONS)}"
        )

    entry_id = _required(entry, _ID_KEY)
    if entry_id is not None and (isinstance(entry_id, bool) or not isinstance(entry_id, int)):
        raise EntryContractError(f"diary entry id must be an integer or null, got {entry_id!r}")

    timestamp = _required(entry, _TIMESTAMP_KEY)
    if not _is_iso8601(timestamp):
        raise EntryContractError(
            f"diary entry timestamp must be an ISO-8601 string, got {timestamp!r}"
        )

    payload = _required(entry, _PAYLOAD_KEY)
    if not isinstance(payload, Mapping):
        raise EntryContractError(
            f"diary entry payload must be a mapping, not {type(payload).__name__}"
        )
    food_key = payload.get(_PAYLOAD_FOOD_KEY)
    if not isinstance(food_key, str) or not food_key.strip():
        raise EntryContractError(
            f"diary entry payload food_key must be a non-empty string, got {food_key!r}"
        )
    grams = payload.get(_PAYLOAD_GRAMS)
    if isinstance(grams, bool) or not isinstance(grams, (int, float)) or float(grams) <= 0.0:
        raise EntryContractError(
            f"diary entry payload grams must be a positive number, got {grams!r}"
        )
    measure = payload.get(_PAYLOAD_MEASURE, "")
    note = payload.get(_PAYLOAD_NOTE, "")
    if not isinstance(measure, str) or not isinstance(note, str):
        raise EntryContractError(
            f"diary entry payload measure/note must be strings, got {measure!r}/{note!r}"
        )

    provenance = _validated_provenance(_required(entry, _PROVENANCE_KEY))

    return {
        _VERSION_KEY: version,
        _ID_KEY: entry_id,
        _TIMESTAMP_KEY: timestamp,
        _PAYLOAD_KEY: {
            _PAYLOAD_FOOD_KEY: food_key,
            _PAYLOAD_MEASURE: measure,
            _PAYLOAD_GRAMS: float(grams),
            _PAYLOAD_NOTE: note,
        },
        _PROVENANCE_KEY: asdict(provenance),
    }
