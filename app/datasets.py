"""Reference data: the record types, the one storage format, and the lookups.

There is exactly ONE ``Dataset`` in foodcore, and it is this one. For a while
there were two — an in-memory one built by the USDA adapter and a SQLite one
behind the public API — with two parsers of the same five upstream CSVs and two
unit vocabularies. Nothing had integrated against either yet, so they were
collapsed here rather than left to drift (see ``sources/usda.py``). The split
that remains is by RESPONSIBILITY, not by storage:

* ``units.py``        the spelling vocabulary, shared by all of the below;
* ``sources/*.py``    parse ONE provider's export into the records below;
* this module         the records, the file format, and reading it back.

Why SQLite, and why a file at all
---------------------------------
The reference data we care about (USDA portion weights, per-100 g nutrients) is
tens of megabytes of mostly-cold rows that are queried by key. Options were:

* **JSON/CSV in memory** — simple, but a full USDA portions+nutrients load is
  hundreds of MB resident in every gunicorn worker of every host app. Rejected.
* **A database server** — a second deployment for the user to install, which is
  exactly what this package was turned into a library to avoid. Rejected.
* **One SQLite file** — random access by key without loading the dataset,
  one file the host can place in its own data dir and back up with everything
  else, and ``sqlite3`` is in the **standard library**, so it costs zero
  dependencies. Chosen.

Where the file comes from, in order:

1. the path passed to ``load_dataset(path)`` — a host app that knows its own
   data dir should always use this;
2. ``$FOODCORE_DATASET`` — for a host that configures by environment;
3. the **bundled minimal fallback**, so ``import foodcore`` and a test suite
   work with no setup at all.

The bundled fallback contains only definitional facts (unit identities and the
density of water), labelled ``source="internal"``, ``method="inferred"``. It
contains **no USDA or Open Food Facts data**: shipping a handful of
remembered-looking nutrient numbers under a ``measured``/``CC0-1.0`` label
would be fabricated provenance, which is the one thing this package is built to
make impossible. ``Dataset.is_minimal`` is True for it so a host can tell the
user their reference data has not been imported yet.

The bulk dataset is NEVER committed: it is built on the host with
``python3 -m foodcore.cli build-usda`` (see ``cli.py``).

A dataset VERSION is a file, not a row
--------------------------------------
``build_dataset`` writes to a temporary path and renames, so a build either
replaces the dataset atomically or leaves it untouched; a host that wants to
keep the previous snapshot keeps the previous file. Rebuilding from the same
export yields a byte-identical file, which is what makes "re-import changes
nothing" checkable rather than asserted. Several provider snapshots can coexist
inside one file — the ``source`` table is keyed ``(provider, dataset_version)``
— and every value's provenance names the one it came from.
"""
from __future__ import annotations

import functools
import itertools
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, NamedTuple, Sequence

from .provenance import (
    Outcome,
    Provenance,
    ReaskOption,
    Resolved,
    Unresolved,
    bounded_ref,
)
from .registry import SourceRecord
from .rules.household_v1 import (
    AS_IS,
    free_from,
    household_note,
    household_source_id,
    is_other_milk,
    is_usual_meaning,
    name_choices,
    plant_dairy,
    refused_name,
    usda_wording,
    usual_state_note,
    wording_note,
)
from .rules.household_v1 import CONFIDENCE as AS_IS_CONFIDENCE
from .units import SCALE_VOLUMES, VOLUME_ML, measure_key, normalise, tokenise

#: Set by a host app that configures through the environment. Checked only when
#: no explicit path is given — never as a default location.
DATASET_ENV_VAR = "FOODCORE_DATASET"

_BUNDLED_RESOURCE = "bundled.json"

# Bumped when the table layout below OR THE VOCABULARY STORED IN IT changes
# incompatibly. A Dataset refuses to open a file built for a DIFFERENT schema
# rather than silently mis-reading it.
# 2: portions gained size/qualifier/amount/seq_num/raw_text and foods gained a
#    token index, so one food can publish "cup, chopped" and "cup, sliced"
#    without them colliding on one primary key.
# 3: the nutrient vocabulary became `nutrition.NUTRIENTS`' ids (energy->calories,
#    carbohydrate->carbs, fat_total->fat, fat_saturated->saturated_fat,
#    sugars->sugar).
#
#    A rename is why "the vocabulary counts as the schema" is in this comment.
#    The table LAYOUT is untouched, so a v2 file opens, queries and reads
#    perfectly — and answers `Unresolved(reason="no_nutrient_data")` for every
#    nutrient, with a curated message that sends the operator off to import a
#    different dataset or pick a closer match. That is the exact
#    indistinguishable-from-no-data failure this vocabulary change exists to
#    remove, one layer down, and both host apps build their own file from an FDC
#    export and pin foodcore by SHA — so moving the SHA without rebuilding is
#    the normal way to hit it, not an exotic one. A stored key the reader cannot
#    name is a schema break whatever the columns say.
# 4: the matcher folds Unicode. Foods gained `name_norm` — normalise(name), the
#    needle side of the search LIKE path — and the token index is now built
#    from normalised names, so a stored 'CRÈME' is found by 'creme'. The
#    derived columns are computed by ONE function pair (_match_tokens /
#    normalise); a schema-3 file's index and raw name predate that pairing,
#    so accent-folded queries would silently miss them. Refused, not
#    mis-read: rebuild with `python3 -m foodcore.cli build-usda`.
#
# This is the single declaration: foodcore.DATASET_SCHEMA_VERSION is derived
# from here, so a bump changes this literal alone (the ledger test in
# tests/test_datasets.py proves the two stay coherent).
SCHEMA_VERSION = 4

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE source (
    provider        TEXT NOT NULL,
    dataset_version TEXT NOT NULL,
    retrieved_at    TEXT NOT NULL,
    license         TEXT NOT NULL,
    record_count    INTEGER NOT NULL DEFAULT 0,
    notes           TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (provider, dataset_version)
);

CREATE TABLE food (
    key       TEXT PRIMARY KEY,   -- "<provider>:<source_id>", stable across builds
    name      TEXT NOT NULL,
    provider  TEXT NOT NULL,
    source_id TEXT NOT NULL,
    data_type TEXT NOT NULL DEFAULT '',
    -- Search PREFILTER only, never the decision: the singularised tokens of
    -- the NORMALISED `name` (see `_match_tokens`), space-padded so LIKE
    -- '% tok %' narrows on whole tokens rather than substrings. Correctness
    -- comes from the Python re-check in resolve_food, which is why the
    -- padding can be removed without changing any answer (only the number
    -- of rows examined).
    -- HONEST LIMITATION: a leading wildcard means NO index applies, so this is
    -- a full scan — measured at ~3.5 s for a common token on a 200k-row export.
    -- It is fast enough for the SR-Legacy/Foundation subset these apps import
    -- and too slow for a full branded export; an FTS side-table is the fix when
    -- that day comes. Do not claim this avoids reading the table.
    tokens    TEXT NOT NULL DEFAULT '',
    -- Normalised name for the search LIKE path: `units.normalise(name)` —
    -- NFKD, combining marks dropped, casefolded, whitespace collapsed. The
    -- query is normalised the same way before the LIKE, because SQLite's
    -- lower() folds ASCII only and a stored 'CRÈME' would be invisible to a
    -- lower-case query. Derived at build, never caller-supplied, exactly
    -- like `tokens`. Display always uses `name`; this column decides.
    name_norm TEXT NOT NULL DEFAULT ''
);
CREATE INDEX food_name ON food (name);
CREATE INDEX food_source ON food (provider, source_id);

CREATE TABLE portion (
    food_key   TEXT NOT NULL REFERENCES food (key),
    measure    TEXT NOT NULL,     -- canonical unit: "cup", "tbsp", "slice"
    -- A size word ("medium") and a preparation qualifier ("chopped") are part
    -- of WHICH measurement this is, so they are part of the key. Flattening
    -- them into `measure` is what made onion's "cup, chopped" (160 g) and
    -- "cup, sliced" (115 g) overwrite each other, turning a refusal into a
    -- silent 39% error.
    size       TEXT NOT NULL DEFAULT '',
    qualifier  TEXT NOT NULL DEFAULT '',
    amount     REAL NOT NULL DEFAULT 1.0,   -- upstream's "3 cloves = 9 g" -> 3
    grams      REAL NOT NULL,               -- for `amount` of the measure
    seq_num    INTEGER,                     -- upstream display order; tie-break
    raw_text   TEXT NOT NULL DEFAULT '',    -- the modifier as published
    method     TEXT NOT NULL,
    confidence REAL NOT NULL,
    source_id  TEXT NOT NULL,
    PRIMARY KEY (food_key, measure, size, qualifier, source_id)
);
CREATE INDEX portion_lookup ON portion (food_key, measure);

