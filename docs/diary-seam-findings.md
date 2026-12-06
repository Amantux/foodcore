# Diary seam, harness and test-command findings — task `t_5645f5fb`

Scope of this note (facts only, task `t_5645f5fb` — *Confirm the canonical test
command and locate the upsert/undo seam and harness*): the canonical test command
of this checkout, and where the diary write seam / undo-redo harness live. Recorded
so the follow-up cards (parametrized idempotency matrix, mutation check) do not
re-discover them.

## The canonical test command (recorded)

- Stack: **Python** (`>=3.10`, package floor; CI matrix runs 3.10 and 3.12), zero
  runtime dependencies, **pytest** as the test runner — not npm. There is no
  `package.json`, no `npm test`, no JS anywhere in this repo.
- Canonical command: `python -m pytest -q` (README Development section writes it
  as `python3 -m pytest -q`). Runs from the checkout, no install needed.
- Already wired (nothing to add): `pyproject.toml` carries
  `[tool.pytest.ini_options] testpaths = ["tests"]`; the `dev` extra is
  `pytest>=8.0` + `ruff>=0.16`; CI (`.github/workflows/ci.yml`) runs
  `ruff check .` + `python -m pytest -q` on the 3.10/3.12 matrix plus a clean-venv
  install / zero-runtime-dependency / installed-artifact acceptance job.
- Verified locally on 2026-12-02 in this checkout: `python -m pytest -q` →
  **561 passed** in ~2.2 s.

## Where this checkout stands

`/work/foodcore/ideas/74/repo` (branch `forge/foodcore/t_17077185`, HEAD `f34d831`,
annotated tag `v0.2.4`) is a **pre-diary** checkout. `git ls-files` shows no
diary module, no diary test file and no diary doc, and a case-insensitive search of
the working tree returns no diary hits at all.

So the diary store, the upsert seam and the undo/redo harness are **not** in this
checkout.

## The diary write seam (upsert) — idea 38

Lives in the diary-bearing sibling checkouts under `/work/foodcore/ideas/`, not in
this one.

- `/work/foodcore/ideas/38/repo` (branch `forge/foodcore/t_a53d369e`) — the
  **upsert seam from idea 38**: `app/diary/store.py` → module `foodcore.diary.store`;
  class `EntryStore`; **the single write seam**:
  `upsert(entry, provenance, *, origin: str = "device-local") -> DiaryEntry`.
  Two stores live behind it — `_synced` (final entries) and `_snapshots`
  (device-local undo) — and only `upsert` writes.
  - Contract (one line, at the seam): "the synced store only ever receives final
    entries with valid provenance; snapshots never cross."
  - Closed vocabularies: `PROVENANCES = {"manual", "imported"}`,
    `ORIGINS = {"device-local", "synced"}`; `DiaryEntry` is a frozen dataclass that
    validates provenance in `__post_init__` and raises `DiaryProvenanceError`
    (a `ValueError`).
  - Upsert refuses a caller/stamped provenance disagreement, refuses overwriting a
    synced entry whose provenance differs, writes device-local writes to the snapshot
    only, and purges the stale snapshot on a final write.

