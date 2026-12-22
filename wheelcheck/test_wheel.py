"""Conformance suite for the INSTALLED foodcore wheel.

Runs against a wheel installed into a clean venv, from OUTSIDE the source
checkout, with the checkout absent from sys.path. Everything it asserts is
about the artifact hosts actually install:

* the module that answered is the installed one (name, version, location);
* there is no second copy under the host apps' own ``app`` name;
* the distribution declares zero runtime dependencies;
* no web/ORM framework leaked into the venv;
* the ``rules`` subpackage — which once shipped missing while 506 source
  tests stayed green — imports and loads from the artifact;
* the bundled reference dataset is present, readable and loadable, and the
  public API answers real questions from it (household word resolution,
  provenance-bearing portion weights, allergen screening).

Design rules, enforced by review rather than tooling:

* imports: stdlib + pytest + foodcore ONLY — never ``tests/``, never ``app/``;
* no conftest.py beside this file; no relative paths into a checkout;
* ZERO ``pytest.skip``/``skipif``: in this suite the absence of data is a
  FAIL. A checkout fixture may skip; an artifact check may not.
* assertions are on OUTCOMES and VALUES (Resolved vs Unresolved, numbers,
  state enums), never on message text.

Required environment (set by CI, or by hand per README.md):

* ``WHEELCHECK_VERSION`` — the version ``pyproject.toml`` declares.
* ``WHEELCHECK_REPO`` — absolute path of the source checkout, used only to
  prove the installed copy — not the tree — answered.

The constants below were verified against the real bundled sqlite (SR Legacy
2018-04, ~7,800 foods) during development, by reading the actual rows: the
household citation and the pinned 337 g cup weight come from the curated
HOUSEHOLD_FOODS table in ``tests/test_household.py`` and its
``test_the_new_entries_actually_carry_the_weight_they_were_added_for``; the
allergen case is the ADR-0001 material-boundary rule (``peanut butter`` is
peanuts — one material — not milk plus almond).
"""

import gzip
import importlib.metadata
import importlib.resources
import importlib.util
import os
import shutil
import sysconfig

import pytest

import foodcore

DATASET_NAME = "usda-sr-legacy-2018-04.sqlite.gz"

# HOUSEHOLD_FOODS["molasses"] = ("168820", "Molasses", ...): a bare word the
# catalogue matcher resolves confidently (head-exact, score 100) against the
# real import, and the cup weight (337 g) is already pinned by
# tests/test_household.py::test_the_new_entries_actually_carry_the_weight_they_were_added_for.
HOUSEHOLD_WORD = "molasses"
CITED_FDC_ID = "168820"
CITED_DESCRIPTION = "Molasses"
PINNED_MEASURE = "cup"
# The pinned tests pin household-rule weights, so that is the rule kind whose
# version the portion lookup stamps onto its provenance.
HOUSEHOLD_RULE_KIND = "household"

# "peanut butter" is one material (peanuts), not milk+almond — the
# MATERIAL_PHRASES material-boundary rule (docs/adr/0001). Verified CONTAINS
# against the shipped ruleset during development.
ALLERGEN = "peanuts"
TEXT_WITH_ALLERGEN = "peanut butter"

# Carried over from the existing CI job: the artifact must not drag a web or
# ORM framework into a host's venv.
FORBIDDEN_VENV_MODULES = ("flask", "sqlalchemy", "alembic", "psycopg", "requests")


@pytest.fixture(scope="session")
def shipped_dataset(tmp_path_factory):
    """The dataset the wheel SHIPS, expanded and loaded.

    Same technique as tests/conftest.py::shipped_dataset (gzip -> file under
    tmp), but the failure mode is inverted on purpose: that fixture skips when
    the asset is absent, because a source checkout may legitimately lack it.
    An artifact check may not: a wheel without its dataset is exactly the
    silent failure this suite exists to catch, so absence is a FAIL here.
    """
    data_dir = importlib.resources.files("foodcore.data")
    asset = data_dir / DATASET_NAME
    if not asset.is_file():
        pytest.fail(
            f"the shipped dataset {DATASET_NAME!r} is missing from "
            f"foodcore.data ({data_dir!r}): the wheel's package-data dropped "
            f"it — this suite treats a missing asset as a FAIL, never a skip"
        )
    target = tmp_path_factory.mktemp("shipped") / "usda.sqlite"
    try:
        with gzip.open(asset, "rb") as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
    except (OSError, EOFError) as exc:
        pytest.fail(f"the shipped dataset {DATASET_NAME!r} is unreadable: {exc}")
    return foodcore.load_dataset(str(target))