CREATE TABLE nutrient (
    food_key   TEXT NOT NULL REFERENCES food (key),
    nutrient   TEXT NOT NULL,     -- "calories", "protein", "fat", …
    per_100g   REAL NOT NULL,
    unit       TEXT NOT NULL,     -- "kcal", "g", "mg"
    method     TEXT NOT NULL,
    confidence REAL NOT NULL,
    source_id  TEXT NOT NULL,
    PRIMARY KEY (food_key, nutrient)
);
"""


class DatasetError(Exception):
    """The dataset file is missing, unreadable, or of an unusable schema.

    A *curated* message: it names the path and the schema version, never the
    underlying driver text.
    """


# --------------------------------------------------------------------------
# The structure contract: the layout _SCHEMA declares, checked at construction
# --------------------------------------------------------------------------

class Finding(NamedTuple):
    """One conformance violation: which rule fired, and why.

    ``detail`` is ONE host-readable line — never raw sqlite3 driver text: no
    exception repr, no driver message, not even the exception type name. A
    host app may print or log these verbatim.
    """

    rule_id: str
    detail: str


def _table_layout(conn: sqlite3.Connection) -> dict[str, tuple[str, ...]]:
    """``{table: column names}`` read from an open connection — metadata only.

    ``sqlite_master`` and ``PRAGMA table_info`` and nothing else: no row is
    scanned, so the cost is the same on the bundled 3-row file and on a
    300k-row export. Names beginning ``sqlite_`` are SQLite's own internals
    and are excluded. INDEXES are deliberately NOT part of the contract:
    they are performance artifacts, and every query in this module stays
    correct without them.
    """
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT GLOB 'sqlite[_]*'"
    )]
    layout: dict[str, tuple[str, ...]] = {}
    for name in tables:
        # The name is quoted as an identifier, with any embedded double-quote
        # doubled, so a table name from a drifted file cannot break the
        # PRAGMA's syntax — a drifted file is exactly where names get weird.
        quoted = name.replace('"', '""')
        layout[name] = tuple(
            row[1] for row in conn.execute(f'PRAGMA table_info("{quoted}")')
        )
    return layout


@functools.cache
def _expected_layout() -> dict[str, tuple[str, ...]]:
    """The layout ``_SCHEMA`` declares — derived, never restated.

    The DDL is the single source of truth: this executes it into a throwaway
    in-memory database and reads the result back through the same
    ``_table_layout`` used on real files, so there is no second hand-written
    layout declaration that could drift from the first. Cached because the
    construction gate runs on every ``Dataset`` and the DDL is constant for
    the life of the process.
    """
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(_SCHEMA)
        return _table_layout(conn)
    finally:
        conn.close()


def _structure_findings(conn: sqlite3.Connection) -> list[Finding]:
    """Every way ``conn``'s layout has drifted from ``_SCHEMA``, one each.

    Compared per table by SET: a missing table, an extra table, a missing
    column, an extra column. Column ORDER is not a violation — every query
    in this module names its columns, so reordering them changes no answer.
    """
    expected = _expected_layout()
    actual = _table_layout(conn)
    findings: list[Finding] = []
    for table in sorted(set(expected) - set(actual)):
        findings.append(Finding("structure", f"table {table!r} is missing"))
    for table in sorted(set(actual) - set(expected)):
        findings.append(Finding("structure", f"table {table!r} is extra"))
    for table in sorted(set(expected) & set(actual)):
        want = expected[table]
        have = set(actual[table])
        for column in want:
            if column not in have:
                findings.append(Finding(
                    "structure",
                    f"table {table!r} is missing column {column!r}",
                ))
        for column in actual[table]:
            if column not in want:
                findings.append(Finding(
                    "structure",
                    f"table {table!r} has extra column {column!r}",
                ))
    return findings


#: How many discrepancies a construction-time refusal lists before pointing
#: at the rest: a drifted file can have dozens, and the operator needs the
#: shape of the problem, not an exhaustive census of it.
_MAX_LISTED_FINDINGS = 5


# --------------------------------------------------------------------------
# The records
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FoodRow:
    """A food as the dataset knows it, WITHOUT its measurements.

    What ``search_foods`` returns. Deliberately not a thinned-out
    ``FoodRecord``: a record whose ``portions`` is empty says "this food
    publishes no portions", and a candidate list must not say that about every
    candidate. If you need the measurements, ask for ``food_record(key)``.
    """

    key: str
    name: str
    provider: str
    source_id: str


#: Qualifiers of a volume row that name the pack or the shape it was sold in.
#: Read from all 141 the dataset has: "tsp or 1 packet" (prepared mustard),
#: "cup BB's" (the round Butterfinger) and "pint as purchased, yields" (berries).
_NOT_A_PREPARATION = frozenset({"packet", "bb's", "as purchased yields"})

#: "portion, amount to make 1/2 cup": the dry mix for half a cup of dessert, so
#: not the weight of a cup of anything. Never a choice for "which cup?".
_NOT_THIS_MEASURE = "portion amount to make"


@dataclass(frozen=True)
class Portion:
    """One measured household portion. ``grams_per_unit`` is the useful bit."""

    food_key: str
    measure: str
    size: str | None
    qualifier: str
    amount: float
    gram_weight: float
    method: str = "measured"
    confidence: float = 0.95
    source_id: str = ""
    seq_num: int | None = None
    #: The modifier exactly as the provider published it, for display and audit.
    raw_text: str = ""

    @property
    def grams_per_unit(self) -> float:
        """Divide by `amount`: upstream's '3 cloves = 9 g' is 3 g per clove."""
        return self.gram_weight / self.amount if self.amount else 0.0

    @property
    def preparation(self) -> str:
        """``qualifier``, or "" when USDA's words describe no preparation:
        "tsp or 1 packet" is a teaspoon."""
        plain = self.measure in VOLUME_ML and self.qualifier in _NOT_A_PREPARATION
        return "" if plain else self.qualifier


#: States that must never be collapsed into one another. Spec FR-01's regression
#: list names "1 cup rice" raw vs cooked explicitly: 185 g vs 158 g in the real
#: data, a 17% error if they merge.
STATES = ("raw", "cooked", "dry", "canned", "frozen", "dried", "toasted", "boiled")


def only_as(description: str, measure: str, qualifiers: list[str]) -> str:
    """The sentence of a ``qualifier_required`` refusal, for every engine."""
    ask = ("confirm that is what you mean" if len(qualifiers) == 1
           else "these differ materially, so say which")
    return f'{description} publishes "{measure}" only as {", ".join(qualifiers)}; {ask}'


def assumed_ref(portion: Portion) -> str:
    """A row id that says which state was assumed, for ``Provenance.source_id``."""
    return f"{portion.source_id}?assumed={portion.qualifier}"


def _match_tokens(text: str) -> tuple[str, ...]:
    """The matcher's ONE tokenisation: ``tokenise(normalise(text))``.

    Every tokenisation in this module that feeds matching goes through here —
    the stored token index, ``FoodRecord.tokens``/``head``, and both of
    ``resolve_food``'s sides (query and candidate re-check) — so there is
    exactly one matching behaviour and the SQL prefilter can never disagree
    with the Python decision. ``normalise`` (units) accent-folds and
    casefolds first, so a stored 'CRÈME' is found by 'creme'; for pure-ASCII
    input this is identical to bare ``tokenise``. ``tokenise`` itself stays
    ASCII-only because unit parsing depends on it byte-identically.
    """
    return tokenise(normalise(text))


@dataclass(frozen=True)
class FoodRecord:
    """A food and its measurements. The thing the engines actually reason over.

    Produced two ways from the same definition: by a source adapter parsing an
    export (on the operator's machine) and by ``Dataset.food_record`` reading
    the built file (in a host app's request path). One definition is the point —
    when the parse and the read had separate record types, the parse knew about
    preparation qualifiers and the read did not.
    """

    key: str
    description: str
    provider: str
    source_id: str
    data_type: str = ""
    portions: tuple[Portion, ...] = ()
    #: foodcore nutrient key -> (amount per 100 g, unit). Loaded, not
    #: interpreted — nutrition arithmetic is a sibling module's job.
    nutrients: dict[str, tuple[float, str]] = field(default_factory=dict)

    @property
    def head(self) -> tuple[str, ...]:
        """Tokens before the first comma: USDA's head noun ('Wheat flour')."""
        return _match_tokens(self.description.split(",")[0])

    @property
    def tokens(self) -> tuple[str, ...]:
        return _match_tokens(self.description)

    @property
    def states(self) -> frozenset[str]:
        return frozenset(s for s in STATES if s in self.tokens)

    def portion(self, measure: str, size: str | None = None,
                *, qualifier: str | None = None) -> Portion | None:
        """Best portion for `measure` (+ `size` and `qualifier` when given), or None.

        By default **only UNQUALIFIED rows are eligible.** This is the
        refuse-rather-than-fabricate rule applied to portion selection, and it
        is not fussiness: onions publish "cup, chopped" 160 g and "cup, sliced"
        115 g and no plain cup, cream publishes "cup, whipped" 120 g and "cup,
        fluid" 238 g, and cheddar publishes shredded 113 g / diced 132 g /
        melted 244 g. Letting a bare "1 cup" pick whichever row sorts first is
        a silent 2x error, so a bare "1 cup onion" is treated as genuinely
        under-specified instead (see `qualified_portions`).

        The caller may also name the modifier: with `qualifier` given, only
        rows published with exactly that qualifier are eligible. The
        refuse-rather-than-guess rule still holds — the choice comes from the
        caller, not from row order — this just lets a refusal's published
        options be passed back through the same entry point.

        Ties break on seq_num then source_id, so the answer is stable across
        loads rather than dependent on row order.
        """
        if qualifier is None:
            same = [p for p in self.portions
                    if p.measure == measure and p.gram_weight > 0
                    and not p.preparation and p.size == size]
        else:
            same = [p for p in self.portions
                    if p.measure == measure and p.gram_weight > 0
                    and p.qualifier == qualifier and p.size == size]
        if not same:
            return None
        return sorted(same, key=lambda p: (p.seq_num if p.seq_num is not None else 9999,
                                           p.source_id))[0]

    def sized_portions(self, measure: str) -> tuple[Portion, ...]:
        return tuple(p for p in self.portions
                     if p.measure == measure and p.size is not None)

    def qualified_portions(self, measure: str) -> tuple[Portion, ...]:
        """Rows for `measure` that carry a preparation qualifier — the ones
        `portion()` deliberately refuses to choose between."""
        return tuple(p for p in self.portions
                     if p.measure == measure and p.preparation and p.size is None
                     and p.qualifier != _NOT_THIS_MEASURE)

    @property
    def as_is_state(self) -> str:
        """The state the food is in before a kitchen step: cream "fluid",
        powdered sugar "unsifted". "" for any food not in the reviewed
        ``AS_IS`` table."""
        entry = AS_IS.get(self.source_id) if self.provider == "usda" else None
        return entry[0] if entry else ""

    def as_is_portion(self, measure: str) -> Portion | None:
        """The row for `measure` in that state, or None."""
        state = self.as_is_state
        return self.portion(measure, qualifier=state) if state else None

    def volume_portion(self, near: str | None = None, *,
                       state: str = "") -> Portion | None:
        """The volume portion to derive a density from when the asked-for
        volume unit has no portion row of its own (2 litres of milk from the
        published quart): an unqualified one, or one published as ``state``.

        ``near`` is that unit. A spoon and a cup of one food pack differently
        (grated parmesan: 5 g a tablespoon, 100 g a cup, which is 25% denser),
        so a unit takes the row closest to it in size. Units read off a scale
        (``SCALE_VOLUMES``) keep the biggest row, as does passing no unit.
        """
        vols = [p for p in self.portions
                if p.measure in VOLUME_ML and p.size is None and p.gram_weight > 0
                and p.amount > 0 and p.preparation == state
                # A pint box of berries is heaped, so it is no measure of volume.
                and p.qualifier != "as purchased yields"]
        if not vols:
            return None

        def rank(p: Portion) -> tuple[float, float, str]:
            ml = VOLUME_ML[p.measure] * p.amount
            distance = (0.0 if near is None or near in SCALE_VOLUMES
                        else abs(math.log(ml / VOLUME_ML[near])))
            # Biggest measured volume = smallest relative measurement error.
            return (distance, -ml, p.source_id)

        return min(vols, key=rank)


