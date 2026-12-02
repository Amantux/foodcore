"""foodcore.diary — the household food diary.

The diary is the user's own log of what was eaten, and with what. Entries
carry a food, a measure, a gram weight, and optionally a note, and each one is
supposed to carry the provenance of where the answer came from.

This package is deliberately split into two concerns that land in separate
modules:

* :mod:`foodcore.diary.persistence` — PRIVATE. Owns the SQLite file and the
  schema. Nothing outside this package imports it; the store facade that exposes
  the operations lives here next, and it decides what an entry *is*.
* the public surface — the store facade — arrives with the versioned entry
  contract.

Like the reference-data layer (``datasets.py``), there is exactly one way to
store a diary entry: through the private persistence module. Adding a second
storage shape would give the diary two loaders for one kind of data, which is
the drift this package exists to prevent.
"""
