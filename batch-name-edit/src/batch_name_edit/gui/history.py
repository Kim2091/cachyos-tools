"""History, undo / redo and the interrupted-batch dialog (PLAN §5.10, §5.15, §7.4).

What is shown here is read from the journals in this process (read-only). Anything that
renames - an undo, a redo (the undo of an undo), a recovery - runs in a CLI child process,
like a batch: ``batch-name-edit-cli undo|recover ... --yes --json``.
"""
from __future__ import annotations

import base64
import os
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
                               QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QTextEdit,
                               QVBoxLayout)

from ..engine import api

STATE = {"complete": "done", "rolled_back": "failed, put back", "stopped": "stopped part way",
         "interrupted": "interrupted", "rollback_incomplete": "putting back did not finish", "refused": "refused",
         "abandoned": "never started", "set_aside": "set aside", None: "unfinished"}
KIND = {"rename": "Rename", "undo": "Undo", "rollback": "Put back", "finish": "Finish"}


def _fs(b) -> str:
    return os.fsdecode(b) if isinstance(b, bytes) else str(b)


def _field(rec: dict, key: str) -> str:
    """A name field of a journal record: text, or ``<key>_b64`` for bytes that are not UTF-8."""
    if key + "_b64" in rec:
        return os.fsdecode(base64.b64decode(rec[key + "_b64"]))
    return str(rec.get(key) or "")


def undoable(e) -> bool:
    return e.kind in ("rename", "undo") and e.state in ("complete", "stopped") and not e.undone_by


class UndoConfirm(QDialog):
    """The pre-check result first (§7.4), then one button. ``args`` are the CLI arguments."""

    def __init__(self, entry, chk, parent=None):
        super().__init__(parent)
        redo = entry.kind == "undo"
        self.setWindowTitle("Redo" if redo else "Undo")
        self.setModal(True)
        self.entry, self.chk = entry, chk
        v = QVBoxLayout(self)
        what = "Redo (undo the undo)" if redo else "Undo"
        self.headline = QLabel()
        self.headline.setWordWrap(True)
        v.addWidget(self.headline)
        self.only_cb = None
        self.ack_cb = None
        lines = []
        if chk.problems:
            asm = chk.assessment
            for i, why in sorted(chk.problems.items())[:200]:
                p = asm.items[i] if asm and i in asm.items else None
                lines.append(f"{_fs(p.new) if p else i}: {why}")
            self.headline.setText(f"<b>{what}: {len(chk.problems)} of the items changed since the batch.</b> "
                                  f"{len(chk.matching)} still match and can be put back on their own.")
            self.only_cb = QCheckBox(f"Put back only the {len(chk.matching)} that still match")
            v.addWidget(self.only_cb)
        else:
            self.headline.setText(f"<b>{what}: {chk.to_move} items get their earlier names back.</b>")
        if chk.needs_ack:
            self.ack_cb = QCheckBox("Some items are on a drive without a stable identity: they are recognised "
                                    "by name, size and date only")
            self.ack_cb.setToolTip(", ".join(sorted(chk.needs_ack)))
            v.addWidget(self.ack_cb)
        if lines:
            t = QTextEdit()
            t.setReadOnly(True)
            t.setAccessibleName("Items that changed since the batch")
            t.setPlainText("\n".join(lines))
            v.addWidget(t, 1)
        bb = QDialogButtonBox()
        self.cancel_btn = bb.addButton(QDialogButtonBox.Cancel)
        self.ok_btn = QPushButton("Redo" if redo else "Undo")
        bb.addButton(self.ok_btn, QDialogButtonBox.AcceptRole)
        self.ok_btn.clicked.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        for cb in (self.only_cb, self.ack_cb):
            if cb is not None:
                cb.toggled.connect(self._update)
        self.cancel_btn.setDefault(True)
        self._update()

    def _update(self, *_):
        ok = (not self.chk.problems or (self.only_cb.isChecked() and self.chk.matching)) and \
             (self.ack_cb is None or self.ack_cb.isChecked())
        self.ok_btn.setEnabled(bool(ok))

    def args(self) -> list[str]:
        a = ["undo", self.entry.batch_id, "--yes", "--json"]
        if self.only_cb is not None and self.only_cb.isChecked():
            a.append("--only-matching")
        if self.ack_cb is not None and self.ack_cb.isChecked():
            a += ["--ack", ",".join(sorted(self.chk.needs_ack))]
        return a


