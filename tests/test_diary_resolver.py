"""The diary resolver, pinned against the real fixture dataset.

Every test here goes through the built SQLite file the way a host app does —
the resolver's job is the join, and the join is only as honest as the file
behind it. The failure modes are the point: a nutrient is either a
:class:`Resolved` with provenance or an :class:`Unresolved` with a reason,
and no test accepts a zero where the dataset is silent.
"""

import json
import sqlite3

import pytest

from foodcore import SourceRecord, build_dataset, load_dataset
from foodcore.diary.contract import DiaryFood, Entry, UndoSnapshot
from foodcore.diary.resolver import LoggedFood, resolve_logged_food
from foodcore.diary_export import export_diary
from foodcore.provenance import Provenance, Resolved, Unresolved
from foodcore.store import DAILY_NUTRIENTS

#: Lemon juice, raw — unqualified cup (244 g) and fl oz portions, and all
#: four diary nutrients reported. The happy path's anchor.
LEMON_JUICE = "usda:167747"

#: Onions, raw — publishes "cup, chopped" and "cup, sliced" but NO unqualified
#: cup, so a bare "1 cup" must be refused, not guessed.
ONIONS = "usda:170000"

#: Honey — publishes cup, packet and tbsp portions, and NO "slice": a measure
#: the dataset's other foods are sliced by (bread, cheese, mushrooms), but
#: this one is not. The measure is in the dataset's vocabulary; the portion
#: for THIS food is not — a measure/portion mismatch, never a guessed weight.
HONEY = "usda:169640"

#: A food built below through the public writer that reports calories and
#: protein and says NOTHING about carbs or fat: the unreported-nutrient pin.
PARTIAL = "usda:1"


def test_resolve_via_food_key(dataset):
    """A key is the dataset's own primary key: lookup is never a guess."""
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=LEMON_JUICE, measure="cup", quantity=1)
    )
    assert unresolved == []
    assert set(amounts) == set(DAILY_NUTRIENTS)
    for value in amounts.values():
        assert isinstance(value, Resolved)
        assert isinstance(value.provenance, Provenance)
        assert value.value > 0
    # 1 cup = 244 g; 22 kcal per 100 g. The join multiplies, it does not copy.
    assert amounts["calories"].value == pytest.approx(244 * 22 / 100)


def test_resolve_via_confident_name(dataset):
    """A name that matches exactly one food proceeds like a key does."""
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(name="lemon juice", measure="cup", quantity=1)
    )
    assert unresolved == []
    assert set(amounts) == set(DAILY_NUTRIENTS)
    assert amounts["calories"].value == pytest.approx(244 * 22 / 100)


# Mutation-checked 2026-12-23: ledger row idea 324 — answer an ambiguous name
# with its first candidate instead of refusing and this goes red.
def test_ambiguous_name_is_unresolved(dataset):
    """MUTATION GUARD for idea 324 — "rice" matches raw AND cooked rice —
    refusing is the whole point: guessing either one is the failure pinned."""
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(name="rice", measure="cup", quantity=1)
    )
    assert amounts == {}
    assert len(unresolved) == 1
    assert isinstance(unresolved[0], Unresolved)
    assert unresolved[0].reason == "ambiguous_food"
    # The refusal names the candidates, so the host can re-ask: the keys are
    # data on the options — the exact value a re-ask carries — because idea
    # 316 keeps machine identifiers out of the detail prose.
    values = {opt.value for opt in unresolved[0].options}
    assert "usda:168877" in values
    assert "usda:168878" in values


# Mutation-checked 2026-12-23: ledger row idea 324 — answer an unknown key
# with a guessed food instead of the refusal and this goes red.
def test_unknown_food_key_is_unresolved(dataset):
    """MUTATION GUARD for idea 324 — a key the dataset does not hold is the
    dataset's fact, not a licence to substitute some other food's numbers."""
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key="usda:999999999", measure="cup", quantity=1)
    )
    assert amounts == {}
    assert len(unresolved) == 1
    assert unresolved[0].reason == "unknown_food_key"


def test_blocked_line_propagates_as_unresolved(dataset):
    """Onion's cup is published only chopped or sliced: a bare "1 cup" is
    under-specified, evaluate_line blocks the whole line, and the block —
    with its re-ask options — IS the answer. Never a guessed 160 g."""
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=ONIONS, measure="cup", quantity=1)
    )
    assert amounts == {}
    assert len(unresolved) == 1
    assert unresolved[0].reason == "qualifier_required"
    # The re-ask choices survive the block: the host can offer them.
    assert unresolved[0].options


