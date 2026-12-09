"""Main window (PLAN §7.1, §7.4, §7.5). Shows the session; every decision is the session's."""
from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QDockWidget, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QSplitter,
                               QPushButton, QSpinBox, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from ..engine import api
from ..engine import settings as app_settings
from .foldertree import FolderTree
from .listing import Filter
from .gcpace import IdleCollector
from .review import ReviewDialog
from .history import HistoryDialog, RecoveryDialog, pending_families
from .runner import (STATE_TEXT, BatchRun, BusyDialog, CliRun, ProgressDialog, ResultDialog, ask_decision,
                     new_names, new_paths, refuse_close)
from .extras import (PresetBar, RenameOneDialog, WhyDialog, one_item_preview, problems_text,
                     read_pairs_file)
from .steps import StepPanel
from .session import Notice, Session
from .table import ListModel, ListView


class NoticeBar(QWidget):
    """One notice: text, an optional action, and a close button. Stays until dismissed (S6)."""
    action = Signal(str)        # kind

    def __init__(self, n: Notice):
        super().__init__()
        self.kind = n.kind
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 6, 2)
        self.label = QLabel(n.text)
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        if n.action:
            b = QPushButton(n.action)
            b.clicked.connect(lambda: self.action.emit(self.kind))
            lay.addWidget(b)
        x = QToolButton()
        x.setText("×")
        x.setToolTip("Dismiss")
        x.clicked.connect(self.close_bar)
        lay.addWidget(x)
        self.setAutoFillBackground(True)
        self.setStyleSheet("NoticeBar { border: 1px solid palette(mid); border-radius: 3px; }")

    def close_bar(self):
        self.setParent(None)
        self.deleteLater()


