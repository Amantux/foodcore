# wheelcheck — verify the artifact hosts actually install

The checkout suite (`tests/`) runs against the source tree through the root
`conftest.py`, which puts the repo root on `sys.path` so the tests import the
`foodcore/` package directory itself. That is the right
loop for development, but it cannot see packaging failures: `foodcore.rules`
once shipped missing from the wheel while 506 source tests stayed green, and
the `shipped_dataset` fixture skips when the data asset is absent. `wheelcheck/`
is the layer that can see those failures. It is deliberately NOT in
`testpaths`, so `pytest` from the checkout never collects it.

## check_wheel.py — inspect the built artifact against the tree

Stdlib only; no pytest, and no imports from the checkout (it reads the tree,
never imports it). Run from the checkout after `python -m build`:

    python wheelcheck/check_wheel.py dist/foodcore-*.whl .

It asserts: the dataset is listed in the wheel's RECORD at full size (RECORD
size == the zip entry's uncompressed size, >= half the measured 6,013,628
bytes); the source asset exists in the repo; every subpackage on disk (every
directory with an `__init__.py` under `foodcore/`, plus `foodcore` itself)
is present in the artifact; the wheel installs no top-level `app/` entries
(dual-import hazard — both hosts have their own top-level `app`); the wheel's
console scripts are exactly `foodcore` (an extra script is an executable on the
host's PATH and can shadow a system command); and an sdist
beside the wheel carries the dataset too. Exit 0 = green; any failure prints a
message and exits 1.

## test_wheel.py — conformance suite for the INSTALLED wheel

A self-contained pytest suite (stdlib + pytest + foodcore only, no conftest,
no repo-relative paths) run from OUTSIDE the checkout against a wheel installed
in a clean venv. Zero `skip`/`skipif` by design: in this suite the absence of
data is a FAIL. It takes two environment variables:

- `WHEELCHECK_VERSION` — the version `pyproject.toml` declares
- `WHEELCHECK_REPO` — absolute path of the source checkout (used only to prove
  the installed copy — not the tree — answered)

### Local recipe

    pip install build
    python -m build
    python -m venv /tmp/v
    /tmp/v/bin/pip install dist/*.whl
    /tmp/v/bin/pip install pytest
    cp -r wheelcheck /tmp/wheelcheck-run
    cd /tmp/wheelcheck-run
    WHEELCHECK_VERSION=0.2.4 WHEELCHECK_REPO=/path/to/checkout /tmp/v/bin/python -m pytest -q .

(Replace `0.2.4` with the version `pyproject.toml` declares.)

What it proves: the module that answered is the installed one (name, version,
inside the venv's site-packages, not under the checkout); no second copy hides
under the host apps' own `app` name; the distribution declares zero runtime
dependencies; no web/ORM framework leaked into the venv; the `rules`
subpackage imports and loads from the artifact; and the bundled dataset is
present, readable and loadable, with the public API answering real questions
from it — bare-word household resolution, a provenance-bearing portion weight,
and allergen screening — with every constant verified against the real bundled
sqlite, not invented.

## Recorded tamper proof (2026-12-11, local, both historical failures)

Both packaging failures that shipped once were re-created against this job's
exact commands; both layers turned red each time, then the baseline was re-run
green and the tree left clean.

1. **Dataset missing from the wheel.** `mv foodcore/data/usda-sr-legacy-2018-04.sqlite.gz /tmp/` + `python -m build` — the
   build still succeeds (that is the historical silent failure).
   `check_wheel.py` exits 1: *"foodcore/data/usda-sr-legacy-2018-04.sqlite.gz
   is not listed in foodcore-0.2.4.dist-info/RECORD: the wheel does not ship
   the reference dataset"* (plus the source-asset and sdist checks). The
   tampered wheel installed in a fresh venv: the `shipped_dataset` fixture
   fails loudly (*"...treats a missing asset as a FAIL, never a skip"*) —
   exit 1, zero skips.

2. **Subpackage dropped from `packages`.** Remove `"foodcore.rules"` from
   pyproject's `packages` array. With the toolchain generation that produced
   the historical incident (`setuptools==68.2.2` — this repo's declared
   `setuptools>=68` build floor) the wheel genuinely ships without
   `foodcore/rules/`: `check_wheel.py` exits 1 (*"on-disk subpackage
   'foodcore/rules' (foodcore/rules/__init__.py) has no foodcore/rules/__init__.py
   in the wheel"*) and the installed suite fails
   `test_rules_subpackage_ships_and_loads` +
   `test_allergen_screening_reports_presence` with
   `ModuleNotFoundError: No module named 'foodcore.rules'` — 2 failed, no
   skips. **Caveat for anyone re-running this tamper:** with current
   setuptools (84.2.1, what `pip install build` installs today) the same
   pyproject edit does NOT break the wheel — setuptools copies the unlisted
   subpackage's `.py` files into the wheel as *data files* of `foodcore`
   (it prints "Package 'foodcore.rules' is absent from the `packages`
   configuration" yet ships them anyway), the installed wheel works, and both
   layers stay green — correctly, because the artifact is not broken. The
   disk-vs-artifact check above is what turns red whenever a toolchain does
   not self-heal the drop.