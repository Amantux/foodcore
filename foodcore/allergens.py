"""Allergen screening (FR-06) — four states, evidence always, fail-closed.

Pure: no Flask, no database, no I/O. Everything here operates on plain data, so
it is unit-testable and safe to call from any surface (REST, MCP, HA).

## Why the return type looks like this

The failure this module exists to prevent is one line of calling code::

    if verdict.state != AllergenState.CONTAINS:
        show_recipe()          # WRONG. "unknown" is not "safe".

``Food.allergens`` in myMeal is an empty JSON list for anything a user typed,
and the moment a "hide recipes containing nuts" filter ships, ``[] == safe`` is
the default reading. So the API is shaped to make the unsafe reading awkward:

1. **There is no boolean without a policy.** The only way to get a ``bool`` is
   :meth:`AllergenVerdict.permitted_under` / :meth:`AllergenScreening.decide`,
   and ``policy`` is a **required positional argument with no default**. You
   cannot accidentally get the lenient reading; you have to name it, in code,
   where a reviewer can see it.
2. **Verdicts and screenings have no truth value.** ``bool(verdict)`` and
   ``if screening:`` raise :class:`TypeError` with a message explaining what to
   call instead. The shortest wrong thing to write does not compile-by-accident,
   it blows up in the first test.
3. **Nothing in this module is named ``safe``, ``ok``, ``passes`` or ``free``.**
   The fourth state is spelled ``NO_KNOWN_INGREDIENT_IDENTIFIED`` because that
   is what it means: we found nothing matching *in the data we have*. Its
   ``str()`` says so out loud.
4. **Under the strict policy, ``unknown`` is excluded.** Not flagged, not
   passed-with-a-warning: excluded, exactly like ``contains``. That is the rule
   that protects someone with a real allergy, and ``test_allergens.py``
   mutation-checks it.

## Evidence

Every verdict carries ``evidence``: which ingredient, which rule, which rule
version, what text matched, and what that match contributed. A verdict with no
evidence is a bug and the constructor raises. Even the fourth state carries
evidence — a coverage record stating how many ingredients were screened against
which ruleset — because "we looked and found nothing" is only meaningful if you
can see what "looked" meant.

## The material boundary

``docs/adr/0001`` says a substring match must never cross a material boundary:
"almond milk" is not milk. That rule is enforced here by construction, not by a
special case — phrase matching is **longest-first and consuming**, and
``MATERIAL_PHRASES`` in the rule data holds the compounds whose head word
belongs to another material. ``almond milk`` is a longer phrase than ``milk``,
so it matches first, consumes both tokens, and ``milk`` never fires.

The failure direction is deliberately the opposite of
``food_resolve.normalize``'s. There, an unknown phrase is left alone ("didn't
normalise"). Here, an unlisted compound such as "tiger nut milk" still matches
``milk`` and is excluded from a milk-avoiding search. A missing rule costs a
false exclusion; it must never cost a false clearance.
"""
from __future__ import annotations

import functools
import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable, Mapping, Sequence

from .provenance import Provenance, bounded_ref
from . import units
from .rules import AllergenRuleset, allergen_ruleset
from .rules import text_v1
from .rules.rulesets import CUSTOM_PREFIX, PhraseHit

__all__ = [
    "AllergenState",
    "AvoidancePolicy",
    "Evidence",
    "IngredientRef",
    "SensitivityProfile",
    "AllergenVerdict",
    "AllergenScreening",
    "ScreeningDecision",
    "US_MAJOR_ALLERGENS",
    "screen",
    "screen_text",
    "resolve_allergen_key",
    "normalize_text",
    "tokenize",
    "build_phrase_index",
    "match_phrases",
    "PhraseMatch",
]


class AllergenState(Enum):
    """The four outcomes. The last two are different and the difference matters.

    * ``CONTAINS`` — positive evidence the allergen is present.
    * ``MAY_CONTAIN`` — precautionary, ambiguous, optional or claim-downgraded
      evidence. Presence is plausible and unresolved.
    * ``UNKNOWN`` — we could not screen some of this. An unrecognised branded
      item, an opaque composite ("sauce"), text we did not understand. **Not a
      clearance.**
    * ``NO_KNOWN_INGREDIENT_IDENTIFIED`` — every ingredient was recognised and
      none of them matched a rule for this allergen. This is the strongest
      statement the engine can make, and it is still **not proof of safety**:
      it is bounded by the rule data and by what the recipe actually declares.
    """

    CONTAINS = "contains"
    MAY_CONTAIN = "may_contain"
    UNKNOWN = "unknown"
    NO_KNOWN_INGREDIENT_IDENTIFIED = "no_known_ingredient_identified"

    def __str__(self) -> str:  # pragma: no cover - human-facing only
        if self is AllergenState.NO_KNOWN_INGREDIENT_IDENTIFIED:
            return "no known ingredient identified (not a safety claim)"
        return self.value.replace("_", " ")


# Which evidence wins when several ingredients disagree. Strictly ordered, and
# `UNKNOWN` deliberately outranks "found nothing": one opaque ingredient makes
# the whole recipe unscreened, it does not get averaged away.
_PRECEDENCE: dict[AllergenState, int] = {
    AllergenState.CONTAINS: 3,
    AllergenState.MAY_CONTAIN: 2,
    AllergenState.UNKNOWN: 1,
    AllergenState.NO_KNOWN_INGREDIENT_IDENTIFIED: 0,
}


class AvoidancePolicy(Enum):
    """How much uncertainty a caller is willing to accept.

    ``STRICT`` is a hard constraint — a medical allergy. It excludes
    ``CONTAINS``, ``MAY_CONTAIN`` **and** ``UNKNOWN``. Unknown is never
    silently passed.

    ``PREFERENCE`` is a dislike or a soft avoidance. It excludes only
    ``CONTAINS`` and reports everything uncertain in
    :attr:`ScreeningDecision.flagged`, so the UI can still say so.
    """

    STRICT = "strict"
    PREFERENCE = "preference"


_EXCLUDED_UNDER: dict[AvoidancePolicy, frozenset[AllergenState]] = {
    AvoidancePolicy.STRICT: frozenset({
        AllergenState.CONTAINS,
        AllergenState.MAY_CONTAIN,
        AllergenState.UNKNOWN,
    }),
    AvoidancePolicy.PREFERENCE: frozenset({AllergenState.CONTAINS}),
}

