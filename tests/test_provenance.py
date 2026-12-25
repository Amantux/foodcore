"""The provenance contract is the thing three other modules code against, so
its ENFORCEMENT is tested, not just its happy path. Each rejection test would
pass vacuously if the guard were removed, so they assert the raise explicitly.
"""
import base64
import dataclasses
import re

import pytest

from foodcore.provenance import (
    LICENSES,
    METHODS,
    REASK_KINDS,
    SOURCES,
    Provenance,
    ReaskOption,
    Resolved,
    Unresolved,
    VocabularyError,
    bounded_ref,
)
from foodcore.token_store import token_fingerprint
from foodcore.tokens import TOKEN_SHAPE


def prov(**kw) -> Provenance:
    base = dict(
        source="usda",
        source_id="168893",
        retrieved="2025-04-01",
        method="measured",
        version="convert/1",
        confidence=1.0,
        license="CC0-1.0",
    )
    base.update(kw)
    return Provenance(**base)


# --- vocabularies -------------------------------------------------------

def test_every_declared_method_is_accepted():
    for method in METHODS:
        assert prov(method=method).method == method


def test_every_declared_license_is_accepted():
    for lic in LICENSES:
        assert prov(license=lic).license == lic


def test_every_declared_source_is_accepted():
    for source in SOURCES:
        assert prov(source=source).source == source


@pytest.mark.parametrize("bad", ["mesured", "MEASURED", "guessed", "", None])
def test_unknown_method_is_rejected(bad):
    # A typo'd method would otherwise be stored and later be indistinguishable
    # from real evidence, so construction must fail loudly.
    with pytest.raises(VocabularyError):
        prov(method=bad)


@pytest.mark.parametrize("bad", ["CC0", "MIT", "proprietary", "", None])
def test_unknown_license_is_rejected(bad):
    with pytest.raises(VocabularyError):
        prov(license=bad)


@pytest.mark.parametrize("bad", ["USDA", "fdc", "openfoodfacts", "", None])
def test_unknown_source_is_rejected(bad):
    with pytest.raises(VocabularyError):
        prov(source=bad)


def test_vocabulary_error_names_the_accepted_values():
    with pytest.raises(VocabularyError) as exc:
        prov(method="guessed")
    message = str(exc.value)
    assert "guessed" in message
    for method in METHODS:
        assert method in message


# --- other field rules --------------------------------------------------

@pytest.mark.parametrize("bad", [-0.1, 1.1, 2, "high", None, True])
def test_confidence_outside_0_1_is_rejected(bad):
    with pytest.raises(ValueError):
        prov(confidence=bad)


@pytest.mark.parametrize("ok", [0.0, 0.5, 1, 1.0])
def test_confidence_bounds_are_inclusive(ok):
    assert prov(confidence=ok).confidence == ok


def test_version_is_required():
    # Without a version a stored value cannot be traced to the rule that made
    # it, which defeats the point of recording provenance at all.
    with pytest.raises(ValueError):
        prov(version="  ")


def test_version_within_bounds_is_accepted():
    # The bound is inclusive at 128 characters: a normal version like
    # "convert/1" and a maximal one both construct fine.
    assert prov(version="convert/1").version == "convert/1"
    assert prov(version="x" * 128).version == "x" * 128


def test_version_over_length_is_rejected():
    # A version is what lets a stored value be traced; an unbounded one could
    # be stuffed with anything, so it is capped.
    with pytest.raises(ValueError, match="at most 128"):
        prov(version="v/" + "x" * 128)


def test_source_id_over_length_is_rejected():
    with pytest.raises(ValueError, match="at most 128"):
        prov(source_id="x" * 129)


# --- ids the engine composes itself ---------------------------------------
# The bound above is for what a caller passes in. The engines also build ids
# out of data, and route those through bounded_ref so that an id nobody passed
# cannot make a Resolved | Unresolved function raise. The tests above are the
# other half of the contract: bounded_ref is not a way round them.

def test_an_engine_ref_that_already_fits_is_returned_unchanged():
    assert bounded_ref("168894#p1", "row", 2) == "168894#p1"
    assert bounded_ref("x" * 128, "row") == "x" * 128
    assert bounded_ref("", "row") == ""


@pytest.mark.parametrize(
    "value",
    ["x" * 129, "Chopped\ttomatoes", "0001234\n", "a\x00b", "a\x7fb", "a\x9fb",
     "\ud800" * 129],
)
def test_an_engine_ref_provenance_would_refuse_becomes_kind_count_and_digest(value):
    got = bounded_ref(value, "row", 2)
    assert re.fullmatch(r"row\(2:[0-9a-f]{12}\)", got)
    # The point of it: Provenance takes the result in either bounded field.
    assert prov(source_id=got).source_id == got
    assert prov(version=got).version == got


def test_an_engine_ref_digest_is_stable_and_distinct_per_value():
    # Pinned: a stored id must mean the same thing in the next release.
    assert bounded_ref("x" * 129, "row") == "row(1:0ec9eb33e745)"
    assert bounded_ref("x" * 129, "row") != bounded_ref("x" * 130, "row")


