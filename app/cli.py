"""``python3 -m foodcore.cli`` — build and inspect a reference dataset, drive the diary.

Four command groups, all run by an operator (or a host app's import job), never in a
request path:

    python3 -m foodcore.cli build-usda --fdc-dir ./FoodData_Central_csv \\
        --out /config/mymeal/foodcore.sqlite --dataset-version "April 2025"

    python3 -m foodcore.cli info --dataset /config/mymeal/foodcore.sqlite

    python3 -m foodcore.cli check --dataset /config/mymeal/foodcore.sqlite

``--dataset-version`` and ``--retrieved`` are **required** for a build because
they become ``Provenance.dataset_version`` / ``retrieved`` on every value the
file yields. A dataset that cannot say which snapshot it is cannot be cited,
and an uncitable value is one this package will not serve.
"""
from __future__ import annotations

import argparse
import datetime
import sqlite3
import sys
from pathlib import Path

from . import store
from .datasets import DatasetError, build_dataset, check_dataset, load_dataset
from .diary import (
    LoggedFood,
    add_entry,
    day_totals,
    delete_entry,
    import_csv,
    init_db,
    list_entries,
    resolve_logged_food,
    update_entry,
)

#: The CLI diary is one household's diary, so its single goal is stored under
#: this user id. Per-user isolation is the store layer's job; the command line
#: has exactly one household to name.
GOAL_USER = "household"

#: The goal store's default file: ``data/goals.db`` at the repo root, the same
#: state directory the household log uses. Its own file, because the goal lives
#: in foodcore.store's database — whose ``entries`` table has a different
#: schema from the household log's — and the two must not share one.
GOAL_DB = Path(__file__).resolve().parent.parent / "data" / "goals.db"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m foodcore.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser(
        "build-usda",
        help="turn a USDA FoodData Central CSV export into a compact dataset file",
    )
    build.add_argument("--fdc-dir", required=True,
                       help="directory containing food.csv, food_portion.csv, …")
    build.add_argument("--out", required=True, help="dataset file to write")
    build.add_argument("--dataset-version", required=True,
                       help='upstream release id, e.g. "April 2025" — it is cited '
                            "in every value's provenance")
    build.add_argument("--retrieved", default=datetime.date.today().isoformat(),
                       help="ISO date this export was downloaded (default: today)")
    build.add_argument("--data-type", action="append", default=[],
                       help="limit to an FDC data_type (repeatable), e.g. "
                            "foundation_food. Default: everything in the export")
    build.add_argument("--limit", type=int, default=None,
                       help="stop after N foods (for a quick trial build)")

    info = sub.add_parser("info", help="describe a dataset file")
    info.add_argument("--dataset", default=None,
                      help="path to the dataset (default: $FOODCORE_DATASET, "
                           "else the bundled minimal one)")

    check = sub.add_parser(
        "check",
        help="validate a dataset file against the conformance rules",
    )
    check.add_argument("--dataset", default=None,
                       help="path to the dataset (default: $FOODCORE_DATASET, "
                            "else the bundled minimal one)")

    diary = sub.add_parser(
        "diary",
        help="the household food diary: add / list / edit / delete / import / goal",
    )
    diary_commands = diary.add_subparsers(dest="diary_command", required=True)

    diary_list = diary_commands.add_parser(
        "list",
        help="list entries, newest first, grouped by day, with each day's kcal total",
    )
    diary_list.add_argument(
        "--db",
        default=None,
        help="diary store file (default: the diary's own store)",
    )

    diary_add = diary_commands.add_parser(
        "add",
        help="add one eating occasion",
    )
    diary_add.add_argument("title", help="what was eaten, e.g. \"Chicken stir-fry\"")
    diary_add.add_argument("--kind", default="food", choices=("meal", "food"),
                           help="meal slot or standalone food (default: food)")
    diary_add.add_argument("--note", default=None, help="free text")
    diary_add.add_argument("--kcal", type=float, default=None,
                           help="measured kcal for the eating occasion; omit when "
                               "unmeasured — the food is then resolved against "
                               "--dataset, or logged with an honest unknown")
    diary_add.add_argument("--dataset", default=None,
                           help="reference dataset file to resolve the food against")
    diary_add.add_argument("--measure", default=None,
                           help="household measure for --quantity, e.g. cup")
    diary_add.add_argument("--quantity", type=float, default=None,
                           help="how many measures were eaten")
    diary_add.add_argument("--tags", default=None, help="comma-separated tags")
    diary_add.add_argument("--when", default=None,
                            help="ISO datetime of the meal (default: now)")
    diary_add.add_argument("--db", default=None, help="diary store file")

    diary_edit = diary_commands.add_parser(
        "edit",
        help="update the fields of a diary entry",
    )
    diary_edit.add_argument("entry_id", type=int, help="id of the entry to edit")
    diary_edit.add_argument("--when", default=None, help="ISO datetime of the meal")
    diary_edit.add_argument("--kind", default=None, choices=("meal", "food"),
                             help="meal slot or standalone food")
    diary_edit.add_argument("--title", default=None, help="what was eaten")
    diary_edit.add_argument("--note", default=None, help="free text")
    diary_edit.add_argument("--kcal", type=float, default=None, help="kcal")
    diary_edit.add_argument("--tags", default=None, help="comma-separated tags")
    diary_edit.add_argument("--db", default=None, help="diary store file")

    diary_delete = diary_commands.add_parser(
        "delete",
        help="delete a diary entry",
    )
    diary_delete.add_argument("entry_id", type=int, help="id of the entry to delete")
    diary_delete.add_argument("--db", default=None, help="diary store file")

    diary_import = diary_commands.add_parser(
        "import",
        help="import a diary CSV (when,title,kcal)",
    )
    diary_import.add_argument("path", help="path to the diary CSV to import")
    diary_import.add_argument("--db", default=None, help="diary store file")

    # The kcal is a plain string, not `type=int`: a bad value must surface
    # through the project's own error style (a `foodcore:` line on stderr),
    # not through argparse's usage text.
    diary_goal = diary_commands.add_parser(
        "goal",
        help="show or set the household's daily calorie goal",
    )
    diary_goal.add_argument(
        "kcal", nargs="?",
        help="the new daily goal in kcal; omit to show the current one",
    )
    diary_goal.add_argument("--db", default=None, help="goal store file")

    args = parser.parse_args(argv)
    if args.command == "build-usda":
        return _build_usda(args)
    if args.command == "info":
        return _info(args)
    if args.command == "check":
        return _check(args)
    if args.command == "diary":
        return _diary(args)
    return 2