class HistoryDialog(QDialog):
    """Past batches, newest first. ``run_requested`` carries CLI arguments for the window to run."""
    run_requested = Signal(list, str)        # args, what to show while it runs

    def __init__(self, parent=None, select: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("History")
        self.resize(900, 460)
        v = QVBoxLayout(self)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["When", "What", "Result", "Items", "Folder", "Undone"])
        self.table.setAccessibleName("Past batches")
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._update)
        self.table.itemActivated.connect(lambda _: self.details())
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.undo_btn = QPushButton("Undo...")
        self.undo_btn.clicked.connect(self.undo)
        self.details_btn = QPushButton("Details")
        self.details_btn.clicked.connect(self.details)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(self.undo_btn)
        row.addWidget(self.details_btn)
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)
        self.confirm: UndoConfirm | None = None
        self.reload(select)

    def reload(self, select: str | None = None) -> None:
        self.entries = api.history_entries()
        self.table.setRowCount(len(self.entries))
        for r, e in enumerate(self.entries):
            what = KIND.get(e.kind, e.kind) + (f" of {e.parent[:8]}" if e.parent else "")
            cells = [time.strftime("%Y-%m-%d %H:%M", time.localtime(e.created)), what, STATE.get(e.state, e.state),
                     str(e.items), ", ".join(_fs(f) for f in e.folders[:2]) + (" ..." if len(e.folders) > 2 else ""),
                     f"by {e.undone_by[:8]}" if e.undone_by else ""]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(e.batch_id)
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()
        target = 0
        if select:
            target = next((r for r, e in enumerate(self.entries) if e.batch_id == select), 0)
        if self.entries:
            self.table.selectRow(target)
        self._update()

    def current(self):
        rows = self.table.selectionModel().selectedRows()
        return self.entries[rows[0].row()] if rows else None

    def _update(self) -> None:
        e = self.current()
        self.undo_btn.setEnabled(e is not None and undoable(e))
        self.undo_btn.setText("Redo..." if e is not None and e.kind == "undo" else "Undo...")
        self.details_btn.setEnabled(e is not None)

    def undo(self) -> None:
        e = self.current()
        if e is None or not undoable(e):
            return
        chk = api.check_undo(e.batch_id)              # read-only pre-check, shown first
        if chk.refusal:
            QMessageBox.information(self, "Cannot undo", f"This batch cannot be undone: {chk.refusal}")
            return
        dlg = UndoConfirm(e, chk, self)
        dlg.accepted.connect(lambda: self.run_requested.emit(
            dlg.args(), "Redoing..." if e.kind == "undo" else "Undoing..."))
        self.confirm = dlg
        dlg.open()

    def details(self) -> None:
        e = self.current()
        if e is None:
            return
        recs = api.journal_records(e.batch_id)
        dirs = {r["d"]: r for r in recs if r.get("t") == "dir"}
        lines = [f"Batch {e.batch_id}", f"{KIND.get(e.kind, e.kind)}, {STATE.get(e.state, e.state)}", ""]
        for r in recs:
            if r.get("t") == "item":
                d = dirs.get(r.get("d"), {})
                lines.append(f"{_field(d, 'path')}/{_field(r, 'old')}  ->  {_field(r, 'new')}")
        box = QDialog(self)
        box.setWindowTitle("Batch details")
        box.resize(760, 420)
        bv = QVBoxLayout(box)
        t = QTextEdit()
        t.setReadOnly(True)
        t.setAccessibleName("Batch details")
        t.setPlainText("\n".join(lines))
        bv.addWidget(t)
        self.details_box = box
        box.open()