@dataclass(frozen=True)
class FoodMatch:
    """Outcome of resolving a name. `confident` gates every write-ish use."""

    query: str
    confident: bool
    candidates: tuple[tuple[FoodRecord, int], ...]
    #: Why this food, when the choice is a cooking convention ("flour" means
    #: wheat flour) and not the food's own name. Empty for an ordinary match.
    #: The weight is still measured; only the identification is assumed.
    #: Set with ``confident=False`` when a stored product of that name could be
    #: something else ("rice" cooked, "oil" sunflower): the first candidate is
    #: the usual meaning in a recipe.
    convention: str = ""

    @property
    def food(self) -> FoodRecord | None:
        return self.candidates[0][0] if (self.confident and self.candidates) else None

    def describe(self, limit: int = 5) -> str:
        """The candidates as plain descriptions, for a host to show.

        Keys, states and scores stay in the data fields (``candidates``);
        no refusal detail embeds this string any more.
        """
        return "; ".join(rec.description for rec, _ in self.candidates[:limit])


#: Scores are by KIND of evidence with wide gaps, per the estate's resolution
#: rule: a stronger kind of match always beats a pile of weaker ones.
_SCORE_HEAD_EXACT = 100     # query IS the head noun ("butter" -> "Butter, salted")
_SCORE_HEAD_SUBSET = 70     # query inside the head ("butter" -> "Peanut butter, ...")
_SCORE_SEGMENTS = 70        # query is whole segments ("sesame oil" -> "Oil, sesame, ...")
_SCORE_HOUSEHOLD = 100      # a curated cooking word ("flour" -> white wheat flour)
_SCORE_ANYWHERE = 50        # query somewhere in the full description

#: Words that say a food has been turned into a different one. A row declaring
#: one the query never mentioned is not what was asked for, however well the
#: rest lines up: "napa cabbage" is not "Cabbage, napa, cooked", and "sliced
#: apples" is not "Apples, canned, sweetened, sliced". "dried" is absent on
#: purpose: USDA files a dried herb as "Spices, oregano, dried", and the bare
#: word means that one.
_TRANSFORMED = frozenset({"cooked", "pickled", "canned", "frozen"})

#: First segments that are a filing category rather than a food, as tokens. Any
#: OTHER first segment is the food itself, so a query that leaves it out is
#: asking for something else: "cooked honey" is not "Ham, honey, smoked, cooked".
_CATEGORIES = frozenset({
    ("spice",), ("nut",), ("seed",), ("cheese",), ("sauce",), ("soup",),
    ("beverage",), ("candy",), ("cereal",), ("leavening", "agent"), ("melon",),
})

#: USDA writes a name as segments: "Oil, sesame, salad or cooking", with
#: synonyms in brackets or either side of "or" ("Lettuce, cos or romaine").
_SEGMENT_RE = re.compile(r"[,()]|\bor\b")


#: Every column ``_record`` needs. One constant so a new column cannot be added
#: to the materialiser and forgotten in one of the three queries that feed it.
_FOOD_SELECT = "SELECT key, name, provider, source_id, data_type FROM food"

#: The narrower projection `FoodRow` needs. Separate constant, same reason:
#: adding a FoodRow field must not leave one of its two queries behind.
_FOOD_ROW_SELECT = "SELECT key, name, provider, source_id FROM food"

#: How many candidates a LOW match returns. The caller shows a human 3-5 of
#: them; materialising every food that merely contains the query tokens would
#: make a one-word query on a 300k-row export read the whole table.
_MAX_CANDIDATES = 10

#: Longer text is not the name of a food (USDA's longest is 134) and finds nothing,
#: before any work is done on it.
_MAX_FOOD_TEXT = 500


def _readable(text: str) -> bool:
    """False for text too long to be a name, or with a broken character in it:
    half of one, which SQLite cannot be asked about, or the mark left by one."""
    return len(text) <= _MAX_FOOD_TEXT and not any(
        "\ud800" <= c <= "\udfff" or c == "\ufffd" for c in text)


def _unasked_state(query: set[str], description: str) -> bool:
    """True when the row says it was transformed and the query did not."""
    asked = query | {"cooked"} if "boiled" in query else query
    return bool(_TRANSFORMED & set(_match_tokens(description)) - asked)


#: Words that name whose meat it is, as `tokenise` leaves them.
_ANIMALS = frozenset({
    "chicken", "turkey", "duck", "goose", "beef", "veal", "pork", "lamb",
    "mutton", "goat", "bison", "deer", "elk", "rabbit",
})


def _another_meat(query: set[str], row: tuple[str, ...]) -> bool:
    """True when the query names an animal and the row adds one, or a coating,
    that it did not: "pork sausage" is not "Sausage, turkey, pork, and beef"."""
    if not query & _ANIMALS:
        return False
    return bool((_ANIMALS | {"breaded"}) & set(row) - query)


#: How USDA marks a plant as sold, not made into something.
_WHOLE = frozenset({"raw", "uncooked", "mature"})


def _is_not_the_plant_one(pair: tuple[str, str], name: str) -> bool:
    """For "pea milk", a row with other milk in it: neither made of peas ("pea
    milk") nor itself a milk ("Milk, chocolate", "Fruit butters, apple")."""
    words, head = _match_tokens(name), _match_tokens(name.split(",")[0])
    return (pair not in zip(words, words[1:]) and "".join(pair) not in words
            and pair[1] not in (*head[:1], *head[-1:]))


def _has_what_it_is_free_of(free: frozenset[str], others: tuple[str, ...], name: str) -> bool:
    """A row naming what the text says it is free of, outside a claim of its own.

    Every row looked at has every word of the text, so it does name the thing:
    in a claim ("Bread, gluten-free"), or as what is in it. A row may do both
    ("flakes without milk, whole milk added"), and then so must the text.
    """
    claims, rest = free_from(name)
    return any(what in rest and not (what in claims and what in others) for what in free)


#: Words that make the named food without its meat.
_MEATLESS = frozenset({"vegetarian", "vegan", "meatless", "veggie"})
_JOINS = frozenset({"and", "with", "in"})
#: Foods that change what somebody can eat, so a row may not add one silently.
_ADDED_FOODS = frozenset({"soy", "soya", "hazelnut", "almond", "peanut"})
#: Names that already say soy.
_SOY_NAMES = frozenset({"silk", "tamari"})


def _another_food(query: set[str], description: str) -> bool:
    """True when the row's first segment joins two foods and the query leaves
    one out: "ham roll" is not "Ham and cheese loaf or roll". Beside an "and" only
    the two words it joins are asked for; before a "with" or "in", all of them.
    Also true of a meatless version nobody asked for ("meatloaf" is not
    "Vegetarian meatloaf"), and of soy or a nut anywhere in the row ("cherry
    yogurt" is not the soy one)."""
    # In brackets is a note about the first food, not a second one.
    plain = re.sub(r"\([^)]*\)", " ", description)
    words = set(_match_tokens(plain))
    if (_MEATLESS & words) - query:
        return True
    if (_ADDED_FOODS & words) - query and not _SOY_NAMES & query:
        return True
    head = _match_tokens(plain.split(",")[0])
    joined = {word for i, joint in enumerate(head) if joint in _JOINS
              for word in head[max(0, i - 1) if joint == "and" else 0:i + 2]}
    return bool(joined - _JOINS - query)


def _name_score(q: tuple[str, ...], description: str) -> int:
    """How well a name that contains every token of `q` is named by them."""
    query = set(q)
    head = set(_match_tokens(description.split(",")[0]))
    if _another_food(query, description):
        return _SCORE_ANYWHERE
    if query == head:
        return _SCORE_HEAD_EXACT
    if _unasked_state(query, description) or _another_meat(query, _match_tokens(description)):
        return _SCORE_ANYWHERE
    if query <= head:
        return _SCORE_HEAD_SUBSET
    if _names_whole_segments(query, description):
        return _SCORE_SEGMENTS
    return _SCORE_ANYWHERE


