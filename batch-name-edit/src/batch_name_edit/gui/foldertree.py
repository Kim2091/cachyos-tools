"""The folder tree dock: subfolders only, listed lazily on a worker (PLAN §7.1, M7 budgets).

Qt's QFileSystemModel reads every entry of a folder (and watches it) on the GUI thread; in a
100 000-file folder that froze the window for 1.5 s. This tree reads only folder names, off
the GUI thread, and only when a node is expanded or on the way to the open folder.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QIcon, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QTreeView

from .listing import natural_key
from .workers import QueueWorker

PathRole = Qt.UserRole + 1
LoadedRole = Qt.UserRole + 2
PLACEHOLDER = "…"


def list_subfolders(path: bytes) -> list[bytes]:
    """Names of the subfolders (no symlinks followed), visible ones only, naturally sorted."""
    out = []
    with os.scandir(path) as it:
        for e in it:
            if e.name.startswith(b"."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    out.append(e.name)
            except OSError:
                continue
    return sorted(out, key=lambda n: natural_key(os.fsdecode(n)))


class FolderTree(QTreeView):
    folder_activated = Signal(str)

    def __init__(self):
        super().__init__()
        self.m = QStandardItemModel(self)
        self.setModel(self.m)
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        self.setEditTriggers(QTreeView.NoEditTriggers)          # browsing only; never renames anything
        self._icon = QIcon.fromTheme("folder")
        self._items: dict[bytes, QStandardItem] = {}
        self._target: list[bytes] = []                          # path chain still to walk down
        self._worker = QueueWorker("bne-tree")
        self._worker.finished.connect(self._loaded)
        root = self._make(b"/", "/")
        self.m.appendRow(root)
        self.expanded.connect(self._on_expanded)
        self.activated.connect(self._on_activated)
        self.clicked.connect(self._on_activated)

    def shutdown(self) -> None:
        self._worker.stop()

    def _make(self, path: bytes, text: str) -> QStandardItem:
        it = QStandardItem(self._icon, text)
        it.setData(path, PathRole)
        it.setData(False, LoadedRole)
        it.appendRow(QStandardItem(PLACEHOLDER))
        self._items[path] = it
        return it

    def _on_expanded(self, ix: QModelIndex) -> None:
        it = self.m.itemFromIndex(ix)
        if it is not None and not it.data(LoadedRole):
            self._request(it.data(PathRole))

    def _request(self, path: bytes) -> None:
        self._worker.submit(path, lambda: list_subfolders(path))

    def _loaded(self, path: bytes, names, err) -> None:
        it = self._items.get(path)
        if it is None:
            return
        it.removeRows(0, it.rowCount())
        it.setData(True, LoadedRole)
        for n in names or ():
            child = os.path.join(path, n)
            it.appendRow(self._make(child, os.fsdecode(n)))
        if err:
            it.setToolTip(err)
        self._walk()

    def _on_activated(self, ix: QModelIndex) -> None:
        it = self.m.itemFromIndex(ix)
        if it is not None and it.data(PathRole) is not None:
            self.folder_activated.emit(os.fsdecode(it.data(PathRole)))

    def show_folder(self, path: bytes) -> None:
        """Expand down to ``path`` and make it current, loading each level on the worker."""
        chain = []
        p = path
        while True:
            chain.append(p)
            if p == b"/":
                break
            p = os.path.dirname(p)
        self._target = list(reversed(chain))
        self._walk()

    def _walk(self) -> None:
        while self._target:
            p = self._target[0]
            it = self._items.get(p)
            if it is None:
                self._target = []                               # not reachable (hidden or gone)
                return
            ix = self.m.indexFromItem(it)
            if len(self._target) == 1:
                self.setCurrentIndex(ix)
                self.scrollTo(ix)
                self._target = []
                return
            if not it.data(LoadedRole):
                self._request(p)
                return                                          # continues in _loaded
            self.blockSignals(True)
            self.expand(ix)
            self.blockSignals(False)
            self._target.pop(0)

    def current_path(self) -> bytes | None:
        it = self.m.itemFromIndex(self.currentIndex())
        return None if it is None else it.data(PathRole)
