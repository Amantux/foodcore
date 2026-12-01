"""The diary entry contract — the single source of truth for diary entries.

A diary entry is a household fact: what was eaten, on which day, in which
portion, in which meal slot, with notes. Like every other record foodcore
stores, an entry that cannot say which shape it was written under — and which
provenance wrote it — is not a fact this package will stand behind.

The shape is versioned like the dataset file is: adding a field is a new schema
and renaming or narrowing one silently re-interprets every stored entry. A
schema version is therefore refused fail-closed — a payload from a future
version raises ``DiaryContractError`` rather than being guessed at — mirroring
the dataset loader's refusal of a future dataset file.

The shape is also closed. Unknown fields are rejected, not ignored, so a
writer cannot smuggle a field into storage the contract does not describe.

Privacy invariant: the *content* of a diary entry — the food text, the portion
or amount, the meal slot, the notes, any free text — is personal and must never
cross a boundary outward from the diary: a log line, an analytics event, a
crash report, a recommender input. Only identifiers (the entry id, the day, the
provenance class) and a redacted shape may. The single implementation of that
boundary is :func:`foodcore.diary.redact.redact`; any feature that would carry
diary content outward must take it through that gate or not carry it at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

#: The diary entry shape this foodcore reads. Bumped only on an incompatible
#: change; anything else is refused rather than mis-read.
DIARY_SCHEMA_VERSION = 1

#: Where a diary entry came from. ``manual``: a human logged it. ``import``: a
#: device or derived transfer brought it in. Closed vocabulary, enforced here so
#: a typo can never be stored and later mistaken for a real diary fact.
PROVENANCE_MANUAL = "manual"
PROVENANCE_IMPORT = "import"
PROVENANCES = frozenset({PROVENANCE_MANUAL, PROVENANCE_IMPORT})

#: The fields every diary entry must carry.
ENTRY_REQUIRED_FIELDS: tuple[str, ...] = (
    "entry_id",
    "day",
    "food",
    "portion",
    "slot",
    "notes",
    "provenance",
)

#: Fields an entry may carry beyond the required ones. The store stamps the
#: timestamps, so they are optional in a payload but still part of the shape.
ENTRY_OPTIONAL_FIELDS: tuple[str, ...] = ("created_at", "updated_at")

ENTRY_FIELDS: frozenset[str] = frozenset(ENTRY_REQUIRED_FIELDS + ENTRY_OPTIONAL_FIELDS)


class DiaryContractError(ValueError):
    """A diary entry payload does not conform to the diary contract."""


def _require_str(value: Any, field: str, *, allow_empty: bool) -> str:
    if not isinstance(value, str):
        raise DiaryContractError(
            f"diary entry field {field!r} must be a string, got {type(value).__name__}: {value!r}"
        )
    if not allow_empty and not value.strip():
        raise DiaryContractError(f"diary entry field {field!r} must not be empty: {value!r}")
    return value


def _require_day(value: Any) -> str:
    day = _require_str(value, "day", allow_empty=False)
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise DiaryContractError(
            f"diary entry day {day!r} is not an ISO-8601 calendar date (YYYY-MM-DD)"
        ) from None
    return day


def _validate_values(
    entry_id: Any,
    day: Any,
    food: Any,
    portion: Any,
    slot: Any,
    notes: Any,
    provenance: Any,
    created_at: Any,
    updated_at: Any,
    schema_version: Any,
) -> None:
    """Check one diary entry against the contract. Raises ``DiaryContractError``."""
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        raise DiaryContractError(
            f"diary schema version must be an integer, got {schema_version!r}"
        )
    if schema_version != DIARY_SCHEMA_VERSION:
        raise DiaryContractError(
            f"diary schema version {schema_version} is not one this foodcore reads "
            f"(diary schema {DIARY_SCHEMA_VERSION}); refusing rather than guessing at "
            "a future diary shape."
        )
    _require_str(entry_id, "entry_id", allow_empty=False)
    _require_day(day)
    _require_str(food, "food", allow_empty=False)
    _require_str(portion, "portion", allow_empty=False)
    _require_str(slot, "slot", allow_empty=False)
    _require_str(notes, "notes", allow_empty=True)
    _require_str(provenance, "provenance", allow_empty=False)
    if provenance not in PROVENANCES:
        raise DiaryContractError(
            f"diary entry provenance {provenance!r} is not one of: "
            f"{', '.join(sorted(PROVENANCES))}"
        )
    _require_str(created_at, "created_at", allow_empty=True)
    _require_str(updated_at, "updated_at", allow_empty=True)


@dataclass(frozen=True)
class DiaryEntry:
    """One diary entry, as it is stored and returned by the upsert seam.

    ``schema_version`` is the contract version the entry was accepted under;
    the store stamps it on every write.
    """

    entry_id: str
    day: str
    food: str
    portion: str
    slot: str
    notes: str
    provenance: str
    created_at: str = ""
    updated_at: str = ""
    schema_version: int = DIARY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_values(
            entry_id=self.entry_id,
            day=self.day,
            food=self.food,
            portion=self.portion,
            slot=self.slot,
            notes=self.notes,
            provenance=self.provenance,
            created_at=self.created_at,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
        )

    def to_dict(self) -> dict[str, Any]:
        """The plain-data form of this entry — the shape that crosses any wire."""
        return {
            "entryId": self.entry_id,
            "day": self.day,
            "food": self.food,
            "portion": self.portion,
            "slot": self.slot,
            "notes": self.notes,
            "provenance": self.provenance,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "schemaVersion": self.schema_version,
        }


def validate(
    payload: Mapping[str, Any], *, schema_version: int = DIARY_SCHEMA_VERSION
) -> DiaryEntry:
    """Validate one diary entry payload against the contract.

    Fail-closed by design: an unknown field, a missing required field, a
    wrong-typed field, a bad provenance, a malformed day or a future schema
    version all raise ``DiaryContractError`` — nothing is returned half-checked
    and nothing is silently defaulted into storage.
    """
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        raise DiaryContractError(
            f"diary schema version must be an integer, got {schema_version!r}"
        )
    if schema_version != DIARY_SCHEMA_VERSION:
        raise DiaryContractError(
            f"diary schema version {schema_version} is not one this foodcore reads "
            f"(diary schema {DIARY_SCHEMA_VERSION}); refusing rather than guessing at "
            "a future diary shape."
        )
    unknown = sorted(set(payload) - ENTRY_FIELDS)
    if unknown:
        raise DiaryContractError(
            f"unknown diary entry field(s): {', '.join(unknown)}; refusing rather than "
            "guessing at a shape we do not know."
        )
    missing = [field for field in ENTRY_REQUIRED_FIELDS if field not in payload]
    if missing:
        raise DiaryContractError(
            f"diary entry is missing required field(s): {', '.join(missing)}"
        )
    return DiaryEntry(
        entry_id=payload["entry_id"],
        day=payload["day"],
        food=payload["food"],
        portion=payload["portion"],
        slot=payload["slot"],
        notes=payload["notes"],
        provenance=payload["provenance"],
        created_at=payload.get("created_at") or "",
        updated_at=payload.get("updated_at") or "",
        schema_version=schema_version,
    )
