"""The properties that make "standalone library" true rather than aspirational.

These are structural tests. They are cheap, and each one fails loudly the first
time somebody reaches for a host app's convenience.
"""
import ast
import importlib
import os
import pathlib
import re
import subprocess
import sys
import textwrap

import pytest

import foodcore

PKG_DIR = pathlib.Path(__file__).resolve().parent.parent / "foodcore"

#: Anything in here would make the package non-installable into a host app, or
#: would tie it to one of them.
FORBIDDEN_IMPORTS = {
    "flask", "flask_sqlalchemy", "sqlalchemy", "alembic", "psycopg", "psycopg2",
    "gunicorn", "requests", "httpx", "pydantic", "app",
}


def _module_files():
    return sorted(PKG_DIR.rglob("*.py"))


def _imported_roots(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text())
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # level > 0 is a relative import — always fine, and the only way
            # intra-package imports may be written.
            if node.level == 0 and node.module:
                roots.add(node.module.split(".")[0])
    return roots


@pytest.mark.parametrize("path", _module_files(), ids=lambda p: p.name)
def test_module_imports_nothing_outside_the_standard_library(path):
    forbidden = _imported_roots(path) & FORBIDDEN_IMPORTS

    assert not forbidden, (
        f"{path.name} imports {sorted(forbidden)}. foodcore must install into "
        "two host apps with zero dependencies; an absolute import of a host "
        "app's package ('app') would also break extraction into its own repo."
    )