_NO_TRUTH_VALUE = (
    "{cls} has no truth value, on purpose: 'not CONTAINS' is not 'safe'. "
    "Call {cls}.{method}(policy) with an explicit AvoidancePolicy "
    "(STRICT excludes unknown; PREFERENCE does not)."
)

# How confident a kind of match is, and how the provenance model describes it.
# `declared` = someone stated it (a label, a free-from claim); `inferred` = we
# worked it out from the rule data.
_CONFIDENCE: dict[str, float] = {
    "declared_label": 1.0,
    "may_contain_label": 0.9,
    "canonical": 0.95,
    "alias": 0.9,
    "material_boundary": 0.9,
    "custom": 0.9,
    "derivative": 0.85,
    "precautionary_statement": 0.6,
    "ambiguous": 0.5,
    "declared_free_from": 0.5,
    "optional_ingredient": 0.5,
    "coverage": 0.5,
    "opaque_composite": 0.0,
    "unrecognised_text": 0.0,
}
_DECLARED_KINDS = frozenset({
    "declared_label", "may_contain_label", "declared_free_from",
})


# --- text matching (shared with dietary.py) ---------------------------------

_NONWORD_RE = re.compile(r"[^a-z0-9]+")
_NUMERIC_RE = re.compile(r"^[0-9]+([./][0-9]+)?$")
# "200ml" -> "200 ml". Digit-then-letter only: the reverse direction would
# shred additive codes and vitamin names ("e220", "vitamin d3").
_GLUED_UNIT_RE = re.compile(r"(?<=[0-9])(?=[a-z])")


def normalize_text(raw: str) -> str:
    """Lowercase, accent-folded, punctuation-to-space.

    Deliberately different from ``food_resolve.normalize_text``, which drops
    everything after the first comma and strips parentheticals: those are
    preparation noise when you are asking "which food is this?", but they are
    exactly where allergen information hides ("margarine (contains milk)",
    "bread, may contain sesame"). Nothing is discarded here.
    """
    low = (raw or "").strip().lower()
    low = "".join(
        c for c in unicodedata.normalize("NFKD", low) if not unicodedata.combining(c)
    )
    low = _GLUED_UNIT_RE.sub(" ", low)
    return _NONWORD_RE.sub(" ", low).strip()


