"""Reference model + seeded sequence generator for the diary's toast/edit-sheet seam.

Test support only: stdlib plus ``foodcore.diary`` -- the seam under test. Nothing
here is imported by the app; the only consumer is ``tests/test_diary_model.py``
until the fuzzer card lands.

## The seam this mirrors (traced against this checkout, HEAD 111f24a)

``foodcore.diary`` (``foodcore/diary/``) is NOT a persistent store with a history
stack. It is the diary's transient toast + inline edit sheet:

- ``LogEntry`` -- the entry: day, meal slot, kcal, optional note.
- A successful log mints a ``LogToast`` carrying the logged summary, the
  recent-entry pointer (``entry=``) and a one-tap undo handler minted by
  ``undo_handler_for(entry, remove=...)``. The toast auto-expires after
  ``TOAST_WINDOW_SECONDS``; an undo that arrives late (or is never used) keeps
  the entry exactly as it was written.
- ``LogToast.confirm(now=...)`` applies the tap: True when the just-logged
  entry was taken back, False when there was nothing to undo (no handler, or
  the window had elapsed).
- Tapping an entry opens an ``EditSheet`` whose draft the controls edit;
  ``save_edits()`` persists the draft through the host's upsert
  (``save_handler_for(save=...)``) and ``delete_entry()`` takes the entry back
  through ``delete_handler_for(entry, remove=...)``. Both return False when the
  respective control was never minted.
- Only the LAST logged entry is ever undoable: each successful log mints a
  fresh pointer and no history is kept.

The seam itself reports booleans per operation -- it has no receipt or digest.
The storage the seam's own tests drive is a plain ``list[LogEntry]`` with
host-supplied ``remove``/``save`` callables, freshly instantiated per test (see
``tests/test_diary.py``). This module therefore defines the receipt: a
canonical string over the surviving entries (in log order) plus whether an undo
is currently available, and ``RunResult`` additionally carries the per-operation
booleans the seam returned.

## Degenerate-op semantics both sides mirror

- ``undo`` with nothing to undo (no live toast/pointer) -> False, no change.
- ``undo`` whose pointed entry was already deleted -> False, no change, and the
  tap consumes the pointer either way (the seam keeps no history).
- ``edit`` of a deleted entry: the sheet's target is the most recent SURVIVING
  entry; with an empty diary there is nothing to tap -> False, no change.
- ``re-log`` after undo is a plain fresh log at the storage layer: a new entry,
  a new pointer, a new toast. ``re-log`` on an empty diary also succeeds --
  "again" is a UI affordance, not a storage precondition.
- ``delete`` (the sheet's Delete on the most recent entry) with an empty diary
  -> False, no change.

The clock is frozen (``EPOCH``, inside the toast window), so auto-expiry is not
exercised here -- the seam's own tests cover it, and ``DiarySeamHarness`` takes
``now=`` so a future fuzzer can drive it.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from foodcore.diary import (
    EditSheet,
    LogEntry,
    LogToast,
    delete_handler_for,
    save_handler_for,
    undo_handler_for,
)

#: The operations a sequence is made of. ``re-log`` repeats the most recent
#: entry's fields; ``delete`` is the edit sheet's Delete on the most recent
#: entry (full removal of that entry -- the seam has no clear-all).
OpType = Literal["log", "edit", "undo", "re-log", "delete"]

#: Ops that carry entry fields.
_LOG_FIELDS = ("log", "edit", "re-log")

#: Fixed instant every toast is minted against (frozen clock, inside the
#: window), so sequences are deterministic.
EPOCH = datetime(2026, 1, 1, 12, 0, 0)


@dataclass(frozen=True)
class Operation:
    """One operation in a sequence; log-family ops carry the entry fields."""

    op: OpType
    day: str | None = None
    meal: str | None = None
    kcal: float | None = None
    note: str | None = None


@dataclass(frozen=True)
class RunResult:
    """What one side returned for one sequence."""

    results: tuple[bool, ...]
    receipt: str
    entries: tuple[tuple[str, str, float, str | None], ...]


def _format_receipt(
    entries: list[tuple[str, str, float, str | None]], undoable: bool
) -> str:
    """The canonical receipt: surviving entries in log order + undo availability.

    The seam reports booleans, not digests, so this is the digest the test
    support defines; both sides format identically, so equal state means an
    equal string.
    """
    body = ";".join(f"{day}|{meal}|{kcal!r}|{note!r}" for day, meal, kcal, note in entries)
    return f"{body}#{'undo' if undoable else 'idle'}"


# ---------------------------------------------------------------------------
# Reference model
# ---------------------------------------------------------------------------


class ReferenceModel:
    """Plain in-memory mirror of the seam's storage semantics (stdlib only).

    Entries carry a monotonically increasing ordinal minted at log time; the
    undo pointer names the ordinal the most recent log minted, exactly like the
    real seam's recent-entry pointer names the entry that log produced. Edits
    replace fields at an ordinal without moving it; deletes drop the most
    recent entry; every undo tap consumes the pointer (the seam keeps no
    history, so a second undo has nothing to take back).
    """

    def __init__(self) -> None:
        self._entries: list[tuple[int, tuple[str, str, float, str | None]]] = []
        self._next_ordinal = 0
        self._pointer: int | None = None

    def _mint(self) -> int:
        ordinal = self._next_ordinal
        self._next_ordinal += 1
        return ordinal

    def log(self, day: str, meal: str, kcal: float, note: str | None = None) -> bool:
        ordinal = self._mint()
        self._entries.append((ordinal, (day, meal, kcal, note)))
        self._pointer = ordinal
        return True

    def re_log(self, day: str, meal: str, kcal: float, note: str | None = None) -> bool:
        # Re-logging after undo is a plain fresh log at the storage layer.
        return self.log(day, meal, kcal, note)

    def edit(self, day: str, meal: str, kcal: float, note: str | None = None) -> bool:
        if not self._entries:
            # Nothing to tap: editing a deleted/missing entry changes nothing.
            return False
        ordinal, _ = self._entries[-1]
        self._entries[-1] = (ordinal, (day, meal, kcal, note))
        return True

    def undo(self) -> bool:
        pointer = self._pointer
        self._pointer = None  # every tap consumes the pointer: no history kept
        if pointer is None:
            return False
        for i, (ordinal, _) in enumerate(self._entries):
            if ordinal == pointer:
                del self._entries[i]
                return True
        return False  # the pointed entry was already deleted

    def delete(self) -> bool:
        if not self._entries:
            return False
        self._entries.pop()
        return True

    # -- queries (the surface the generator reads) --

    def entries(self) -> list[tuple[str, str, float, str | None]]:
        return [fields for _, fields in self._entries]

    def last_entry(self) -> tuple[str, str, float, str | None] | None:
        return self._entries[-1][1] if self._entries else None

    def undoable(self) -> bool:
        return any(ordinal == self._pointer for ordinal, _ in self._entries)

    def receipt(self) -> str:
        return _format_receipt(self.entries(), self.undoable())


# ---------------------------------------------------------------------------
# The real seam, driven through its public API
# ---------------------------------------------------------------------------


class DiarySeamHarness:
    """The real seam (``foodcore.diary``) over a minimal host store.

    The host store is the plain ``list[LogEntry]`` the seam's own tests use,
    freshly instantiated per harness. Every mutation goes through the seam's
    public API -- ``LogToast.after_log``/``confirm``, an ``EditSheet`` with
    ``save_edits()``, and the handlers minted by ``undo_handler_for`` /
    ``save_handler_for`` / ``delete_handler_for`` -- so a sequence run here
    exercises the real code path, not a copy of it.

    The undo pointer is tracked by the ordinal minted at log time, keyed on the
    logged ``LogEntry`` object's id (the toast and its handler keep that object
    alive). Every ``LogEntry`` that can reach ``remove`` was registered at log
    time, and logging re-registers any recycled id before it can be used.
    """

    def __init__(self, now: datetime | None = None) -> None:
        self._now = now if now is not None else EPOCH
        self._log: list[LogEntry] = []  # surviving entries, log order
        self._ordinals: list[int] = []  # parallel: each entry's log ordinal
        self._ordinal_by_id: dict[int, int] = {}
        self._next_ordinal = 0
        self._toast: LogToast | None = None
        self._pointer_ordinal: int | None = None

    def _remove(self, target: LogEntry) -> bool:
        ordinal = self._ordinal_by_id.get(id(target))
        if ordinal is None:
            return False
        for i, entry_ordinal in enumerate(self._ordinals):
            if entry_ordinal == ordinal:
                del self._log[i]
                del self._ordinals[i]
                return True
        return False  # the pointed entry was already deleted

    def log(self, day: str, meal: str, kcal: float, note: str | None = None) -> bool:
        entry = LogEntry(day=day, meal=meal, kcal=kcal, note=note)
        ordinal = self._next_ordinal
        self._next_ordinal += 1
        self._ordinal_by_id[id(entry)] = ordinal
        self._log.append(entry)
        self._ordinals.append(ordinal)
        self._pointer_ordinal = ordinal
        self._toast = LogToast.after_log(
            f"Logged: {note or meal}",
            entry=entry,
            undo=undo_handler_for(entry, remove=self._remove),
            now=self._now,
        )
        return True

    def re_log(self, day: str, meal: str, kcal: float, note: str | None = None) -> bool:
        # A re-log mints a fresh write through the same path a log does.
        return self.log(day, meal, kcal, note)

    def edit(self, day: str, meal: str, kcal: float, note: str | None = None) -> bool:
        if not self._log:
            # Nothing to tap: editing a deleted/missing entry changes nothing.
            return False
        ordinal = self._ordinals[-1]
        entry = self._log[-1]

        def upsert(edited: LogEntry) -> bool:
            # The host's upsert: an edit replaces the entry in place, keeping
            # its ordinal so the toast's pointer still names this log event.
            for i, entry_ordinal in enumerate(self._ordinals):
                if entry_ordinal == ordinal:
                    self._log[i] = edited
                    self._ordinal_by_id[id(edited)] = ordinal
                    return True
            return False

        sheet = EditSheet(
            entry=entry,
            draft=LogEntry(day=day, meal=meal, kcal=kcal, note=note),
            save=save_handler_for(save=upsert),
            delete=delete_handler_for(entry, remove=self._remove),
        )
        return sheet.save_edits()

    def undo(self) -> bool:
        if self._toast is None:
            return False
        result = self._toast.confirm(self._now)
        self._toast = None  # every tap consumes the toast: no history kept
        self._pointer_ordinal = None
        return result

    def delete(self) -> bool:
        if not self._log:
            return False
        entry = self._log[-1]
        return delete_handler_for(entry, remove=self._remove)()

    # -- queries (the surface the generator reads) --

    def entries(self) -> list[tuple[str, str, float, str | None]]:
        return [(e.day, e.meal, e.kcal, e.note) for e in self._log]

    def last_entry(self) -> tuple[str, str, float, str | None] | None:
        return self.entries()[-1] if self._log else None

    def undoable(self) -> bool:
        if self._toast is None or self._toast.is_expired(self._now):
            return False
        return any(o == self._pointer_ordinal for o in self._ordinals)

    def receipt(self) -> str:
        return _format_receipt(self.entries(), self.undoable())


# ---------------------------------------------------------------------------
# Applying a sequence to either side
# ---------------------------------------------------------------------------


def apply_op(store: ReferenceModel | DiarySeamHarness, op: Operation) -> bool:
    """Apply one operation; both sides expose the same method names."""
    if op.op in _LOG_FIELDS:
        if op.day is None or op.meal is None or op.kcal is None:
            raise ValueError(f"{op.op!r} operation requires day/meal/kcal: {op!r}")
        method = {"log": store.log, "edit": store.edit, "re-log": store.re_log}[op.op]
        return bool(method(op.day, op.meal, op.kcal, op.note))
    if op.op == "undo":
        return bool(store.undo())
    if op.op == "delete":
        return bool(store.delete())
    raise ValueError(f"unknown operation: {op!r}")


def run_on_real(ops: list[Operation]) -> RunResult:
    """Run one sequence against the real seam over a fresh host store."""
    harness = DiarySeamHarness()
    results = tuple(apply_op(harness, op) for op in ops)
    return RunResult(results=results, receipt=harness.receipt(), entries=tuple(harness.entries()))


def run_on_reference(ops: list[Operation]) -> RunResult:
    """Run one sequence against the reference model."""
    model = ReferenceModel()
    results = tuple(apply_op(model, op) for op in ops)
    return RunResult(results=results, receipt=model.receipt(), entries=tuple(model.entries()))


def compare(real: RunResult, ref: RunResult) -> str | None:
    """None when both sides agree; otherwise a human-readable mismatch."""
    if real.results != ref.results:
        return f"per-op results differ:\n  real={real.results}\n  ref ={ref.results}"
    if real.receipt != ref.receipt:
        return f"final receipts differ:\n  real={real.receipt}\n  ref ={ref.receipt}"
    if real.entries != ref.entries:
        return f"final entries differ:\n  real={real.entries}\n  ref ={ref.entries}"
    return None


# ---------------------------------------------------------------------------
# Seeded sequence generator
# ---------------------------------------------------------------------------

_DAYS = ("2026-01-01", "2026-01-02", "2026-01-03")
_MEALS = ("breakfast", "lunch", "dinner")
_NOTES = ("mom cooked", "pizza", "salad", None)

# Operation weights, gated on what the store currently allows so every emitted
# operation is executable (see the degenerate cases in the module docstring):
# log is always allowed; edit/re-log/delete need an entry to act on; undo needs
# a live, unexpired pointer whose entry still survives.
_WEIGHTS = {"log": 3.0, "edit": 2.0, "undo": 2.0, "re-log": 1.0, "delete": 2.0}


def generate_sequence(
    rng: random.Random,
    store: ReferenceModel | DiarySeamHarness | None = None,
    max_len: int = 50,
) -> list[Operation]:
    """Emit a deterministic, executable operation sequence for ``rng``.

    ``store`` supplies the executability state and is applied to as operations
    are emitted, so pass a fresh one (or ``None``, which mints a
    ``ReferenceModel``) -- the same seed always reproduces the identical list.
    The length is drawn once, up to ``max_len``; each step then draws one
    weighted choice and, for the log-family ops, the entry fields: log/edit
    draw fresh day/meal/kcal/note, re-log repeats the most recent entry's
    fields, undo/delete carry none.
    """
    if store is None:
        store = ReferenceModel()
    ops: list[Operation] = []
    for _ in range(rng.randint(1, max_len)):
        available: list[tuple[str, float]] = [("log", _WEIGHTS["log"])]
        if store.entries():
            available += [
                ("edit", _WEIGHTS["edit"]),
                ("re-log", _WEIGHTS["re-log"]),
                ("delete", _WEIGHTS["delete"]),
            ]
            if store.undoable():
                available.append(("undo", _WEIGHTS["undo"]))
        total = sum(weight for _, weight in available)
        r = rng.random() * total
        chosen = "log"
        cumulative = 0.0
        for op_name, weight in available:
            cumulative += weight
            if r <= cumulative:
                chosen = op_name
                break
        if chosen == "re-log":
            day, meal, kcal, note = store.last_entry()
            op = Operation(op="re-log", day=day, meal=meal, kcal=kcal, note=note)
        elif chosen in ("log", "edit"):
            op = Operation(
                op=chosen,
                day=rng.choice(_DAYS),
                meal=rng.choice(_MEALS),
                kcal=rng.uniform(100.0, 1000.0),
                note=rng.choice(_NOTES),
            )
        else:
            op = Operation(op=chosen)
        ops.append(op)
        apply_op(store, op)
    return ops