@pytest.mark.parametrize("path", _module_files(), ids=lambda p: p.name)
def test_no_path_escapes_the_package(path):
    """Standalone also fails if the CODE reaches out to a host-app path.

    Checked against code, not raw text: an earlier version grepped the whole
    file and failed on a *comment* that explains why foodcore exists by naming
    myMeal's units.py. Referring to a host app in prose is correct and useful;
    opening a file there is the defect. A guard that cannot tell those apart
    trains people to delete the sentence rather than fix the import.
    """
    import ast

    tree = ast.parse(path.read_text())
    # Identify docstrings by NODE, not by value: ast.get_docstring() returns a
    # cleandoc()-normalised string that never equals the raw Constant, so a
    # value-based exclusion silently excludes nothing.
    docstring_nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            first = next(iter(node.body), None)
            if (isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                docstring_nodes.add(id(first.value))

    code_literals = [n.value for n in ast.walk(tree)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     and id(n) not in docstring_nodes]

    offenders = [v for v in code_literals
                 if "/root/" in v or "backend/app" in v or v.startswith("../")]

    assert not offenders, (
        f"{path.name} builds a path outside the package: {offenders}. "
        "foodcore must install into two host apps and be extractable to its "
        "own repo without edits; the host owns the dataset path and passes it in."
    )


def test_pyproject_declares_zero_runtime_dependencies():
    text = (PKG_DIR.parent / "pyproject.toml").read_text()
    block = text.split("dependencies = ", 1)[1].splitlines()[0]

    assert block.strip() == "[]"


def test_public_surface_is_small_and_explicit():
    # The README is the integration contract; __all__ is its machine-readable
    # half. Growing it is a deliberate act, not a side effect.
    assert set(foodcore.__all__) == {
        "Provenance", "Resolved", "Unresolved", "ReaskOption", "Outcome",
        "VocabularyError",
        "SOURCES", "METHODS", "LICENSES",
        "SourceRecord",
        "Dataset", "Finding", "FoodRow", "FoodRecord", "Portion", "FoodMatch",
        "load_dataset", "build_dataset", "check_dataset",
        "__version__", "RULE_EPOCH", "DATASET_SCHEMA_VERSION", "rule_version",
    }


def test_everything_in_all_actually_exists():
    for name in foodcore.__all__:
        assert hasattr(foodcore, name), name


def test_reask_option_is_part_of_the_public_surface():
    # Unresolved.options carries ReaskOption values, so a host needs the name
    # to build and branch on choices. It must be the SAME class the contract
    # module defines — a second copy would make isinstance checks lie.
    from foodcore.provenance import ReaskOption

    assert foodcore.ReaskOption is ReaskOption


def test_importing_the_package_does_not_require_the_engines():
    # The engines land in sibling modules; `import foodcore` must work before
    # they all exist, and a host that only needs conversions must not pay for
    # the rest. They are exposed lazily via module __getattr__.
    assert "convert" in dir(foodcore)
    with pytest.raises(AttributeError):
        foodcore.not_an_engine


def test_rule_version_derives_from_the_package_epoch():
    assert foodcore.rule_version("convert") == f"convert/{foodcore.RULE_EPOCH}"
    assert foodcore.rule_version("nutrition").startswith("nutrition/")


@pytest.mark.parametrize("bad", ["", "convert/2"])
def test_rule_version_rejects_a_pre_versioned_kind(bad):
    with pytest.raises(ValueError):
        foodcore.rule_version(bad)


#: What ``__version__`` becomes when there is no installed distribution to read
#: it from. Named here so the test below cannot mistake a MALFORMED version for
#: the source checkout and take the lenient branch.
_SOURCE_SENTINEL = "0.0.0+source"


def test_the_package_version_is_a_single_source_of_truth():
    """pyproject declares the version; ``__version__`` mirrors it.

    Two branches, because ``__version__`` is read from installed distribution
    METADATA and a source checkout has none. This test asserted the equality
    unconditionally and so could only pass where foodcore happened to be
    pip-installed -- which is true on a dev box and false in CI, where the job
    installs pytest and ruff and runs against the checkout via the root
    conftest shim.

    It therefore went red on main the moment ``__version__`` stopped being a
    hardcoded literal, and stayed red across two commits while passing locally
    for whoever made the change. Environment-dependent assertions are worth
    writing carefully for exactly that reason: a local green says nothing.
    """
    text = (PKG_DIR.parent / "pyproject.toml").read_text()
    declared = re.search(r'^version = "([^"]+)"', text, re.M)

    assert declared, "pyproject.toml must declare a version -- it is the source"

    if foodcore.__version__ == _SOURCE_SENTINEL:
        # Uninstalled checkout: there is no metadata to compare against, so the
        # single-source claim is all that can be checked here. The equality is
        # covered by the clean-venv install test, which is where an INSTALLED
        # artifact's version is the thing under test.
        return

    assert foodcore.__version__ == declared.group(1), (
        f"installed metadata says {foodcore.__version__}, pyproject declares "
        f"{declared.group(1)} -- two declarations of one version, which is the "
        f"drift this derivation removed")


def test_the_package_is_imported_as_foodcore_not_app():
    # Importing both names loads every module twice and yields two
    # incompatible Provenance classes. One name, one copy.
    assert foodcore.__name__ == "foodcore"
    assert foodcore.Provenance.__module__ == "foodcore.provenance"


def test_a_hosts_own_app_package_cannot_produce_a_second_provenance(tmp_path):
    """MUTATION GUARD for the app/ -> foodcore/ rename.

    The source directory used to be app/, and the root conftest registered it
    under the name foodcore. If that arrangement ever returns — an app/
    directory reappears, or a shim re-registers the package under 'app' —
    then in a host process ``import app`` can resolve to foodcore's code,
    every module loads twice, and the process ends up with two incompatible
    Provenance classes.

    The test above checks the same invariant in-process, but the test
    environment has no host app on the path, so it cannot show what happens
    when one is importable. This test supplies the host: a stub top-level app
    package with its own Provenance, ahead of the checkout on the interpreter
    path. The scenario runs in a SUBPROCESS because a stub on the test
    process's own sys.path would leak into every other test — and a host
    scenario is a fresh interpreter anyway. In the child:

    * no sys.modules key is 'app' or starts with 'app.' — foodcore never
      registers under the host's name;
    * foodcore.provenance.Provenance exists;
    * every class named Provenance anywhere in sys.modules has
      __module__ == 'foodcore.provenance' — foodcore's is the only one.
    """
    host = tmp_path / "host"
    (host / "app").mkdir(parents=True)
    (host / "app" / "__init__.py").write_text("", encoding="utf-8")
    (host / "app" / "provenance.py").write_text(
        textwrap.dedent("""\
            class Provenance:
                host_marker = True
        """),
        encoding="utf-8",
    )

    script = tmp_path / "import_foodcore_with_host_app.py"
    script.write_text(
        textwrap.dedent("""\
            import importlib.util
            import sys

            # Without a host on the path the scenario proves nothing, so
            # prove the stub is importable before proving anything about it.
            assert importlib.util.find_spec("app") is not None, (
                "the stub host app is not on the interpreter path"
            )

            import foodcore
            from foodcore import provenance

            # (a) foodcore never registers under the host's name.
            strays = sorted(
                name for name in sys.modules
                if name == "app" or name.startswith("app.")
            )
            assert not strays, (
                "foodcore registered modules under the host's name: "
                f"{strays}"
            )

            # (b) foodcore's own Provenance exists.
            assert hasattr(provenance, "Provenance"), (
                "foodcore.provenance.Provenance is missing"
            )

            # (c) foodcore's is the only Provenance class in the process.
            provenances = set()
            for module in list(sys.modules.values()):
                if module is None:
                    continue
                for value in list(vars(module).values()):
                    if isinstance(value, type) and value.__name__ == "Provenance":
                        provenances.add(value)
            strays = sorted(
                f"{cls.__module__}.{cls.__qualname__}"
                for cls in provenances
                if cls.__module__ != "foodcore.provenance"
            )
            assert not strays, (
                f"a second Provenance class is in the process: {strays}"
            )
        """),
        encoding="utf-8",
    )

    env = dict(os.environ)
    # The stub goes first: in a host process 'app' resolves to the host's
    # own package, ahead of anything else on the path.
    env["PYTHONPATH"] = os.pathsep.join([str(host), str(PKG_DIR.parent)])

    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr


def test_no_service_artefacts_remain():
    # foodcore was briefly built as a Home Assistant add-on. A half-deleted
    # service in the tree is a trap for the next reader.
    root = PKG_DIR.parent
    for stale in ("config.yaml", "Dockerfile", "run.sh", "apparmor.txt",
                  "ha_discovery.py", "alembic.ini", "migrations",
                  "foodcore/api", "foodcore/models", "foodcore/extensions.py",
                  "foodcore/settings.py"):
        assert not os.path.exists(root / stale), stale


def test_every_subpackage_is_declared_for_distribution():
    """MUTATION GUARD for the packaging list.

    A subpackage missing from pyproject's `packages` is invisible in the source
    checkout (the directory is right there) and only explodes on
    `import foodcore.<name>` from an installed wheel. `foodcore.rules` shipped
    exactly that way: 506 tests green, and the installed package could not load
    the allergen rules at all.
    """
    # Parsed with a regex rather than tomllib: that is 3.11+, foodcore supports
    # 3.10, and taking a TOML dependency to read our own manifest would violate
    # the zero-dependency rule this very test file enforces elsewhere.
    import re

    pyproject = (PKG_DIR.parent / "pyproject.toml").read_text()
    block = re.search(r"^packages\s*=\s*\[(.*?)\]", pyproject,
                      re.S | re.M)
    assert block, "pyproject.toml has no `packages = [...]` array"
    declared = set(re.findall(r'"([^"]+)"', block.group(1)))
    on_disk = {
        f"foodcore.{p.name}"
        for p in PKG_DIR.iterdir()
        if p.is_dir() and (p / "__init__.py").exists()
    } | {"foodcore"}

    assert on_disk <= declared, (
        f"subpackage(s) {sorted(on_disk - declared)} exist on disk but are not "
        "declared in pyproject.toml, so they will be missing from the wheel."
    )


def test_the_declared_version_matches_the_build_metadata():
    """MUTATION GUARD. __version__ used to be a second hardcoded literal, and
    it drifted: v0.2.1 and v0.2.2 were both cut while it still said "0.2.0", so
    a consumer pinned to a tag and printing foodcore.__version__ got a
    different answer from the one it had asked for — the exact ambiguity that
    tagging releases was introduced to remove."""
    import re

    import foodcore

    pyproject = (PKG_DIR.parent / "pyproject.toml").read_text()
    declared = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M).group(1)

    # In an installed environment these must agree exactly. In a bare source
    # checkout there is no metadata, and the sentinel says so rather than
    # inventing a number.
    assert foodcore.__version__ in (declared, "0.0.0+source")