def _build_usda(args) -> int:
    # Imported here, not at module scope: the adapter is only needed by a build,
    # and `foodcore.cli info` must work on a host that never imports a parser.
    from .sources.usda import UsdaImportError, load_fdc_csv

    # BOTH halves are inside the try. The parse half was guarded and the
    # STORAGE half was not, so `--out` pointing at a non-existent directory
    # printed a raw `sqlite3.OperationalError` traceback — the exact thing the
    # comment below says this does not do. A ValueError from a malformed row
    # escaped the same way, printing the whole row.
    try:
        export = load_fdc_csv(
            args.fdc_dir,
            version=args.dataset_version,
            retrieved=args.retrieved,
            data_types=tuple(args.data_type) or None,
            limit=args.limit,
        )
        foods, portions, nutrients = export.rows()
        counts = build_dataset(
            args.out,
            sources=[export.source_record()],
            foods=foods,
            portions=portions,
            nutrients=nutrients,
            builder="foodcore.cli build-usda",
        )
    except (UsdaImportError, DatasetError, ValueError) as exc:
        # Typed domain exceptions with curated messages — not a raw traceback,
        # not the csv module's text, and not the sqlite3 driver's.
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1

    print(f"wrote {args.out}")
    print(export.stats.report())
    print("rows: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    # The parser's count and the file's count must agree. When they do not,
    # rows collapsed on a primary key, and the operator is the only one who can
    # decide whether that matters — so say it rather than printing two numbers
    # and hoping somebody compares them.
    expected = {"foods": len(foods), "portions": len(portions),
                "nutrients": len(nutrients)}
    collapsed = {k: (v, counts[k]) for k, v in expected.items() if counts[k] != v}
    if collapsed:
        print("NOTE: rows collapsed on a primary key (parsed -> stored): "
              + ", ".join(f"{k} {a}->{b}" for k, (a, b) in sorted(collapsed.items())),
              file=sys.stderr)
    return 0


def _info(args) -> int:
    try:
        dataset = load_dataset(args.dataset)
    except DatasetError as exc:
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1
    where = "bundled minimal dataset" if dataset.path is None else dataset.path
    print(f"dataset:        {where}")
    print(f"schema version: {dataset.schema_version}")
    if dataset.is_minimal:
        print("NOTE: this is the bundled fallback — definitional facts only, no "
              "USDA or Open Food Facts data. Household measures will mostly "
              "return 'unresolved' until a real dataset is built.")
    for record in dataset.sources:
        print(
            f"source:         {record.provider} {record.dataset_version} "
            f"(retrieved {record.retrieved_at}, {record.license}, "
            f"{record.record_count} records)"
        )
    return 0


def _check(args) -> int:
    try:
        findings = check_dataset(args.dataset)
    except DatasetError as exc:
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1
    for finding in findings:
        print(f"{finding.rule_id}: {finding.detail}")
    if not findings:
        # One line of its own, so an operator can tell "ran and passed"
        # from "did nothing".
        print("dataset is conformant")
    return 1 if findings else 0


def _diary(args) -> int:
    if args.diary_command == "list":
        return _diary_list(args)
    if args.diary_command == "add":
        return _diary_add(args)
    if args.diary_command == "edit":
        return _diary_edit(args)
    if args.diary_command == "delete":
        return _diary_delete(args)
    if args.diary_command == "goal":
        return _diary_goal(args)
    return _diary_import(args)


def _diary_list(args) -> int:
    init_db(db=args.db)
    entries = list_entries(db=args.db)
    totals = day_totals(db=args.db)
    days: dict[str, list[dict]] = {}
    for entry in entries:
        days.setdefault(str(entry["when"])[:10], []).append(entry)
    for day, group in days.items():
        print(day)
        for entry in group:
            moment = str(entry["when"])
            clock = moment[11:16] if len(moment) > 16 else moment
            line = f"  {clock}  {entry['title']}"
            if entry["kcal"] is not None:
                line += f" ({_fmt_kcal(entry['kcal'])} kcal)"
            print(line)
        print(f"  total: {_fmt_kcal(totals.get(day, 0.0))}")
    return 0


def _diary_add(args) -> int:
    try:
        init_db(db=args.db)
        kcal = args.kcal
        if kcal is None and args.dataset is not None:
            # No measurement given: compute the quantity from the dataset
            # instead of accepting a hand-built number. Unresolvable means an
            # honest unknown (NULL), never a guess or a zero.
            dataset = load_dataset(args.dataset)
            amounts, _unresolved = resolve_logged_food(
                dataset,
                LoggedFood(
                    name=args.title,
                    measure=args.measure or "",
                    quantity=args.quantity if args.quantity is not None else 0.0,
                ),
            )
            calories = amounts.get("calories")
            kcal = float(calories.value) if calories is not None else None
        entry_id = add_entry(
            when=args.when or datetime.datetime.now().isoformat(timespec="seconds"),
            title=args.title,
            kind=args.kind,
            note=args.note,
            kcal=kcal,
            tags=args.tags,
            source="manual",
            db=args.db,
        )
    except (DatasetError, ValueError, sqlite3.Error) as exc:
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1
    print(f"added entry {entry_id}")
    return 0


def _diary_edit(args) -> int:
    fields = {}
    for key in ("when", "kind", "title", "note", "kcal", "tags"):
        value = getattr(args, key, None)
        if value is not None:
            fields[key] = value
    try:
        init_db(db=args.db)
        updated = update_entry(args.entry_id, fields, db=args.db)
    except (ValueError, sqlite3.Error) as exc:
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1
    if updated is None:
        print(f"no entry {args.entry_id}", file=sys.stderr)
        return 1
    print(f"updated entry {args.entry_id}")
    return 0


def _diary_delete(args) -> int:
    try:
        init_db(db=args.db)
        deleted = delete_entry(args.entry_id, db=args.db)
    except (ValueError, sqlite3.Error) as exc:
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1
    if deleted:
        print(f"deleted entry {args.entry_id}")
        return 0
    print(f"no entry {args.entry_id}", file=sys.stderr)
    return 1


def _diary_import(args) -> int:
    try:
        init_db(db=args.db)
        count = import_csv(args.path, db=args.db)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1
    print(f"imported {count} entries from {args.path}")
    return 0


def _diary_goal(args) -> int:
    path = args.db if args.db is not None else str(GOAL_DB)
    try:
        # The value is validated before the store is opened, so a rejected
        # goal writes nothing at all — not a row, not a file.
        kcal = None if args.kcal is None else _parse_goal_kcal(args.kcal)
        # "Created on first use" includes the directory it lands in — the
        # same deal the household log's store makes for every path it opens.
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = store.init_db(path)
        if kcal is None:
            goal = store.get_goal(conn, GOAL_USER)
            print(f"goal: {goal}" if goal is not None else "no goal set")
        else:
            store.set_goal(conn, GOAL_USER, kcal)
            print(f"goal: {kcal}")
    except (ValueError, sqlite3.Error) as exc:
        print(f"foodcore: {exc}", file=sys.stderr)
        return 1
    return 0


def _parse_goal_kcal(value: str) -> int:
    """Parse a goal typed on the command line, in the project's plain words.

    The parser hands the value over as a plain string, so a bad one is
    refused here — before anything is written — with a message an operator
    can act on, instead of Python's ``invalid literal for int()`` text.
    """
    try:
        kcal = int(value)
    except ValueError:
        raise ValueError("the daily goal must be a whole number of calories") from None
    if kcal <= 0:
        raise ValueError("the daily goal must be greater than zero")
    return kcal


def _fmt_kcal(value: float) -> str:
    """Render a kcal figure without a trailing ``.0`` on whole numbers."""
    return f"{float(value):g}"


if __name__ == "__main__":
    sys.exit(main())
