"""The diary entry contract — the one versioned schema for a diary entry.

Scope of this module: the shape of a diary entry and the closed vocabulary of
its provenance.

It is deliberately its own module, separate from the reference-data library
(:mod:`foodcore.provenance` describes a *reference* fact — a gram of flour weighed
against a USDA portion — while a diary entry is *user* data with its own lifecycle:
logged, edited, undone, imported). The separation is why it lives under
``diary/`` rather than next to the provenance module, and why it carries its own
version rather than borrowing the reference-data one.

The contract exists so the three places that would otherwise each hand-write the
same entry shape stop drifting:

* the write seam (:mod:`foodcore.diary.store`) stamps provenance from
  :data:`PROVENANCE_VOCABULARY`;
* the storage ``CHECK`` — :func:`validate_provenance`, which validates against
  that same vocabulary — refuses anything outside it;
* the undo snapshots serialise :class:`Entry` itself, wrapped in an
  :class:`UndoSnapshot` that carries :data:`SNAPSHOT_VERSION` alongside the
  entry.

``CONTRACT_VERSION`` versions this shape. It is bumped only when a change makes
the shape incompatible; additive changes keep the version.

``SNAPSHOT_VERSION`` versions the undo snapshot envelope that serialises an
:class:`Entry` — the entry shape plus the version field that travels alongside
it. It is bumped only when a change makes a snapshot unreadable; additive changes
keep the version.

The module also carries the versioned diary-entry contract — the one place the
diary decides the SHAPE of an entry it will accept, and it decides it
*versioned*, so a change to what a diary entry means ships as a new version
instead of as a silent reinterpretation of every entry already sitting in the
file. Implements idea 46. An entry is versioned, not just the schema:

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
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from ..provenance import Provenance, VocabularyError

__all__ = [
    # the entry shape and its closed provenance vocabulary
    "CONTRACT_VERSION",
    "SNAPSHOT_VERSION",
    "DiaryFood",
    "Entry",
    "PROVENANCE_VOCABULARY",
    "UndoSnapshot",
    "validate_provenance",
    # the versioned entry mapping the store validates before persistence
    "ENTRY_CONTRACT_VERSION",
    "ENTRY_CONTRACT_VERSIONS",
    "EntryContractError",
    "UnknownEntryVersion",
    "is_supported_entry_version",
    "validate_entry",
]


#: The diary's closed provenance vocabulary: ``manual`` — a person logged the
#: entry; ``imported`` — it arrived through an importer. The point of the set is
#: that no third kind exists, by design: not yet, and not by accident of a
#: typo'd write. The write seam, the storage ``CHECK`` and this module all read
#: the same set, so a value outside it is refused before it can be stored and
#: later mistaken for a real entry.
PROVENANCE_VOCABULARY: frozenset[str] = frozenset({"manual", "imported"})

#: The version of the diary entry shape implemented here. Bumped only on a
#: breaking change to the shape; additive changes keep it.
CONTRACT_VERSION = "1"

#: The schema version of an undo snapshot envelope (:class:`UndoSnapshot`). It
#: versions the snapshot — the contract-serialised entry plus the version field
#: that travels alongside it — rather than the entry shape alone, and is bumped
#: only on a breaking change to the snapshot shape; additive changes keep it.
SNAPSHOT_VERSION = "1"


def validate_provenance(value: object) -> str:
    """The diary's provenance CHECK: accept only values in the closed vocabulary.

    The allowed set is :data:`PROVENANCE_VOCABULARY` — the single source of truth
    for the diary's provenance, imported here rather than re-declared — so the
    write seam, the storage CHECK and this module all read the same set and a
    value outside it is refused before it can be stored and later mistaken for a
    real entry.
    """
    if not isinstance(value, str) or value not in PROVENANCE_VOCABULARY:
        raise VocabularyError(
            f"diary provenance {value!r} is not one of: "
            f"{', '.join(sorted(PROVENANCE_VOCABULARY))}"
        )
    return value


@dataclass(frozen=True)
class DiaryFood:
    """One food on a diary entry, with the quantity it was consumed at."""

    food: str
    quantity: float

    def __post_init__(self) -> None:
        if not str(self.food).strip():
            raise ValueError(
                "DiaryFood requires a food: an entry that names no food has "
                "nothing to log"
            )
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, (int, float)):
            raise ValueError(f"DiaryFood quantity must be a number, got {self.quantity!r}")
        if self.quantity < 0:
            raise ValueError(f"DiaryFood quantity cannot be negative, got {self.quantity}")


@dataclass(frozen=True)
class Entry:
    """One diary entry: its identity, its foods, and the provenance on it.

    ``id`` identifies the entry within the diary; ``created_at`` / ``updated_at``
    are the ISO-8601 timestamps of its first write and of its last edit; ``foods``
    is the list of foods consumed, each with its quantity; ``provenance`` is the
    closed-vocabulary value (``manual`` | ``imported``) stamped on the entry.
    """

    id: str
    created_at: str
    updated_at: str
    foods: tuple[DiaryFood, ...] = ()
    provenance: str = "manual"

    def __post_init__(self) -> None:
        if not str(self.id).strip():
            raise ValueError("Entry id is required: a diary entry with no id cannot be traced")
        for key in ("created_at", "updated_at"):
            value = getattr(self, key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"Entry {key} is required — an ISO-8601 timestamp — got {value!r}"
                )
        object.__setattr__(self, "foods", tuple(self.foods))
        object.__setattr__(self, "provenance", validate_provenance(self.provenance))

    def to_dict(self) -> dict[str, Any]:
        """Serialize the entry to the plain mapping a store or snapshot persists."""
        return {
            "id": self.id,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "foods": [{"food": f.food, "quantity": f.quantity} for f in self.foods],
            "provenance": self.provenance,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Entry":
        """Inverse of :meth:`to_dict`, accepting either camelCase or snake_case keys."""

        def pick(*names: str, default: Any = None) -> Any:
            for name in names:
                if name in data:
                    return data[name]
            return default

        foods: tuple[DiaryFood, ...] = ()
        for item in pick("foods") or ():
            if isinstance(item, DiaryFood):
                foods = foods + (item,)
            elif isinstance(item, Mapping):
                foods = foods + (
                    DiaryFood(food=str(item["food"]), quantity=float(item["quantity"])),
                )
            else:
                raise ValueError(f"Entry foods must be DiaryFood or a mapping, got {item!r}")

        return cls(
            id=str(pick("id")),
            created_at=str(pick("createdAt", "created_at")),
            updated_at=str(pick("updatedAt", "updated_at")),
            foods=foods,
            provenance=str(pick("provenance", default="manual")),
        )


@dataclass(frozen=True)
class UndoSnapshot:
    """A device-local undo snapshot: the entry a just-logged write takes back.

    The snapshot envelope serialises the entry through the contract
    (:meth:`Entry.to_dict`) and carries its own schema version alongside the
    entry (:data:`SNAPSHOT_VERSION`). A reader validates the snapshot version
    before accepting the snapshot, so a snapshot minted by a different diary
    shape is refused rather than mistaken for one this build wrote.
    """

    entry: Entry

    def to_dict(self) -> dict[str, Any]:
        """Serialize the snapshot: the contract-serialised entry plus the version."""
        return {
            "version": SNAPSHOT_VERSION,
            "entry": self.entry.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "UndoSnapshot":
        """Read a snapshot back, accepting only the current snapshot schema version."""
        version = data.get("version")
        if version != SNAPSHOT_VERSION:
            raise ValueError(
                f"Undo snapshot version {version!r} is not one this build can read; "
                f"expected {SNAPSHOT_VERSION!r}"
            )
        entry_data = data.get("entry")
        if not isinstance(entry_data, Mapping):
            raise ValueError("An undo snapshot requires an 'entry' mapping")
        return cls(entry=Entry.from_dict(entry_data))


# --- the versioned entry mapping ---------------------------------------------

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