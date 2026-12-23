"""The read-aloud guard: no machine artifact may reach a human-facing string.

Every human-readable string foodcore returns — the ``Unresolved.detail`` of a
refusal and the ``describe()``/``explain()``/``reasons()`` prose of the
evidence and verdict types — is one plain sentence a screen reader can read
aloud cleanly. Machine identifiers (source keys like usda:171263, rule_id,
rule_version, score=, bracketed states, repr quotes, arrows) live only in
data fields.

The refusal table below mirrors and extends the ("call", "reason") table in
tests/test_convert.py::test_refusal_reasons — the same refusals, plus the
read-aloud assertions the reason table does not make. Pinned in
tests/test_regression_ledger.py (idea 316).
"""
from __future__ import annotations

import re

import pytest

from foodcore import SourceRecord, build_dataset, load_dataset
from foodcore.allergens import AvoidancePolicy, SensitivityProfile, screen
from foodcore.convert import convert, convert_text
from foodcore.diary import LogToast
from foodcore.dietary import screen_diets
from foodcore.outcome import flag_marker
from foodcore.provenance import Unresolved

#: A source-key token: letters/underscores, colon, digits (usda:171263).
_SOURCE_KEY = re.compile(r"[a-z_]+:\d")
#: A bracketed token containing digits ("[v1]").
_BRACKETED_DIGITS = re.compile(r"\[[^\]]*\d[^\]]*\]")
#: Identifiers that must never appear as words in prose.
_MACHINE_WORDS = ("rule_id", "rule_version", "source_id")


def _assert_read_aloud_clean(text: str) -> None:
    """The read-aloud rule, one assertion per artifact class."""
    assert text, "a refusal or evidence string must not be empty"
    assert "\\" not in text, f"backslash escape in prose: {text!r}"
    assert "\n" not in text and "\r" not in text, f"prose spans lines: {text!r}"
    enclosed = len(text) > 1 and text[0] == text[-1] and text[0] in "\"'"
    assert not enclosed, f"prose wrapped in repr quotes: {text!r}"
    assert "score=" not in text, f"score in prose: {text!r}"
    assert not _SOURCE_KEY.search(text), f"source key in prose: {text!r}"
    assert "->" not in text and "→" not in text, f"arrow in prose: {text!r}"
    assert not _BRACKETED_DIGITS.search(text), f"bracketed token: {text!r}"
    for word in _MACHINE_WORDS:
        assert word not in text, f"{word} in prose: {text!r}"


@pytest.mark.parametrize(("call", "reason"), [
    (lambda d: convert(0, "cup", "ml"), "nonpositive_amount"),
    (lambda d: convert(-1, "cup", "ml"), "nonpositive_amount"),
    (lambda d: convert(1, "furlong", "g"), "unknown_unit"),
    (lambda d: convert(1, "cup", "parsec"), "unknown_unit"),
    (lambda d: convert(1, "cup", "g"), "food_required"),
    (lambda d: convert_text("1 can tomatoes", "g", dataset=d), "no_package_size"),
    # "grain" is the fixture's ambiguous cooking word: the refusal must name
    # it plainly and leave the choice to the options, never a score dump.
    (lambda d: convert_text("1 cup grain", "g", dataset=d), "ambiguous_food"),
    (lambda d: convert_text("2 cups unobtainium", "g", dataset=d), "unknown_food"),
    (lambda d: convert_text("flour", "g", dataset=d), "no_quantity"),
    (lambda d: convert_text("1 cup onions", "g", dataset=d), "qualifier_required"),
    # No dataset at all: the refusal is still one plain sentence.
    (lambda d: convert_text("2 cups flour", "g"), "no_dataset"),
    # The fixture's onion record (FDC 170000) publishes no "jumbo" piece row.
    (lambda d: convert(1, "piece", "g", food=d.food_record("usda:170000"),
                       dataset=d, size="jumbo"), "no_portion_record"),
])
def test_no_detail_contains_a_machine_artifact(dataset, call, reason):
    """MUTATION GUARD for #40 (idea 316): every refusal detail reads aloud
    cleanly — no repr quotes, source keys, scores, arrows or machine words.

    Put one detail back to f'... {text!r}', or re-embed ``match.describe()``
    with its scores, and this test goes red on that case.
    """
    got = call(dataset)
    assert isinstance(got, Unresolved), f"expected a refusal, got {got}"
    assert got.reason == reason
    _assert_read_aloud_clean(got.detail)


