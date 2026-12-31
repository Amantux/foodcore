"""Make ``import foodcore`` work in an un-installed source checkout.

The package directory is ``foodcore/`` — the same name the distribution
installs and the same name every import uses — so a checkout only needs its
repo root on ``sys.path``.

This registration is **unconditional**, and deliberately takes precedence
over an installed ``foodcore`` if one is present. It used to defer to the
installed copy, which meant that on a machine where a host app had
``pip install``ed foodcore, running ``pytest`` in this checkout silently
tested the INSTALLED package — green on code that was not the code being
edited, and red with mystery ImportErrors the moment a new name was added
here. Running the tests in a checkout means testing the checkout. The
installed artifact is verified separately, by the clean-venv install test
in the README.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))