def test_an_engine_ref_can_leave_room_for_a_readable_suffix():
    assert bounded_ref("x" * 100, "id", room=100) == "x" * 100
    assert re.fullmatch(r"id\(1:[0-9a-f]{12}\)", bounded_ref("x" * 101, "id", room=100))


@pytest.mark.parametrize(
    "bad",
    ["convert/1\n", "convert/1\r", "convert/1\x00", "convert/1\x7f", "convert/1\x85"],
)
def test_version_with_control_character_is_rejected(bad):
    # C0 (<0x20) and C1 (0x7F-0x9F) control characters must not reach a version.
    with pytest.raises(ValueError, match="control character"):
        prov(version=bad)


@pytest.mark.parametrize(
    "bad",
    ["168893\n", "168893\x00", "168893\x7f", "168893\x9f"],
)
def test_source_id_with_control_character_is_rejected(bad):
    with pytest.raises(ValueError, match="control character"):
        prov(source_id=bad)


# --- credential-shaped values are refused (fail closed) --------------------

def _token_shaped() -> str:
    """A value with the documented token shape, assembled at runtime so no
    credential-shaped literal exists in this file (the tests/test_redact.py
    convention). Segment lengths clear the minima baked into
    ``foodcore.tokens.TOKEN_SHAPE``: nonce >=22, expiry >=8, mac >=43."""

    def seg(fill: bytes) -> str:
        return base64.urlsafe_b64encode(fill).decode().rstrip("=")

    return ".".join([seg(b"n" * 22), seg(b"e" * 8), seg(b"m" * 43)])


def test_the_runtime_built_value_is_really_token_shaped():
    # Pins the fixture against the single source of truth: if the shape ever
    # changes, these tests must keep testing a real token, not a lookalike.
    assert TOKEN_SHAPE.search(_token_shaped())


def test_token_shaped_source_id_is_rejected():
    # A raw token stamped into source_id would serialize into persisted and
    # exported provenance and become recoverable credential material, so the
    # stamp seam refuses it outright.
    shaped = _token_shaped()
    with pytest.raises(ValueError) as raised:
        prov(source_id=shaped)
    message = str(raised.value)
    assert "source_id" in message
    assert "token_fingerprint" in message  # points at the sanctioned way
    assert shaped not in message           # the refusal must not become a leak
    for segment in shaped.split("."):
        assert segment not in message


def test_token_shaped_version_is_rejected():
    shaped = _token_shaped()
    with pytest.raises(ValueError) as raised:
        prov(version=shaped)
    message = str(raised.value)
    assert "version" in message
    assert "token_fingerprint" in message
    assert shaped not in message
    for segment in shaped.split("."):
        assert segment not in message


def test_token_shaped_retrieved_is_rejected():
    # ``retrieved`` is the last free-text member of the serialized provenance
    # dict, so it gets the same refusal as ``source_id`` and ``version``.
    shaped = _token_shaped()
    with pytest.raises(ValueError) as raised:
        prov(retrieved=shaped)
    message = str(raised.value)
    assert "retrieved" in message
    assert shaped not in message


def test_fingerprint_shaped_source_id_is_still_accepted():
    # The sanctioned way to name a token in provenance is its one-way
    # fingerprint (16 hex) — never the token itself, and not blocked by the
    # credential-shaped refusal.
    fingerprint = token_fingerprint("n0nce-urlsafe-string")
    assert len(fingerprint) == 16
    assert prov(source_id=fingerprint).source_id == fingerprint


def test_source_id_may_be_empty_for_internal_defaults():
    assert prov(source="internal", source_id="", license="internal").source_id == ""


def test_provenance_is_frozen():
    p = prov()
    with pytest.raises(dataclasses.FrozenInstanceError):
        p.confidence = 0.1


# --- Resolved / Unresolved ---------------------------------------------

def test_resolved_round_trips_to_dict():
    r = Resolved(value=240.0, unit="g", provenance=prov(method="calculated"))
    assert r.to_dict() == {
        "status": "resolved",
        "value": 240.0,
        "unit": "g",
        "provenance": {
            "source": "usda",
            "sourceId": "168893",
            "retrieved": "2025-04-01",
            "method": "calculated",
            "version": "convert/1",
            "confidence": 1.0,
            "license": "CC0-1.0",
        },
    }


def test_resolved_requires_provenance():
    with pytest.raises(ValueError):
        Resolved(value=1.0, unit="g", provenance=None)


def test_resolved_requires_a_unit():
    with pytest.raises(ValueError):
        Resolved(value=1.0, unit="", provenance=prov())


def test_unresolved_round_trips_to_dict():
    u = Unresolved(
        reason="no_portion_data",
        detail="USDA has no portion weight for 'canned tomatoes'; give a weight or a volume.",
    )
    assert u.to_dict() == {
        "status": "unresolved",
        "reason": "no_portion_data",
        "detail": (
            "USDA has no portion weight for 'canned tomatoes'; give a weight or a volume."
        ),
    }


def test_unresolved_requires_a_reason_code_and_a_detail():
    with pytest.raises(ValueError):
        Unresolved(reason="", detail="something")
    with pytest.raises(ValueError):
        Unresolved(reason="no_portion_data", detail="")