def _names_whole_segments(query: set[str], description: str) -> bool:
    """True when the query is made of WHOLE segments of a description.

    What separates "Spices, paprika" for "paprika" from "Snacks, potato chips,
    made from dried potatoes, sour-cream and onion-flavor" for "dried onions":
    in the first the words are the row's own name parts, in the second they are
    fragments of unrelated phrases.
    """
    segments = [_match_tokens(s) for s in _SEGMENT_RE.split(description.lower())]
    if segments[0] not in _CATEGORIES and not set(segments[0]) <= query:
        return False
    query = query - {"or"}   # the split drops it from the description too
    return set().union(*(s for s in segments if set(s) <= query)) == query


def _token_index(text: str) -> str:
    """Space-padded token string, so LIKE '% tok %' is a whole-token prefilter."""
    toks = _match_tokens(text)
    return f" {' '.join(toks)} " if toks else " "


def _like_escape(text: str) -> str:
    """Neutralise LIKE wildcards in a query token (used with ESCAPE '\\')."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Dataset:
    """Read-only access to one reference-data file.

    Lookups return ``Resolved | Unresolved`` like every other foodcore answer:
    a missing portion weight is a legitimate "we don't know", not a zero and
    not an exception.

    Thread-safe by construction: each thread gets its own read-only connection,
    because a host app serves requests on gunicorn threads and ``sqlite3``
    connections must not be shared across them.
    """

    def __init__(self, path: str | None, *, is_minimal: bool = False,
                 _populate: Callable[[sqlite3.Connection], None] | None = None):
        self.path = path
        self.is_minimal = is_minimal
        self._populate = _populate
        self._local = threading.local()
        # Fail at construction, not at the first lookup hours later.
        raw_version = self._meta().get("schema_version", "0")
        try:
            self._schema_version = int(raw_version)
        except (TypeError, ValueError):
            # An unparseable version is a broken file, not a crash: a host app
            # catches DatasetError, and ValueError would escape it.
            raise DatasetError(
                f"{self._describe()} declares a dataset schema version of "
                f"{raw_version!r}, which is not a number. Rebuild it with "
                "`python3 -m foodcore.cli build-usda`."
            ) from None
        if self._schema_version != SCHEMA_VERSION:
            raise DatasetError(
                f"{self._describe()} was built with dataset schema "
                f"{self._schema_version}, but this foodcore reads schema "
                f"{SCHEMA_VERSION}. Rebuild it with "
                "`python3 -m foodcore.cli build-usda`, or upgrade foodcore."
            )
        # Right version, drifted layout: a file can declare schema 3 and
        # still have lost a column or a table to a hand-edit, a
        # half-applied migration, or a writer from another build — and then
        # every lookup fails with the generic 'unusable' hours later. Fail
        # HERE instead, naming the discrepancy: the module's rule is to fail
        # at construction, not at the first lookup. The version check ABOVE
        # must stay first — a file with no meta table keeps failing through
        # _meta/_query the way it does today; this gate only fires when the
        # version read succeeded. Metadata-only (sqlite_master + PRAGMA
        # table_info), so the gate costs nothing beside the version read.
        try:
            findings = _structure_findings(self._connect())
        except sqlite3.Error:
            # Curated like every other boundary in this module: the driver's
            # text never escapes, and a layout that cannot even be read is a
            # file this foodcore cannot serve.
            raise DatasetError(
                f"the table layout of {self._describe()} could not be read. "
                "Rebuild it with `python3 -m foodcore.cli build-usda`."
            ) from None
        if findings:
            listed = "; ".join(f.detail for f in findings[:_MAX_LISTED_FINDINGS])
            if len(findings) > _MAX_LISTED_FINDINGS:
                listed += f"; … and {len(findings) - _MAX_LISTED_FINDINGS} more"
            raise DatasetError(
                f"{self._describe()} declares dataset schema "
                f"{self._schema_version}, but its layout does not match "
                f"that schema: {listed}. Rebuild it with "
                "`python3 -m foodcore.cli build-usda`."
            )
        self._sources = self._read_sources()

    # -- plumbing --------------------------------------------------------

    def _describe(self) -> str:
        return "the bundled minimal dataset" if self.path is None else f"{self.path!r}"

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        try:
            if self.path is None:
                conn = sqlite3.connect(":memory:")
                if self._populate is not None:
                    self._populate(conn)
            else:
                # mode=ro: a reference dataset is never written by the library,
                # and opening read-only means a mistake cannot corrupt the
                # host's file.
                conn = sqlite3.connect(
                    f"file:{self.path}?mode=ro", uri=True, check_same_thread=False
                )
            conn.row_factory = sqlite3.Row
        except sqlite3.Error as exc:
            # Curated: the host sees what to do, not the driver's text.
            raise DatasetError(
                f"could not open the foodcore dataset at {self._describe()}: "
                f"{type(exc).__name__}. Rebuild it with "
                "`python3 -m foodcore.cli build-usda`."
            ) from None
        self._local.conn = conn
        return conn

    def _query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        try:
            return self._connect().execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise DatasetError(
                f"the foodcore dataset at {self._describe()} is unusable: "
                f"{type(exc).__name__}. Rebuild it with "
                "`python3 -m foodcore.cli build-usda`."
            ) from None

    def _meta(self) -> dict[str, str]:
        return {row["key"]: row["value"] for row in self._query("SELECT key, value FROM meta")}

    def _read_sources(self) -> tuple[SourceRecord, ...]:
        rows = self._query(
            "SELECT provider, dataset_version, retrieved_at, license, record_count, "
            "notes FROM source ORDER BY provider, dataset_version"
        )
        try:
            return tuple(SourceRecord(**dict(row)) for row in rows)
        except (ValueError, TypeError) as exc:
            # The forward-compatibility case the schema check CANNOT catch: a
            # structurally valid schema-2 file naming a provider or licence this
            # foodcore does not know. SourceRecord enforces the closed
            # vocabularies with ValueError; a host app catches DatasetError.
            raise DatasetError(
                f"{self._describe()} names a data source this foodcore does not "
                f"recognise ({exc}). Upgrade foodcore, or rebuild the dataset."
            ) from None

    def _source_for(self, provider: str) -> SourceRecord | None:
        """The snapshot to cite for ``provider``, with a safe licence.

        Most recent wins when a provider has several, and the tie-break is
        ``dataset_version`` so the answer never depends on row order.

        The licence is handled separately, by `_license_for` — see there.
        """
        matches = [s for s in self._sources if s.provider == provider]
        if not matches:
            return None
        return max(matches, key=lambda s: (s.retrieved_at, s.dataset_version))

    def _license_for(self, provider: str) -> str:
        """The licence to cite for ``provider``, conjoined when it is ambiguous.

        `_source_for` picks ONE snapshot, which is right for a date and an id
        but wrong for a licence: a file holding two same-dated `off` snapshots,
        one CC0 and one ODbL, would cite whichever sorted first and could
        silently drop ODbL's share-alike duty. A licence obligation must never
        evaporate because an equally-recent sibling was more permissive, so
        equally-recent snapshots that disagree yield the SPDX conjunction.
        `provenance._require_license` accepts "A AND B" for exactly this reason.

        Deliberately NOT done by building a `SourceRecord` with a synthetic
        licence: a SourceRecord describes one real snapshot, and its validation
        rightly rejects a conjunction. The combination is a property of the
        QUESTION "what may I do with a value from this provider", not of any
        row, so it lives here.
        """
        matches = [s for s in self._sources if s.provider == provider]
        if not matches:
            return ""
        newest = max(s.retrieved_at for s in matches)
        terms = sorted({
            term
            for s in matches if s.retrieved_at == newest
            for term in s.license.split(" AND ")
        })
        return " AND ".join(terms)

    # -- the surface a host app and the engines use ----------------------

    @property
    def sources(self) -> tuple[SourceRecord, ...]:
        """Every snapshot in this file. Plain data; persist it if you want to."""
        return self._sources

    @property
    def schema_version(self) -> int:
        return self._schema_version

    def food(self, key: str) -> FoodRow | None:
        rows = self._query(_FOOD_ROW_SELECT + " WHERE key = ?", (key,))
        return FoodRow(**dict(rows[0])) if rows else None

    def search_foods(self, text: str, limit: int = 10) -> list[FoodRow]:
        """Foods to offer for a word: decides nothing, and says nothing about
        which is meant.

        In order: the reviewed foods for a listed cooking word; names containing
        the text, in your words and then in USDA's, shortest first; and, for a
        British word or when nothing else is found, names containing every word
        of it in any order. Text with a comma is taken as USDA's own wording and
        only matched as written.

        Deliberately dumb: *ranking* a user's words onto a food is policy, and
        it lives in ``resolve_food`` where it can refuse. This returns
        candidates for a human to pick from; it does not decide.
        """
        needle = normalise(text)
        if not needle or not _readable(needle):
            return []
        limit = max(1, int(limit))
        if "," in needle:
            return self._names_containing(needle, limit, None)
        source_id = household_source_id(needle)
        reviewed = self._usda_foods(
            ((source_id,) if source_id else ()) + name_choices(needle)
            + (refused_name(needle) or ()))
        found = {f.key: FoodRow(f.key, f.description, f.provider, f.source_id)
                 for f in reviewed}
        names = dict.fromkeys((needle, usda_wording(needle)))
        for name in names:
            for row in self._names_containing(name, limit, self._ruled_out(name)):
                found.setdefault(row.key, row)
        if not found or len(names) > 1:
            for name in names:
                for row in sorted(self._rows_with_every_word(name),
                                  key=lambda r: (len(r["name"]), r["name"])):
                    found.setdefault(row["key"], FoodRow(
                        row["key"], row["name"], row["provider"], row["source_id"]))
        return list(found.values())[:limit]

    def _names_containing(self, needle: str, limit: int,
                          ruled_out: Callable[[str], bool] | None) -> list[FoodRow]:
        # `name_norm` is normalise(name), built at write time; `needle` comes
        # in already normalised, so SQLite's ASCII-only lower() never decides.
        rows = self._query(
            _FOOD_ROW_SELECT + " WHERE name_norm LIKE ? ESCAPE '\\' "
            "ORDER BY length(name), name LIMIT ?",
            (f"%{_like_escape(needle)}%", -1 if ruled_out else limit),
        )
        kept = (row for row in rows if not (ruled_out and ruled_out(row["name"])))
        return [FoodRow(**dict(row)) for row in itertools.islice(kept, limit)]

    # -- full records ----------------------------------------------------

    def food_record(self, key: str) -> FoodRecord | None:
        """A food WITH its portions and nutrients, or None.

        This is what ``convert`` and ``nutrition`` take. The portions come back
        with their size, qualifier and upstream amount intact, which is what
        lets the engine refuse a bare "1 cup onion" instead of guessing between
        chopped and sliced.
        """
        rows = self._query(_FOOD_SELECT + " WHERE key = ?", (key,))
        return self._record(rows[0]) if rows else None

    def _portions(self, food_key: str, measure: str | None = None) -> tuple[Portion, ...]:
        sql = (
            "SELECT food_key, measure, size, qualifier, amount, grams, seq_num, "
            "raw_text, method, confidence, source_id FROM portion WHERE food_key = ?"
        )
        params: list[Any] = [food_key]
        if measure is not None:
            sql += " AND measure = ?"
            params.append(measure)
        return tuple(
            Portion(
                food_key=p["food_key"],
                measure=p["measure"],
                size=p["size"] or None,
                qualifier=p["qualifier"] or "",
                amount=float(p["amount"]),
                gram_weight=float(p["grams"]),
                method=p["method"],
                confidence=float(p["confidence"]),
                source_id=p["source_id"],
                seq_num=p["seq_num"],
                raw_text=p["raw_text"] or "",
            )
            for p in self._query(
                sql + " ORDER BY measure, size, qualifier, source_id", params
            )
        )

    def _record(self, row: sqlite3.Row, *, measure: str | None = None) -> FoodRecord:
        """Materialise a food. ``measure`` narrows the portions to one measure —
        used by ``portion_grams``, which needs the selection policy but not the
        food's other hundred rows."""
        key = row["key"]
        nutrients = {} if measure is not None else {
            n["nutrient"]: (float(n["per_100g"]), n["unit"])
            for n in self._query(
                "SELECT nutrient, per_100g, unit FROM nutrient WHERE food_key = ? "
                "ORDER BY nutrient",
                (key,),
            )
        }
        return FoodRecord(
            key=key,
            description=row["name"],
            provider=row["provider"],
            source_id=row["source_id"],
            data_type=row["data_type"],
            portions=self._portions(key, measure),
            nutrients=nutrients,
        )

    def food_by_source_id(self, source_id: str) -> FoodRecord | None:
        """The food a provider id names, or None if this dataset lacks it.

        Exists so a curated convention can cite a stable upstream id (an FDC
        number) rather than an internal key, which differs by import. Returning
        None for an absent id is deliberate: releases differ and a convention
        pointing at a row this dataset does not have must degrade to "no
        default", never to an error.
        """
        row = self._connect().execute(
            "SELECT key FROM food WHERE source_id = ? LIMIT 1", (str(source_id),)
        ).fetchone()
        return self.food_record(row[0]) if row else None

    def resolve_food(self, query: str) -> FoodMatch:
        """Confidence-tiered name resolution. Refuses rather than guesses.

        The load-bearing rule is **unique full-token coverage**: candidates must
        contain EVERY token of the query, and one of them must be clearly better
        evidence than the rest. A lone candidate still has to clear the same
        floor: "dried onions" is contained only in a bag of crisps.

        Reviewed tables in ``rules.household_v1`` are applied first. A British
        word is read as USDA's, and every other word must still match. A
        listed cooking word ("flour", "heavy cream") names its row, and the
        match says so in ``convention``. Where a product of that name could be
        something else ("rice" cooked, "oil" sunflower), the row is only the
        first candidate. A listed trap ("boiled chicken", which only chicken
        feet match) is never confident, nor is a word for several foods
        ("biscuit"), whose likely ones are offered first.

        SQL does the prefiltering and Python does the deciding: the token index
        narrows the table to the foods containing every query token, then the
        scoring below re-checks coverage exactly. Moving the policy into SQL
        would make it unreadable and untestable.

        The prefilter is a full scan (a leading LIKE wildcard cannot use an
        index) — see the `tokens` column comment for the measured cost and when
        that stops being acceptable.
        """
        q = _match_tokens(query) if _readable(query or "") else ()
        if not q:
            return FoodMatch(query=query, confident=False, candidates=())

        direct = self._by_identifier(query.strip())
        if direct is not None:
            return FoodMatch(query=query, confident=True, candidates=((direct, 100),))

        # Score on the rows; materialise records only for what we return.
        best: dict[str, tuple[sqlite3.Row, int]] = {}
        said = wording_note(query)
        names = [query, usda_wording(query)] if said else [query]
        for name in names:
            for row in self._rows_with_every_word(name):
                score = _name_score(_match_tokens(name), row["name"])
                if row["key"] not in best or score > best[row["key"]][1]:
                    best[row["key"]] = (row, score)
        scored = sorted(best.values(), key=lambda rs: (
            -rs[1], len(_match_tokens(rs[0]["name"])), rs[0]["name"]))

        # The floor holds for a lone candidate too: being the only row to
        # contain the words is not evidence that the words name it.
        top = scored[0][1] if scored else 0
        second = scored[1][1] if len(scored) > 1 else 0
        confident = top >= _SCORE_HEAD_SUBSET and (top - second) >= 30

        source_id = household_source_id(query)
        refused = refused_name(query)
        choices = self._usda_foods(name_choices(query))
        if confident and scored[0][0]["key"] in {food.key for food in choices}:
            choices = []   # a small dataset that has just the one
        # A row called exactly that is not the trap that was reviewed.
        if (refused is not None or choices) and source_id is None and all(
                set(_match_tokens(row["name"])) != set(_match_tokens(name))
                for row, _ in scored for name in names):
            offered = choices or self._usda_foods(refused or ())
            return self._match(query, False, offered, _SCORE_ANYWHERE,
                               [(row, min(s, _SCORE_ANYWHERE)) for row, s in scored])

        usual = is_usual_meaning(query)
        if source_id and (usual or not confident
                          or scored[0][0]["source_id"] != source_id):
            # None when this dataset lacks the row: no default, not an error.
            food = self._usda_food(source_id)
            if food is not None:
                return self._match(query, not usual, [food, *choices],
                                   _SCORE_HOUSEHOLD, scored,
                                   convention=household_note(query))
        if confident and scored[0][0]["provider"] == "usda":
            note = usual_state_note(names[-1], scored[0][0]["name"])
            if note:
                return self._match(query, False, [], 0, scored, convention=note)
        return self._match(query, confident, [], 0, scored,
                           convention=said if confident else "")

    def _rows_with_every_word(self, text: str) -> list[sqlite3.Row]:
        """The foods whose name has every token of `text`, except a dairy food
        for a plant one: "almond milk" is not milk chocolate with almonds."""
        tokens = sorted(set(_match_tokens(text)))
        if not tokens:
            return []
        # The stored index is a prefilter; the name decides.
        rows = self._query(
            f"{_FOOD_SELECT} WHERE " + " AND ".join("tokens LIKE ? ESCAPE '\\'" for _ in tokens),
            [f"% {_like_escape(t)} %" for t in tokens],
        )
        ruled_out = self._ruled_out(text)
        return [row for row in rows if set(tokens) <= set(_match_tokens(row["name"]))
                and not (ruled_out and ruled_out(row["name"]))]

    def _ruled_out(self, text: str) -> Callable[[str], bool] | None:
        """Whether a food's name contradicts what the text says it is: dairy for
        "pea milk", or a food with X in it for "X free". None when nothing can."""
        free, others = free_from(text)
        pair = plant_dairy(text)
        if pair and not self._is_plant(pair[0]):
            pair = None
        if not free and not pair and not is_other_milk(text, ""):
            return None

        def ruled_out(name: str) -> bool:
            if is_other_milk(text, name) or (pair and _is_not_the_plant_one(pair, name)):
                return True
            return bool(free) and _has_what_it_is_free_of(free, others, name)
        return ruled_out

    def _is_plant(self, word: str) -> bool:
        """True for a plant this dataset lists as a food of its own."""
        from .dietary import screen_diets
        verdict = screen_diets([word], ("vegan",)).verdicts[0].state.value
        if verdict not in ("no_conflict_identified", "unknown"):
            return False
        for row in self._query(f"{_FOOD_SELECT} WHERE tokens LIKE ? ESCAPE '\\'",
                               (f"% {_like_escape(word)} %",)):
            segments = [_match_tokens(s) for s in row["name"].split(",")]
            if segments[0] in (("nut",), ("seed",)) and (word,) in segments[1:2]:
                return True
            if segments[0] == (word,) and (
                    ("mature", "seed") in segments
                    or (verdict != "unknown" and _WHOLE & set(_match_tokens(row["name"])))):
                return True
        return False

    def _usda_foods(self, source_ids: Iterable[str]) -> list[FoodRecord]:
        return [food for food in map(self._usda_food, source_ids) if food]

    def _usda_food(self, source_id: str) -> FoodRecord | None:
        """The reviewed tables cite FDC ids; another provider may reuse one."""
        rows = self._query(
            f"{_FOOD_SELECT} WHERE source_id = ? AND provider = 'usda' LIMIT 1",
            (source_id,))
        return self._record(rows[0]) if rows else None

    def _match(self, query: str, confident: bool, first: list[FoodRecord],
               first_score: int, scored: list[tuple[sqlite3.Row, int]],
               convention: str = "") -> FoodMatch:
        """`first`, then the scored rows not already in it."""
        seen = {food.key for food in first}
        rest = [(row, s) for row, s in scored if row["key"] not in seen]
        candidates = tuple((food, first_score) for food in first) + tuple(
            (self._record(row), s) for row, s in rest[:_MAX_CANDIDATES - len(first)])
        return FoodMatch(query=query, confident=confident, candidates=candidates,
                         convention=convention)

    def _by_identifier(self, text: str) -> FoodRecord | None:
        """A food named by its dataset key or its provider's own id.

        Only when it is UNAMBIGUOUS: two providers may both number a food "1",
        and an id that means two things is not an identifier. Ambiguity falls
        through to name scoring rather than picking a row.
        """
        if not text:
            return None
        rows = self._query(f"{_FOOD_SELECT} WHERE key = ? OR source_id = ?",
                           (text, text))
        return self._record(rows[0]) if len(rows) == 1 else None

    # -- the provenance-bearing lookups ----------------------------------

    def portion_grams(self, food_key: str, measure: str, *, version: str,
                      qualifier: str | None = None,
                      size: str | None = None) -> Outcome:
        """Grams for ONE household measure of a food, with provenance.

        ``version`` is the caller's rule version (``foodcore.rule_version(…)``)
        so the returned provenance records which engine asked.

        Refuses the under-specified cases rather than picking a row: a food that
        publishes only "cup, chopped" and "cup, sliced" has no plain cup, and a
        food that publishes only small/medium/large pieces has no plain piece.

        This is the re-ask contract: every option a refusal returns comes back
        here as ``qualifier=``/``size=``, and the ``Resolved`` carries the same
        provenance/version stamping as any other portion_grams answer. The
        defaults keep today's behavior: a refusal is never silently answered.
        """
        wanted = measure_key(measure)
        rows = self._query(_FOOD_SELECT + " WHERE key = ?", (food_key,))
        record = self._record(rows[0], measure=wanted) if rows else None
        chosen = (record.portion(wanted, size, qualifier=qualifier)
                  if record is not None else None)
        row_id, method, confidence = "", "", 0.0
        if chosen is not None:
            row_id, method, confidence = chosen.source_id, chosen.method, chosen.confidence
        elif record is not None and qualifier is None and size is None:
            chosen = record.as_is_portion(wanted)
            if chosen is not None:
                row_id, method = assumed_ref(chosen), "inferred"
                confidence = min(chosen.confidence, AS_IS_CONFIDENCE)
        if chosen is None:
            return self._no_portion(record, food_key, measure, wanted)
        return Resolved(
            value=chosen.grams_per_unit,
            unit="g",
            provenance=self._provenance(
                record.provider,
                bounded_ref(f"{record.source_id}#{row_id}", "row", 2),
                method, confidence, version,
            ),
        )

    def _no_portion(self, record: FoodRecord | None, food_key: str,
                    measure: str, wanted: str) -> Unresolved:
        if record is not None:
            quals = sorted({p.qualifier for p in record.qualified_portions(wanted)})
            if quals:
                return Unresolved(
                    reason="qualifier_required",
                    detail=only_as(record.description, measure, quals),
                    options=tuple(ReaskOption("qualifier", q, q) for q in quals),
                )
            # Only rows a re-ask can actually resolve become size options:
            # portion() matches unqualified rows only, so a qualified+sized row
            # would publish a choice the caller can never answer. The same
            # filtered list feeds the detail sentence and the options, so the
            # two can never disagree.
            sized = [p for p in record.sized_portions(wanted)
                     if p.size and not p.qualifier]
            sizes = sorted({p.size for p in sized})
            if sizes:
                return Unresolved(
                    reason="size_required",
                    detail=(
                        f"{record.description} publishes {measure!r} only by size "
                        f"({', '.join(sizes)}); say which one"
                    ),
                    options=tuple(ReaskOption("size", s, s) for s in sizes),
                )
        return Unresolved(
            reason="no_portion_data",
            detail=(
                f"The reference dataset has no weight for {measure!r} of "
                f"{food_key!r}. Give a weight or a volume, or import a dataset "
                "that covers this food."
                if not self.is_minimal else
                f"No weight for {measure!r} of {food_key!r}: only the bundled "
                "minimal dataset is loaded. Import a USDA dataset to resolve "
                "household measures."
            ),
        )

    def nutrient_per_100g(self, food_key: str, nutrient: str, *, version: str) -> Outcome:
        """One nutrient per 100 g of a food, with provenance.

        An absent nutrient is ``Unresolved``, never ``0``. "This food contains
        no fat" and "this dataset does not record fat for this food" are
        different facts, and a nutrition panel that confuses them lies.
        """
        rows = self._query(
            "SELECT n.per_100g, n.unit, n.method, n.confidence, n.source_id, f.provider "
            "FROM nutrient n JOIN food f ON f.key = n.food_key "
            "WHERE n.food_key = ? AND n.nutrient = ?",
            (food_key, (nutrient or "").strip().lower()),
        )
        if not rows:
            return Unresolved(
                reason="no_nutrient_data",
                detail=(
                    f"The reference dataset records no {nutrient!r} for {food_key!r}. "
                    "This is not zero — import a dataset that covers this food, or "
                    "pick a closer match."
                ),
            )
        row = rows[0]
        return Resolved(
            value=float(row["per_100g"]),
            unit=row["unit"],
            provenance=self._provenance(
                row["provider"], bounded_ref(row["source_id"], "row"),
                row["method"], float(row["confidence"]), version,
            ),
        )

    def provenance_for(self, provider: str, source_id: str, method: str,
                       confidence: float, version: str) -> Provenance:
        """Mint a ``Provenance`` citing this file's snapshot for ``provider``.

        Public because the engines need it: ``convert`` derives a weight from a
        portion row and must cite the same snapshot and licence the row came
        from. Letting an engine assemble its own provenance is how a CC0 label
        ends up on ODbL data.
        """
        return self._provenance(provider, source_id, method, confidence, version)

    def _provenance(self, provider: str, source_id: str, method: str,
                    confidence: float, version: str) -> Provenance:
        snapshot = self._source_for(provider)
        if snapshot is not None:
            prov = snapshot.provenance(source_id, method, version, confidence)
            licensing = self._license_for(provider)
            return prov if licensing == prov.license else replace(
                prov, license=licensing
            )
        # A row whose provider has no snapshot row means the dataset was built
        # by something that skipped the registry. Rather than invent a licence,
        # refuse to claim one: 'internal' is the honest label for "this file
        # told us, and the file cannot say where it got it".
        return Provenance(
            source="internal", source_id=source_id, retrieved="",
            method=method, version=version, confidence=min(confidence, 0.5),
            license="internal",
        )

    def retrieved_for(self, provider: str) -> str:
        """The snapshot date for ``provider``, or "" if this file has none."""
        snapshot = self._source_for(provider)
        return snapshot.retrieved_at if snapshot is not None else ""


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def _resolve_candidate(path: str | os.PathLike[str] | None) -> str | None:
    """The explicit-path → ``$FOODCORE_DATASET`` resolution, shared by
    ``load_dataset`` and ``check_dataset``.

    Returns the configured path, or ``None`` when nothing is configured (the
    caller then falls back to the bundled dataset). Raises the same curated
    ``DatasetError`` when a configured path is absent, so both entry points
    refuse a stale configuration identically. The environment variable is
    still checked ONLY when no explicit path is given — never as a default
    location.
    """
    candidate = str(path) if path is not None else os.environ.get(DATASET_ENV_VAR, "").strip()
    if candidate and not os.path.isfile(candidate):
        raise DatasetError(
            f"no foodcore dataset at {candidate!r}. Build one with "
            "`python3 -m foodcore.cli build-usda --fdc-dir <dir> --out "
            f"{candidate}`."
        )
    return candidate or None


