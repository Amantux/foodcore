"""The food diary: a household log that rides beside the reference engine.

Provenance: PR #54 (9bd7448, 2026-12-25) removed the diary product from the
engine and preserved it at ``e299905`` (``diary-preserved``). Idea 418's
one-tap day move restores the pieces it targets, a card at a time: the SQLite
storage seam (:mod:`foodcore.diary.db`, card t_ab8d1d5e), the move-scoped UI
surface (:mod:`foodcore.diary.ui`, card t_8ce64f42) -- the move control, its
outcome sentence, the live-region announcement, the undo, and the edit sheet's
move hook -- and the versioned-entry contract gate
(:mod:`foodcore.diary.contract`, its private :mod:`foodcore.diary.persistence`
and the :class:`~foodcore.diary.store.DiaryStore` facade, card t_d0912339) so
AC4 is proven where it lives: a move-shaped write that drops a required field
or mismatches the contract version is refused before any file write. The rest
of the removed product -- seam, resolver -- stays out until a card asks for it;
``e299905`` remains the reference for the whole.
"""
from __future__ import annotations

from .contract import Entry, PROVENANCE_VOCABULARY
from .store import EntryStore

__all__ = ["Entry", "EntryStore", "PROVENANCE_VOCABULARY"]
