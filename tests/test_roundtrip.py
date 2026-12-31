"""Round-trip tests for the diary store: seed -> import -> day totals, then
add/edit/delete, then add/move/undo.

The move cycle at the bottom is new (idea 418, card t_aa6efb4d): it drives
``move_entry`` end to end against the same temp-DB seam -- the storage move,
the day-totals recompute, and the revert-only-the-day undo -- proving the
three together with no schema change. The cycle tests above are the preserved
diary lineage's own, restored byte-identical from ``d879d11f`` after PR #54
removed them with the rest of the diary product.
"""

import os
import sqlite3

import pytest

from foodcore.diary import db

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sample.csv")


@pytest.fixture()
def conn(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "diary.db"))
    db.init_db(conn)
    yield conn
    conn.close()


def test_seeded_csv_import_then_per_day_kcal_totals(conn):
    """The committed sample CSV seeds a fresh store, and the day totals are the SUM over its rows."""
    assert db.import_csv(FIXTURE, db=conn) == 4

    # Per-day kcal totals over the seeded rows:
    #   2026-11-25 -> Oats with banana and peanut butter (420) + Turkey sandwich (540) = 960
    #   2026-11-26 -> Grilled salmon with vegetables (610)                       = 610
    #   2026-11-27 -> Herbal tea (NULL)                                          -> 0, not a guess
    assert db.day_totals(db=conn) == {
        "2026-11-25": 960.0,
        "2026-11-26": 610.0,
        "2026-11-27": 0.0,
    }


# Mutation-checked 2026-12-08: ledger row #11 (idea 7) -- cache the day totals instead of summing them on demand and this goes red.
def test_add_edit_delete_cycle_totals_reflect_the_remaining_rows(conn):
    """One full add -> edit -> delete cycle, and the day totals follow the rows."""
    assert db.import_csv(FIXTURE, db=conn) == 4
    seeded_totals = db.day_totals(db=conn)

    # add: a new eating occasion lands on an existing day and moves its total.
    entry_id = db.add_entry("2026-11-25", "Pizza with pepperoni", kcal=350.0, db=conn)
    assert db.day_totals(db=conn)["2026-11-25"] == 1310.0

    # edit: changing the title and kcal moves the total again.
    updated = db.update_entry(
        entry_id, {"title": "Pizza with pepperoni and mushrooms", "kcal": 425.0}, db=conn
    )
    assert updated is not None
    assert updated["title"] == "Pizza with pepperoni and mushrooms"
    assert updated["kcal"] == 425.0
    assert db.day_totals(db=conn)["2026-11-25"] == 1385.0

    # delete: the row is gone and the totals fall back to the seeded rows only.
    assert db.delete_entry(entry_id, db=conn) is True
    assert db.get_entry(entry_id, db=conn) is None
    assert db.day_totals(db=conn) == seeded_totals


# --- the one-tap move cycle: add -> move -> undo, end to end (idea 418) -----------


def test_add_move_undo_cycle_the_row_and_the_totals_come_back_exactly(conn):
    """One full add -> move -> undo cycle through the storage seam.

    The move writes one column -- ``when`` -- and the day totals follow the
    row; the undo reverts only the day, and the totals return to the pre-move
    state. Every other column of the row is identical at every step, which is
    also the no-schema-change proof: the same columns read back the same way
    before the move, after it, and after the undo.
    """
    # Seed: one fully-populated entry on 2026-11-25 -- every column set, so a
    # move that re-stamped kind, note, tags, or the ``source`` provenance
    # would be caught below -- plus an anchor entry on each day, so both days
    # are in the totals before and after and the deltas are literal.
    entry_id = db.add_entry(
        "2026-11-25",
        "Grilled salmon with vegetables",
        kind="meal",
        note="leftovers, reheated",
        kcal=610.0,
        tags="fish,dinner",
        source="imported",
        db=conn,
    )
    db.add_entry("2026-11-25", "Turkey sandwich", kcal=540.0, db=conn)
    db.add_entry("2026-11-26", "Oats with banana", kcal=420.0, db=conn)
    seeded = db.get_entry(entry_id, db=conn)
    seeded_totals = db.day_totals(db=conn)
    assert seeded_totals == {"2026-11-25": 1150.0, "2026-11-26": 420.0}

    # move: the entry lands on the other day ...
    moved = db.move_entry(entry_id, "2026-11-26", db=conn)
    after_move = db.get_entry(entry_id, db=conn)
    assert moved == after_move
    assert after_move["when"] == "2026-11-26"
    # ... and every other column is exactly the seeded row: id, kind, title,
    # note, kcal, tags, and the ``source`` provenance -- moving never
    # re-stamps where the row's data came from.
    assert {k: v for k, v in after_move.items() if k != "when"} == {
        k: v for k, v in seeded.items() if k != "when"
    }
    # The totals followed the row: the old day lost exactly what the new day
    # gained (610.0). Totals are summed on demand, so they can never disagree
    # with the move.
    assert db.day_totals(db=conn) == {"2026-11-25": 540.0, "2026-11-26": 1030.0}

    # undo: the one-tap undo reverts only the day -- the same ``move_entry``
    # back to the original day, and nothing else.
    undone = db.move_entry(entry_id, "2026-11-25", db=conn)
    after_undo = db.get_entry(entry_id, db=conn)
    assert undone == after_undo
    # The row is exactly the seeded row again -- ``when`` restored, every
    # other column untouched by the round trip.
    assert after_undo == seeded
    # ... and the totals are the pre-move totals, day for day.
    assert db.day_totals(db=conn) == seeded_totals


def test_a_same_day_move_is_a_no_op_for_the_row_and_the_totals(conn):
    """A move to the day the entry is already on changes nothing: the row does
    not budge and the totals do not move -- not even a write of the same
    value."""
    entry_id = db.add_entry("2026-11-25", "Pizza with pepperoni", kcal=350.0, db=conn)
    before = db.get_entry(entry_id, db=conn)
    totals_before = db.day_totals(db=conn)
    changes_before = conn.total_changes

    result = db.move_entry(entry_id, "2026-11-25", db=conn)

    assert result == before
    assert db.get_entry(entry_id, db=conn) == before
    assert db.day_totals(db=conn) == totals_before
    # No INSERT/UPDATE/DELETE ran at all, not even a write of the same value.
    assert conn.total_changes == changes_before
