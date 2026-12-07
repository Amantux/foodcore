"""The diary CSV importer — reads files, writes through the store's writer.

The store owns every write to the ``entries`` table and owns the source
vocabulary that table defends (``manual`` | ``imported``). This module is the
file-facing half of that deal: it reads a CSV and hands each data row to
:func:`foodcore.store.add_entry` with ``source="imported"`` — hard-coded here,
because the CSV format carries no source column of its own and the provenance
of an imported row is a fact about the *act* of import, not about the row.

It owns no SQL of its own (never constructs a statement, never touches a cursor)
and no connection of its own (the caller passes in the connection it got from
:func:`foodcore.store.init_db`). Whatever a CSV row claims, this path can only
ever write ``imported`` — there is no way to steer it toward ``manual``,
``generated`` or ``planned``, and the store is the single place that could.

The CSV carries no user and names no food, so the host supplies the
``user_id`` whose diary is being imported, and every row lands on the slot
 ``(user_id, date, meal, "")``: the empty entry is the CSV's own silence about
the food's name, and it keeps exactly one imported row per day-meal, as the
flat CSV describes one.
"""
from __future__ import annotations

import csv
import sqlite3

from . import store

__all__ = ("import_csv",)

#: The entry name an imported row carries: the CSV names no food, so the slot
#: key falls back to the empty entry — one imported row per (user, day, meal).
_IMPORTED_ENTRY = ""


def import_csv(conn: sqlite3.Connection, path: str, user_id: str) -> int:
    """Import the diary CSV at ``path`` through the store's single writer.

    The CSV's header row is ``date,meal,kcal,note`` and nothing more — there is
    deliberately no source column; an entry written here is always stamped
    ``source="imported"``.

    Returns the number of rows written. A data row with a blank required field
    or an unparseable ``kcal`` is skipped, not counted. A row whose slot is
    already present is treated as already imported — the collision is absorbed
    as a no-op rather than an overwrite, so re-importing the same file is safe
    and idempotent. The store's write is an upsert, so the importer checks the
    slot through the store's read path before writing: a row that is already
    there, and its provenance, stand.

    :param conn: the connection from :func:`foodcore.store.init_db`; the caller
        owns it from here on.
    :param path: filesystem path to the diary CSV.
    :param user_id: the user whose diary the CSV is imported into.
    :return: how many rows this call actually wrote to the table.
    """
    written = 0
    with open(path, "r", newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        for index, row in enumerate(reader):
            if index == 0:
                # Header row: date,meal,kcal,note. Never a data row.
                continue
            fields = list(row) + [""] * max(0, 4 - len(row))
            date = fields[0].strip()
            meal = fields[1].strip()
            kcal_raw = fields[2].strip()
            note = fields[3].strip()
            if not date or not meal or not kcal_raw:
                # A blank required field means the row is not importable.
                continue
            try:
                kcal = float(kcal_raw)
            except ValueError:
                # An unparseable kcal means the row is not importable.
                continue
            # The slot stands already when an entry-less row sits on this
            # day/meal: absorbed as a no-op, never overwritten.
            standing = store.get_entries(conn, user_id, date=date, meal=meal)
            if any(standing_row["entry"] == _IMPORTED_ENTRY for standing_row in standing):
                continue
            store.add_entry(
                conn, user_id, date, meal, _IMPORTED_ENTRY, kcal, note,
                source="imported",
            )
            written += 1
    return written