def test_import_conformance():
    declared = os.environ.get("WHEELCHECK_VERSION")
    assert declared, "WHEELCHECK_VERSION must be set to the version pyproject.toml declares"
    assert foodcore.__name__ == "foodcore"
    assert foodcore.__version__ == declared, (
        f"foodcore reports __version__ {foodcore.__version__!r}, expected {declared!r}"
    )
    assert foodcore.__version__ != "0.0.0+source", (
        "foodcore fell back to the source sentinel: the installed distribution "
        "metadata is missing"
    )
    repo = os.environ.get("WHEELCHECK_REPO")
    assert repo, "WHEELCHECK_REPO must be set to the absolute path of the source checkout"
    installed_at = os.path.realpath(foodcore.__file__)
    repo_real = os.path.realpath(repo)
    assert not installed_at.startswith(repo_real + os.sep), (
        f"foodcore answered from the source checkout ({installed_at}), not from "
        f"an installed wheel"
    )
    site_packages = os.path.realpath(sysconfig.get_paths()["purelib"])
    assert installed_at.startswith(site_packages + os.sep), (
        f"foodcore resolved to {installed_at}, outside the interpreter's "
        f"site-packages ({site_packages})"
    )


def test_no_dual_import_of_the_host_app_package():
    assert importlib.util.find_spec("app") is None, (
        "a top-level 'app' package is importable: the wheel must not install "
        "one (both host apps have their own top-level 'app')"
    )
    # One name, one copy: the value object must come from foodcore.provenance.
    assert foodcore.Provenance.__module__ == "foodcore.provenance"


def test_artifact_declares_zero_runtime_dependencies():
    # pyproject.toml keeps `dependencies = []` as a hard rule; the only
    # Requires-Dist lines may be the dev extra (pytest, ruff), which install
    # only with `pip install foodcore[dev]` and are not runtime dependencies.
    requires = importlib.metadata.metadata("foodcore").get_all("Requires-Dist") or []
    runtime = [r for r in requires if "extra ==" not in r]
    assert runtime == [], f"the wheel declares runtime dependencies: {runtime}"


@pytest.mark.parametrize("module", FORBIDDEN_VENV_MODULES)
def test_no_frameworks_leaked_into_the_venv(module):
    assert importlib.util.find_spec(module) is None, (
        f"{module!r} is importable in the venv: the artifact (or its extras) "
        f"leaked a framework in"
    )


def test_rules_subpackage_ships_and_loads():
    # This exact import-and-call is the historical incident: foodcore.rules
    # once shipped missing from the wheel while the source suite stayed green.
    from foodcore.rules.rulesets import allergen_ruleset

    ruleset = allergen_ruleset()
    assert ruleset is not None


def test_shipped_dataset_is_shipped_and_loads(shipped_dataset):
    assert isinstance(shipped_dataset, foodcore.Dataset)


def test_bare_household_word_resolves_to_the_cited_food(shipped_dataset):
    match = shipped_dataset.resolve_food(HOUSEHOLD_WORD)
    assert match.confident is True
    top_record, _score = match.candidates[0]
    assert top_record.description.startswith(CITED_DESCRIPTION)


def test_household_cup_weight_is_resolved_with_provenance(shipped_dataset):
    record = shipped_dataset.food_by_source_id(CITED_FDC_ID)
    assert record is not None, (
        f"fdc id {CITED_FDC_ID} ({CITED_DESCRIPTION!r}) is missing from the "
        f"shipped dataset"
    )
    out = shipped_dataset.portion_grams(
        record.key, PINNED_MEASURE, version=foodcore.rule_version(HOUSEHOLD_RULE_KIND)
    )
    assert out.resolved is True
    assert out.value > 0
    assert out.unit == "g"
    assert out.provenance.version.strip() != ""


def test_allergen_screening_reports_presence():
    profile = foodcore.allergens.SensitivityProfile(allergens=(ALLERGEN,))
    screening = foodcore.allergens.screen_text(TEXT_WITH_ALLERGEN, profile)
    verdict = screening.verdict(ALLERGEN)
    contains = foodcore.allergens.AllergenState.CONTAINS
    assert verdict.state is contains
    assert verdict.evidence, "the CONTAINS verdict carries no evidence"
    assert any(e.contributes is contains for e in verdict.evidence)