def test_qualifier_resolves_the_blocked_portion(dataset):
    """The re-ask the refusal offered is the fix: "cup, chopped" weighs."""
    amounts, unresolved = resolve_logged_food(
        dataset,
        LoggedFood(food_key=ONIONS, measure="cup", quantity=1,
                   qualifier="chopped"),
    )
    assert unresolved == []
    assert set(amounts) == set(DAILY_NUTRIENTS)
    # 1 chopped cup = 160 g, not the 115 g of a sliced one.
    assert amounts["calories"].value == pytest.approx(160 * 40 / 100)


def test_zero_quantity_is_not_zero_kcal(dataset):
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=LEMON_JUICE, measure="cup", quantity=0)
    )
    assert amounts == {}
    assert len(unresolved) == 1
    assert unresolved[0].reason == "zero_quantity"


def test_mass_measure_is_definitional(dataset):
    """"150 g" needs no portion row — the unit table already knows it."""
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=LEMON_JUICE, measure="g", quantity=150)
    )
    assert unresolved == []
    assert amounts["calories"].value == pytest.approx(150 * 22 / 100)


def test_entry_must_name_a_food():
    with pytest.raises(ValueError):
        LoggedFood(measure="cup", quantity=1)


# --- ledger-pinned failure modes (idea 324) ---------------------------------


def _partial_report_dataset(tmp_path):
    """A one-food dataset built through the public writer: it reports calories
    and protein and says NOTHING about carbs or fat."""
    path = str(tmp_path / "partial.sqlite")
    build_dataset(
        path,
        sources=[SourceRecord(
            provider="usda",
            dataset_version="April 2025",
            retrieved_at="2025-04-01",
            license="CC0-1.0",
            record_count=1,
        )],
        foods=[{"key": PARTIAL, "name": "Partial, reported food",
                "provider": "usda", "source_id": "1"}],
        portions=[{"food_key": PARTIAL, "measure": "Cup", "grams": 100.0,
                   "method": "measured", "confidence": 0.95,
                   "source_id": "1"}],
        nutrients=[
            {"food_key": PARTIAL, "nutrient": "calories", "per_100g": 50.0,
             "unit": "kcal", "method": "measured", "confidence": 0.95,
             "source_id": "1"},
            {"food_key": PARTIAL, "nutrient": "protein", "per_100g": 10.0,
             "unit": "g", "method": "measured", "confidence": 0.95,
             "source_id": "1"},
        ],
        builder="test",
    )
    return load_dataset(path)


# Mutation-checked 2026-12-23: ledger row idea 324 — zero-fill a nutrient the
# source does not report in _composition and this goes red.
def test_unreported_nutrient_is_unknown_never_zero(tmp_path):
    """MUTATION GUARD for idea 324 — the source reports calories and protein
    and is SILENT on carbs and fat: those two come back nutrient_not_reported
    — unknown, never a silent zero, never silently dropped either."""
    dataset = _partial_report_dataset(tmp_path)
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=PARTIAL, measure="g", quantity=100)
    )
    # The reported nutrients resolve from the dataset's own rows...
    assert amounts["calories"].value == pytest.approx(50.0)
    assert amounts["protein"].value == pytest.approx(10.0)
    # ...and the unreported ones are explicit refusals naming the nutrient —
    # never 0, and never missing from the answer.
    assert set(amounts) == {"calories", "protein"}
    assert {u.reason for u in unresolved} == {"nutrient_not_reported"}
    details = " ".join(u.detail for u in unresolved)
    assert "carbs" in details and "fat" in details


# Mutation-checked 2026-12-23: ledger row idea 324 — let a zero quantity
# through as a resolved zero (or answer an under-specified portion with a
# guess) and this goes red.
def test_zero_or_under_specified_quantity_stays_unresolved(dataset):
    """MUTATION GUARD for idea 324 — zero and under-specified both persist as
    the refusal: the entry keeps the unresolved, never a resolved zero."""
    # Zero quantity: an unknown amount, not 0 kcal.
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=LEMON_JUICE, measure="cup", quantity=0)
    )
    assert amounts == {}
    assert [u.reason for u in unresolved] == ["zero_quantity"]
    # Under-specified: a bare "1 cup" onion is chopped OR sliced — refused
    # with its re-ask options, never resolved to either weight.
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=ONIONS, measure="cup", quantity=1)
    )
    assert amounts == {}
    assert [u.reason for u in unresolved] == ["qualifier_required"]
    assert unresolved[0].options  # the re-ask choices survive the block