def load_dataset(path: str | os.PathLike[str] | None = None, *,
                 allow_minimal: bool = True) -> Dataset:
    """Open the reference dataset the host app owns.

    Resolution order: explicit ``path`` → ``$FOODCORE_DATASET`` → the bundled
    minimal fallback. There is deliberately **no** default filesystem location:
    a library guessing at ``/data`` is how two host apps end up fighting over
    one file.

    Pass ``allow_minimal=False`` to refuse the fallback — a host that has
    imported a real dataset wants a loud failure, not silently thin answers.
    """
    candidate = _resolve_candidate(path)
    if candidate:
        return Dataset(candidate)
    if not allow_minimal:
        raise DatasetError(
            "no foodcore dataset configured: pass a path to load_dataset() or set "
            f"${DATASET_ENV_VAR}. (The bundled minimal dataset was refused by "
            "allow_minimal=False.)"
        )
    return bundled_dataset()


def bundled_dataset() -> Dataset:
    """The minimal fallback: definitional facts only, no third-party data.

    Built into an in-memory SQLite database so there is exactly ONE query path
    for both the bundled and the host-owned dataset — a second code path here
    would be a second chance to behave differently in production than in tests.
    """
    try:
        from importlib import resources

        raw = (resources.files(f"{__package__}.data") / _BUNDLED_RESOURCE).read_text()
    except (OSError, ModuleNotFoundError) as exc:
        raise DatasetError(
            "the bundled minimal dataset is missing from this foodcore install "
            f"({type(exc).__name__}); reinstall the package."
        ) from None
    payload = json.loads(raw)
    records = _Records(
        sources=[SourceRecord.from_dict(s) for s in payload["sources"]],
        foods=payload["foods"],
        portions=payload["portions"],
        nutrients=payload["nutrients"],
        builder=f"bundled/{payload.get('version', '?')}",
    )
    return Dataset(
        None, is_minimal=True, _populate=lambda conn: _write(conn, records)
    )


