"""Seeded mutation/undo sequence fuzzer for the diary's toast/edit-sheet seam.

Builds on ``tests/diary_model.py`` (task t_ae67244b): the in-memory reference
model, the seeded executable-sequence generator, and the ``DiarySeamHarness``
that drives the REAL ``foodcore.diary`` seam over a fresh host store. Every
seeded sequence is driven against both sides in lockstep:

* every step's result AND canonical receipt must agree across the two sides --
  the receipt (surviving entries in log order + undo availability) is the
  digest ``tests/diary_model.py`` defines for a seam that only reports
  booleans, so equal state means an equal string;
* after EVERY sequence the real store's receipt must equal the reference
  model's (``compare``), so drift anywhere in the sequence fails the run;
* per-step invariants the seam itself promises, probed inside the runner:

  1. undo-of-undo: after a successful undo, one more Undo tap must return
     False and leave the canonical state exactly as it was -- the extra tap
     restores/preserves the previous state instead of eating a second entry
     or leaving residue (the seam keeps no history: every tap consumes the
     pointer). A failed undo tap must likewise change nothing.
  2. double-tap equals a single tap on the seam's repeated-write path: this
     checkout's ``re-log`` is a plain fresh log at the storage layer (a new
     entry per tap -- two taps are two entries, never one, per the model's
     own docstring), so the card's "double-tap re-log equals a single re-log"
     maps onto the in-place write the edit sheet persists: tapping Save twice
     with the same draft must leave the canonical digest unchanged. The
     fresh-write side of re-log is covered by the per-step cross-side
     agreement: every tap must land exactly where the model says it lands.
  3. a full delete leaves the store empty but the window open: whenever a
     delete empties the store the state must be empty, yet ``undoable()`` is
     True -- the windowed delete toast holds the one entry it deleted last --
     and the delete probe stays False. The undo tap is deliberately not probed
     here (it would restore the entry and desync the sequence); the restore
     path is covered by the ledger guards in ``tests/test_diary_model.py``.

Determinism / replay: the default seeds are module-level constants and the
same seed always reproduces the identical sequence and run. Set
``FOODCORE_DIARY_FUZZ_SEED`` to one seed or a comma-separated list to rerun
the loop with specific seeds. Every assertion message carries the failing
seed and the full operation sequence, so any failure replays exactly::

    FOODCORE_DIARY_FUZZ_SEED=123 python3 -m pytest -q tests/test_diary_fuzz.py
"""
import os
import random

from tests.diary_model import (
    DiarySeamHarness,
    Operation,
    ReferenceModel,
    RunResult,
    apply_op,
    compare,
    generate_sequence,
)

#: The fixed default seeds: a spread of eight, enough coverage to stay
#: deterministic and fast in CI (each seed = one fresh real store + a fresh
#: reference model, sequences up to ``SEQUENCE_LENGTH`` ops).
DEFAULT_SEEDS = (101, 202, 303, 404, 505, 606, 707, 808)

#: Sequence length cap -- the generator draws one length per seed, 1..this.
SEQUENCE_LENGTH = 50

#: Env var for rerunning the loop with specific seeds (single or comma-separated).
SEED_ENV_VAR = "FOODCORE_DIARY_FUZZ_SEED"


def _active_seeds() -> tuple[int, ...]:
    """The seeds this run fuzzes: the env-var override, else the constants."""
    raw = os.environ.get(SEED_ENV_VAR, "").strip()
    if not raw:
        return DEFAULT_SEEDS
    try:
        seeds = tuple(int(part) for part in raw.split(",") if part.strip())
    except ValueError:
        raise AssertionError(
            f"{SEED_ENV_VAR} must be comma-separated integers, got {raw!r}"
        ) from None
    if not seeds:
        raise AssertionError(f"{SEED_ENV_VAR} is set but names no seeds: {raw!r}")
    return seeds


def _format_ops(ops: list[Operation]) -> str:
    """The full operation sequence, compact but exact enough to replay."""
    parts = []
    for op in ops:
        if op.op in ("undo", "delete"):
            parts.append(op.op)
        else:
            parts.append(f"{op.op}({op.day}/{op.meal}/{op.kcal!r}/{op.note!r})")
    return " ".join(parts)