# Mutation-checked 2026-12-23: ledger row idea 324 — answer a missing portion
# with a guessed weight and this goes red.
def test_measure_without_a_published_portion_is_unresolved(dataset):
    """MUTATION GUARD for idea 324 — the dataset slices bread and cheese but
    never honey: logging honey by "slice" is a measure/portion mismatch — the
    refusal is no_portion_data, never a guessed weight."""
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=HONEY, measure="slice", quantity=1)
    )
    assert amounts == {}
    assert len(unresolved) == 1
    assert unresolved[0].reason == "no_portion_data"


_ENTRIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries (
    entry_id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    food TEXT NOT NULL,
    portion TEXT NOT NULL,
    slot TEXT NOT NULL,
    notes TEXT NOT NULL,
    provenance TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    schema_version TEXT NOT NULL
);
"""


# Mutation-checked 2026-12-23: ledger row idea 324 — drop a field in any of
# the three serializers (or break a reconstruction) and this goes red.
def test_a_resolved_entry_survives_every_serialization_path_unchanged(
        tmp_path, dataset):
    """MUTATION GUARD for idea 324 — an entry with resolved amounts survives
    the contract serializer, the diary export document and the undo snapshot
    unchanged: each is reconstructed from its serialized form and compares
    equal to what went in."""
    # The resolver's honest output for one logged food: lemon juice, 1 cup.
    # The entry carries the resolver's resolved amount — 1 cup = 244 g — and
    # the kcal below is what that resolved weight is worth per the dataset.
    amounts, unresolved = resolve_logged_food(
        dataset, LoggedFood(food_key=LEMON_JUICE, measure="cup", quantity=1)
    )
    assert unresolved == []
    resolved_grams = 244.0
    assert amounts["calories"].value == pytest.approx(resolved_grams * 22 / 100)

    # (a) The contract's Entry serializer: the entry round-trips through
    # to_dict/from_dict unchanged, resolved amount intact.
    entry = Entry(
        id="e1",
        created_at="2026-12-23T00:00:00",
        updated_at="2026-12-23T00:00:00",
        foods=(DiaryFood(food="Lemon juice, raw", quantity=resolved_grams),),
        provenance="manual",
    )
    restored = Entry.from_dict(entry.to_dict())
    assert restored == entry
    assert restored.to_dict() == entry.to_dict()
    assert restored.foods[0].quantity == pytest.approx(resolved_grams)

    # (b) The diary export path: the same entry as the diary stores it — the
    # resolved amount riding in the portion — exports to a document and
    # reconstructs from the serialized file unchanged.
    db_path = str(tmp_path / "diary.db")
    dest = tmp_path / "diary-export.json"
    conn = sqlite3.connect(db_path)
    conn.executescript(_ENTRIES_SCHEMA)
    conn.execute(
        "INSERT INTO entries (entry_id, day, food, portion, slot, notes, "
        "provenance, created_at, updated_at, schema_version) VALUES "
        "('e1', '2026-12-23', 'Lemon juice, raw', '244 g', 'breakfast', '', "
        "'manual', '2026-12-23T00:00:00', '2026-12-23T00:00:00', '1')"
    )
    conn.commit()
    conn.close()
    export_diary(db_path, dest)
    reloaded = json.loads(dest.read_text(encoding="utf-8"))
    (exported,) = reloaded["entries"]
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT entry_id, day, food, portion, slot, notes, provenance, "
        "created_at, updated_at, schema_version FROM entries "
        "WHERE entry_id = 'e1'"
    ).fetchone()
    conn.close()
    assert exported == {
        "entryId": row[0], "day": row[1], "food": row[2], "portion": row[3],
        "slot": row[4], "notes": row[5], "provenance": row[6],
        "createdAt": row[7], "updatedAt": row[8], "schemaVersion": int(row[9]),
    }
    assert exported["portion"] == "244 g"  # the resolver's resolved amount

    # (c) The undo snapshot: the snapshot envelope round-trips through
    # to_dict/from_dict unchanged, entry intact.
    snapshot = UndoSnapshot(entry=entry)
    restored_snapshot = UndoSnapshot.from_dict(snapshot.to_dict())
    assert restored_snapshot.entry == entry
    assert restored_snapshot.to_dict() == snapshot.to_dict()