# --------------------------------------------------------------------------
# The file-time conformance gate: check_dataset and its content rules
# --------------------------------------------------------------------------
#
# ``load_dataset`` refuses a file it cannot SERVE, and the importer-time
# vocabulary guard (test_importer_targets_are_a_subset_of_the_declared_registry)
# proves the USDA adapter only emits declared nutrient ids. Between those two
# sits a gap: any OTHER builder's file can be well-formed, open cleanly, and
# still carry content no consumer can read — an undeclared nutrient, a zero
# portion weight, a food key that is not ``<provider>:<source_id>``. These
# rules close the gap for any file, from any builder.
#
# One named function per rule, ``(conn) -> list[Finding]``, registered in
# ``_CONTENT_RULES``. Every rule reads RAW rows with plain SQL and never
# constructs a SourceRecord or calls ``_read_sources``: a host file naming an
# unknown provider must still be checkable, because refusing the vocabulary
# is ``_read_sources``' job at construction, not this gate's.

def _rule_nutrient_undeclared(conn: sqlite3.Connection) -> list[Finding]:
    """Every ``nutrient.nutrient`` must be a key of ``nutrition.NUTRIENTS``.

    Ids are lower-cased on the way in (``_only(..., lower=('nutrient',))``),
    so the stored value is compared to the registry directly. One finding per
    DISTINCT undeclared id, naming one example food_key.
    """
    # Lazy INSIDE the rule body: this module must have NO module-scope import
    # of an engine (the ledger test parses the AST to prove it), and the
    # nutrient registry lives in one.
    from .nutrition import NUTRIENTS

    return [
        Finding(
            "nutrient_undeclared",
            f"nutrient {nutrient!r} is not declared by the nutrition registry "
            f"(first seen on food {example!r})",
        )
        for nutrient, example in conn.execute(
            "SELECT nutrient, MIN(food_key) FROM nutrient GROUP BY nutrient"
        )
        if nutrient not in NUTRIENTS
    ]


