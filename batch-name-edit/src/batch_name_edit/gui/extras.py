"""Smaller M8 pieces: "Why this name?" (Ctrl+D), renaming one item by hand (F2), the presets
bar, imported pairs and names from clipboard lines (PLAN §4.3, §7.4, §7.6)."""
from __future__ import annotations

import os

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ..engine import api, presets
from .steps import CARDS, EXTRAS
from .workers import LatestWorker

TITLES = {k: f"{n}  {t}" for n, (k, t, _) in enumerate(CARDS, 1)} | {k: t for k, t, _ in EXTRAS}
TITLES |= {"start": "Current name", "pairs": "Imported name (replaces the steps)"}
MAX_PAIRS_FILE = 64 * 1024 * 1024


class WhyDialog(QDialog):
    """The name after each step for one row, computed on a worker exactly as the preview does."""

    def __init__(self, title: str, job, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Why this name? - {title}")
        self.resize(620, 360)
        v = QVBoxLayout(self)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Step", "Name after it"])
        self.table.setAccessibleName("Name after each step")
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        v.addWidget(self.table, 1)
        self.status = QLabel("Working...")
        v.addWidget(self.status)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.worker = LatestWorker("why")
        self.worker.finished.connect(self._done)
        self.worker.submit(1, job)
        self.finished.connect(lambda _: self.worker.stop())

    def _done(self, _gen, trace, err) -> None:
        if err is not None:
            self.status.setText("Could not compute: " + err.splitlines()[0])
            return
        self.trace = trace
        self.table.setRowCount(len(trace))
        prev = None
        for r, (kind, name) in enumerate(trace):
            self.table.setItem(r, 0, QTableWidgetItem(TITLES.get(kind, kind)))
            it = QTableWidgetItem(name)
            if prev is not None and name == prev:
                it.setForeground(self.palette().placeholderText())
                it.setToolTip("unchanged by this step")
            self.table.setItem(r, 1, it)
            prev = name
        steps = len(trace) - 1
        self.status.setText("No step changes this name." if steps <= 0 else
                            f"{steps} step{'s' if steps != 1 else ''} changed or kept this name, top to bottom.")


class RenameOneDialog(QDialog):
    """F2 (S20): rename the cursor row by hand. It ignores the selection, and says so."""

    def __init__(self, old: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Rename this one item (the selection is not used)")
        v = QVBoxLayout(self)
        v.addWidget(QLabel(f"New name for <b>{old.replace('&', '&amp;').replace('<', '&lt;')}</b>:"))
        self.edit = QLineEdit(old)
        self.edit.setAccessibleName("New name")
        stem_end = old.rfind(".") if old.rfind(".") > 0 else len(old)
        self.edit.setSelection(0, stem_end)
        v.addWidget(self.edit)
        v.addWidget(QLabel("You review the change before anything is renamed."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Review...")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.resize(480, 130)

    def name(self) -> str:
        return self.edit.text()


def one_item_preview(snap, entry_id: int, new: str) -> api.PreviewResult:
    """A preview of exactly one entry renamed by hand: an imported pair, validated as usual."""
    e = snap.entries[entry_id]
    ctx = api.make_context(pairs={snap.path_of(e): os.fsencode(new)})
    return api.preview_selection(snap, api.Recipe(), [entry_id], ctx)


class PresetBar(QWidget):
    """Load / Save / Save as. Explicit only: a preset is never loaded or saved on its own."""
    load_requested = Signal(object)      # Recipe

    def __init__(self, current_recipe, parent=None):
        super().__init__(parent)
        self.current_recipe = current_recipe
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel("&Preset:")
        h.addWidget(lbl)
        self.combo = QComboBox()
        lbl.setBuddy(self.combo)
        self.combo.setMinimumWidth(200)
        h.addWidget(self.combo)
        self.load_btn = QPushButton("Load")
        self.save_btn = QPushButton("Save")
        self.save_as_btn = QPushButton("Save as...")
        self.load_btn.clicked.connect(self.load)
        self.save_btn.clicked.connect(self.save)
        self.save_as_btn.clicked.connect(self.save_as)
        for b in (self.load_btn, self.save_btn, self.save_as_btn):
            h.addWidget(b)
        h.addStretch(1)
        self.refresh()

    def refresh(self, select: str | None = None) -> None:
        cur = select or self.combo.currentText()
        self.combo.clear()
        self.combo.addItems(presets.list_presets())
        if cur:
            i = self.combo.findText(cur)
            if i >= 0:
                self.combo.setCurrentIndex(i)
        has = self.combo.count() > 0
        self.load_btn.setEnabled(has)
        self.save_btn.setEnabled(has)

    def load(self) -> None:
        name = self.combo.currentText()
        if not name:
            return
        try:
            r = presets.load(name)
        except (presets.PresetError, OSError) as e:
            QMessageBox.warning(self, "Cannot load the preset", f"{name}: {e}")
            return
        self.load_requested.emit(r)

    def save(self) -> None:
        name = self.combo.currentText()
        if not name:
            return self.save_as()
        if QMessageBox.question(self, "Save preset", f"Replace the preset {name!r} with the current steps?",
                                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        self._write(name, overwrite=True)

    def save_as(self, name: str | None = None) -> None:
        if name is None:
            name, ok = QInputDialog.getText(self, "Save preset as", "Name:")
            if not ok or not name:
                return
        self._write(name, overwrite=False)

    def _write(self, name: str, overwrite: bool) -> None:
        try:
            presets.save(name, self.current_recipe(), overwrite=overwrite)
        except (presets.PresetError, OSError) as e:
            QMessageBox.warning(self, "Cannot save the preset", str(e))
            return
        self.refresh(name)


def read_pairs_file(path: str) -> bytes:
    with open(path, "rb") as f:
        data = f.read(MAX_PAIRS_FILE + 1)
    if len(data) > MAX_PAIRS_FILE:
        raise ValueError("the file is larger than 64 MiB")
    return data


def problems_text(e: Exception) -> str:
    probs = list(getattr(e, "problems", None) or [str(e)])
    shown = [str(p) for p in probs[:20]]
    if len(probs) > 20:
        shown.append(f"... and {len(probs) - 20} more")
    return "\n".join(shown)

