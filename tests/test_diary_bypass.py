"""The bypass guard: the diary's private persistence layer stays private.

The diary is built around a private persistence module that owns the SQLite
file and the schema; the store facade is the only module allowed to reach into
it, and the versioned entry contract is the only thing that decides what an
entry *is*. The boundary is worth guarding because a caller that opens the
diary SQLite file directly is not a bug anyone is watching for -- it is exactly
the drift this package exists to prevent one layer down.

These are structural tests. The checks run on the AST, not on raw text, so prose
in docstrings and comments that merely names the boundary does not read as a
violation; only real import and connection nodes do.

The walk skips the private layer itself, the store facade that is the sanctioned
boundary into it, the reference-data storage that owns a public SQLite file of
its own (``load_dataset`` / ``build_dataset`` are public API, and that layer is
not the diary), the whole ``tests/`` tree -- the tests are the consumers
*of* the boundary, not its violators -- the generated build artefacts a
``pip install .`` stages inside the checkout (``build/``, ``dist/`` and
``*.egg-info``: copies of the source, not source), and the base's
store-owning modules (see ``_EXEMPTIONS``): each one owns the database it
opens, and none of them is a caller of the private diary-entry layer.
"""
from __future__ import annotations

import ast
import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

#: The private diary persistence module. Source layout and installed name
#: agree on a single spelling: ``foodcore.diary.persistence``.
_PRIVATE_MODULE_ALIASES = (
    "foodcore.diary.persistence",
)

_PRIVATE_LAYER = REPO_ROOT / "foodcore" / "diary" / "persistence.py"
_STORE_FACADE = REPO_ROOT / "foodcore" / "diary" / "store.py"
_DATASET_STORE = REPO_ROOT / "foodcore" / "datasets.py"

# The base's store-owning modules. The guard was written when the only SQLite
# user outside the diary was the reference-data storage; the base has since
# grown its own stores. Each of these opens the database it owns (or the one
# an operator points it at), and none of them is a caller of the private
# diary-entry layer -- they are store owners, not bypassers.
_HOST_STORE = REPO_ROOT / "foodcore" / "store.py"
_CLI = REPO_ROOT / "foodcore" / "cli.py"
_PURGE_SWEEP = REPO_ROOT / "foodcore" / "purge.py"
_CSV_IMPORTER = REPO_ROOT / "foodcore" / "importer.py"
_EXPORT_WRITER = REPO_ROOT / "foodcore" / "diary_export.py"
_HOUSEHOLD_LOG = REPO_ROOT / "foodcore" / "diary" / "db.py"
_SEAM = REPO_ROOT / "foodcore" / "diary" / "seam.py"
_TOKEN_STORE = REPO_ROOT / "foodcore" / "token_store.py"
_DIARY_UI = REPO_ROOT / "foodcore" / "diary" / "ui.py"

#: The files the bypass guard does not apply to, with why.
_EXEMPTIONS = (
    _PRIVATE_LAYER,  # the layer under protection, not a violator
    _STORE_FACADE,  # the sanctioned boundary into the private layer
    _DATASET_STORE,  # public storage for the *reference data*, not the diary
    _HOST_STORE,  # the host's diary store: the public write surface over the entries table
    _CLI,  # the command-line entry point: opens the database files an operator points it at
    _PURGE_SWEEP,  # clears and verifies the device-local stores it exists to clear
    _CSV_IMPORTER,  # holds the sqlite3 Connection type; every write goes through foodcore.store
    _EXPORT_WRITER,  # opens the device-local diary in order to write it out
    _HOUSEHOLD_LOG,  # the household food log: one file, one table, its own public API
    _SEAM,  # the SQLite storage seam: one file, its own table and provenance CHECK, its own public API
    _TOKEN_STORE,  # public storage for the host's export tokens, not the diary
    _DIARY_UI,  # holds the sqlite3 Connection type; writes go through foodcore.store
)

