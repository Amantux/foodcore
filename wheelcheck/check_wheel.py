"""Inspect the built foodcore wheel (and its sdist) against the source tree.

Usage: python wheelcheck/check_wheel.py <path-to-wheel.whl> <repo-root>

Run this from the checkout after ``python -m build``. It compares the
artifact's contents against the on-disk tree — which subpackages exist there,
whether the reference dataset shipped — so it needs the tree, but it never
imports from it: everything here is zipfile/tarfile inspection of the built
files. Stdlib only; no pytest.

Each failed check prints a clear message to stderr; the exit status is 0 when
every check passes, 1 when any check fails, 2 on a usage error.
"""

import configparser
import pathlib
import re
import sys
import tarfile
import zipfile

DATASET_NAME = "usda-sr-legacy-2018-04.sqlite.gz"
DATASET_WHEEL_PATH = f"foodcore/data/{DATASET_NAME}"
SOURCE_DATASET_REL = pathlib.Path("foodcore") / "data" / DATASET_NAME

#: Measured size of foodcore/data/usda-sr-legacy-2018-04.sqlite.gz when this
#: check was written: 6,013,628 bytes (the ~7,800-food SR Legacy 2018-04
#: import). The floor is half of that: a truncated or placeholder asset must
#: not pass as "shipped".
DATASET_SIZE_MEASURED = 6_013_628
DATASET_SIZE_FLOOR = DATASET_SIZE_MEASURED // 2  # 3,006,814

RECORD_NAME_RE = re.compile(r"foodcore-[^/]+\.dist-info/RECORD")
ENTRY_POINTS_NAME_RE = re.compile(r"foodcore-[^/]+\.dist-info/entry_points\.txt")

#: Every console script the wheel may install, and what it runs. Exact, not a
#: floor: a console script is an executable dropped on the host's PATH, so an
#: extra one can shadow a system command. `test = "pytest:main"` once did —
#: both host entrypoints run `gosu app test -w "$DATA_DIR"`, and with that
#: script installed the call resolved to a pytest launcher in an image that
#: has no pytest, so the data-dir check failed and the add-on refused to boot.
ALLOWED_CONSOLE_SCRIPTS = {"foodcore": "foodcore.cli:main"}
# Equivalent of the glob */data/usda-sr-legacy-2018-04.sqlite.gz: the package
# source is <sdist-root>/foodcore/, so the dataset lands at
# foodcore-<version>/foodcore/data/<dataset> inside the sdist.
SDIST_DATASET_RE = re.compile(r".*/data/" + re.escape(DATASET_NAME))


def _fail(failures: list[str], msg: str) -> None:
    failures.append(msg)
    print(f"FAIL: {msg}", file=sys.stderr)


def _ok(msg: str) -> None:
    print(f"ok: {msg}")


def check_dataset_in_record(
    wheel: zipfile.ZipFile, namelist: list[str], failures: list[str]
) -> None:
    """The dataset must be listed in RECORD, at full size, matching the zip."""
    record_names = [n for n in namelist if RECORD_NAME_RE.fullmatch(n)]
    if len(record_names) != 1:
        _fail(
            failures,
            f"expected exactly one foodcore-*.dist-info/RECORD in the wheel, "
            f"found {record_names}",
        )
        return
    record_name = record_names[0]
    # Only this one line is parsed, so RECORD's CSV quoting of other paths
    # never matters; the dataset path itself contains no comma.
    line = next(
        (
            entry
            for entry in wheel.read(record_name).decode("utf-8").splitlines()
            if entry.startswith(DATASET_WHEEL_PATH + ",")
        ),
        None,
    )
    if line is None:
        _fail(
            failures,
            f"{DATASET_WHEEL_PATH} is not listed in {record_name}: the wheel "
            f"does not ship the reference dataset",
        )
        return
    # RECORD lines are CSV: path,hash,size — the size is the last field.
    fields = line.split(",")
    try:
        recorded_size = int(fields[-1])
    except (IndexError, ValueError):
        _fail(failures, f"malformed RECORD line for {DATASET_WHEEL_PATH}: {line!r}")
        return
    if DATASET_WHEEL_PATH not in namelist:
        _fail(
            failures,
            f"RECORD lists {DATASET_WHEEL_PATH} but the zip has no such entry",
        )
        return
    zip_size = wheel.getinfo(DATASET_WHEEL_PATH).file_size
    if zip_size != recorded_size:
        _fail(
            failures,
            f"RECORD size {recorded_size} != zip uncompressed size {zip_size} "
            f"for {DATASET_WHEEL_PATH}",
        )
    elif recorded_size < DATASET_SIZE_FLOOR:
        _fail(
            failures,
            f"{DATASET_WHEEL_PATH} is only {recorded_size} bytes; the floor is "
            f"{DATASET_SIZE_FLOOR} (measured {DATASET_SIZE_MEASURED}): the "
            f"shipped asset is truncated or a placeholder",
        )
    else:
        _ok(
            f"{DATASET_WHEEL_PATH} shipped at full size "
            f"({recorded_size} bytes, RECORD matches the zip entry)"
        )


def check_source_dataset(repo_root: pathlib.Path, failures: list[str]) -> None:
    source = repo_root / SOURCE_DATASET_REL
    if not source.is_file():
        _fail(
            failures,
            f"source dataset {source} does not exist in the repo: the wheel "
            f"was built from a tree missing the asset",
        )
    else:
        _ok(f"source dataset present in the repo ({source.stat().st_size} bytes)")


