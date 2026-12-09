"""The review dialog (PLAN §7.4, S13, S14, S18).

It holds one ``PreviewResult``, the one the main button was rendered from, and builds the plan
from that object and nothing else. Before handing the plan on it checks that the plan belongs
to this preview and has exactly the number of items the button showed; a mismatch is an
internal error and nothing runs.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableView, QVBoxLayout)

from ..engine import api
from ..engine.model import Kind
from ..engine.planner import PlanError


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k} {one if k == 1 else (many or one + 's')}"


class _Pairs(QAbstractTableModel):
    """Old -> new for the rows that change; ``set_filter`` narrows it (plain substring, any case)."""

    def __init__(self, rows: list[tuple[str, str, str]], show_folder: bool):
        super().__init__()
        self.all = rows
        self.rows = rows
        self.cols = ["Name", "New name"] + (["Folder"] if show_folder else [])

    def set_filter(self, text: str) -> None:
        self.beginResetModel()
        t = text.casefold()
        self.rows = self.all if not t else [r for r in self.all if t in r[0].casefold() or t in r[1].casefold()
                                            or t in r[2].casefold()]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return self.rows[index.row()][index.column()]
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.cols[section]
        return None


class ReviewDialog(QDialog):
    plan_ready = Signal(object)          # the OperationPlan, already checked against this preview

    def __init__(self, res: api.PreviewResult, expected: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Review and rename")
        self.setModal(True)
        self.resize(820, 600)
        self.res, self.expected = res, expected
        self.preview_id = res.preview.preview_id
        snap = res.snapshot
        E = snap.entries
        changed = [r for r in res.preview.rows if r.changed]
        folders = sum(E[r.entry_id].kind is Kind.DIR for r in changed)
        files = len(changed) - folders
        dirs = sorted({os.fsdecode(snap.dirs[E[r.entry_id].dir_id].path) for r in changed})
        v = QVBoxLayout(self)
        # S14: the same number as on the button
        parts = [_n(files, "file")] + ([_n(folders, "folder")] if folders else [])
        self.headline = QLabel(f"<b>{_n(len(changed), 'item')} in {_n(len(dirs), 'folder')} will be renamed: "
                               f"{', '.join(parts)}</b>")
        v.addWidget(self.headline)
        where = dirs[0] if len(dirs) == 1 else f"{dirs[0]} and {_n(len(dirs) - 1, 'more folder')}"
        used = {E[r.entry_id].dir_id for r in changed}
        vols = {snap.dirs[d].volume.mnt_id: snap.dirs[d].volume for d in used}
        fs = ", ".join(f"{vol.fstype} ({os.fsdecode(vol.mountpoint)})" for vol in vols.values()) or "unknown"
        info = QLabel(f"In: {where}\nDrive: {fs}\nNothing is ever overwritten. If a rename fails, you choose "
                      "whether to put everything back or stop there.")
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(info)
        # one tick box per kind of warning (ACK)
        self.acks: dict[str, QCheckBox] = {}
        needed = res.acks_needed()
        if needed:
            box = QGroupBox("Confirm before renaming")
            bv = QVBoxLayout(box)
            for code in sorted(needed):
                msgs = [d.message for d in res.preview.diagnostics if d.code == code]
                hit = [r for r in changed if any(d.code == code for d in r.diagnostics)]
                msgs += [d.message for r in hit[:1] for d in r.diagnostics if d.code == code]
                text = msgs[0] if msgs else code
                text = f"{_n(len(hit), 'item')}: {text}" if hit else text[:1].upper() + text[1:]
                cb = QCheckBox(text)
                cb.setToolTip(code)
                cb.toggled.connect(self._update)
                self.acks[code] = cb
                bv.addWidget(cb)
            v.addWidget(box)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the names")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search the names")
        v.addWidget(self.search)
        rows = [(E[r.entry_id].text, r.new_text, os.fsdecode(snap.dirs[E[r.entry_id].dir_id].path)) for r in changed]
        if len(dirs) <= 1:
            rows = [(a, b, "") for a, b, _ in rows]
        self.pairs = _Pairs(rows, len(dirs) > 1)
        self.table = QTableView()
        self.table.setModel(self.pairs)
        self.table.setAccessibleName("Names before and after")
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionMode(QTableView.NoSelection)
        self.search.textChanged.connect(self.pairs.set_filter)
        v.addWidget(self.table, 1)
        bb = QDialogButtonBox()
        self.cancel_btn = bb.addButton(QDialogButtonBox.Cancel)
        self.rename_btn = QPushButton(f"Rename {_n(len(changed), 'item')}")
        bb.addButton(self.rename_btn, QDialogButtonBox.AcceptRole)
        bb.rejected.connect(self.reject)
        self.rename_btn.clicked.connect(self._rename)
        v.addWidget(bb)
        # with warnings to confirm, Enter must not rename: Cancel is the default button
        (self.cancel_btn if needed else self.rename_btn).setDefault(True)
        self.count = len(changed)
        self._update()

    def _update(self, *_):
        missing = [c for c, cb in self.acks.items() if not cb.isChecked()]
        self.rename_btn.setEnabled(not missing)
        self.rename_btn.setToolTip("Tick each warning above first" if missing else "")

    def _rename(self) -> None:
        acks = {c for c, cb in self.acks.items() if cb.isChecked()}
        if acks != self.res.acks_needed():
            return
        try:
            plan = api.plan(self.res, acks)
        except PlanError as e:
            QMessageBox.warning(self, "Cannot rename", str(e))
            return
        # S13: the plan is this preview's, with the number of items the button and headline showed
        if plan.preview_id != self.preview_id or len(plan.items) != self.expected or self.count != self.expected:
            QMessageBox.critical(self, "Internal error", "The plan does not match the preview that was reviewed "
                                 f"({len(plan.items)} items, {self.expected} expected). Nothing was renamed.")
            self.reject()
            return
        self.plan = plan
        self.plan_ready.emit(plan)
        self.accept()