def _singularize(word: str) -> str:
    """Crude plural folding, applied to both sides so they always agree.

    Same rules as ``food_resolve.singularize``; correctness of the *English* is
    irrelevant as long as a rule phrase and a query fold identically.
    """
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("oes", "ches", "shes", "sses", "xes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(raw: str) -> tuple[str, ...]:
    """Normalized, singular-folded tokens."""
    return tuple(_singularize(w) for w in normalize_text(raw).split() if w)


#: Stands in the tokens for whatever may part two foods. No rule phrase holds
#: it, so nothing matches across it.
BREAK = ","
#: All that may stand inside one food's name: a space, an apostrophe, a tight
#: hyphen. Any other character that is no letter or digit is a break, so
#: one nobody thought of parts two foods rather than joins them.
_INSIDE_A_NAME = {
    " ": " ", "\u00a0": " ", "\u202f": " ", "\u3000": " ",
    "'": "'", "\u2018": "'", "\u2019": "'", "\u02bc": "'", "\uff07": "'",
    "-": "-", "\u2010": "-", "\u2011": "-",
}
#: One space, since a column of a list is parted by more, and a hyphen only when
#: tight: "low-fat", not "rice - milk".
_WITHIN_RE = re.compile(r" ?'?|' |-")


@functools.lru_cache(maxsize=4096)
def _letters_or_break(char: str) -> str:
    """One lowercased character as :func:`normalize_text` reads it."""
    if char in _INSIDE_A_NAME:
        return _INSIDE_A_NAME[char]
    if unicodedata.combining(char):
        return ""
    plain = "".join(c for c in unicodedata.normalize("NFKD", char)
                    if not unicodedata.combining(c))
    return _NONWORD_RE.sub(BREAK, plain)


def _with_breaks(raw: str) -> str:
    """:func:`normalize_text`, with a :data:`BREAK` where two foods may part."""
    low = "".join(map(_letters_or_break, (raw or "").strip().lower()))
    return " ".join(_NONWORD_RE.sub(
        lambda run: " " if _WITHIN_RE.fullmatch(run.group()) else f" {BREAK} ",
        _GLUED_UNIT_RE.sub(" ", low)).split())


@dataclass(frozen=True)
class PhraseMatch:
    phrase: str  # the rule phrase as written in the rule data
    start: int
    length: int
    value: object


def build_phrase_index(
    phrases: Mapping[str, object],
) -> tuple[dict[tuple[str, ...], tuple[str, object]], int]:
    """``{folded token tuple: (original phrase, value)}`` plus the longest key.

    A later phrase folding onto an earlier one keeps the first — rule data is
    ordered, so this is deterministic rather than whichever-dict-order.
    """
    index: dict[tuple[str, ...], tuple[str, object]] = {}
    longest = 1
    for phrase, value in phrases.items():
        key = tokenize(phrase)
        if not key:
            continue
        index.setdefault(key, (phrase, value))
        longest = max(longest, len(key))
    return index, longest


def match_phrases(
    tokens: Sequence[str],
    index: Mapping[tuple[str, ...], tuple[str, object]],
    max_words: int,
) -> tuple[tuple[PhraseMatch, ...], tuple[str, ...]]:
    """Longest-match-first, left-to-right, **consuming** phrase matching.

    The consuming part is the material boundary (ADR-0001): once ``almond
    milk`` matches, its tokens are gone and ``milk`` cannot match them.
    """
    matches: list[PhraseMatch] = []
    leftover: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        for width in range(min(max_words, n - i), 0, -1):
            key = tuple(tokens[i:i + width])
            found = index.get(key)
            if found is not None:
                matches.append(PhraseMatch(found[0], i, width, found[1]))
                i += width
                break
        else:
            leftover.append(tokens[i])
            i += 1
    return tuple(matches), tuple(leftover)


def _breaks(text: str) -> set[int]:
    """The tokens of ``text`` that have a :data:`BREAK` before them."""
    at, breaks = 0, set()
    for word in _with_breaks(text).split():
        if word == BREAK:
            breaks.add(at)
        else:
            at += 1
    return breaks


def _read_across(breaks: set[int], match: PhraseMatch) -> bool:
    """Whether punctuation stands inside the match. "Half & half" has its own."""
    return (match.length > 1
            and bool(breaks & set(range(match.start + 1, match.start + match.length)))
            and BREAK not in _with_breaks(match.phrase))


def words_of(text: str, how: str = "") -> tuple[str, ...]:
    """The words of the text, plurals kept, with a :data:`BREAK` where two foods
    may part if it is read :data:`APART`."""
    return tuple((_with_breaks(text) if how == APART else normalize_text(text)).split())


@functools.lru_cache(maxsize=8)
def _folded(words: frozenset[str]) -> frozenset[str]:
    """``words`` as written and as :func:`tokenize` leaves them ("plus" is "plu")."""
    return words | {_singularize(w) for w in words}


#: The other ways to read a line, when the first one may be wrong.
APART = "apart"      # no name across punctuation: "rice, milk" is not rice milk
OTHER = "other"      # the other of two names that overlap: "dried banana" + "bread"
MEASURE = "measure"  # a unit, not part of a name: "a gram" + "flour"

_UNITS = _folded(frozenset({
    *units.VOLUME_ML, *units.MASS_G, *units.COUNT_UNITS, *units.PACKAGE_UNITS,
    *units._UNIT_ALIASES,
})) - {"whole", "fruit", "item", "unit"}
_NUMBERS = _folded(text_v1.NUMBER_WORDS)
#: "1. gram flour" is the first of a list.
_LIST_NUMBER_RE = re.compile(r"\s*\(?[0-9]{1,2}[.)]\s")


def _measures(text: str, words: Sequence[str], start: int = 0) -> tuple[set[int], set[int]]:
    """The words that are units though a name starts with them, and those that may
    be. ``start`` is the offset of ``words`` in the whole text."""
    sure: set[int] = set()
    maybe: set[int] = set()
    for i, word in enumerate(words):
        unit = _singularize(word)
        if unit not in text_v1.UNITS_IN_NAMES:
            continue
        if word != unit:          # "grams", "glasses"
            sure.add(i)
            continue
        folded = unicodedata.normalize("NFKD", text)
        percents = {len(tokenize(folded[:m.start()])) - 1 for m in re.finditer("%", folded)}
        beside = True
        for j in range(i - 1, -1, -1):
            before = _singularize(words[j])
            at = start + sum(w != BREAK for w in words[:j])
            if at in percents:
                continue
            if _NUMERIC_RE.match(before) or before in _NUMBERS:
                first = at == 0 and _LIST_NUMBER_RE.match(folded)
                (sure if beside and not first else maybe).add(i)
                break
            if beside and before in text_v1.MAYBE_NUMBERS:
                maybe.add(i)
                break
            if before in _UNITS or before not in _folded(text_v1.STOP_WORDS):
                break
            beside = False
    return sure, maybe


def _contained(entry: object) -> set[str]:
    return {h.allergen for h in entry.hits if h.state == "contains"}  # type: ignore[attr-defined]


def read_names(
    text: str,
    words: Sequence[str],
    index: Mapping[tuple[str, ...], tuple[str, object]],
    max_words: int,
    how: str = "",
    start: int = 0,
    says: Callable[[object], set[str]] = _contained,
) -> tuple[tuple[PhraseMatch, ...], dict[str, str]]:
    """The listed names in ``words``, and why another reading may be right.

    :func:`match_phrases` with three more rules. A harmless word does not keep a
    name from a longer one ("dried banana bread" is banana bread), unless that
    would drop what the first one ``says`` ("wild rice milk"). A unit after
    an amount starts no name ("200 gram flour"). And where the line can be read
    another way, the result says which (:data:`APART`, :data:`OTHER` or
    :data:`MEASURE`) and why: a caller reads it again with ``how`` and must not
    call it clear of what either reading holds.

    ``start`` is the offset of ``words`` in the tokens of the whole ``text``.
    """
    tokens = tuple(_singularize(w) for w in words)
    sure, maybe = _measures(text, words, start)
    taken = sure | maybe if how == MEASURE else sure
    passing = _folded(text_v1.STOP_WORDS)
    also: dict[str, str] = {}

    def longest(i: int, limit: int) -> int:
        if i in taken:
            limit = 1
        return next((width for width in range(min(limit, max_words, len(tokens) - i), 0, -1)
                     if tokens[i:i + width] in index), 0)

    def said(i: int, end: int) -> set[str]:
        """All that the names in these tokens say."""
        found: set[str] = set()
        while i < end:
            width = longest(i, end - i)
            if width:
                found |= says(index[tokens[i:i + width]][1])
            i += width or 1
        return found

    matches: list[PhraseMatch] = []
    i = 0
    while i < len(tokens):
        width = longest(i, max_words)
        for j in range(i + 1, i + width):
            if tokens[j - 1] not in passing:
                break
            longer = longest(j, max_words)
            if longer > i + width - j:
                phrase, value = index[tokens[i:i + width]]
                also[OTHER] = f"{phrase!r} may be read two ways"
                kept = said(j, j + longer)
                # "Dried" is only what was done to the apple of apple butter.
                drops = (says(value) if tokens[i] in ("dry", "dried")
                         else says(value) | said(i + width, j + longer)) - kept
                if bool(drops) is (how == OTHER):
                    width = longest(i, j - i)
                break
        if width:
            phrase, value = index[tokens[i:i + width]]
            matches.append(PhraseMatch(phrase, i, width, value))
            if width > 1 and i in maybe:
                also[MEASURE] = f"{phrase!r} may be read two ways"
        i += width or 1
    if any(m.length > 1 for m in matches):
        breaks = {at - start for at in _breaks(text)}
        for match in matches:
            if _read_across(breaks, match):
                also.setdefault(APART, f"{match.phrase!r} may be one food or more than one")
    return tuple(matches), {} if how else also


_INDEX_CACHE: dict[str, tuple[dict[tuple[str, ...], tuple[str, object]], int]] = {}


def _index_for(ruleset: AllergenRuleset):
    cached = _INDEX_CACHE.get(ruleset.version)
    if cached is None:
        index, longest = build_phrase_index(ruleset.phrases)
        index = _inherited(index, ruleset)
        for phrase in text_v1.STOP_PHRASES:
            index.setdefault(tokenize(phrase), (phrase, _Entry((), note=True)))
        cached = index, max(longest, 3)
        _INDEX_CACHE[ruleset.version] = cached
    return cached


@dataclass(frozen=True)
class _Entry:
    hits: tuple[PhraseHit, ...]
    unscreened: str = ""   # why the allergens it does not name are unknown
    note: bool = False     # names no food: "zest and juice"


def _foods(matches: Sequence[PhraseMatch]) -> tuple[PhraseMatch, ...]:
    return tuple(m for m in matches if not m.value.note)  # type: ignore[attr-defined]


def _inherited(index, ruleset: AllergenRuleset):
    """Every entry, saying no less than any shorter entry inside it.

    Longest match wins, so without this a longer entry HIDES the shorter ones:
    "fresh pasta" was listed for its egg and lost the wheat of "pasta". A
    complete entry keeps what it says, and hides its own words from an entry
    that contains it ("peanut butter cup" does not get milk from "butter").
    """
    complete = {tokenize(p) for p in ruleset.complete}
    opaque = {tokenize(p) for p in ruleset.opaque}
    process = {tokenize(p) for p in ruleset.process}

    def reason(key, phrase, hits):
        if key in process:
            return f"{phrase!r} can add ingredients the name does not say"
        if key in opaque:
            return (f"only some of what {phrase!r} can contain is listed" if hits else
                    f"{phrase!r} is a composite whose ingredients are not declared")
        return ""

    out = {}
    for key, (phrase, own) in index.items():
        hits = list(own)
        why = reason(key, phrase, own)
        if key not in complete:
            spans = [(i, i + n) for n in range(len(key) - 1, 0, -1)
                     for i in range(len(key) - n + 1) if key[i:i + n] in index]
            whole = [s for s in spans if key[s[0]:s[1]] in complete]
            for start, end in spans:
                if any(a <= start and end <= b and (a, b) != (start, end) for a, b in whole):
                    continue
                inner = key[start:end]
                inner_phrase, inner_hits = index[inner]
                hits += [h for h in inner_hits
                         if not any(h.allergen == o.allergen
                                    and o.state in ("contains", h.state) for o in hits)]
                why = why or reason(inner, inner_phrase, inner_hits)
        out[key] = (phrase, _Entry(tuple(hits), why))
    return out


#: Before "cup" or "stick" these make it a measure: "half a cup".
_AMOUNT_WORDS = frozenset({"a", "an", "half", "quarter", "third", "per", "one", "each", "x"})


_FLESH = frozenset({"fish", "crustacean_shellfish", "molluscs"})


def _is_flesh(match: PhraseMatch, ruleset: AllergenRuleset) -> bool:
    return (match.phrase in ruleset.meat
            or any(h.allergen in _FLESH for h in match.value.hits))  # type: ignore[attr-defined]


def _names_a_dish(matches: Sequence[PhraseMatch], ruleset: AllergenRuleset) -> bool:
    """Meat or fish beside another food: "lemon chicken", "beef and broccoli"."""
    flesh = [_is_flesh(m, ruleset) for m in matches]
    return any(flesh) and any(not f and m.phrase not in ruleset.dish_neutral
                              for f, m in zip(flesh, matches))


def _names_a_form(tokens: Sequence[str], matches: Sequence[PhraseMatch],
                  ruleset: AllergenRuleset) -> str:
    """The "cup" or "stick" that is the food and not a measure of it, or ""."""
    in_entry = {i for m in matches for i in range(m.start, m.start + m.length)}
    for i, token in enumerate(tokens):
        if token not in ruleset.form_or_unit or i == 0 or i in in_entry:
            continue
        before = tokens[i - 1]
        if _NUMERIC_RE.match(before) or before in _AMOUNT_WORDS:
            continue
        if before not in _folded(ruleset.stop_words) or i == len(tokens) - 1:
            return token
    return ""


def _changes_the_food(tokens: Sequence[str], matches: Sequence[PhraseMatch], breaks: set[int],
                      index: Mapping, ruleset: AllergenRuleset) -> str:
    """The harmless word that is not harmless beside this food, or "".

    "Cod chunks" may be breaded, and cod "cut into chunks" is cod. "Dry mango" is
    dried mango, which may hold more than mango does.
    """
    owner = {i: m for m in matches for i in range(m.start, m.start + m.length)}
    skipped = _folded(ruleset.stop_words) | {BREAK}

    def passed_over(i: int, step: int) -> tuple[int, set[str]]:
        """The next token that is no harmless word, and the ones on the way."""
        words = set()
        i += step
        while 0 <= i < len(tokens) and i not in owner and (
                tokens[i] in skipped or _NUMERIC_RE.match(tokens[i])):
            words.add(tokens[i])
            i += step
        return i, words

    for i, token in enumerate(tokens):
        if i in owner:
            continue
        if token == "chunk" and any(_is_flesh(m, ruleset) for m in matches):
            before = passed_over(i, -1)[1]
            if "into" not in before and not {"cut", "in"} <= before:
                return token
        if token in ("dry", "dried"):
            # "Apple, dry white wine" says nothing about the apple.
            beside = ([i + 1] if i + 1 in owner and i + 1 not in breaks else
                      [passed_over(i, 1)[0], passed_over(i, -1)[0]])
            for food in (owner[at] for at in beside if at in owner):
                name = tuple(tokens[food.start:food.start + food.length])
                dried = index.get(("dried", *name))
                if dried and ({h.allergen for h in dried[1].hits}
                              - {h.allergen for h in food.value.hits}):  # type: ignore[attr-defined]
                    return token
    return ""


#: After these a word is not the end of the name: "potatoes, skins on".
_GOES_ON = frozenset({"on", "off", "in", "for", "to", "of", "per", "as", "from", "with"})


def _ends_in_a_form(words: Sequence[str], matches: Sequence[PhraseMatch],
                    ruleset: AllergenRuleset) -> str:
    """The "slice" of "steak slice", or "". ``words`` keep their plurals."""
    in_entry = {i for m in matches for i in range(m.start, m.start + m.length)}
    end = len(words)
    while end and words[end - 1] not in ruleset.forms_at_the_end and (
            _NUMERIC_RE.match(words[end - 1])
            or words[end - 1] in ruleset.stop_words - _GOES_ON):
        end -= 1
    if end < 2 or words[end - 1] not in ruleset.forms_at_the_end or end - 1 in in_entry:
        return ""
    before = words[end - 2]
    return "" if _NUMERIC_RE.match(before) or before in _AMOUNT_WORDS else words[end - 1]


def _heading(text: str, tokens: Sequence[str], matches: Sequence[PhraseMatch],
             ruleset: AllergenRuleset) -> PhraseMatch | None:
    """The "Nuts" of "Nuts, almonds", when a food it groups is named."""
    first = matches[0] if matches else None
    if (first is None or first.start or first.phrase not in ruleset.headings
            or tokenize(text.split(",")[0]) != tuple(tokens[:first.length])
            or ruleset.unnamed & set(tokens)):
        return None
    group = {h.allergen for h in first.value.hits if h.state == "contains"}  # type: ignore[attr-defined]
    named = any(h.allergen in group and h.state == "contains"
                for m in matches[1:] for h in m.value.hits)  # type: ignore[attr-defined]
    return first if named else None


# --- allergen key resolution -------------------------------------------------

# What users and labels actually write, mapped to ruleset keys. Unknown names
# are rejected rather than ignored: a profile asking to avoid "tree nut" and
# silently getting nothing screened is the failure mode of a lenient parser.
_KEY_ALIASES: Mapping[str, str] = {
    "dairy": "milk", "lactose": "milk", "cows milk": "milk", "cow milk": "milk",
    "eggs": "egg", "hen egg": "egg",
    "tree nut": "tree_nuts", "tree nuts": "tree_nuts", "nuts": "tree_nuts",
    "nut": "tree_nuts",
    "peanut": "peanuts", "groundnut": "peanuts", "groundnuts": "peanuts",
    "soy": "soybeans", "soya": "soybeans", "soybean": "soybeans",
    "shellfish": "crustacean_shellfish", "crustacean": "crustacean_shellfish",
    "crustaceans": "crustacean_shellfish", "crustacean shellfish":
        "crustacean_shellfish",
    "mollusc": "molluscs", "mollusk": "molluscs", "mollusks": "molluscs",
    "sulphites": "sulfites", "sulphite": "sulfites", "sulfite": "sulfites",
    "gluten free": "gluten",
    "fishes": "fish", "seafood": "fish",
    "sesame seed": "sesame", "sesame seeds": "sesame",
}


def resolve_allergen_key(name: str, ruleset: AllergenRuleset | None = None) -> str:
    """A user- or label-supplied allergen name as a ruleset key. Never guesses."""
    rs = ruleset or allergen_ruleset()
    raw = (name or "").strip().lower()
    if raw.startswith(CUSTOM_PREFIX) and raw in rs.labels:
        return raw
    squashed = re.sub(r"[\s_-]+", " ", raw).strip()
    underscored = squashed.replace(" ", "_")
    for candidate in (underscored, squashed, _KEY_ALIASES.get(squashed, "")):
        if candidate and candidate in rs.labels:
            return candidate
    mapped = _KEY_ALIASES.get(squashed)
    if mapped:
        return mapped
    raise ValueError(
        f"unknown allergen {name!r}; known keys: {sorted(rs.labels)}"
    )


US_MAJOR_ALLERGENS: tuple[str, ...] = (
    "milk", "egg", "fish", "crustacean_shellfish", "tree_nuts",
    "peanuts", "wheat", "soybeans", "sesame",
)


# --- inputs ------------------------------------------------------------------

@dataclass(frozen=True)
class IngredientRef:
    """One ingredient line, as plain data.

    ``declared_contains`` / ``declared_may_contain`` are label declarations and
    outrank anything inferred from the text. ``components`` is a declared
    composition for a compound ingredient (a sauce whose recipe we hold): when
    present, the parent's own text no longer triggers an opacity ``unknown``,
    because the composition IS the answer.
    """

    text: str
    declared_contains: tuple[str, ...] = ()
    declared_may_contain: tuple[str, ...] = ()
    components: tuple["IngredientRef", ...] = ()
    optional: bool = False
    provenance: Provenance | None = None


@dataclass(frozen=True)
class SensitivityProfile:
    """What this person avoids, and how hard.

    The default policy is ``STRICT`` because the fail-closed direction is the
    only defensible default for a profile that exists to avoid an allergen.
    """

    allergens: tuple[str, ...] = US_MAJOR_ALLERGENS
    custom_exclusions: tuple[str, ...] = ()
    policy: AvoidancePolicy = AvoidancePolicy.STRICT

    @classmethod
    def us_major_allergens(
        cls, policy: AvoidancePolicy = AvoidancePolicy.STRICT
    ) -> "SensitivityProfile":
        return cls(allergens=US_MAJOR_ALLERGENS, policy=policy)


# --- outputs -----------------------------------------------------------------

#: An ingredient line is the user's own text, and an explanation may be shown,
#: logged or read aloud: quote this much of it, on one line.
_MAX_QUOTE = 80
#: How many pieces of evidence an explanation spells out before counting.
_MAX_REASONS = 3


def quoted(text: str) -> str:
    """``text`` on one line, without control characters, and not too long."""
    plain = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return plain if len(plain) <= _MAX_QUOTE else plain[:_MAX_QUOTE - 1] + "…"


def explained(label: str, state, evidence, limit: int = _MAX_REASONS) -> str:
    """"Peanuts: contains. The ingredient "satay" contains peanut." The full
    list, with notes, rule ids and versions, is ``evidence``."""
    head = f"{label}: {state}"
    if state.value.startswith("no_"):   # nothing decided it: that is the answer
        return head
    why = list(dict.fromkeys(e.finding() for e in evidence if e.contributes is state))
    if not why:
        return head
    sentences = [w[0].upper() + w[1:] for w in why[:limit]]
    if len(why) > limit:
        sentences.append(f"And {len(why) - limit} more")
    return ". ".join([head, *sentences]) + "."


@dataclass(frozen=True)
class Evidence:
    """Why a verdict says what it says. Always present, always specific."""

    ingredient: str
    matched_term: str
    rule_id: str
    rule_version: str
    match_kind: str
    contributes: AllergenState
    note: str = ""
    provenance: Provenance | None = None

    def describe(self) -> str:
        """One plain sentence a screen reader can read aloud cleanly.

        The machine trail (rule_id, rule_version, match_kind, provenance)
        stays in the data fields; this is the human half of the same
        evidence. A ruleset note folds in plainly when there is one.
        """
        body = self.finding()
        return f"{body}. {self.note}" if self.note else body

    def finding(self) -> str:
        """Which ingredient, which term and what it means, without the note."""
        where = (f'the ingredient "{quoted(self.ingredient)}"'
                 if self.ingredient else "the recipe")
        term = quoted(self.matched_term)
        if self.contributes is AllergenState.CONTAINS:
            body = (f"{where} contains {term}" if term
                    else f"{where} contains the allergen")
        elif self.contributes is AllergenState.MAY_CONTAIN:
            body = (f"{where} may contain {term}" if term
                    else f"{where} may contain the allergen")
        elif self.contributes is AllergenState.UNKNOWN:
            body = f"{where} could not be screened"
        else:  # NO_KNOWN_INGREDIENT_IDENTIFIED — the coverage record
            body = f"{where} shows no known ingredient identified"
        return body


@dataclass(frozen=True)
class AllergenVerdict:
    """One allergen's state for one recipe, with its evidence.

    Has no truth value. The only boolean is :meth:`permitted_under`, and its
    ``policy`` argument has no default.
    """

    allergen: str
    label: str
    state: AllergenState
    evidence: tuple[Evidence, ...]
    ruleset_version: str

    def __post_init__(self) -> None:
        if not self.evidence:
            raise ValueError(
                f"verdict for {self.allergen!r} has no evidence; a "
                "classification without an evidence trail is a bug"
            )

    def __bool__(self) -> bool:
        raise TypeError(
            _NO_TRUTH_VALUE.format(cls="AllergenVerdict", method="permitted_under")
        )

    def permitted_under(self, policy: AvoidancePolicy) -> bool:
        """Whether this state is acceptable under ``policy``.

        ``policy`` is required. Under ``STRICT`` this is False for
        ``CONTAINS``, ``MAY_CONTAIN`` and ``UNKNOWN``.
        """
        if not isinstance(policy, AvoidancePolicy):
            raise TypeError(
                "policy must be an AvoidancePolicy, not "
                f"{type(policy).__name__} — there is no default on purpose"
            )
        return self.state not in _EXCLUDED_UNDER[policy]

    @property
    def needs_review(self) -> bool:
        """True when the state is anything other than positive or negative."""
        return self.state in (AllergenState.MAY_CONTAIN, AllergenState.UNKNOWN)

    def explain(self) -> str:
        """The label, the state, and which ingredient and term decided it."""
        return explained(self.label, self.state, self.evidence)

    def __str__(self) -> str:  # pragma: no cover - human-facing only
        return f"{self.label}: {self.state}"


@dataclass(frozen=True)
class IngredientCoverage:
    """What the engine understood about one ingredient line."""

    ingredient: str
    recognised: tuple[str, ...]
    unscreened: tuple[str, ...]  # reasons; empty means fully screened

    @property
    def fully_screened(self) -> bool:
        return not self.unscreened


@dataclass(frozen=True)
class ScreeningDecision:
    """A boolean you can only obtain by naming a policy."""

    policy: AvoidancePolicy
    allowed: bool
    blocking: tuple[AllergenVerdict, ...]
    flagged: tuple[AllergenVerdict, ...]
    ruleset_version: str

    def __post_init__(self) -> None:
        if self.allowed != (not self.blocking):
            raise ValueError("decision.allowed disagrees with decision.blocking")

    def __bool__(self) -> bool:
        return self.allowed

    def reasons(self) -> tuple[str, ...]:
        """Each blocking verdict, with the first ingredient that decided it."""
        return tuple(explained(v.label, v.state, v.evidence, limit=1)
                     for v in self.blocking)


@dataclass(frozen=True)
class AllergenScreening:
    """Every requested allergen's verdict for one recipe.

    Has no truth value; call :meth:`decide` with a policy.
    """

    verdicts: tuple[AllergenVerdict, ...]
    coverage: tuple[IngredientCoverage, ...]
    ruleset_version: str
    profile: SensitivityProfile

    def __bool__(self) -> bool:
        raise TypeError(_NO_TRUTH_VALUE.format(cls="AllergenScreening", method="decide"))

    def verdict(self, allergen: str) -> AllergenVerdict:
        key = resolve_allergen_key(allergen) if CUSTOM_PREFIX not in allergen else allergen
        for v in self.verdicts:
            if v.allergen in (allergen, key):
                return v
        raise KeyError(f"{allergen!r} was not screened; screened: "
                       f"{[v.allergen for v in self.verdicts]}")

    def decide(self, policy: AvoidancePolicy) -> ScreeningDecision:
        """Apply ``policy`` to every verdict. ``policy`` is required."""
        if not isinstance(policy, AvoidancePolicy):
            raise TypeError(
                "policy must be an AvoidancePolicy, not "
                f"{type(policy).__name__} — there is no default on purpose"
            )
        blocking = tuple(v for v in self.verdicts if not v.permitted_under(policy))
        flagged = tuple(
            v for v in self.verdicts if v.needs_review and v not in blocking
        )
        return ScreeningDecision(
            policy=policy,
            allowed=not blocking,
            blocking=blocking,
            flagged=flagged,
            ruleset_version=self.ruleset_version,
        )

    @property
    def fully_screened(self) -> bool:
        return all(c.fully_screened for c in self.coverage)

    def explain(self) -> str:
        return "\n".join(v.explain() for v in self.verdicts)


# --- the engine --------------------------------------------------------------

@dataclass
class _Scan:
    label: str
    matched: dict[str, list[Evidence]] = field(default_factory=dict)
    recognised: list[str] = field(default_factory=list)
    unscreened: list[str] = field(default_factory=list)

    def add(self, allergen: str, ev: Evidence) -> None:
        self.matched.setdefault(allergen, []).append(ev)


def _provenance(ruleset: AllergenRuleset, rule_id: str, kind: str) -> Provenance:
    return Provenance(
        source=ruleset.source,
        source_id=bounded_ref(rule_id, "rule"),
        retrieved=ruleset.retrieved,
        method="declared" if kind in _DECLARED_KINDS else "inferred",
        version=ruleset.version,
        confidence=_CONFIDENCE.get(kind, 0.5),
        license=ruleset.license,
    )


def _evidence(
    ruleset: AllergenRuleset,
    *,
    ingredient: str,
    matched_term: str,
    allergen: str,
    kind: str,
    state: AllergenState,
    note: str = "",
) -> Evidence:
    rule_id = f"{allergen}.{kind}" + (f".{matched_term}" if matched_term else "")
    return Evidence(
        ingredient=ingredient,
        matched_term=matched_term,
        rule_id=rule_id,
        rule_version=ruleset.version,
        match_kind=kind,
        contributes=state,
        note=note,
        provenance=_provenance(ruleset, rule_id, kind),
    )


def _split_precaution(normalized: str, markers: Sequence[str]) -> tuple[str, str]:
    """``(main, precautionary)`` — everything from the first marker onwards is
    a precautionary statement and can only ever yield ``may_contain``."""
    cut = None
    for marker in markers:
        found = normalized.find(normalize_text(marker))
        if found >= 0 and (cut is None or found < cut):
            cut = found
    if cut is None:
        return normalized, ""
    return normalized[:cut].strip(), normalized[cut:].strip()


@dataclass(frozen=True)
class _Claim:
    note: str
    word: str = ""             # what it says it is free of, as a token
    at: tuple[int, ...] = ()   # where the text says so

    def covers(self, match: PhraseMatch, hit: PhraseHit) -> bool:
        """Whether the claim is about this match. Not when the match is the food
        itself: "egg free eggs" are eggs, and lactose free milk is milk."""
        if not self.word or (match.length == 1 and match.start in self.at):
            return True
        if self.word == "lactose" or (self.word == "allergen" and hit.kind == "canonical"):
            return False
        return self.word not in tokenize(match.phrase)


#: Where one part of a name ends: "eggs, free range" is not "egg-free".
_PART_RE = re.compile(r"[,;:()\[\]|/\n]|\s[-\u2010-\u2015]+\s")


def _free_from_claims(
    text: str, tokens: Sequence[str], ruleset: AllergenRuleset
) -> dict[str, list[_Claim]]:
    """The claims the ingredient's own text makes, by allergen key.

    A claim NEVER clears an allergen; it downgrades an inferred ``contains`` to
    ``may_contain``, because we have read a claim, not verified a label.
    """
    claims: dict[str, list[_Claim]] = {}
    parts = [tokenize(part) for part in _PART_RE.split(text)]
    together = {pair for part in parts for pair in zip(part, part[1:])}
    folded = {k: tokenize(k) for k in ruleset.free_from}
    said: dict[str, list[int]] = {}
    for i, token in enumerate(tokens[:-1]):
        if (tokens[i + 1] == "free" and (token, "free") in together
                and tokens[i + 2:i + 3] not in {(w,) for w in text_v1.NOT_FREE_OF}):
            said.setdefault(token, []).append(i)
    for claim, key_tokens in folded.items():
        if key_tokens and key_tokens[-1] in said:
            word = key_tokens[-1]
            for allergen in ruleset.free_from[claim]:
                claims.setdefault(allergen, []).append(
                    _Claim(f"declared {claim}-free", word, tuple(said[word])))
    if "vegan" in tokens:
        for allergen in ruleset.vegan_claim_allergens:
            claims.setdefault(allergen, []).append(_Claim("declared vegan"))
    return claims


def _unread(text: str) -> str:
    """Why part of the text could not be read, or "". The screen reads Latin
    letters; any other, and half a character, is a word it did not see."""
    folded = unicodedata.normalize("NFKD", text)
    if any(c == "\ufffd" or unicodedata.category(c) == "Cs"
           or (unicodedata.category(c)[0] in "LN" and not c.isascii()) for c in folded):
        return "unrecognised: characters that cannot be read"
    if any(lo <= ord(c) <= hi for c in text for lo, hi in text_v1.FOOD_EMOJI):
        return "unrecognised: a picture of a food"
    return ""


def _scan_ingredient(
    ing: IngredientRef,
    ruleset: AllergenRuleset,
    path: str = "",
) -> list[_Scan]:
    """One ``_Scan`` per screened line (a compound yields its components too)."""
    label = f"{path} → {ing.text}" if path else ing.text
    scan, also = _scan_text(ing, ruleset, label)
    for how, why in also.items():
        other, _ = _scan_text(ing, ruleset, label, how)
        if set(other.matched) - set(scan.matched):
            scan.unscreened.append(why)
        if how == OTHER:
            # What dried banana may hold, dried banana bread may hold.
            for allergen, evidence in other.matched.items():
                for ev in evidence:
                    if ev.contributes is AllergenState.MAY_CONTAIN and allergen not in scan.matched:
                        scan.add(allergen, ev)
        scan.unscreened += [r for r in other.unscreened if r not in scan.unscreened]
    scans = [scan]
    for component in ing.components:
        scans.extend(_scan_ingredient(component, ruleset, path=label))
    return scans


def _scan_text(
    ing: IngredientRef, ruleset: AllergenRuleset, label: str, how: str = "",
) -> tuple[_Scan, dict[str, str]]:
    """The line's own text read one way, and why another may be right: see
    :func:`read_names`."""
    scan = _Scan(label=label)
    index, max_words = _index_for(ruleset)

    def record(allergen: str, term: str, kind: str, state: AllergenState, note: str = "") -> None:
        scan.add(allergen, _evidence(
            ruleset, ingredient=label, matched_term=term, allergen=allergen,
            kind=kind, state=state, note=note,
        ))

    main, precaution = _split_precaution(
        " ".join(words_of(ing.text, how)),
        ruleset.precaution_markers)
    main_tokens = tuple(_singularize(w) for w in main.split() if w)
    precaution_tokens = tuple(_singularize(w) for w in precaution.split() if w)

    claims = _free_from_claims(ing.text, main_tokens, ruleset)

    matches, also = read_names(ing.text, tuple(main.split()), index, max_words, how)
    read = {i for m in matches for i in range(m.start, m.start + m.length)}
    matches = _foods(matches)
    breaks = set() if how == APART else _breaks(ing.text)
    opaque_hit = ""
    heading = _heading(ing.text, main_tokens, matches, ruleset)
    for match in matches:
        scan.recognised.append(match.phrase)
        if not ing.components:
            opaque_hit = opaque_hit or match.value.unscreened  # type: ignore[attr-defined]
        for hit in match.value.hits:  # type: ignore[attr-defined]
            assert isinstance(hit, PhraseHit)
            if match is heading and hit.state == "may_contain":
                continue
            state = (
                AllergenState.CONTAINS if hit.state == "contains"
                else AllergenState.MAY_CONTAIN
            )
            note = hit.note
            kind = hit.kind
            claim = next((c for c in claims.get(hit.allergen, ())
                          if c.covers(match, hit)), None)
            if claim and state is AllergenState.CONTAINS:
                state = AllergenState.MAY_CONTAIN
                kind = "declared_free_from"
                note = f"{claim.note}; claim not verified" + (f" — {note}" if note else "")
            record(hit.allergen, match.phrase, kind, state, note)

    # Precautionary segment: matches here can only be `may_contain`.
    if precaution_tokens:
        prec_matches, more = read_names(
            ing.text, tuple(precaution.split()), index, max_words, how, len(main_tokens))
        prec_matches = _foods(prec_matches)
        also = {**more, **also}
        for match in prec_matches:
            scan.recognised.append(match.phrase)
            for hit in match.value.hits:  # type: ignore[attr-defined]
                record(
                    hit.allergen, match.phrase, "precautionary_statement",
                    AllergenState.MAY_CONTAIN,
                    "stated as a precautionary warning on the ingredient",
                )

    # Label declarations outrank everything inferred, and are never downgraded.
    for name in ing.declared_contains:
        key = resolve_allergen_key(name, ruleset)
        record(key, name, "declared_label", AllergenState.CONTAINS,
               "declared on the ingredient's own label")
    for name in ing.declared_may_contain:
        key = resolve_allergen_key(name, ruleset)
        record(key, name, "may_contain_label", AllergenState.MAY_CONTAIN,
               "precautionary declaration on the ingredient's own label")

    # What we could not screen. Both halves matter: an opaque composite whose
    # head word we recognise ("secret sauce") is no more screened than text we
    # did not recognise at all.
    # Of a fish they are fish; "turkey, trimmings" are the rest of the dinner.
    read |= {m.start + m.length for m in matches
             if main_tokens[m.start + m.length:][:1] == ("trimming",)
             and m.start + m.length not in breaks
             and any(h.allergen == "fish" for h in m.value.hits)}  # type: ignore[attr-defined]
    unrecognised = tuple(
        t for i, t in enumerate(main_tokens)
        if i not in read and t != BREAK
        and t not in _folded(ruleset.stop_words) and not _NUMERIC_RE.match(t)
    )
    form = "" if ing.components else (
        _names_a_form(main_tokens, matches, ruleset)
        or _ends_in_a_form(tuple(w for w in main.split() if w), matches, ruleset)
        or _changes_the_food(main_tokens, matches, breaks, index, ruleset))
    if form and not opaque_hit:
        opaque_hit = f"{form!r} can add ingredients the name does not say"
    if not opaque_hit and not ing.components and _names_a_dish(matches, ruleset):
        opaque_hit = "a dish named by some of what is in it"
    if opaque_hit:
        scan.unscreened.append(opaque_hit)
    if unrecognised and not ing.components:
        scan.unscreened.append(
            "unrecognised: " + ", ".join(sorted(set(unrecognised)))
        )

    unread = _unread(ing.text) if not ing.components else ""
    if unread:
        scan.unscreened.append(unread)
    elif ing.text.strip() and not scan.recognised and not unrecognised and not ing.components:
        scan.unscreened.append("unrecognised: no food is named")

    # An optional ingredient can be left out, so positive evidence becomes
    # precautionary — but never a clearance, so `unknown` stays `unknown`.
    if ing.optional:
        for allergen, evidence in scan.matched.items():
            downgraded = []
            for ev in evidence:
                if ev.contributes is AllergenState.CONTAINS:
                    downgraded.append(_evidence(
                        ruleset, ingredient=label, matched_term=ev.matched_term,
                        allergen=allergen, kind="optional_ingredient",
                        state=AllergenState.MAY_CONTAIN,
                        note=f"ingredient is optional; would otherwise be "
                             f"'contains' via {ev.match_kind}",
                    ))
                else:
                    downgraded.append(ev)
            scan.matched[allergen] = downgraded

    return scan, also


def _contributing(ruleset: AllergenRuleset, key: str) -> tuple[str, ...]:
    """``key`` plus every allergen that implies it (wheat implies gluten)."""
    extra = tuple(k for k, implied in ruleset.implies.items() if key in implied)
    return (key, *extra)


def screen(
    ingredients: Iterable[IngredientRef | str],
    profile: SensitivityProfile | None = None,
    *,
    ruleset_version: str | None = None,
) -> AllergenScreening:
    """Screen ``ingredients`` against ``profile``.

    Returns an :class:`AllergenScreening`, which has no truth value. To get a
    boolean, call :meth:`AllergenScreening.decide` with an explicit
    :class:`AvoidancePolicy`.
    """
    prof = profile or SensitivityProfile.us_major_allergens()
    ruleset = allergen_ruleset(ruleset_version)
    if prof.custom_exclusions:
        ruleset = ruleset.with_custom_exclusions(prof.custom_exclusions)

    refs = [
        IngredientRef(text=i) if isinstance(i, str) else i for i in ingredients
    ]
    scans: list[_Scan] = []
    for ref in refs:
        scans.extend(_scan_ingredient(ref, ruleset))

    keys: list[str] = []
    for name in prof.allergens:
        key = resolve_allergen_key(name, ruleset)
        if key not in keys:
            keys.append(key)
    for term in prof.custom_exclusions:
        key = CUSTOM_PREFIX + term.strip().lower()
        if key in ruleset.labels and key not in keys:
            keys.append(key)

    verdicts = []
    for key in keys:
        contributing = _contributing(ruleset, key)
        evidence: list[Evidence] = []
        for scan in scans:
            found = [ev for a in contributing for ev in scan.matched.get(a, [])]
            evidence.extend(found)
            if scan.unscreened and not found:
                # This line could not be screened and produced nothing for this
                # allergen — which is `unknown`, not "nothing found".
                for reason in scan.unscreened:
                    evidence.append(_evidence(
                        ruleset, ingredient=scan.label, matched_term="",
                        allergen=key,
                        kind=("unrecognised_text" if reason.startswith("unrecognised")
                              else "opaque_composite"),
                        state=AllergenState.UNKNOWN, note=reason,
                    ))
        if evidence:
            state = max(
                (ev.contributes for ev in evidence), key=lambda s: _PRECEDENCE[s]
            )
        else:
            state = AllergenState.NO_KNOWN_INGREDIENT_IDENTIFIED
            evidence = [_evidence(
                ruleset, ingredient="", matched_term="", allergen=key,
                kind="coverage", state=state,
                note=(
                    f"{len(scans)} ingredient line(s) screened against "
                    f"{ruleset.version}; every line was recognised and none "
                    f"matched a {ruleset.label(key)} rule. This is not a "
                    "safety claim — it is bounded by the rule data."
                ),
            )]
        verdicts.append(AllergenVerdict(
            allergen=key,
            label=ruleset.label(key),
            state=state,
            evidence=tuple(evidence),
            ruleset_version=ruleset.version,
        ))

    coverage = tuple(
        IngredientCoverage(
            ingredient=s.label,
            recognised=tuple(s.recognised),
            unscreened=tuple(s.unscreened),
        )
        for s in scans
    )
    return AllergenScreening(
        verdicts=tuple(verdicts),
        coverage=coverage,
        ruleset_version=ruleset.version,
        profile=prof,
    )


def screen_text(
    text: str,
    profile: SensitivityProfile | None = None,
    *,
    ruleset_version: str | None = None,
) -> AllergenScreening:
    """Screen a single ingredient line. Convenience over :func:`screen`."""
    return screen([IngredientRef(text=text)], profile,
                  ruleset_version=ruleset_version)