class RecoveryDialog(QDialog):
    """An interrupted batch (§5.10): what happened, when, how far it got, and the choices."""
    run_requested = Signal(list, str)

    def __init__(self, fam, parent=None):
        super().__init__(parent)
        self.setWindowTitle("An interrupted batch needs attention")
        self.setModal(True)
        self.resize(820, 480)
        self.fam = fam
        asm = api.assess(fam)
        self.asm = asm
        root = fam.root
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(root.created))
        items = list(asm.items.values())
        moved = sum(1 for p in items if p.found and p.at == p.new)
        v = QVBoxLayout(self)
        head = QLabel(f"<b>A {KIND.get(root.kind, root.kind).lower()} started {when} did not finish.</b><br>"
                      f"{moved} of {len(items)} items have their new name; the others are listed below. "
                      "Nothing more is renamed until you choose.")
        head.setWordWrap(True)
        self.headline = head
        v.addWidget(head)
        expl = {"consistent": "Every item was found; the batch can be put back or finished.",
                "done": "Every item already has its new name; it only needs to be marked finished.",
                "untouched": "Nothing was renamed yet.", "abandoned": "It never started.",
                "inconsistent": "Some items are not where the batch left them.",
                "volume_missing": "A drive of this batch is not mounted.",
                "unrecoverable": "The batch record is damaged."}
        v.addWidget(QLabel(expl.get(asm.classification, asm.classification)))
        for r in asm.reasons:
            v.addWidget(QLabel("• " + r))
        t = QTableWidget(len(items), 3)
        t.setHorizontalHeaderLabels(["Name before", "Name planned", "Now"])
        t.setAccessibleName("Items of the interrupted batch")
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for r, p in enumerate(items):
            now = _fs(os.path.join(p.dir_now, p.at)) if p.found and p.dir_now else f"not found ({p.why})"
            for c, text in enumerate([_fs(p.old), _fs(p.new), now]):
                t.setItem(r, c, QTableWidgetItem(text))
        v.addWidget(t, 1)
        bb = QDialogButtonBox()
        self.buttons: dict[str, QPushButton] = {}
        untouched = asm.classification in ("untouched", "abandoned")
        choices = [("rollback", "Put everything back", asm.can_undo or untouched),
                   ("finish", "Finish the rename", asm.can_finish or asm.classification == "done"),
                   ("restore_safe", "Put back what is safe",
                    asm.classification == "inconsistent" and bool(asm.restorable)),
                   ("set_aside", "Decide later", fam.root.state != "set_aside")]
        for key, label, ok in choices:
            b = QPushButton(label)
            b.setEnabled(bool(ok))
            b.clicked.connect(lambda _=False, k=key: self._choose(k))
            bb.addButton(b, QDialogButtonBox.ActionRole)
            self.buttons[key] = b
        v.addWidget(bb)
        later = self.buttons["set_aside"]
        later.setDefault(True)

    def _choose(self, key: str) -> None:
        flag = {"rollback": "--rollback", "finish": "--finish", "restore_safe": "--restore-safe",
                "set_aside": "--set-aside"}[key]
        self.choice = key
        self.run_requested.emit(["recover", self.fam.batch_id, flag, "--yes", "--json"],
                                {"rollback": "Putting the names back...", "finish": "Finishing the rename...",
                                 "restore_safe": "Putting back what is safe...", "set_aside": "Setting aside..."}[key])
        self.accept()

    def reject(self) -> None:          # Esc / close = decide later, never "ignore"
        self._choose("set_aside") if self.buttons["set_aside"].isEnabled() else super().reject()


def pending_families() -> list:
    """Interrupted batches that need a decision now (set-aside ones wait until asked)."""
    try:
        api.mark_abandoned_trivial()
    except Exception:          # the lock is busy (a batch runs): classification only
        pass
    return api.unresolved(include_set_aside=False)