def check_subpackages_in_wheel(
    wheel: zipfile.ZipFile,
    namelist: list[str],
    repo_root: pathlib.Path,
    failures: list[str],
) -> None:
    """Every subpackage on disk must be in the artifact.

    Generalizes tests/test_package.py::test_every_subpackage_is_declared_for_distribution
    from a pyproject-regex check to the built artifact — the layer where
    foodcore.rules once shipped missing while 506 source tests stayed green.
    """
    source_pkg = repo_root / "foodcore"
    if not source_pkg.is_dir():
        _fail(failures, f"{source_pkg} does not exist: is <repo-root> the checkout?")
        return
    names = set(namelist)
    # The source directory IS the package: foodcore itself, and every
    # directory with an __init__.py under it (at any depth), maps to
    # foodcore/<relpath>/.
    package_dirs = {source_pkg} | {p.parent for p in source_pkg.rglob("__init__.py")}
    for pkg_dir in sorted(package_dirs, key=lambda d: d.relative_to(source_pkg).as_posix()):
        rel = pkg_dir.relative_to(source_pkg).as_posix()
        rel = "" if rel == "." else rel
        pkg = f"foodcore/{rel}" if rel else "foodcore"
        expected = f"{pkg}/__init__.py"
        if expected not in names:
            _fail(
                failures,
                f"on-disk subpackage {pkg!r} (foodcore/{rel + '/' if rel else ''}"
                f"__init__.py) has no {expected} in the wheel: the installed "
                f"package would be missing it",
            )
        else:
            _ok(f"{expected} in the wheel")


def check_no_top_level_app(namelist: list[str], failures: list[str]) -> None:
    app_entries = [n for n in namelist if n == "app" or n.startswith("app/")]
    if app_entries:
        _fail(
            failures,
            f"the wheel installs top-level 'app/...' entries "
            f"({len(app_entries)}, e.g. {app_entries[:3]}): both host apps "
            f"have their own top-level 'app' package, so this is a "
            f"dual-import hazard",
        )
    else:
        _ok("no top-level app/ entries in the wheel")


def check_console_scripts(
    wheel: zipfile.ZipFile, namelist: list[str], failures: list[str]
) -> None:
    """The wheel's console scripts must be exactly ALLOWED_CONSOLE_SCRIPTS."""
    names = [n for n in namelist if ENTRY_POINTS_NAME_RE.fullmatch(n)]
    scripts: dict[str, str] = {}
    if names:
        parser = configparser.ConfigParser(delimiters=("=",))
        parser.optionxform = str  # script names are case-sensitive
        parser.read_string(wheel.read(names[0]).decode("utf-8"))
        if parser.has_section("console_scripts"):
            scripts = {k: v.strip() for k, v in parser.items("console_scripts")}
    if scripts != ALLOWED_CONSOLE_SCRIPTS:
        extra = sorted(set(scripts) - set(ALLOWED_CONSOLE_SCRIPTS))
        _fail(
            failures,
            f"the wheel's console scripts are {scripts}, expected exactly "
            f"{ALLOWED_CONSOLE_SCRIPTS}"
            + (
                f": {extra} would be installed as executables on the host's "
                f"PATH, where they can shadow a system command"
                if extra
                else ""
            ),
        )
    else:
        _ok(f"console scripts are exactly {sorted(scripts)}")


def check_sdist(wheel_path: pathlib.Path, failures: list[str]) -> None:
    """An sdist must sit beside the wheel in dist/ and carry the dataset."""
    parts = wheel_path.stem.split("-")
    if len(parts) < 2:
        _fail(
            failures,
            f"cannot derive the expected sdist name from wheel name "
            f"{wheel_path.name!r}",
        )
        return
    sdist_path = wheel_path.parent / f"{parts[0]}-{parts[1]}.tar.gz"
    if not sdist_path.is_file():
        found = ", ".join(p.name for p in sorted(wheel_path.parent.glob("*.tar.gz")))
        _fail(
            failures,
            f"expected sdist {sdist_path} beside the wheel "
            f"(found in {wheel_path.parent}: {found or 'none'}): build both "
            f"with `python -m build`",
        )
        return
    with tarfile.open(sdist_path) as tf:
        matches = [
            m for m in tf.getmembers() if m.isfile() and SDIST_DATASET_RE.fullmatch(m.name)
        ]
        if not matches:
            _fail(
                failures,
                f"sdist {sdist_path.name} contains no */data/{DATASET_NAME}: "
                f"the dataset did not make it into the source distribution",
            )
            return
        member = matches[0]
        if member.size <= 0:
            _fail(failures, f"sdist entry {member.name} is empty")
        else:
            _ok(f"sdist {sdist_path.name} ships {member.name} ({member.size} bytes)")


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"usage: {argv[0]} <path-to-wheel.whl> <repo-root>", file=sys.stderr)
        return 2
    wheel_path = pathlib.Path(argv[1])
    repo_root = pathlib.Path(argv[2])
    if not wheel_path.is_file():
        print(f"FAIL: wheel {wheel_path} does not exist", file=sys.stderr)
        return 1
    try:
        wheel = zipfile.ZipFile(wheel_path)
    except (zipfile.BadZipFile, OSError) as exc:
        print(f"FAIL: cannot open wheel {wheel_path}: {exc}", file=sys.stderr)
        return 1
    with wheel:
        namelist = wheel.namelist()
        failures: list[str] = []
        check_dataset_in_record(wheel, namelist, failures)
        check_source_dataset(repo_root, failures)
        check_subpackages_in_wheel(wheel, namelist, repo_root, failures)
        check_no_top_level_app(namelist, failures)
        check_console_scripts(wheel, namelist, failures)
        check_sdist(wheel_path, failures)
    if failures:
        print(
            f"\n{len(failures)} check(s) FAILED for {wheel_path.name}",
            file=sys.stderr,
        )
        return 1
    print(f"\nOK: {wheel_path.name} passes all checks against {repo_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))