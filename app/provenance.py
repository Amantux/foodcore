"""The provenance contract — the one module every engine in foodcore depends on.

This is adopted near-verbatim from the Food Intelligence Platform spec (§5.3),
which docs/food-intelligence-platform.md calls "the best part of the document".
Three rules make it worth the ceremony:

1. **Every engine returns ``Resolved | Unresolved``.** Never ``None``, and never
   ``0`` as a stand-in for unknown. Conflating "zero grams of fat" with "we
   don't know the fat content" is the single defect this whole service exists to
   prevent: it is how a nutrition panel ends up quietly lying, and how an
   allergen filter ends up calling an unknown food safe.
2. **``Unresolved`` is a legitimate answer, not an error.** Refusing to
   fabricate a conversion for "1 can of tomatoes" is correct behaviour; it
   carries a machine-readable ``reason`` so callers can branch, and a
   human-readable ``detail`` saying what would fix it.
3. **Vocabularies are enforced, not documented.** ``source``, ``method`` and
   ``license`` are closed sets. A typo'd ``method="mesured"`` would otherwise
   propagate into stored records and be indistinguishable from real data later,
   so construction fails loudly instead.

Values are frozen dataclasses: a provenance record describes a measurement that
already happened, so mutating one is always a bug.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Union

from .tokens import TOKEN_SHAPE

# --------------------------------------------------------------------------
# Closed vocabularies
# --------------------------------------------------------------------------

#: Where a value came from. ``internal`` covers foodcore's own rules/defaults.
SOURCES = frozenset({"usda", "off", "foodon", "internal"})

#: How a value came to be known, ordered weakest-to-strongest evidence:
#:   measured   — somebody physically measured it (USDA lab analysis)
#:   declared   — a party asserted it (manufacturer label, OFF submission)
#:   calculated — exact arithmetic over resolved inputs (per-100g x grams)
#:   inferred   — a deterministic rule over related data (density of a class)
#:   estimated  — a model or heuristic guessed it (LLM, nearest-neighbour)
#: Consumers may legitimately refuse to display or trust ``estimated``, which is
#: only possible because the distinction is recorded at the source.
METHODS = frozenset({"measured", "declared", "calculated", "inferred", "estimated"})

#: Licences of the datasets foodcore is allowed to ingest. ODbL (Open Food
#: Facts) carries share-alike/attribution duties that CC0 (USDA) does not, so
#: the licence has to travel WITH the value — a downstream app cannot work out
#: its attribution obligations from an aggregate number.
LICENSES = frozenset({"CC0-1.0", "ODbL-1.0", "CC-BY-4.0", "internal"})

#: What kind of thing a ``ReaskOption`` offers. ``qualifier`` and ``size``
#: narrow a portion the dataset already knows; ``food`` picks between foods.
#: Closed so a refusal can never offer a choice no engine accepts back.
REASK_KINDS = frozenset({"qualifier", "size", "food"})


class VocabularyError(ValueError):
    """A provenance field was given a value outside its closed vocabulary."""


def _require(value: Any, allowed: frozenset[str], field: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise VocabularyError(
            f"provenance {field}={value!r} is not one of: "
            f"{', '.join(sorted(allowed))}"
        )
    return value


def _require_license(value: Any) -> str:
    """Licences combine; sources and methods do not.

    A value derived from a CC0 ingredient weight and an ODbL product label is
    subject to BOTH — ODbL's share-alike duty does not evaporate because the
    other input was public domain. Collapsing to one licence is how that
    obligation silently goes missing, so an SPDX-style conjunction
    ("CC0-1.0 AND ODbL-1.0") is a legitimate value here.

    The vocabulary stays closed: every TERM must be a known licence, so a typo
    or an unvetted dataset is still rejected. Terms are normalised to sorted
    order so the same combination always compares equal.
    """
    if not isinstance(value, str) or not value.strip():
        raise VocabularyError(f"provenance license={value!r} is required")
    terms = [t.strip() for t in value.split(" AND ")]
    unknown = [t for t in terms if t not in LICENSES]
    if unknown:
        raise VocabularyError(
            f"provenance license={value!r} contains unknown term(s) "
            f"{unknown}; each term must be one of: {', '.join(sorted(LICENSES))}"
        )
    return " AND ".join(sorted(set(terms)))


#: Bounded length for caller-supplied provenance trace fields: ``version`` and
#: ``source_id``. A value longer than this cannot be cited reliably and is
#: treated as hostile or sloppy input rather than stored.
MAX_PROVENANCE_FIELD_LEN = 128


def _reject_control_characters(value: str, field: str) -> None:
    """Refuse C0 (<0x20) and C1 (0x7F-0x9F) control characters.

    A newline or escape inside a version or source id would corrupt fingerprints,
    stored keys and log lines, so construction fails loudly instead.
    """
    if _has_control_character(value):
        raise ValueError(f"provenance {field} {value!r} contains a control character")


def _has_control_character(value: str) -> bool:
    return any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in value)


def bounded_ref(value: str, kind: str, parts: int = 1, *,
                room: int = MAX_PROVENANCE_FIELD_LEN) -> str:
    """An id or version the ENGINE put together, in a form ``Provenance`` takes.

    The bound and the control-character refusal on ``Provenance`` exist for
    what a caller hands in. But the engines also build ids of their own out of
    data — ``food#portion``, ``a+b``, ``calc(...)``, a package's label, a joined
    version — and those can break the same rules with nobody having passed a
    bad value. An engine that promises ``Resolved | Unresolved`` must not raise
    because of an id it chose itself, so every such id goes through here.

    ``value`` comes back unchanged whenever it is inside the bound and free of
    control characters, which keeps every id that was already valid exactly
    what it was. Otherwise it becomes ``<kind>(<parts>:<digest>)``: what sort of id it was, how many
    members it had, and the first 12 hex digits of the SHA-256 of the id that
    did not fit — stable, short, and still distinct per input. It is a name for
    the value, not a way back to it.

    ``room`` is for a caller that appends a suffix it wants kept readable.

    This is NOT a way round ``Provenance`` validation: a caller constructing a
    ``Provenance`` directly is still refused.
    """
    if len(value) <= room and not _has_control_character(value):
        return value
    digest = hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return f"{kind}({parts}:{digest})"


def _reject_token_shaped(value: str, field: str) -> None:
    """Refuse credential-shaped values in a free-text provenance field.

    A provenance dict is serialized into persisted and exported records
    (``app/diary/persistence.py``), so a raw export token stamped into
    ``source_id``, ``retrieved`` or ``version`` would become recoverable
    credential material. The shape is the single documented one from
    :mod:`foodcore.tokens` — never a second definition here. The sanctioned
    way to name a token in provenance is its one-way fingerprint
    (:func:`foodcore.token_store.token_fingerprint`), which is not
    credential-shaped. Unlike the control-character refusal above, this
    error never echoes the rejected value: a message that repeats the
    secret is itself a leak.
    """
    if TOKEN_SHAPE.search(value):
        raise ValueError(
            f"provenance {field} looks like a credential; name tokens by "
            "their one-way fingerprint (token_store.token_fingerprint), "
            "never by value"
        )


# --------------------------------------------------------------------------
# The records
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Provenance:
    """Where a value came from, how it was established, and how far to trust it.

    The fields split into two kinds, and the split is the contract:

    * **Closed vocabularies.** ``source``, ``method`` and ``license`` accept
      only values from ``SOURCES``, ``METHODS`` and ``LICENSES``. Construction
      fails loudly (:class:`VocabularyError`) on anything else, so a typo can
      never masquerade as real provenance in a stored record.
    * **Identifiers, never free text.** ``source_id`` and ``version`` name the
      record or rule that produced the value — dataset ids, rule ids, ruleset
      versions — and must never carry caller-supplied free text: only
      controlled vocabulary and digests. They are bounded to
      ``MAX_PROVENANCE_FIELD_LEN`` characters and reject control characters.
      Where a user can name something, the name is digested rather than
      persisted verbatim in a version: the terms of a custom exclusion become
      a short sha256 in the derived ruleset version
      (``app/rules/rulesets.py``), so a stored verdict names the customisation
      it was produced under without persisting what the user typed. The terms
      themselves surface only in returned results — verdict labels and
      evidence — never in the version string that travels with the record.
    """

    source: str       # "usda" | "off" | "foodon" | "internal"
    source_id: str    # FDC id, GTIN, rule id — empty for internal defaults
    retrieved: str    # ISO-8601 date of the dataset snapshot
    method: str       # measured | declared | calculated | inferred | estimated
    version: str      # transformation or rule version, e.g. "convert/1"
    confidence: float  # 0.0-1.0
    license: str      # "CC0-1.0" | "ODbL-1.0" | "CC-BY-4.0" | "internal"

    def __post_init__(self) -> None:
        _require(self.source, SOURCES, "source")
        _require(self.method, METHODS, "method")
        object.__setattr__(self, "license", _require_license(self.license))
        if not isinstance(self.confidence, (int, float)) or isinstance(
            self.confidence, bool
        ):
            raise ValueError(f"provenance confidence must be a number, got {self.confidence!r}")
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise ValueError(
                f"provenance confidence must be between 0.0 and 1.0, got {self.confidence!r}"
            )
        if not str(self.version).strip():
            raise ValueError(
                "provenance version is required: it is what lets a stored value be "
                'traced to the rule that produced it (e.g. "convert/1")'
            )
        version = str(self.version)
        if len(version) > MAX_PROVENANCE_FIELD_LEN:
            raise ValueError(
                f"provenance version must be at most {MAX_PROVENANCE_FIELD_LEN} characters, got {len(version)}"
            )
        _reject_control_characters(version, "version")
        _reject_token_shaped(version, "version")

        source_id = str(self.source_id)
        if len(source_id) > MAX_PROVENANCE_FIELD_LEN:
            raise ValueError(
                f"provenance source_id must be at most {MAX_PROVENANCE_FIELD_LEN} characters, got {len(source_id)}"
            )
        _reject_control_characters(source_id, "source_id")
        _reject_token_shaped(source_id, "source_id")

        # ``retrieved`` is the last free-text member of the serialized
        # provenance dict (source/method/license are closed vocabularies and
        # confidence is numeric), so it gets the same refusal.
        _reject_token_shaped(str(self.retrieved), "retrieved")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "sourceId": self.source_id,
            "retrieved": self.retrieved,
            "method": self.method,
            "version": self.version,
            "confidence": float(self.confidence),
            "license": self.license,
        }


@dataclass(frozen=True)
class Resolved:    # a value we can stand behind
    value: float
    unit: str
    provenance: Provenance

    def __post_init__(self) -> None:
        if not isinstance(self.provenance, Provenance):
            raise ValueError(
                "Resolved requires a Provenance — an unattributed value is exactly "
                "what this service exists to stop producing"
            )
        if not str(self.unit).strip():
            raise ValueError("Resolved requires a unit; a bare number is not a quantity")

    @property
    def resolved(self) -> bool:
        return True

    def to_dict(self) -> dict[str, Any]:
        # ``status`` is the discriminator callers (and the REST layer) branch on,
        # so a JSON consumer never has to infer resolvedness from which keys
        # happen to be present.
        return {
            "status": "resolved",
            "value": float(self.value),
            "unit": self.unit,
            "provenance": self.provenance.to_dict(),
        }


@dataclass(frozen=True)
class ReaskOption:  # one published choice a caller can pass back to re-ask with
    """A choice an ``Unresolved`` publishes, as data rather than prose.

    ``kind`` says what is being chosen from (a closed set, ``REASK_KINDS``);
    ``label`` is the text a host displays for it; ``value`` is the exact
    argument the caller passes back to the API — the published qualifier
    string, a portion size, or a food key like ``"usda:170000"``. Display
    text and machine value are separate fields on purpose: a host may show a
    friendlier label than the value it sends back.
    """

    kind: str       # "qualifier" | "size" | "food"
    label: str      # human display text, e.g. "1 cup, chopped"
    value: str      # the exact argument to re-ask with, e.g. "usda:170000"

    def __post_init__(self) -> None:
        _require(self.kind, REASK_KINDS, "kind")
        if not str(self.label).strip():
            raise ValueError(
                "ReaskOption requires a label: it is what the host displays "
                "for the choice, and an unlabelled option cannot be shown"
            )
        if not str(self.value).strip():
            raise ValueError(
                "ReaskOption requires a value: it is the exact argument the "
                "caller passes back to re-ask, and without it the choice "
                "cannot be acted on"
            )

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "label": self.label, "value": self.value}


@dataclass(frozen=True)
class Unresolved:  # refusing to fabricate — NOT an error, a legitimate answer
    """A refusal, optionally carrying the choices that would fix it.

    ``options`` turns "detail says what would fix it" into data: the published
    choices, each ``value`` being the exact argument to re-ask with. Absent
    when the dataset publishes no choice — a refusal is never required to
    offer one, and ``detail`` remains the human-readable fallback either way.
    """

    reason: str    # machine-readable code, e.g. "no_portion_data"
    detail: str    # one human sentence explaining what would fix it
    options: tuple[ReaskOption, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.reason).strip():
            raise ValueError(
                "Unresolved requires a machine-readable reason code so callers can "
                'branch on it (e.g. "no_portion_data")'
            )
        if not str(self.detail).strip():
            raise ValueError(
                "Unresolved requires a human-readable detail saying what would fix "
                "it; a bare refusal is not actionable"
            )
        for opt in self.options:
            if not isinstance(opt, ReaskOption):
                raise ValueError(
                    "Unresolved.options must contain ReaskOption values: a "
                    "refusal's choices are data a host acts on, not free text"
                )

    @property
    def resolved(self) -> bool:
        return False

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "status": "unresolved",
            "reason": self.reason,
            "detail": self.detail,
        }
        if self.options:
            # Additive only when there is something to offer, so a consumer
            # that never asked for options never sees a new key appear.
            d["options"] = [o.to_dict() for o in self.options]
        return d


#: The return type of EVERY engine in this service. Annotate with this rather
#: than ``Resolved | None``, which reintroduces the conflation.
Outcome = Union[Resolved, Unresolved]