- Sibling diary-store shapes found while locating the seam:
  - `/work/foodcore/ideas/46/repo` — `app/diary/store.py` → `foodcore.diary.store`
    (`DiaryStore`, `Entry`, `PROVENANCE_VOCABULARY`); tests `tests/test_diary_store.py`,
    `tests/test_diary_contract.py`.
  - `/work/foodcore/ideas/48/repo` — `app/diary/{store,contract,delete,export,redact}.py`
    → `foodcore.diary.*` (`DiaryStore`, `DiaryStoreError`, `DiaryContractError`,
    `DiaryDeleteError`, `validate`, `export_diary`, `redact`, `delete_all`);
    tests `tests/test_diary.py`.
  - `/work/foodcore/ideas/7/repo` — `app/diary/` package → `foodcore.diary.db`
    (`init_db`, `add_entry`, `update_entry`, `delete_entry`, `list_entries`,
    `get_entry`, `import_csv`, `day_totals`); default store file `data/diary.db`.
  - `/work/foodcore/ideas/8/repo` / `/work/foodcore/ideas/9/repo` — `app/store.py` →
    `foodcore.store` (single write surface: `add_entry`, `add_imported`; log slot
    `PRIMARY KEY (user_id, date, meal, entry)` with `ON CONFLICT … DO UPDATE`;
    importer absorbs a collision as an idempotent no-op) plus `app/diary.py` /
    `app/diary/` → `foodcore.diary` (`LogAgainRow`, `LogAgainChip`, `log_again_write`,
    `LogToast`, `logged_after_write`).

## The undo / redo / edit handler layer — ideas 16, 31, 32, 37, 38

- `/work/foodcore/ideas/38/repo` and `/work/foodcore/ideas/48/repo`: `app/diary/`
  package → `foodcore.diary` — handlers `undo_handler_for(entry, *, remove)`,
  `save_handler_for(*, save)`, `delete_handler_for(entry, *, remove)`; the toast mints
  the undo handler, the edit sheet the save/delete handlers, and the handlers are
  **delegated** so the diary module never writes itself.
- `/work/foodcore/ideas/16/repo`, `/work/foodcore/ideas/9/repo`: `app/diary.py` →
  `foodcore.diary` — `LogEntry`, `UndoSnapshot`, `LogToast`, `EditSheet`,
  `LogAgainRow`, `LogAgainChip`, `log_again_write`, `logged_after_write`.
- Undo semantics (idea 37 contract, `/work/foodcore/ideas/37/repo/docs/diary-contract.md`):
  `TOAST_WINDOW_SECONDS = 10`, window inclusive at its boundary; snapshot is
  ephemeral (never persisted/serialised/hand to store/export/model); undo is a
  tombstone (delegated row removal), never a restore; undo never touches store,
  export or model; only the last logged entry is undoable.

## The test harness (existing invariant tests)

- Diary-bearing checkouts, diary suite:
  - `/work/foodcore/ideas/38/repo/tests/test_diary.py` — write-seam / provenance /
    device-local-snapshot / relog / undo-snapshot tests.
  - `/work/foodcore/ideas/46/repo/tests/test_diary_store.py`, `tests/test_diary_contract.py`.
  - `/work/foodcore/ideas/48/repo/tests/test_diary.py` — behavioural contract + upsert seam tests.
  - `/work/foodcore/ideas/7/repo/tests/test_diary.py`, `tests/test_roundtrip.py`.
  - `/work/foodcore/ideas/9/repo/tests/test_diary.py`, `tests/test_store.py`, `tests/test_import.py`.
  - `/work/foodcore/ideas/16/repo/tests/test_diary.py` — toast / undo / edit-sheet tests.
- Library baseline harness (this checkout): `tests/` (`conftest.py` registers `app/`
  under the single name `foodcore`).

## Handoff for the follow-up tasks

1. **Confirm runner and seam** (this task): done — command is `python -m pytest -q`,
   already wired, green (561 passed); the diary write seam / undo harness live in the
   diary-bearing siblings listed above.
2. **Add the parametrized idempotency matrix** (next card): drive the existing
   `EntryStore.upsert` seam and the undo/redo handlers from the diary-bearing
   checkout's `tests/test_diary*.py` harness.
3. **Mutation-check**: remove the idempotency guard, observe failures, restore.

## Finding

The task's premise — that the foodcore repo being inspected holds the diary store,
the upsert seam and the undo/redo harness — does not hold for this checkout. The
diary subsystem exists only in the sibling diary-bearing checkouts under
`/work/foodcore/ideas/`. The canonical test command is nevertheless confirmed set
and green in this checkout: `python -m pytest -q` (pytest; no npm).