#: Every module FoodCore is made of. This list is the point of the test below,
#: not a convenience for it.
#:
#: FoodCore is a REFERENCE ENGINE: what a food weighs, what it contains, what
#: it must be declared as, and where each of those facts came from. Units,
#: conversion, datasets and their sources, nutrition arithmetic, allergen and
#: dietary screening, provenance — and nothing a host app would call a
#: feature. It has two hosts (Edibl, myMeal) and has to stay installable into
#: both with zero dependencies.
#:
#: It once grew a whole product in here — a food diary with its own store,
#: importer, export tokens and UI contracts, 18 modules — one reasonable PR at
#: a time, each green. Nothing ever asked "does this belong in the engine?",
#: so this does. Adding a module means adding it to this list, and adding it
#: to this list means you have decided it is reference-engine work. If it is
#: something a user does rather than something a food is, it belongs in a
#: host app, or in its own package that depends on this one.
ENGINE_MODULES = {
    "__init__.py",
    "allergens.py",
    "cli.py",
    "convert.py",
    "datasets.py",
    "dietary.py",
    "nutrition.py",
    "provenance.py",
    "registry.py",
    #: Restored 2026-12-29 (idea 418, card t_4e0f070e): the JSON-day read
    #: path -- daily_total/DailyTotal and the summary card renderer -- with
    #: the SQLite write surface that rides in the same preserved module.
    #: Preserved at e299905, restored so AC1/AC8/AC9 are proven where they
    #: live: the daily total and the card recompute across a moved entry's
    #: changed day.
    "store.py",
    "summary.py",
    "test_contract.py",
    "units.py",
    "data/__init__.py",
    #: Restored 2026-12-29 on forge direction (idea 418, cards t_ab8d1d5e and
    #: t_8ce64f42): the diary storage seam and the move-scoped UI surface
    #: preserved at e299905 after PR #54 removed them from the engine.
    "diary/__init__.py",
    "diary/db.py",
    "diary/ui.py",
    #: Restored 2026-12-29 (idea 418, card t_d0912339): the versioned-entry
    #: contract gate -- contract.py, its private persistence.py, and the
    #: DiaryStore facade store.py -- preserved at e299905, restored so AC4 is
    #: proven where it lives: a move-shaped write that drops a required field
    #: or mismatches the contract version is refused before any file write.
    #: seam.py and resolver.py stay out until a card asks for them.
    "diary/contract.py",
    "diary/persistence.py",
    "diary/store.py",
    "rules/__init__.py",
    "rules/allergens_v1.py",
    "rules/dietary_v1.py",
    "rules/household_v1.py",
    "rules/rulesets.py",
    "rules/text_v1.py",
    "sources/__init__.py",
    "sources/usda.py",
}