def test_status_discriminates_without_inspecting_keys():
    resolved = Resolved(value=0.0, unit="g", provenance=prov())
    unresolved = Unresolved(reason="unknown_food", detail="No matching food.")
    # The whole point: a genuine ZERO is resolved, and "we don't know" is not
    # spelled with a zero. A consumer must never have to tell them apart by
    # looking at the number.
    assert resolved.to_dict()["status"] == "resolved"
    assert resolved.resolved is True
    assert unresolved.to_dict()["status"] == "unresolved"
    assert unresolved.resolved is False


# --- ReaskOption: a refusal can carry the choices that would fix it -------

def test_every_declared_reask_kind_is_accepted():
    for kind in REASK_KINDS:
        assert ReaskOption(kind=kind, label="l", value="v").kind == kind


def test_reask_option_round_trips_to_dict():
    opt = ReaskOption(kind="size", label="1 cup, chopped", value="cup, chopped")
    assert opt.to_dict() == {
        "kind": "size",
        "label": "1 cup, chopped",
        "value": "cup, chopped",
    }


def test_reask_option_is_frozen():
    # A published choice describes something the dataset already decided;
    # mutating one after the fact is always a bug.
    opt = ReaskOption(kind="food", label="Tomato", value="usda:170000")
    with pytest.raises(dataclasses.FrozenInstanceError):
        opt.value = "usda:99999"


@pytest.mark.parametrize("bad", ["", "   "])
def test_reask_option_requires_a_label(bad):
    # The label is what the host displays for the choice; an unlabelled
    # option can be sent but not shown, so it is not an option.
    with pytest.raises(ValueError):
        ReaskOption(kind="size", label=bad, value="cup")


@pytest.mark.parametrize("bad", ["", "   "])
def test_reask_option_requires_a_value(bad):
    # The value is the exact argument the caller passes back to re-ask;
    # without it the choice can be displayed but not acted on.
    with pytest.raises(ValueError):
        ReaskOption(kind="qualifier", label="chopped", value=bad)


@pytest.mark.parametrize("bad", ["volume", "", None, 42])
def test_unknown_reask_kind_is_rejected(bad):
    # A kind outside the closed set would let a refusal offer a choice no
    # engine accepts back. VocabularyError IS a ValueError, so callers can
    # branch on either.
    with pytest.raises(ValueError):
        ReaskOption(kind=bad, label="l", value="v")


def test_unresolved_options_default_to_empty_and_stay_out_of_the_dict():
    u = Unresolved(reason="r", detail="d")
    assert u.options == ()
    # Additive contract: a refusal with no published choices must serialize
    # exactly as it always has, or existing dict consumers see a new key.
    assert "options" not in u.to_dict()


def test_unresolved_carries_options_in_order_through_to_dict():
    first = ReaskOption(kind="qualifier", label="chopped", value="chopped")
    second = ReaskOption(kind="size", label="1 cup", value="cup")
    u = Unresolved(
        reason="no_portion_data",
        detail="Say which cup.",
        options=(first, second),
    )
    assert u.to_dict()["options"] == [first.to_dict(), second.to_dict()]


def test_unresolved_options_must_be_reask_options():
    # MUTATION GUARD. Options are data a host acts on; free text or dicts
    # here would put the guess back where the contract removed it.
    with pytest.raises(ValueError):
        Unresolved(reason="r", detail="d", options=("chopped",))


# --- licences compose; the vocabulary stays closed -------------------------

def test_licences_compose_because_obligations_do():
    """A value derived from CC0 and ODbL inputs is subject to BOTH. Collapsing
    to one licence is how an ODbL share-alike duty silently goes missing, so an
    SPDX-style conjunction is a legitimate value."""
    p = Provenance(source="internal", source_id="usda:1+off:2",
                   retrieved="2026-01-01", method="calculated",
                   version="nutrition/1", confidence=0.9,
                   license="CC0-1.0 AND ODbL-1.0")

    assert p.license == "CC0-1.0 AND ODbL-1.0"


def test_a_conjunction_is_normalised_so_equal_combinations_compare_equal():
    a = Provenance(source="internal", source_id="", retrieved="2026-01-01",
                   method="calculated", version="v/1", confidence=1.0,
                   license="ODbL-1.0 AND CC0-1.0")

    assert a.license == "CC0-1.0 AND ODbL-1.0"   # sorted, deduped


def test_every_term_in_a_conjunction_must_still_be_known():
    """MUTATION GUARD. Accepting conjunctions must not become 'accept any
    string containing a known licence' — that would let an unvetted dataset in
    under cover of a CC0 term."""
    with pytest.raises(VocabularyError):
        Provenance(source="usda", source_id="", retrieved="2026-01-01",
                   method="measured", version="v/1", confidence=1.0,
                   license="CC0-1.0 AND Proprietary-EULA")

    with pytest.raises(VocabularyError):
        Provenance(source="usda", source_id="", retrieved="2026-01-01",
                   method="measured", version="v/1", confidence=1.0,
                   license="CC0-1.0,ODbL-1.0")      # comma is not the separator