class _SequenceRunner:
    """Drives one sequence against a fresh real harness AND reference model.

    Owns the seed and the full op list so every assertion message can carry
    them for exact replay. ``run()`` applies each op to both sides, checks
    the per-step cross-side agreement and the per-step invariants below, and
    finishes with the post-sequence receipt/digest equality check.
    """

    def __init__(self, seed: int | None, ops: list[Operation]) -> None:
        self.seed = seed
        self.ops = ops
        self.real = DiarySeamHarness()
        self.ref = ReferenceModel()
        self._real_results: list[bool] = []
        self._ref_results: list[bool] = []

    def _context(self, step: int, invariant: str) -> str:
        """The replay context every failure message carries: seed + full sequence."""
        origin = f"seed {self.seed}" if self.seed is not None else "hand-written sequence"
        return (
            f"{origin}, step {step} of {len(self.ops)} [{invariant}]:\n"
            f"  sequence: {_format_ops(self.ops)}"
        )

    def execute(self, op: Operation, step: int) -> None:
        before_receipt = self.real.receipt()
        real_result = apply_op(self.real, op)
        ref_result = apply_op(self.ref, op)
        after_receipt = self.real.receipt()
        ctx = self._context(step, f"op {op.op!r}")

        # Per-step cross-side agreement: result AND canonical receipt.
        assert real_result == ref_result, (
            f"{ctx}\n  cross-side result drift: real={real_result!r} ref={ref_result!r}"
        )
        assert after_receipt == self.ref.receipt(), (
            f"{ctx}\n  cross-side receipt drift: real={after_receipt!r} "
            f"ref={self.ref.receipt()!r}"
        )

        # Invariant 1: undo-of-undo. The seam keeps no history, so a second
        # tap after a successful undo must be consumed (False) and must leave
        # the previous state exactly as it was -- no second entry eaten, no
        # residue. A failed tap must change nothing either.
        if op.op == "undo":
            if real_result:
                probe = apply_op(self.real, Operation(op="undo"))
                assert probe is False, (
                    f"{ctx}\n  undo-of-undo went through twice: the seam keeps no history"
                )
                assert self.real.receipt() == after_receipt, (
                    f"{ctx}\n  undo-of-undo changed state: before={after_receipt!r} "
                    f"after={self.real.receipt()!r}"
                )
            else:
                assert self.real.receipt() == before_receipt, (
                    f"{ctx}\n  a failed undo tap changed state: before={before_receipt!r} "
                    f"after={self.real.receipt()!r}"
                )

        # Invariant 2: double-tap equals a single tap on the in-place write.
        # Same draft saved twice must leave the canonical digest unchanged
        # (the upsert replaces at the entry's ordinal; it never appends).
        if op.op == "edit":
            if real_result:
                again = apply_op(self.real, op)
                assert again is True, (
                    f"{ctx}\n  double-tap save of the same draft did not go through"
                )
                assert self.real.receipt() == after_receipt, (
                    f"{ctx}\n  double-tap save changed state: single={after_receipt!r} "
                    f"double={self.real.receipt()!r}"
                )

        # Invariant 3: a full delete leaves the store empty but the window
        # open. The windowed delete toast holds the one entry it deleted
        # last, so undoable() is True; the delete probe stays False (nothing
        # left to delete). The undo tap is NOT probed -- it would restore the
        # entry and desync the sequence (covered by the ledger guards in
        # tests/test_diary_model.py).
        if op.op == "delete":
            if real_result and not self.real.entries():
                assert self.real.undoable() is True, (
                    f"{ctx}\n  full delete lost the delete toast: the one "
                    f"ephemeral entry should still be undoable"
                )
                assert apply_op(self.real, Operation(op="delete")) is False, (
                    f"{ctx}\n  full delete left a deletable entry behind"
                )

        self._real_results.append(real_result)
        self._ref_results.append(ref_result)

    def finish(self) -> RunResult:
        """The post-sequence check: real store digest == reference model's."""
        real = RunResult(
            results=tuple(self._real_results),
            receipt=self.real.receipt(),
            entries=tuple(self.real.entries()),
        )
        ref = RunResult(
            results=tuple(self._ref_results),
            receipt=self.ref.receipt(),
            entries=tuple(self.ref.entries()),
        )
        mismatch = compare(real, ref)
        origin = f"seed {self.seed}" if self.seed is not None else "hand-written sequence"
        assert mismatch is None, (
            f"{origin}\n  sequence: {_format_ops(self.ops)}\n  {mismatch}"
        )
        return real

    def run(self) -> RunResult:
        for step, op in enumerate(self.ops, start=1):
            self.execute(op, step)
        return self.finish()


def test_seeded_sequences_match_the_reference_model_step_by_step():
    """One fresh store pair per seed; per-step invariants + final digest equality."""
    for seed in _active_seeds():
        ops = generate_sequence(random.Random(seed), max_len=SEQUENCE_LENGTH)
        _SequenceRunner(seed, ops).run()


def test_the_same_seed_replays_the_identical_run():
    """Same seed -> identical sequence, identical per-op results, identical receipt."""
    for seed in _active_seeds():
        first_ops = generate_sequence(random.Random(seed), max_len=SEQUENCE_LENGTH)
        second_ops = generate_sequence(random.Random(seed), max_len=SEQUENCE_LENGTH)
        assert first_ops == second_ops, f"seed {seed}: the generator is not deterministic"
        first = _SequenceRunner(seed, first_ops).run()
        second = _SequenceRunner(seed, second_ops).run()
        assert (first.results, first.receipt) == (second.results, second.receipt), (
            f"seed {seed}: two runs of the same seed diverged\n"
            f"  sequence: {_format_ops(first_ops)}"
        )


def test_a_mutation_followed_by_a_full_delete_keeps_only_the_last_entry():
    """Deterministic coverage of the ephemeral-slot clause: a mutation, then
    delete to empty. The store ends empty, but the window keeps the ONE
    last-deleted entry recoverable; the earlier-deleted entry is gone for good
    (the seam keeps no history stack)."""
    ops = [
        Operation(op="log", day="2026-01-01", meal="breakfast", kcal=250.0, note="salad"),
        Operation(op="log", day="2026-01-01", meal="lunch", kcal=600.0, note=None),
        Operation(
            op="edit",
            day="2026-01-01",
            meal="lunch",
            kcal=650.0,
            note="pizza, extra cheese",
        ),  # the mutation
        Operation(op="delete"),  # the Delete control on the mutated (most recent) entry
        Operation(op="delete"),  # full delete: the store is now empty
    ]
    runner = _SequenceRunner(None, ops)
    run = runner.run()
    assert run.entries == (), f"residue after full delete: {run.entries!r}"
    # The window keeps exactly one recoverable entry: the last one deleted
    # (breakfast -- the mutated lunch entry was deleted first and is gone).
    assert runner.real.undoable() is True, "full delete lost the delete toast"
    # One undo brings that entry back, field for field.
    assert runner.real.undo() is True
    assert tuple(runner.real.entries()) == (
        ("2026-01-01", "breakfast", 250.0, "salad"),
    )
    # A second undo is consumed: no history beyond the one ephemeral entry.
    assert runner.real.undo() is False
    assert runner.real.receipt().endswith("#idle")