@pytest.fixture()
def sized_dataset(tmp_path):
    """A food whose count rows are all sized, so a bare count must ask."""
    path = str(tmp_path / "sized.sqlite")
    build_dataset(
        path,
        sources=[SourceRecord("usda", "April 2025", "2025-04-01", "CC0-1.0")],
        foods=[{"key": "usda:900001", "name": "Turnips, raw", "provider": "usda",
                "source_id": "900001"}],
        portions=[
            {"food_key": "usda:900001", "measure": "piece", "size": "small",
             "grams": 80.0, "method": "measured", "confidence": 0.95,
             "source_id": "t1"},
            {"food_key": "usda:900001", "measure": "piece", "size": "large",
             "grams": 200.0, "method": "measured", "confidence": 0.95,
             "source_id": "t2"},
        ],
        nutrients=[],
    )
    return load_dataset(path)


def test_size_required_detail_is_a_plain_sentence(sized_dataset):
    """The size re-ask refusal, which the session fixture cannot produce."""
    got = convert_text("3 turnips", "g", dataset=sized_dataset)
    assert isinstance(got, Unresolved)
    assert got.reason == "size_required"
    _assert_read_aloud_clean(got.detail)


def test_evidence_and_verdict_prose_is_plain(dataset):
    """One allergen screening and one diet screening, end to end: every
    verdict explain(), evidence describe() and decision reason() must read
    aloud cleanly, whatever state the evidence lands in. FoodMatch.describe()
    is pinned here too — no refusal detail embeds it any more, so the guard
    checks the method itself."""
    match = dataset.resolve_food("grain")
    _assert_read_aloud_clean(match.describe())

    allergens = screen(["200ml whole milk", "may contain wheat", "2 tomatoes"],
                       SensitivityProfile.us_major_allergens())
    for verdict in allergens.verdicts:
        _assert_read_aloud_clean(verdict.explain())
        for ev in verdict.evidence:
            _assert_read_aloud_clean(ev.describe())
    for reason in allergens.decide(AvoidancePolicy.STRICT).reasons():
        _assert_read_aloud_clean(reason)

    diets = screen_diets(["50g parmesan", "200ml whole milk", "2 tomatoes"],
                         ("vegetarian", "vegan"))
    for verdict in diets.verdicts:
        _assert_read_aloud_clean(verdict.explain())
        for ev in verdict.evidence:
            _assert_read_aloud_clean(ev.describe())


def test_the_allergen_flag_prose_reads_aloud_cleanly():
    """The diary's flag strings are human-facing strings too: the flag marker
    (both kinds) and the flagged toast's announced outcome must pass the same
    read-aloud guard the engine's prose passes -- no dict repr, no engine type
    names, no machine artifacts."""
    hit = flag_marker(
        {
            "kind": "hit",
            "allergen": "Milk",
            "sentence": 'the ingredient "Paneer tikka" contains paneer',
            "ruleset_version": "allergens/2026.10.1",
        }
    )
    unscreened = flag_marker(
        {
            "kind": "unscreened",
            "allergen": "Milk",
            "sentence": (
                'the ingredient "Mystery glop" could not be screened. '
                "unrecognised: glop, mystery"
            ),
            "ruleset_version": "allergens/2026.10.1",
        }
    )
    _assert_read_aloud_clean(hit)
    _assert_read_aloud_clean(unscreened)

    announced = LogToast.after_log(
        "Logged: Paneer tikka",
        flag_sentence='the ingredient "Paneer tikka" contains paneer',
    ).announcement
    _assert_read_aloud_clean(announced)

    for text in (hit, unscreened, announced):
        assert "AllergenScreening" not in text
        assert "SensitivityProfile" not in text
        assert "{" not in text and "}" not in text