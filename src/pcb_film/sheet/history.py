"""Undo and redo for one sheet. The snapshot itself stays on the document."""

from __future__ import annotations

_UNDO_LIMIT = 40


class History:
    """The undo and redo stacks, the state ids, and the clean mark."""

    def __init__(self) -> None:
        self._undo: list[tuple[int, tuple]] = []
        self._redo: list[tuple[int, tuple]] = []
        self._state_id = 0
        self._saved_state_id = 0
        self._open_placement = False
        self.restoring = False

    def is_dirty(self) -> bool:
        return self._state_id != self._saved_state_id

    def checkpoint(self, snapshot: tuple, *, coalesce_placement: bool) -> bool:
        """Record the sheet before an edit. A coalesced placement stays one step."""
        if self.restoring:
            return False
        if coalesce_placement and self._open_placement:
            return False
        self._open_placement = coalesce_placement
        self._push(snapshot)
        return True

    def checkpoint_before(self, before: tuple) -> bool:
        """The sheet already shows the edit. Undo returns to ``before``."""
        if self.restoring:
            return False
        self._open_placement = False
        self._push(before)
        return True

    def discard(self) -> bool:
        """Drop the latest checkpoint and return to the state id it saved."""
        if not self._undo:
            return False
        state_id, _snap = self._undo.pop()
        self._state_id = state_id
        return True

    def can_undo(self) -> bool:
        return bool(self._undo) and not self.restoring

    def can_redo(self) -> bool:
        return bool(self._redo) and not self.restoring

    def undo(self, current: tuple) -> tuple | None:
        """Pop one step. ``current`` becomes the redo entry. Returns the snapshot to restore."""
        if not self.can_undo():
            return None
        current_id = self._state_id
        state_id, snap = self._undo.pop()
        self._open_placement = False
        self._redo.append((current_id, current))
        self._state_id = state_id
        return snap

    def redo(self, current: tuple) -> tuple | None:
        if not self.can_redo():
            return None
        current_id = self._state_id
        state_id, snap = self._redo.pop()
        self._open_placement = False
        self._undo.append((current_id, current))
        self._state_id = state_id
        return snap

    def mark_clean(self) -> None:
        self._saved_state_id = self._state_id

    def reset(self) -> None:
        self._undo.clear()
        self._redo.clear()
        self._open_placement = False
        self._state_id = 0
        self._saved_state_id = 0

    def _push(self, snapshot: tuple) -> None:
        self._undo.append((self._state_id, snapshot))
        self._redo.clear()
        if len(self._undo) > _UNDO_LIMIT:
            del self._undo[:-_UNDO_LIMIT]
        self._state_id += 1
