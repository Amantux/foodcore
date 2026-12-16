"""The properties that make "standalone library" true rather than aspirational.

These are structural tests. They are cheap, and each one fails loudly the first
time somebody reaches for a host app's convenience.
"""
import ast
import os
import re
import pathlib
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
        "Provenance", "Resolved", "Unresolved", "Outcome", "VocabularyError",
        "SOURCES", "METHODS", "LICENSES",
        "SourceRecord",
        "Dataset", "FoodRow", "FoodRecord", "Portion", "FoodMatch",
        "load_dataset", "build_dataset",
        "__version__", "RULE_EPOCH", "DATASET_SCHEMA_VERSION", "rule_version",
        # the export-token host contract (README: "Export tokens")
        "verify_export_token", "TokenStore", "TokenStoreError",
        "full_delete", "FullDeleteReceipt", "token_fingerprint",
        "ExportTokenError", "MalformedTokenError",
        "OK", "EXPIRED", "INVALID", "REVOKED",
        "redact_secrets", "REDACTED",
    }


def test_everything_in_all_actually_exists():
    for name in foodcore.__all__:
        assert hasattr(foodcore, name), name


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


def test_the_release_checklist_is_the_single_source_of_truth_for_the_three_gates():
    """MUTATION GUARD for PR #20 (idea 42): the release checklist is the process
    gate for the diary's undo / re-log surface. The gates are owner-attested,
    not CI-enforced -- delete or gut the document and this goes red.
    """
    text = (PKG_DIR.parent / "docs" / "release-checklist.md").read_text(encoding="utf-8")
    assert "single source of truth" in text
    assert "owner-attested, not CI-enforced" in text
    for gate in ("Gate (a)", "Gate (b)", "Gate (c)"):
        assert gate in text, "the checklist no longer names %s" % gate