class MainWindow(QMainWindow):
    review_requested = Signal(object)      # the PreviewResult the button was rendered from (S11, S13)
    batch_done = Signal(dict)              # the child's result record

    def __init__(self, session: Session | None = None):
        super().__init__()
        self.setWindowTitle("Batch Name Edit")
        self.resize(1280, 820)
        self.s = session or Session(self)
        self.batch: BatchRun | None = None
        self.review_dialog = self.progress_dialog = self.decision_box = self.result_dialog = None
        self.close_box = None
        self.cli_run: CliRun | None = None
        self.busy_dialog = self.history_dialog = self.recovery_dialog = None
        self.last_result: dict | None = None
        self._gc = IdleCollector(self.s.is_idle, self)     # M7: no 70-110 ms GC pauses mid-interaction
        self.model = ListModel(self.s)
        self.view = ListView(self.s, self.model)
        self.view.paths_dropped.connect(self.paths_dropped)
        self._history: list[bytes] = []
        self._hpos = -1
        self._build_bars()
        self._build_center()
        self._build_tree()
        self._build_menus()
        self._build_status()
        s = self.s
        s.preview_changed.connect(self._refresh_counts)
        s.selection_changed.connect(self._refresh_counts)
        s.rows_changed.connect(self._refresh_counts)
        s.notice.connect(self.show_notice)
        s.notice_cleared.connect(self.clear_notice)
        s.scan_state.connect(self._scan_state)
        s.location_changed.connect(self.path_edit.setText)
        self._name_controls()
        self._load_settings()
        self._refresh_counts()

    def _name_controls(self) -> None:
        """Names for screen readers where no visible label is attached (M9 accessibility)."""
        for w, name in ((self.back_btn, "Back"), (self.fwd_btn, "Forward"), (self.up_btn, "Parent folder"),
                        (self.path_edit, "Folder path"), (self.mask_edit, "Show only names matching"),
                        (self.depth_sb, "Subfolder depth"), (self.view, "Files and folders"),
                        (self.tree, "Folders"), (self.problems, "Problems"), (self.steps.list, "Steps")):
            w.setAccessibleName(name)

    # --- construction --------------------------------------------------------------------------
    def _build_bars(self):
        top = QWidget()
        v = QVBoxLayout(top)
        v.setContentsMargins(4, 4, 4, 0)
        nav = QHBoxLayout()
        self.back_btn, self.fwd_btn, self.up_btn = QToolButton(), QToolButton(), QToolButton()
        for b, t, tip, f in ((self.back_btn, "<", "Back", self.go_back), (self.fwd_btn, ">", "Forward", self.go_forward),
                             (self.up_btn, "^", "Parent folder", self.go_up)):
            b.setText(t)
            b.setToolTip(tip)
            b.clicked.connect(f)
            nav.addWidget(b)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Folder path (Ctrl+L)")
        self.path_edit.returnPressed.connect(lambda: self.open_folder(self.path_edit.text()))
        nav.addWidget(self.path_edit, 1)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.s.rescan)
        nav.addWidget(self.refresh_btn)
        self.sub_cb = QCheckBox("Subfolders")
        self.sub_cb.toggled.connect(lambda on: self._filter(subfolders=on))
        nav.addWidget(self.sub_cb)
        nav.addWidget(QLabel("depth"))
        self.depth_sb = QSpinBox()
        self.depth_sb.setRange(1, 32)
        self.depth_sb.setValue(3)
        self.depth_sb.valueChanged.connect(lambda d: self._filter(depth=d))
        nav.addWidget(self.depth_sb)
        v.addLayout(nav)
        flt = QHBoxLayout()
        flt.addWidget(QLabel("Show:"))
        self.mask_edit = QLineEdit()
        self.mask_edit.setPlaceholderText("* (e.g. *.jpg; *.png)")
        self.mask_edit.textChanged.connect(lambda t: self._filter(mask=t))
        self.mask_edit.editingFinished.connect(lambda: self._remember("mask", self.mask_edit.text()))
        flt.addWidget(self.mask_edit, 1)
        self.files_cb, self.folders_cb, self.hidden_cb = QCheckBox("Files"), QCheckBox("Folders"), QCheckBox("Hidden")
        self.files_cb.setChecked(True)
        self.folders_cb.setChecked(True)
        self.files_cb.toggled.connect(lambda on: self._filter(files=on))
        self.folders_cb.toggled.connect(lambda on: self._filter(folders=on))
        self.hidden_cb.toggled.connect(lambda on: self._filter(hidden=on))
        for cb in (self.files_cb, self.folders_cb, self.hidden_cb):
            flt.addWidget(cb)
        v.addLayout(flt)
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet("QLabel { padding: 4px; border: 1px solid palette(mid); }")
        self.banner.hide()
        v.addWidget(self.banner)
        self.notices = QVBoxLayout()
        self.notices.setSpacing(2)
        v.addLayout(self.notices)
        self._top = top

    def _build_center(self):
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self._top)
        self.hint = QLabel("Nothing is selected. Select the rows you want to rename; only selected rows change.")
        self.hint.setContentsMargins(8, 2, 8, 2)
        v.addWidget(self.hint)
        self.split = QSplitter(Qt.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.view)
        self.tabs = QTabWidget()
        self.steps = StepPanel()
        self.steps.recipe_changed.connect(self._recipe_changed)
        self.presets = PresetBar(self.steps.recipe)
        self.presets.load_requested.connect(self.steps.set_recipe)
        steps_page = QWidget()
        spv = QVBoxLayout(steps_page)
        spv.setContentsMargins(4, 4, 4, 0)
        spv.addWidget(self.presets)
        spv.addWidget(self.steps, 1)
        self.tabs.addTab(steps_page, "Steps")
        prob = QWidget()
        pv = QVBoxLayout(prob)
        self.problems = QListWidget()
        self.problems.itemActivated.connect(self._problem_activated)
        self.problems.itemClicked.connect(self._problem_activated)
        pv.addWidget(self.problems)
        self.deselect_problem_btn = QPushButton("Deselect these rows")
        self.deselect_problem_btn.clicked.connect(self._deselect_problem)
        self.deselect_problem_btn.setEnabled(False)
        self.problems.currentItemChanged.connect(
            lambda cur, _: self.deselect_problem_btn.setEnabled(bool(cur and cur.data(Qt.UserRole))))
        pv.addWidget(self.deselect_problem_btn, 0, Qt.AlignLeft)
        self.tabs.addTab(prob, "Problems")
        self.split.addWidget(self.tabs)
        self.split.setStretchFactor(0, 1)
        self.split.setSizes([400, 330])
        v.addWidget(self.split, 1)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(8, 2, 8, 4)
        self.summary = QLabel()
        bottom.addWidget(self.summary, 1)
        self.reset_btn = QPushButton("Reset steps")
        self.reset_btn.clicked.connect(self.steps.reset)
        bottom.addWidget(self.reset_btn)
        self.rename_btn = QPushButton()
        self.rename_btn.setDefault(False)
        self.rename_btn.clicked.connect(self.request_review)
        bottom.addWidget(self.rename_btn)
        v.addLayout(bottom)
        self.setCentralWidget(central)

    def _build_tree(self):
        self.tree = FolderTree()
        self.tree.folder_activated.connect(self.open_folder)
        dock = QDockWidget("Folders", self)
        dock.setObjectName("folders")
        dock.setWidget(self.tree)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.tree_dock = dock
        self.resizeDocks([dock], [230], Qt.Horizontal)

    def _act(self, menu, text, slot, shortcut=None, checkable=False):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.WindowShortcut)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        menu.addAction(a)
        return a

    def _build_menus(self):
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self._act(f, "Open folder...", self.choose_folder, "Ctrl+O")
        self._act(f, "Edit path", self.focus_path, "Ctrl+L")
        f.addSeparator()
        self._act(f, "Import names from a file...", self.import_pairs, "Ctrl+Shift+I")
        self._act(f, "Names from clipboard lines", self.names_from_clipboard, "Ctrl+Shift+V")
        self.act_clear_pairs = self._act(f, "Clear imported names", lambda: self.s.set_pairs({}))
        self._act(f, "Capture the clipboard again (for <clip>)", self.capture_clipboard)
        f.addSeparator()
        self._act(f, "Quit", self.close, "Ctrl+Q")
        sel = mb.addMenu("&Select")
        self.act_all = self._act(sel, "All visible", self.s.select_all, "Ctrl+A")
        self._act(sel, "All files", lambda: self.s.select_kind(False), "Ctrl+Shift+A")
        self._act(sel, "All folders", lambda: self.s.select_kind(True))
        self._act(sel, "Invert", self.s.invert, "Ctrl+I")
        self.act_sel_pairs = self._act(sel, "Rows that have an imported name",
                                       lambda: self.s.user_select(self.s.ids_with_pairs(), "menu"))
        self._act(sel, "Deselect all", self.s.deselect_all, "Ctrl+Shift+D")
        sel.addSeparator()
        self.act_restore = self._act(sel, "Restore previous selection", self.s.restore_previous, "Alt+Backspace")
        self.act_pin = self._act(sel, "Pin selection", lambda on: self.s.set_pinned(on), "Ctrl+K", checkable=True)
        view = mb.addMenu("&View")
        self._act(view, "Refresh", self.s.rescan, "F5")
        self._act(view, "Filter", lambda: (self.mask_edit.setFocus(), self.mask_edit.selectAll()), "Ctrl+F")
        view.addSeparator()
        grp = QActionGroup(self)
        self.lens_actions = {}
        for key, text in (("all", "Show all rows"), ("changes", "Show changes only"),
                          ("problems", "Show problems only")):
            a = self._act(view, text, lambda _=False, k=key: self.s.set_lens(k), checkable=True)
            grp.addAction(a)
            self.lens_actions[key] = a
        self.lens_actions["all"].setChecked(True)
        view.addSeparator()
        view.addAction(self.tree_dock.toggleViewAction())
        view.addSeparator()
        lay = QActionGroup(self)
        self.layout_actions = {}
        for key, text in (("pages", "Steps one at a time"), ("all", "All steps at once")):
            a = self._act(view, text, lambda on, k=key: on and self.set_steps_layout(k), checkable=True)
            lay.addAction(a)
            self.layout_actions[key] = a
        self.layout_actions["pages"].setChecked(True)
        ren = mb.addMenu("&Rename")
        self.act_review = self._act(ren, "Review and rename...", self.request_review, "Ctrl+Return")
        self._act(ren, "Why this name?", self.why_this_name, "Ctrl+D")
        self._act(ren, "Rename this item by hand...", self.rename_one, "F2")
        ren.addSeparator()
        self._act(ren, "Reset steps", lambda: self.steps.reset())
        self._act(ren, "Choose a preset", lambda: (self.tabs.setCurrentIndex(0), self.presets.combo.setFocus(),
                                                   self.presets.combo.showPopup()), "Ctrl+P")
        self._act(ren, "Save preset", lambda: self.presets.save(), "Ctrl+S")
        self._act(ren, "Save preset as...", lambda: self.presets.save_as(), "Ctrl+Shift+S")
        hist = mb.addMenu("&History")
        self.act_history = self._act(hist, "History...", lambda: self.open_history(), "Ctrl+H")
        # Ctrl+Z outside text fields: History on the last batch (a text field keeps its own Ctrl+Z)
        self.act_last = self._act(hist, "Undo the last batch...", self.undo_last, "Ctrl+Z")
        self._act(hist, "Interrupted batches...", lambda: self.check_interrupted(explicit=True))
        st = mb.addMenu("Se&ttings")
        self.act_recent = self._act(st, "Remember recent folders and masks", self._toggle_recent, checkable=True)
        self._act(st, "Clear recent entries", self._clear_recent)
        h = mb.addMenu("&Help")
        self._act(h, "About", lambda: QMessageBox.about(self, "Batch Name Edit",
                                                        "Batch Name Edit: a safe bulk renamer for Linux."))

    def _build_status(self):
        sb = self.statusBar()
        self.status_text = QLabel()
        sb.addWidget(self.status_text, 1)
        self.chip_time, self.chip_pin, self.chip_lens = QLabel(), QLabel("Pinned selection"), QLabel("Lens")
        self.chip_pairs, self.chip_clip = QLabel(), QLabel()
        for c in (self.chip_pairs, self.chip_clip, self.chip_time, self.chip_pin, self.chip_lens):
            c.setStyleSheet("QLabel { border: 1px solid palette(mid); border-radius: 8px; padding: 0 6px; }")
            sb.addPermanentWidget(c)

    # --- navigation ------------------------------------------------------------------------------
    def open_folder(self, path: str, record: bool = True) -> None:
        p = os.path.realpath(os.path.expanduser(path))
        if not os.path.isdir(p):
            self.show_notice(Notice("error", f"Not a folder: {path}"))
            return
        if record:
            del self._history[self._hpos + 1:]
            self._history.append(os.fsencode(p))
            self._hpos = len(self._history) - 1
        self.s.open_folder(os.fsencode(p))
        self.tree.show_folder(os.fsencode(p))
        self._remember("path", p)

    def go_back(self):
        if self._hpos > 0:
            self._hpos -= 1
            self.open_folder(os.fsdecode(self._history[self._hpos]), record=False)

    def go_forward(self):
        if self._hpos + 1 < len(self._history):
            self._hpos += 1
            self.open_folder(os.fsdecode(self._history[self._hpos]), record=False)

    def go_up(self):
        if self.s.root:
            self.open_folder(os.fsdecode(os.path.dirname(self.s.root)))

    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Open folder", os.fsdecode(self.s.root or os.path.expanduser("~")))
        if d:
            self.open_folder(d)

    def focus_path(self):
        self.path_edit.setFocus()
        self.path_edit.selectAll()

    # --- filters and steps ---------------------------------------------------------------------
    def _filter(self, **kw):
        flt = self.s.filter.with_(**kw)
        self.s.set_filter(flt)
        # S17 may have switched Folders off
        self.folders_cb.blockSignals(True)
        self.folders_cb.setChecked(self.s.filter.folders)
        self.folders_cb.blockSignals(False)

    # --- notices -------------------------------------------------------------------------------
    def show_notice(self, n: Notice) -> None:
        if n.kind in ("replaced", "filter", "folders_hidden"):
            self.clear_notice(n.kind)
        bar = NoticeBar(n)
        bar.action.connect(self._notice_action)
        self.notices.addWidget(bar)

    def clear_notice(self, kind: str) -> None:
        for k in reversed(range(self.notices.count())):
            w = self.notices.itemAt(k).widget()
            if isinstance(w, NoticeBar) and w.kind == kind:
                w.close_bar()

    def notice_texts(self) -> list[str]:
        return [self.notices.itemAt(k).widget().label.text() for k in range(self.notices.count())]

    def _notice_action(self, kind: str) -> None:
        if kind == "replaced":
            self.s.restore_previous()
        elif kind == "filter":
            self.s.restore_hidden()
        elif kind == "pairs":
            self.s.user_select(self.s.ids_with_pairs(), "menu")
        elif kind == "folders_hidden":
            self.clear_notice(kind)
            self.folders_cb.setChecked(True)

    # --- counts, button, problems ----------------------------------------------------------------
    def _refresh_counts(self) -> None:
        s = self.s
        b = s.button_state()
        self.rename_btn.setText(b.text)
        enabled = b.enabled and getattr(self, "batch", None) is None     # one batch at a time
        self.rename_btn.setEnabled(enabled)
        self.rename_btn.setToolTip(b.tooltip)
        self.act_review.setEnabled(enabled)
        self.summary.setText(s.summary_text())
        self.hint.setVisible(s.snapshot is not None and len(s.selection) == 0)
        self.chip_pin.setVisible(s.selection.pinned)
        self.chip_lens.setVisible(s.lens != "all")
        self.chip_pairs.setText(f"Imported names: {len(s.pairs)}")
        self.chip_pairs.setVisible(bool(s.pairs))
        self.act_clear_pairs.setEnabled(bool(s.pairs))
        self.act_sel_pairs.setEnabled(bool(s.pairs))
        clip = s.clipboard or ""
        self.chip_clip.setText("Clipboard: " + (repr(clip[:20] + "...") if len(clip) > 20 else repr(clip)))
        self.chip_clip.setVisible(s.clipboard is not None)
        self.chip_time.setText(f"time frozen {s.frozen_time()}" if s.ctx else "")
        self.chip_time.setVisible(bool(s.ctx))
        self.act_restore.setEnabled(s.selection.can_restore_previous)
        reason = s.unsupported_reason()
        self.banner.setText(reason or "")
        self.banner.setVisible(bool(reason))
        self._fill_problems()

    def _fill_problems(self) -> None:
        probs = self.s.problems()
        self.problems.clear()
        total = 0
        for key, msg, ids in probs:
            sev, code = key.split(":", 1)
            n = len(ids)
            total += max(n, 1)
            it = QListWidgetItem(f"{'Error' if sev == 'ERROR' else 'Needs confirmation'}: {msg}"
                                 + (f"  ({n} rows)" if n != 1 else "  (1 row)"))
            it.setData(Qt.UserRole, ids)
            it.setToolTip(code)
            self.problems.addItem(it)
        self.tabs.setTabText(1, f"Problems ({len(probs)})" if probs else "Problems")

    def _problem_activated(self, item) -> None:
        ids = item.data(Qt.UserRole) or []
        if not ids:
            return
        try:
            row = self.s.shown.index(ids[0])
        except ValueError:
            return
        ix = self.model.index(row, 0)
        self.view.selectionModel().setCurrentIndex(ix, QItemSelectionModel.NoUpdate)
        self.view.scrollTo(ix)

    def _deselect_problem(self) -> None:
        it = self.problems.currentItem()
        if it and it.data(Qt.UserRole):
            self.s.deselect(it.data(Qt.UserRole))

    def _scan_state(self, busy: bool, text: str) -> None:
        self.status_text.setText(text)
        self.refresh_btn.setText("Cancel" if busy else "Refresh")
        try:
            self.refresh_btn.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.refresh_btn.clicked.connect(self.s.cancel_scan if busy else self.s.rescan)
        self._refresh_counts()

    def request_review(self) -> None:
        b = self.s.button_state()
        if not b.enabled or self.batch is not None or self.cli_run is not None:
            return
        if pending_families():              # §5.10.8: no new batch while one is unresolved
            self.check_interrupted()
            return
        res = self.s.preview
        self.review_requested.emit(res)
        dlg = ReviewDialog(res, self.s.counts()["change"], self)
        dlg.plan_ready.connect(self._start_batch)
        dlg.finished.connect(lambda _: setattr(self, "review_dialog", None))
        self.review_dialog = dlg
        dlg.open()

    # --- running a batch (in the CLI child process) ----------------------------------------------
    def _start_batch(self, plan) -> None:
        run = BatchRun(plan, self)
        self.batch = run
        self.progress_dialog = ProgressDialog(run, len(plan.steps), self)
        run.decision_needed.connect(self._decision)
        run.finished.connect(self._batch_finished)
        self.progress_dialog.open()
        self._set_busy(True)
        run.start()

    def _decision(self, rec: dict) -> None:
        run = self.batch
        box = ask_decision(self.progress_dialog or self, rec, bool(rec.get("cancelled")) or run.cancel_requested)
        box.buttonClicked.connect(lambda b: run.decide(box.choices.get(b, "rollback")))
        self.decision_box = box
        box.open()

    def _batch_finished(self, result: dict) -> None:
        run, self.batch = self.batch, None
        self._set_busy(False)
        if self.progress_dialog is not None:
            self.progress_dialog.done(0)
            self.progress_dialog = None
        if self.decision_box is not None:
            self.decision_box.done(0)
            self.decision_box = None
        self.last_result = result
        dlg = ResultDialog(result, run.plan, self)
        dlg.undo_requested.connect(lambda bid: self.open_history(bid).undo())
        dlg.finished.connect(lambda _: setattr(self, "result_dialog", None))
        self.result_dialog = dlg
        self.s.after_run(new_names(run.plan, result), new_paths(run.plan, result))
        self.batch_done.emit(result)
        dlg.open()

    def _set_busy(self, busy: bool) -> None:
        """While a batch runs nothing else may start one, and the list may not change under it."""
        for w in (self.path_edit, self.tree):
            w.setEnabled(not busy)
        self._refresh_counts()

    # --- steps, pairs, clipboard, F2, why this name ----------------------------------------------
    def _recipe_changed(self, recipe) -> None:
        # §4.5: the clipboard is captured when a <clip> tag is first used, then frozen
        if self.s.clipboard is None and "<clip" in recipe.canonical_json():
            self.s.clipboard = QGuiApplication.clipboard().text()
            if self.s.ctx is not None:
                self.s.set_clipboard(self.s.clipboard)
        self.s.set_recipe(recipe)

    def capture_clipboard(self) -> None:
        self.s.set_clipboard(QGuiApplication.clipboard().text())
        self._refresh_counts()

    def import_pairs(self, path: str | None = None) -> None:
        if self.s.snapshot is None or self.s.mode != "folder":
            QMessageBox.information(self, "Import names", "Open a folder first: bare names in the file are "
                                                          "looked up in it.")
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Import names", os.fsdecode(self.s.root),
                                                  "Name lists (*.csv *.txt *.tsv);;All files (*)")
            if not path:
                return
        try:
            pairs = api.parse_pairs(read_pairs_file(path), self.s.root)
        except (api.PairsError, OSError, ValueError) as e:
            QMessageBox.warning(self, "Nothing was imported", problems_text(e))
            return
        self.s.set_pairs(pairs)
        n = len(self.s.ids_with_pairs())
        unmatched = len(pairs) - n
        self.show_notice(Notice("pairs", f"{len(pairs)} names imported; {n} match rows in this list"
                                + (f", {unmatched} match nothing here" if unmatched else "")
                                + ". They apply to selected rows only.", "Select those rows"))
        self._refresh_counts()

    def names_from_clipboard(self, text: str | None = None) -> None:
        if self.s.snapshot is None:
            return
        order = self.s.selected_in_order()
        if text is None:
            text = QGuiApplication.clipboard().text()
        try:
            pairs = api.bind_lines(text, self.s.snapshot, order)
        except api.PairsError as e:
            QMessageBox.warning(self, "Names from clipboard", problems_text(e))
            return
        self.s.set_pairs(pairs, add=True)
        self.show_notice(Notice("pairs", f"{len(pairs)} names from the clipboard are bound to the selected rows "
                                         "in their current order"))
        self._refresh_counts()

    def _cursor_entry(self) -> int | None:
        ix = self.view.currentIndex()
        if not ix.isValid() or ix.row() >= len(self.s.shown):
            return None
        return self.s.shown[ix.row()]

    def why_this_name(self) -> None:
        eid = self._cursor_entry()
        if eid is None:
            return
        job = self.s.explain_job(eid)
        if job is None:
            QMessageBox.information(self, "Why this name?", "Put the cursor on a selected row (and wait for the "
                                                            "preview) to see how its new name is made.")
            return
        dlg = WhyDialog(self.s.snapshot.entries[eid].text, job, self)
        self.why_dialog = dlg
        dlg.open()

    def rename_one(self) -> None:
        """F2 (S20): the cursor row only; the selection is not used and not changed."""
        eid = self._cursor_entry()
        if eid is None or self.batch is not None or self.cli_run is not None or self.s.unsupported_reason():
            return
        snap = self.s.snapshot
        e = snap.entries[eid]
        dlg = RenameOneDialog(e.text, self)
        self.rename_one_dialog = dlg

        def go():
            new = dlg.name()
            if not new or new == e.text:
                return
            if pending_families():
                self.check_interrupted()
                return
            try:
                res = one_item_preview(snap, eid, new)
            except (api.PairsError, ValueError) as err:
                QMessageBox.warning(self, "Cannot rename", str(err))
                return
            errors = [d.message for r in res.preview.rows for d in r.diagnostics if d.severity == "ERROR"] + \
                     [d.message for d in res.preview.diagnostics if d.severity == "ERROR"]
            if errors:
                QMessageBox.warning(self, "Cannot rename", "\n".join(errors))
                return
            rv = ReviewDialog(res, 1, self)
            rv.setWindowTitle("Review: rename one item (F2)")
            rv.plan_ready.connect(self._start_batch)
            rv.finished.connect(lambda _: setattr(self, "review_dialog", None))
            self.review_dialog = rv
            rv.open()
        dlg.accepted.connect(go)
        dlg.open()

    # --- requests from a second invocation and drops -------------------------------------------
    def forwarded(self, req: dict) -> None:
        """A second ``batch-name-edit`` asked for items or a folder (PLAN §7.7)."""
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if self.batch is not None or self.cli_run is not None:
            return
        if "items" in req and req["items"]:
            paths = req["items"]
            if self.s.snapshot is None:
                self.s.open_items(paths)            # like a launch with --items: those are selected
                return
            box = QMessageBox(self)
            box.setWindowTitle("Items from another window")
            box.setText(f"{len(paths)} items were sent to Batch Name Edit.")
            box.setInformativeText("Replace the list (and select them), or add them to the list (not selected)?")
            rep = box.addButton("Replace the list", QMessageBox.AcceptRole)
            add = box.addButton("Add to the list", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(add)
            box.buttonClicked.connect(lambda b: self.s.open_items(paths) if b is rep
                                      else self.s.add_items(paths) if b is add else None)
            self.forward_box = box
            box.open()
        elif "folder" in req:
            folder = os.fsdecode(req["folder"])
            if self.s.snapshot is None:
                self.open_folder(folder)
                return
            box = QMessageBox(self)
            box.setWindowTitle("Open a folder")
            box.setText(f"Open {folder}?")
            box.setInformativeText("The current list and its selection are replaced.")
            op = box.addButton("Open", QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            box.buttonClicked.connect(lambda b: self.open_folder(folder) if b is op else None)
            self.forward_box = box
            box.open()

    def paths_dropped(self, paths: list) -> None:
        """Dropped onto an empty list: those items, selected (S4). Otherwise added, not selected."""
        if not paths or self.batch is not None or self.cli_run is not None:
            return
        if self.s.snapshot is None or not self.s.snapshot.entries:
            self.s.open_items(paths)
        else:
            self.s.add_items(paths)
            self.show_notice(Notice("added", f"{len(paths)} dropped items were added to the list (not selected)"))

    # --- history, undo / redo, recovery ---------------------------------------------------------
    def open_history(self, select: str | None = None) -> HistoryDialog:
        if self.history_dialog is not None:
            self.history_dialog.reload(select)
        else:
            dlg = HistoryDialog(self, select)
            dlg.run_requested.connect(self._run_cli)
            dlg.finished.connect(lambda _: setattr(self, "history_dialog", None))
            self.history_dialog = dlg
        self.history_dialog.show()
        self.history_dialog.raise_()
        return self.history_dialog

    def undo_last(self) -> None:
        from .history import undoable
        last = next((e for e in api.history_entries() if undoable(e)), None)
        dlg = self.open_history(last.batch_id if last else None)
        if last is not None:
            dlg.undo()

    def _run_cli(self, args: list, text: str) -> None:
        if self.batch is not None or self.cli_run is not None:
            return
        run = CliRun(args, self)
        self.cli_run = run
        self.busy_dialog = BusyDialog(text, self)
        run.finished.connect(self._cli_finished)
        self._set_busy(True)
        self.busy_dialog.open()
        run.start()

    def _cli_finished(self, result: dict) -> None:
        self.cli_run = None
        self.busy_dialog.done(0)
        self.busy_dialog = None
        self._set_busy(False)
        self.last_result = result
        st = result.get("state")
        if st not in ("complete", "ok"):
            lines = [STATE_TEXT.get(st, st or "failed")] + list(result.get("refused") or [])
            if result.get("failure"):
                lines.append("Reason: " + result["failure"])
            QMessageBox.warning(self, "Not finished", "\n".join(str(x) for x in lines if x))
        self.s.after_moves()
        if self.history_dialog is not None:
            self.history_dialog.reload()
        self.batch_done.emit(result)
        self.check_interrupted()

    def check_interrupted(self, explicit: bool = False) -> None:
        """At start, before a review, and after each run: an interrupted batch is dealt with first."""
        if self.batch is not None or self.cli_run is not None or self.recovery_dialog is not None:
            return
        fams = pending_families() if not explicit else api.unresolved(include_set_aside=True)
        if not fams:
            if explicit:
                QMessageBox.information(self, "Interrupted batches", "There are no interrupted batches.")
            return
        dlg = RecoveryDialog(fams[0], self)
        dlg.run_requested.connect(self._run_cli)
        dlg.finished.connect(lambda _: setattr(self, "recovery_dialog", None))
        self.recovery_dialog = dlg
        dlg.open()

    # --- settings (§7.6) --------------------------------------------------------------------------
    def _load_settings(self) -> None:
        self.settings = app_settings.load()
        st = self.settings
        try:
            if st["geometry"]:
                self.restoreGeometry(QByteArray.fromHex(st["geometry"].encode()))
            if st["state"]:
                self.restoreState(QByteArray.fromHex(st["state"].encode()))
        except (ValueError, TypeError):
            pass
        if len(st["split"]) == 2 and all(st["split"]):
            self.split.setSizes(st["split"])
        hh = self.view.horizontalHeader()
        for c, wd in enumerate(st["columns"][: self.model.columnCount()]):
            if wd > 10:
                hh.resizeSection(c, wd)
        self.act_recent.setChecked(st["recent_enabled"])
        self.set_steps_layout(st["steps_layout"], grow=False)
        self._fill_recent()

    def set_steps_layout(self, mode: str, grow: bool = True) -> None:
        """Steps one at a time (a list and a page) or all at once (a grid of every step)."""
        self.steps.set_layout_mode(mode)
        self.layout_actions[mode].setChecked(True)
        self.settings["steps_layout"] = mode
        if grow and mode == "all":
            top, bottom = self.split.sizes()
            if bottom < (top + bottom) * 0.55:      # room for the grid; the list keeps the rest
                self.split.setSizes([int((top + bottom) * 0.45), int((top + bottom) * 0.55)])

    def _fill_recent(self) -> None:
        from PySide6.QtWidgets import QCompleter
        for field, edit in (("mask", self.mask_edit), ("path", self.path_edit)):
            c = QCompleter(self.settings["recent"][field], edit)
            c.setCaseSensitivity(Qt.CaseInsensitive)
            c.setCompletionMode(QCompleter.UnfilteredPopupCompletion if field == "mask" else QCompleter.PopupCompletion)
            edit.setCompleter(c)

    def _remember(self, field: str, value: str) -> None:
        if value and self.settings.get("recent_enabled"):
            app_settings.remember(self.settings, field, value)
            self._fill_recent()

    def _toggle_recent(self, on: bool) -> None:
        self.settings["recent_enabled"] = bool(on)
        self.save_settings()

    def _clear_recent(self) -> None:
        self.settings["recent"] = {"mask": [], "path": []}
        self._fill_recent()
        self.save_settings()

    def save_settings(self) -> None:
        st = self.settings
        st["geometry"] = bytes(self.saveGeometry().toHex().data()).decode()
        st["state"] = bytes(self.saveState().toHex().data()).decode()
        st["split"] = list(self.split.sizes())
        hh = self.view.horizontalHeader()
        st["columns"] = [hh.sectionSize(c) for c in range(self.model.columnCount())]
        try:
            app_settings.save(st)
        except OSError as e:
            self.show_notice(Notice("error", f"Settings could not be saved: {e.strerror or e}"))

    def closeEvent(self, ev):
        running = (self.batch is not None and self.batch.running) or (self.cli_run is not None and self.cli_run.running)
        if running:
            ev.ignore()                     # PLAN §3.3: never close while a batch runs
            self.close_box = refuse_close(self, self.batch) if self.batch is not None else \
                QMessageBox.information(self, "Please wait", "An undo or recovery is running.")
            return
        self.save_settings()
        self.s.shutdown()
        self.tree.shutdown()
        self._gc.stop()
        super().closeEvent(ev)