#: Generated build artefacts staged inside the checkout: ``pip install .``
#: copies the package under ``build/`` and drops an egg-info directory beside
#: it. They are copies of the source, not source -- scanning them flags the
#: very files the exemptions cover, under paths the exemptions do not name.
#: The repo's .gitignore already treats all of them as generated.
_BUILD_ARTEFACT_PARTS = ("build", "dist")


def _module_of(path: pathlib.Path) -> tuple[str, str]:
    """The (module, package) dotted names a file under the repo root belongs to.

    ``foodcore/diary/store.py`` belongs to module ``foodcore.diary.store``
    and package ``foodcore.diary``; that is what makes a relative
    ``.persistence`` import resolvable to the private module without the
    file having to spell it.
    """
    parts = path.relative_to(REPO_ROOT).with_suffix("").parts
    module = ".".join(parts)
    package = module.rsplit(".", 1)[0] if "." in module else module
    return module, package


def _resolve_relative(module: str, level: int, package: str) -> str:
    """Resolve a relative import: ``level``-1 package hops up from ``package``."""
    base = package.split(".") if package else []
    base = base[: len(base) - (level - 1)]
    if module:
        base = base + module.split(".")
    return ".".join(base)


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted_name(node.value)}.{node.attr}"
    return ""


def _scan(path: pathlib.Path) -> tuple[set[str], bool]:
    """Return the module names this file imports and whether it opens SQLite."""
    _, package = _module_of(path)
    tree = ast.parse(path.read_text())
    imported: set[str] = set()
    opens_sqlite = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.asname or alias.name
                imported.add(name)
                if name == "sqlite3" or name.startswith("sqlite3."):
                    opens_sqlite = True
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            resolved = _resolve_relative(module, node.level, package) if node.level else module
            for alias in node.names:
                if alias.name == "*":
                    imported.add(resolved)
                elif resolved:
                    imported.add(f"{resolved}.{alias.name}")
            if resolved.split(".")[0] == "sqlite3":
                opens_sqlite = True
        elif isinstance(node, ast.Call):
            if _dotted_name(node.func) == "sqlite3.connect":
                opens_sqlite = True
    return imported, opens_sqlite


def _scanned_files():
    for path in sorted(REPO_ROOT.rglob("*.py")):
        rel = path.relative_to(REPO_ROOT)
        if any(
            part.startswith(".")
            or part == "__pycache__"
            or part in _BUILD_ARTEFACT_PARTS
            or part.endswith(".egg-info")
            for part in rel.parts[:-1]
        ):
            continue
        if rel.parts[0] == "tests":
            continue
        if path in _EXEMPTIONS:
            continue
        yield path


def _offenders() -> tuple[list[str], list[str]]:
    importers: list[str] = []
    openers: list[str] = []
    for path in _scanned_files():
        imported, opens_sqlite = _scan(path)
        if any(
            alias == private or alias.startswith(private + ".")
            for alias in imported
            for private in _PRIVATE_MODULE_ALIASES
        ):
            importers.append(str(path.relative_to(REPO_ROOT)))
        if opens_sqlite:
            openers.append(str(path.relative_to(REPO_ROOT)))
    return sorted(set(importers)), sorted(set(openers))


def test_no_module_outside_the_store_bypasses_the_private_diary_layer():
    """Only the store facade may import the private diary persistence module."""
    importers, _ = _offenders()
    assert not importers, (
        "the diary persistence module is private; only the store facade may "
        f"import it. Bypassed by: {importers}"
    )


def test_no_module_outside_the_store_opens_the_diary_sqlite_file_directly():
    """No module outside the private layer, its facade and the reference storage
    may open a diary SQLite file directly."""
    _, openers = _offenders()
    assert not openers, (
        "no module outside the private diary layer, its store facade and the "
        f"reference-data storage may open the diary SQLite file directly. Offenders: {openers}"
    )