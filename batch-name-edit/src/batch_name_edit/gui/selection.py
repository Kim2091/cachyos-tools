"""The selection is the batch (PLAN §7.2, rules S1-S10). No Qt.

Entries are held by identity, never by row number (S1): folder identity + name + file identity.
Only user gestures add entries (S4); rescans and filters can only take entries away (S6, S7),
and say how many.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from ..engine.model import FileEntry, Snapshot

Key = tuple            # (dir dev, dir ino, name, dev, ino, kind)

HISTORY = 20


def key_of(snap: Snapshot, e: FileEntry) -> Key:
    d = snap.dirs[e.dir_id]
    return (d.dev, d.ino, e.name, e.dev, e.ino, e.kind.value)


def make_index(snap: Snapshot) -> "_Index":
    return _Index(snap)


class _Index:
    """key -> entry id for one snapshot (built once per snapshot)."""

    def __init__(self, snap: Snapshot):
        self.snap = snap
        self.by_key = {key_of(snap, e): e.id for e in snap.entries}
        self.keys = [None] * len(snap.entries)
        for k, i in self.by_key.items():
            self.keys[i] = k


@dataclass(frozen=True)
class Change:
    """What a selection change did, for the notice bar."""
    replaced: int = 0          # S9b: a selection of this many was replaced by a click or key
    dropped: int = 0           # S6: gone or changed at a rescan
    hidden: int = 0            # S7: hidden by a filter
    refused: bool = False      # S10: pinned, the gesture did not change the selection


class SelectionSet:
    def __init__(self):
        self._ids_cache: set[int] | None = None
        self._keys_: set[Key] = set()
        self._index_: _Index | None = None
        self._history: deque[frozenset[Key]] = deque(maxlen=HISTORY)
        self._hidden: set[Key] = set()        # deselected by a filter; brought back only by Restore
        self.pinned = False

    # every change of the keys or the index drops the cached id set
    @property
    def _keys(self) -> set[Key]:
        return self._keys_

    @_keys.setter
    def _keys(self, v: set[Key]) -> None:
        self._keys_ = v
        self._ids_cache = None

    @property
    def _index(self) -> "_Index | None":
        return self._index_

    @_index.setter
    def _index(self, v) -> None:
        self._index_ = v
        self._ids_cache = None

    # --- reading -----------------------------------------------------------------------------
    def bind(self, snap: Snapshot | None, index: "_Index | None" = None) -> None:
        """The snapshot the keys are looked up in (no change to the selection itself).
        ``index``: one built ahead (off the GUI thread) with ``make_index``."""
        if index is not None and index.snap is not snap:
            raise ValueError("index belongs to another snapshot")
        self._index = index if index is not None else (_Index(snap) if snap is not None else None)

    def ids(self) -> set[int]:
        """The selected entry ids (a shared set: do not modify it)."""
        if self._ids_cache is None:
            if self._index is None:
                self._ids_cache = set()
            else:
                bk = self._index.by_key
                self._ids_cache = {bk[k] for k in self._keys if k in bk}
        return self._ids_cache

    def __len__(self) -> int:
        return len(self.ids())

    def contains(self, entry_id: int) -> bool:
        return self._index is not None and self._index.keys[entry_id] in self._keys

    def ordered(self, display_order: list[int]) -> tuple[int, ...]:
        """The selected entry ids in display order: the preview's selection (S5)."""
        sel = self.ids()
        return tuple(i for i in display_order if i in sel)

    @property
    def hidden_count(self) -> int:
        return len(self._hidden)

    @property
    def can_restore_previous(self) -> bool:
        return bool(self._history)

    # --- user gestures (S4, S9, S10) ------------------------------------------------------------
    def user_select(self, ids, visible: set[int], gesture: str = "click") -> Change:
        """The user selected exactly ``ids``. ``gesture``: click | key | menu.

        Only visible rows can be selected (S3). While pinned, only menu gestures change it (S10).
        """
        if self._index is None:
            return Change()
        if self.pinned and gesture != "menu":
            return Change(refused=True)
        keys = self._index.keys
        new = {keys[i] for i in ids if i in visible}
        return self._set(new, gesture)

    def _set(self, new: set[Key], gesture: str) -> Change:
        old = self._keys
        if new == old:
            return Change()
        if old:
            self._history.append(frozenset(old))
        self._keys = new
        self._hidden.clear()
        replaced = len(old) if (len(old) >= 2 and gesture in ("click", "key") and len(old & new) <= 1) else 0
        return Change(replaced=replaced)

    def restore_previous(self, visible: set[int]) -> Change:
        """S9a: bring back the selection before the last change (only entries still visible)."""
        if not self._history or self._index is None:
            return Change()
        prev = self._history.pop()
        bk = self._index.by_key
        self._keys = {k for k in prev if k in bk and bk[k] in visible}
        self._hidden.clear()
        return Change()

    # --- things that can only shrink it (S6, S7, S8) --------------------------------------------
    def rescan(self, snap: Snapshot, index: "_Index | None" = None) -> Change:
        """S6: keep the entries that still exist with the same identity; never add any."""
        self.bind(snap, index)
        bk = self._index.by_key
        kept = {k for k in self._keys if k in bk}
        dropped = len(self._keys) - len(kept)
        self._keys = kept
        self._hidden = {k for k in self._hidden if k in bk}
        self._history = deque((frozenset(k for k in h if k in bk) for h in self._history), maxlen=HISTORY)
        return Change(dropped=dropped)

    def filter_changed(self, visible: set[int]) -> Change:
        """S7: selected rows the filter now hides are deselected (remembered for Restore)."""
        if self._index is None:
            return Change()
        bk = self._index.by_key
        gone = {k for k in self._keys if bk.get(k) not in visible}
        if not gone:
            return Change()
        self._keys -= gone
        self._hidden |= gone
        return Change(hidden=len(gone))

    def restore_hidden(self, visible: set[int]) -> int:
        """The notice's [Restore selection]: re-select remembered rows that are visible again."""
        if self._index is None:
            return 0
        bk = self._index.by_key
        back = {k for k in self._hidden if bk.get(k) in visible}
        self._keys |= back
        self._hidden -= back
        return len(back)

    def folder_changed(self, snap: Snapshot | None, index: "_Index | None" = None) -> None:
        """S8: another folder is another list; S19: nothing is selected after listing."""
        self._keys = set()
        self._hidden = set()
        self._history.clear()
        self.bind(snap, index)

    def after_moves(self, snap: Snapshot, index=None) -> Change:
        """After an undo or a recovery run by this app (names not reported item by item): a
        selected entry whose name changed stays selected when exactly one entry in the same
        folder has its identity (device, inode, kind). Never adds anything else (S4, S6)."""
        idx = index if index is not None else make_index(snap)
        ident: dict = {}
        for k in idx.by_key:
            ident.setdefault((k[0], k[1]) + k[3:], []).append(k)
        moved = set()
        for k in self._keys:
            if k in idx.by_key:
                moved.add(k)
                continue
            cand = ident.get((k[0], k[1]) + k[3:], [])
            if len(cand) == 1:
                moved.add(cand[0])
        self._keys = moved
        return self.rescan(snap, idx)

    def after_run(self, snap: Snapshot, new_names: dict[Key, bytes], index=None) -> Change:
        """S4: after a completed run the same entries stay selected under their new names.
        ``new_names`` maps old keys to the name the item has now (read back from disk)."""
        moved = set()
        for k in self._keys:
            n = new_names.get(k)
            moved.add(k if n is None else (k[0], k[1], n) + k[3:])
        self._keys = moved
        return self.rescan(snap, index)