def _rule_portion_grams_nonpositive(conn: sqlite3.Connection) -> list[Finding]:
    """``grams <= 0`` — the weight a portion is measured for. ``_portion_row``
    refuses it at build time and the schema does not constrain it, so a file
    from another writer can carry it. One finding per row."""
    return [
        Finding(
            "portion_grams_nonpositive",
            f"portion of food {food_key!r} measure {measure!r} (source "
            f"{source_id!r}) has grams {grams}",
        )
        for food_key, measure, grams, source_id in conn.execute(
            "SELECT food_key, measure, grams, source_id FROM portion "
            "WHERE grams <= 0"
        )
    ]


def _rule_portion_method_empty(conn: sqlite3.Connection) -> list[Finding]:
    """Empty or whitespace-only ``portion.method`` — a measurement nobody can
    cite in a Provenance. One finding per row."""
    findings: list[Finding] = []
    for food_key, measure, method, source_id in conn.execute(
        "SELECT food_key, measure, method, source_id FROM portion"
    ):
        if not str(method or "").strip():
            findings.append(Finding(
                "portion_method_empty",
                f"portion of food {food_key!r} measure {measure!r} (source "
                f"{source_id!r}) has an empty method",
            ))
    return findings


def _rule_portion_confidence_out_of_range(
        conn: sqlite3.Connection) -> list[Finding]:
    """``portion.confidence`` outside [0, 1]. The boundaries themselves are
    valid — the bundled file ships 1.0. One finding per row."""
    return [
        Finding(
            "portion_confidence_out_of_range",
            f"portion of food {food_key!r} measure {measure!r} (source "
            f"{source_id!r}) has confidence {confidence}, outside [0, 1]",
        )
        for food_key, measure, confidence, source_id in conn.execute(
            "SELECT food_key, measure, confidence, source_id FROM portion "
            "WHERE confidence < 0 OR confidence > 1"
        )
    ]


def _rule_food_key_format(conn: sqlite3.Connection) -> list[Finding]:
    """``food.key`` must be ``'<provider>:<source_id>'`` — the stable identity
    every portion and nutrient row joins on, and the identifier host apps
    store. One finding per row."""
    return [
        Finding(
            "food_key_format",
            f"food key {key!r} is not '{provider}:{source_id}' (the "
            "'<provider>:<source_id>' form)",
        )
        for key, provider, source_id in conn.execute(
            "SELECT key, provider, source_id FROM food "
            "WHERE key <> provider || ':' || source_id"
        )
    ]


def _rule_food_key_duplicate(conn: sqlite3.Connection) -> list[Finding]:
    """Duplicate ``food.key`` values — a safety net. The primary key prevents
    this in any file built through ``build_dataset``; the rule fires for files
    whose layout was hand-edited to drop it. One finding per duplicated key."""
    return [
        Finding(
            "food_key_duplicate",
            f"food key {key!r} appears {count} times",
        )
        for key, count in conn.execute(
            "SELECT key, COUNT(*) FROM food GROUP BY key HAVING COUNT(*) > 1"
        )
    ]


def _rule_source_provenance_missing(conn: sqlite3.Connection) -> list[Finding]:
    """Empty or whitespace-only ``source.dataset_version`` /
    ``source.retrieved_at`` — without them a stored value cannot be traced to
    the snapshot it came from. ``SourceRecord`` refuses both at construction;
    this checks any builder's FILE. One finding per source row, naming which
    fields are missing."""
    findings: list[Finding] = []
    for provider, dataset_version, retrieved_at in conn.execute(
        "SELECT provider, dataset_version, retrieved_at FROM source"
    ):
        missing = [
            name
            for name, value in (
                ("dataset_version", dataset_version),
                ("retrieved_at", retrieved_at),
            )
            if not str(value or "").strip()
        ]
        if missing:
            findings.append(Finding(
                "source_provenance_missing",
                f"source {provider!r} is missing {' and '.join(missing)}",
            ))
    return findings


def _rule_record_count_mismatch(conn: sqlite3.Connection) -> list[Finding]:
    """A source row that promises more records than the file holds.

    Deliberately ONE-DIRECTIONAL, and only for unambiguous files:

    * ``record_count = 0`` is the default and means "no claim" — never
      flagged, because snapshot tests and hand-built files carry it alongside
      food rows;
    * under-reporting (fewer claimed than present) is never a finding — it
      loses nothing;
    * a provider with SEVERAL source rows is skipped: food rows carry no
      ``dataset_version``, so when a file holds two snapshots of one provider
      the food count cannot be attributed to either row;
    * otherwise ``record_count > COUNT(*) FROM food WHERE provider = ?`` is an
      over-promise: the snapshot claims records that are not there.
    """
    return [
        Finding(
            "record_count_mismatch",
            f"source {provider!r} ({dataset_version!r}) claims "
            f"{record_count} records but the file holds {actual}",
        )
        for provider, dataset_version, record_count, actual in conn.execute(
            "SELECT s.provider, s.dataset_version, s.record_count, "
            "       (SELECT COUNT(*) FROM food f WHERE f.provider = s.provider) "
            "FROM source s "
            "WHERE s.record_count > 0 "
            "  AND (SELECT COUNT(*) FROM source s2 "
            "       WHERE s2.provider = s.provider) = 1 "
            "  AND s.record_count > (SELECT COUNT(*) FROM food f "
            "                        WHERE f.provider = s.provider)"
        )
    ]


#: The content rules, in the order they run: (rule_id, function) pairs.
_CONTENT_RULES: tuple[tuple[str, Callable[[sqlite3.Connection], list[Finding]]], ...] = (
    ("nutrient_undeclared", _rule_nutrient_undeclared),
    ("portion_grams_nonpositive", _rule_portion_grams_nonpositive),
    ("portion_method_empty", _rule_portion_method_empty),
    ("portion_confidence_out_of_range", _rule_portion_confidence_out_of_range),
    ("food_key_format", _rule_food_key_format),
    ("food_key_duplicate", _rule_food_key_duplicate),
    ("source_provenance_missing", _rule_source_provenance_missing),
    ("record_count_mismatch", _rule_record_count_mismatch),
)


def _conformance_findings(conn: sqlite3.Connection, describe: str) -> list[Finding]:
    """The structure comparison, then every content rule — the whole gate.

    A readable database whose layout or content drifted RETURNS findings and
    never raises. A rule that cannot even run — the layout it queries drifted
    away from under it — degrades to one Finding carrying the rule's OWN id,
    never the driver's text and never a traceback; the structure findings say
    what actually moved.
    """
    # Plain tuples, not sqlite3.Row: the rules unpack values positionally.
    conn.row_factory = None
    try:
        findings = _structure_findings(conn)
    except sqlite3.Error as exc:
        # The file opened but cannot be READ at all — corrupt pages, not a
        # layout that drifted. Curated like _connect: the host sees what to
        # do, not the driver's text.
        raise DatasetError(
            f"could not open the foodcore dataset at {describe}: "
            f"{type(exc).__name__}. Rebuild it with "
            "`python3 -m foodcore.cli build-usda`."
        ) from None
    for rule_id, rule in _CONTENT_RULES:
        try:
            findings.extend(rule(conn))
        except sqlite3.Error:
            findings.append(Finding(
                rule_id,
                "could not be evaluated: the file layout drifted — see the "
                "structure finding(s)",
            ))
    return findings