def test_the_engine_is_exactly_these_modules():
    """A new module under ``foodcore/`` fails here until it is added on purpose.

    Mutation-checked 2026-12-25: an empty ``foodcore/diary/__init__.py`` or
    ``foodcore/store.py`` turns this red, and removing it turns it green again.
    """
    on_disk = {p.relative_to(PKG_DIR).as_posix() for p in _module_files()}

    unexpected = sorted(on_disk - ENGINE_MODULES)
    assert not unexpected, (
        f"new module(s) under foodcore/: {unexpected}. FoodCore is a reference "
        "engine (units, conversion, datasets, nutrition, allergen and dietary "
        "screening, provenance). If this is engine work, add it to "
        "ENGINE_MODULES in tests/test_package.py; if it is a feature, it "
        "belongs in a host app or its own package."
    )
    gone = sorted(ENGINE_MODULES - on_disk)
    assert not gone, (
        f"module(s) listed in ENGINE_MODULES no longer exist: {gone}. "
        "Remove them from the list in the same change."
    )


def test_a_release_tag_must_name_the_declared_version(tmp_path):
    """v0.2.1 was tagged on a tree that said 0.2.0. Mutation-checked: making
    `check_tag.main` always return 0 turns this red."""
    script = PKG_DIR.parent / "wheelcheck" / "check_tag.py"
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nversion = "0.2.0"\n')
    codes = {tag: subprocess.run([sys.executable, str(script), tag, str(pyproject)],
                                 capture_output=True).returncode
             for tag in ("v0.2.0", "v0.2.1", "0.2.0")}
    assert codes == {"v0.2.0": 0, "v0.2.1": 1, "0.2.0": 1}


def test_the_contract_calls_every_name_the_readme_calls_public():
    """A name a host may use must be one a host's CI would notice losing."""
    readme = (PKG_DIR.parent / "README.md").read_text(encoding="utf-8")
    tree = ast.parse((PKG_DIR / "test_contract.py").read_text(encoding="utf-8"))
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    table = readme.split("| Module | Public names |")[1].split("\n\n")[0]
    rows = [row.split("|")[1:3] for row in table.splitlines() if "`foodcore." in row]
    assert len(rows) == 5
    for module, names in rows:
        loaded = importlib.import_module(module.strip().strip("`"))
        for name in re.findall(r"`(\w+)`", names):
            assert hasattr(loaded, name) and name in used, (module, name)
