# Diary full-delete / export — location findings

Task `t_ab1e98da` (locate the full-delete flow), child of `t_10084aff`
(the not-yet-built full-delete flow of ideas 48/50).

## Verdict

**The full-delete control and the export control do not exist in this checkout.**

`/work/foodcore/ideas/51/repo` (branch `forge/foodcore/t_10084aff`, HEAD
`f34d831`, annotated tag `v0.2.4`) is a pre-diary checkout of the foodcore
library. `app/` holds only the reference-data library (`allergens`, `cli`,
`convert`, `datasets`, `dietary`, `nutrition`, `provenance`, `registry`,
`units`) plus `app/data/`, `app/rules/`, `app/sources/`. There is no diary
module, no purge, no export, no snapshot code, and no diary tests:

- `grep -ril diary . --exclude-dir=.git` → no hits;
- `git ls-files` → no diary / snapshot / purge / undo / export-delete paths.

## Where the full-delete flow and export control live

They live in the diary-bearing sibling checkouts under `/work/foodcore/ideas/`:

| Concern | Checkout | Location |
|---|---|---|
| Diary store (`DiaryStore`, `DEFAULT_DIARY_DB = "~/.foodcore/diary.db"`) | `/work/foodcore/ideas/48/repo` | `app/diary/store.py` |
| Full delete — `delete_all(store, confirm=None) -> int` | `/work/foodcore/ideas/48/repo` | `app/diary/delete.py` |
| Diary contract / redaction allowlist | `/work/foodcore/ideas/48/repo` | `app/diary/contract.py`, `app/diary/redact.py` |
| One-tap export — `export_diary(store, dest_path) -> dict` | `/work/foodcore/ideas/48/repo` | `app/diary/export.py` |
| Purge sweep + fail-closed full delete + receipts | `/work/foodcore/ideas/50/repo` | `app/purge.py`, `app/diary_export.py`, `docs/diary-store-audit.md` |
| Undo contract | `/work/foodcore/ideas/37/repo` | `docs/diary-contract.md` |
| Diary-location findings (earlier task) | `/work/foodcore/ideas/31/repo` | `docs/diary-location.md` |

## Consequence

The delete button, its confirmation dialog and the export control are host-app
diary-flow surfaces. In this checkout none of them is present, so the
accessibility work must land **with** the full-delete implementation rather than
assuming an existing file: the delete/export control surface does not exist yet
here, and the follow-up tasks should be scoped to build the accessible
confirmation with the flow as it is built in the diary-bearing checkouts named
above.