def check_dataset(path: str | os.PathLike[str] | None = None) -> list[Finding]:
    """Every way a dataset FILE has drifted from what foodcore guarantees.

    The file-time conformance gate. Returns one ``Finding`` per violation —
    an empty list is the all-clear — for the content rules in
    ``_CONTENT_RULES``, after the structure comparison.

    Resolution order is ``load_dataset``'s: explicit ``path`` →
    ``$FOODCORE_DATASET`` → the bundled minimal fallback. A configured path
    that is absent, or a file that cannot be opened or read at all, raises the
    same curated ``DatasetError``; a file that CAN be read returns its
    findings instead of raising. The file is opened read-only (the
    ``_connect`` idiom) and never written.
    """
    candidate = _resolve_candidate(path)
    if candidate:
        try:
            conn = sqlite3.connect(f"file:{candidate}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            # Curated like every other boundary in this module.
            raise DatasetError(
                f"could not open the foodcore dataset at {candidate!r}: "
                f"{type(exc).__name__}. Rebuild it with "
                "`python3 -m foodcore.cli build-usda`."
            ) from None
        try:
            return _conformance_findings(conn, repr(candidate))
        finally:
            conn.close()
    # Nothing configured: the bundled payload, through the SAME write path
    # (bundled_dataset builds via _write), checked on its in-memory
    # connection — so the gate covers the fallback too.
    dataset = bundled_dataset()
    conn = dataset._connect()
    try:
        return _conformance_findings(conn, dataset._describe())
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Records:
    sources: Sequence[SourceRecord]
    foods: Sequence[dict[str, Any]]
    portions: Sequence[dict[str, Any]]
    nutrients: Sequence[dict[str, Any]]
    builder: str = ""


def build_dataset(
    out_path: str | os.PathLike[str],
    *,
    sources: Iterable[SourceRecord],
    foods: Iterable[dict[str, Any]],
    portions: Iterable[dict[str, Any]],
    nutrients: Iterable[dict[str, Any]],
    builder: str = "",
) -> dict[str, int]:
    """Write a dataset file. Used by the CLI and by tests.

    Rows are plain dicts so a host app can build a dataset from a source
    foodcore has no adapter for. Required portion keys are ``food_key``,
    ``measure``, ``grams``, ``method``, ``confidence``, ``source_id``;
    ``size``, ``qualifier``, ``amount``, ``seq_num`` and ``raw_text`` are
    optional and default to "one unqualified unit", so a caller with nothing
    to say about preparation does not have to say it.

    Returns the row counts **as counted from the finished file**, so two input
    rows that collapse onto one primary key are reported as one. A caller can
    therefore compare the counts against what it passed in and notice loss,
    which is impossible if the writer just echoes `len()` back.

    Writes to a unique temporary file in the target directory and renames, so
    an interrupted build cannot leave the host with a half-written dataset that
    opens fine and answers wrongly.

    Raises ``DatasetError`` for anything wrong with the destination or the
    write, and ``ValueError`` for a row missing a required column.
    """
    records = _Records(
        sources=list(sources), foods=list(foods), portions=list(portions),
        nutrients=list(nutrients), builder=builder,
    )
    out_path = str(out_path)
    # A UNIQUE temporary name in the TARGET directory. `out_path + ".partial"`
    # was a fixed name, so two concurrent builds shared it and the first would
    # delete the second's in-progress file.
    directory = os.path.dirname(out_path) or "."
    try:
        handle, tmp_path = tempfile.mkstemp(
            dir=directory, prefix=os.path.basename(out_path) + ".",
            suffix=".partial",
        )
        os.close(handle)
    except OSError as exc:
        raise DatasetError(
            f"cannot write a foodcore dataset next to {out_path!r}: "
            f"{type(exc).__name__}. Check that the directory exists and is "
            "writable."
        ) from None
    try:
        try:
            conn = sqlite3.connect(tmp_path)
        except sqlite3.Error as exc:
            raise DatasetError(
                f"cannot create a foodcore dataset at {out_path!r}: "
                f"{type(exc).__name__}."
            ) from None
        try:
            counts = _write(conn, records)
            conn.commit()
        except sqlite3.Error as exc:
            # Curated, like every other boundary in this module: the CLI prints
            # whatever escapes here, and a raw driver message is both useless to
            # an operator and a place for a DSN or a data row to leak.
            raise DatasetError(
                f"failed writing the foodcore dataset at {out_path!r}: "
                f"{type(exc).__name__}."
            ) from None
        finally:
            conn.close()
        os.replace(tmp_path, out_path)
    except BaseException:
        # Clean up the partial file, but NEVER let the cleanup's own failure
        # replace the real build failure — the caller needs to see why the
        # build broke, not why the tidy-up did.
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return counts


#: Columns every row of a kind must carry, and the ones that have a sensible
#: default. Declared as data so `_only` is one function rather than three.
_FOOD_REQUIRED = ("key", "name", "provider", "source_id")
_FOOD_OPTIONAL = {"data_type": ""}
_PORTION_REQUIRED = ("food_key", "measure", "grams", "method", "confidence",
                     "source_id")
_PORTION_OPTIONAL = {"size": "", "qualifier": "", "amount": 1.0, "seq_num": None,
                     "raw_text": ""}
_NUTRIENT_REQUIRED = ("food_key", "nutrient", "per_100g", "unit", "method",
                      "confidence", "source_id")


def _write(conn: sqlite3.Connection, records: _Records) -> dict[str, int]:
    """Create the schema and insert every row. Values are PARAMETERIZED — never
    interpolated into SQL text, even though they come from a local file."""
    conn.executescript(_SCHEMA)
    conn.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [("schema_version", str(SCHEMA_VERSION)), ("builder", records.builder)],
    )
    conn.executemany(
        "INSERT INTO source (provider, dataset_version, retrieved_at, license, "
        "record_count, notes) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (r.provider, r.dataset_version, r.retrieved_at, r.license,
             r.record_count, r.notes)
            for r in records.sources
        ],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO food (key, name, provider, source_id, data_type, "
        "tokens, name_norm) VALUES (:key, :name, :provider, :source_id, "
        ":data_type, :tokens, :name_norm)",
        [_food_row(f) for f in records.foods],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO portion (food_key, measure, size, qualifier, "
        "amount, grams, seq_num, raw_text, method, confidence, source_id) "
        "VALUES (:food_key, :measure, :size, :qualifier, :amount, :grams, "
        ":seq_num, :raw_text, :method, :confidence, :source_id)",
        [_portion_row(p) for p in records.portions],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO nutrient (food_key, nutrient, per_100g, unit, "
        "method, confidence, source_id) VALUES (:food_key, :nutrient, :per_100g, "
        ":unit, :method, :confidence, :source_id)",
        [
            _only(n, _NUTRIENT_REQUIRED, {}, lower=("nutrient",))
            for n in records.nutrients
        ],
    )
    # Counted from the FILE, not from the input lists. `INSERT OR REPLACE`
    # collapses rows sharing a primary key, so `len(records.portions)` is a
    # claim about what we were HANDED, not about what the host now has. A build
    # that stores 149 of 157 portion weights while reporting 157 is exactly the
    # silent data loss this package exists to prevent.
    return {
        name: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for name, table in (("sources", "source"), ("foods", "food"),
                            ("portions", "portion"), ("nutrients", "nutrient"))
    }


def _food_row(row: dict[str, Any]) -> dict[str, Any]:
    out = _only(row, _FOOD_REQUIRED, _FOOD_OPTIONAL)
    # Derived, never caller-supplied: a token index or a normalised name that
    # disagreed with the name would make a food unfindable with no way to tell
    # from the outside. Both come from the ONE matcher pair (_match_tokens /
    # normalise) the query side uses, so prefilter and re-check cannot drift.
    out["name_norm"] = normalise(out["name"])
    out["tokens"] = _token_index(out["name"])
    return out


def _portion_row(row: dict[str, Any]) -> dict[str, Any]:
    out = _only(row, _PORTION_REQUIRED, _PORTION_OPTIONAL, lower=("measure",))
    # The canonical spelling, so "liter", "litres" and "l" are one row rather
    # than three. Unknown measures pass through trimmed (see units.measure_key).
    out["measure"] = measure_key(out["measure"])
    # '' rather than NULL for the two key columns: NULLs compare distinct in a
    # primary key, so a NULL size would defeat INSERT OR REPLACE and let a
    # rebuild accumulate duplicate rows.
    out["size"] = (out["size"] or "").strip().lower()
    out["qualifier"] = (out["qualifier"] or "").strip().lower()

    # `source_id` is the last column of the portion primary key, so a blank one
    # makes every otherwise-similar row of a food collide and `INSERT OR
    # REPLACE` keeps only the last. An FDC export missing its `id` column lost
    # 8 of 157 measured portion weights exactly this way. Refuse instead: a
    # portion with no identity cannot be cited in a Provenance anyway.
    if not str(out["source_id"]).strip():
        raise ValueError(
            f"dataset portion row needs a non-empty source_id — it is part of "
            f"the portion key, and a blank one silently overwrites sibling "
            f"rows of the same food: {row!r}"
        )

    # A zero or negative amount is a data error, not "one unit". Coercing it
    # would fabricate a per-unit weight from a row that says nothing.
    try:
        amount = float(out["amount"])
    except (TypeError, ValueError):
        amount = 0.0
    if amount <= 0:
        raise ValueError(
            f"dataset portion row needs amount > 0 (it is what `grams` is "
            f"measured FOR, and grams/amount is the per-unit weight): {row!r}"
        )
    out["amount"] = amount
    return out


def _only(row: dict[str, Any], required: Sequence[str],
          optional: dict[str, Any], lower: Sequence[str] = ()) -> dict[str, Any]:
    """Project a row onto the columns we store, normalising lookup keys.

    Measures and nutrient names are lower-cased on the way IN so that queries
    can match exactly — normalising on the way out instead would mean every
    reader had to remember to do it.
    """
    missing = [k for k in required if k not in row]
    if missing:
        raise ValueError(f"dataset row is missing {', '.join(missing)}: {row!r}")
    out = {k: row[k] for k in required}
    for key, default in optional.items():
        out[key] = row.get(key, default)
        if out[key] is None and default is not None:
            out[key] = default
    for key in lower:
        out[key] = str(out[key]).strip().lower()
    return out
