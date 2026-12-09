"""M8: why this name (Ctrl+D), F2, presets, imported names, names from the clipboard, <clip>,
and keyboard reachability (every action in a menu; no two actions share a shortcut)."""
import os

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMessageBox

from batch_name_edit.engine import api
from batch_name_edit.gui.steps import recipe_from_text
from gui_fixtures import folder, win  # noqa: F401  (fixtures)
from test_flow import WAIT, idle, on_disk, ready, selected_texts


def put_cursor(w, text):
    row = next(r for r, i in enumerate(w.s.shown) if w.s.snapshot.entries[i].text == text)
    w.view.selectionModel().setCurrentIndex(w.model.index(row, 0), QItemSelectionModel.NoUpdate)


def new_names(w):
    E = w.s.snapshot.entries
    return {E[r.entry_id].text: r.new_text for r in w.s.preview.preview.rows}


def test_why_this_name(win, folder, qtbot):
    ready(qtbot, win, folder, {"a.txt", "b.txt"}, "case:mode=upper\nnumbering:mode=prefix,pad=2\nadd:suffix=_z")
    put_cursor(win, "b.txt")
    qtbot.keyClick(win.view, Qt.Key_D, Qt.ControlModifier)
    dlg = win.why_dialog
    qtbot.waitUntil(lambda: hasattr(dlg, "trace"), timeout=WAIT)
    kinds = [k for k, _ in dlg.trace]
    assert kinds == ["start", "case", "add", "numbering"]               # pipeline order, not recipe order
    assert dlg.trace[0][1] == "b.txt"
    assert dlg.trace[-1][1] == new_names(win)["b.txt"] == "02_B_z.txt"
    dlg.done(0)


def test_why_this_name_needs_a_selected_row(win, folder, qtbot, monkeypatch):
    ready(qtbot, win, folder, {"a.txt"}, "add:suffix=_z")
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    put_cursor(win, "c.jpg")
    win.why_this_name()
    assert told and win.__dict__.get("why_dialog") is None


def test_f2_renames_the_cursor_row_only(win, folder, qtbot):
    ready(qtbot, win, folder, {"a.txt", "b.txt"}, "add:suffix=_z")
    put_cursor(win, "c.jpg")                    # not selected
    win.rename_one()
    one = win.rename_one_dialog
    assert "selection is not used" in one.windowTitle()
    one.edit.setText("cat.jpg")
    one.accept()
    rv = win.review_dialog
    assert rv is not None and "F2" in rv.windowTitle() and rv.rename_btn.text() == "Rename 1 item"
    rv.rename_btn.click()
    qtbot.waitUntil(lambda: win.last_result is not None, timeout=WAIT)
    assert win.last_result["state"] == "complete"
    assert "cat.jpg" in on_disk(folder) and "a.txt" in on_disk(folder)
    idle(qtbot, win)
    assert selected_texts(win) == ["a.txt", "b.txt"]                     # untouched


def test_f2_refuses_an_existing_name(win, folder, qtbot, monkeypatch):
    ready(qtbot, win, folder, {"a.txt"}, "add:suffix=_z")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    put_cursor(win, "c.jpg")
    win.rename_one()
    win.rename_one_dialog.edit.setText("b.txt")
    win.rename_one_dialog.accept()
    assert warned and win.review_dialog is None
    assert "c.jpg" in on_disk(folder)


def test_presets_save_and_load(win, qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    win.steps.set_recipe(recipe_from_text("case:mode=lower\nadd:prefix=x_"))
    win.presets.save_as("Lower x")
    assert win.presets.combo.currentText() == "Lower x"
    saved = win.steps.recipe()
    win.steps.reset()
    assert win.steps.recipe() == api.Recipe()
    win.presets.load()
    assert win.steps.recipe() == saved
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: errors.append(a[2]))
    win.presets.save_as("Lower x")                       # never replaced without asking
    assert errors and "already exists" in errors[0]


def test_import_names(win, folder, qtbot, monkeypatch, tmp_path):
    win.open_folder(str(folder))
    idle(qtbot, win)
    f = tmp_path / "names.csv"
    f.write_text("a.txt,alpha.txt\nb.txt,beta.txt\nmissing.txt,m.txt\n")
    win.import_pairs(str(f))
    assert win.chip_pairs.text() == "Imported names: 3"
    assert any("2 match rows" in t for t in win.notice_texts())
    assert not win.s.selection.ids()                                     # nothing selected by importing
    win.act_sel_pairs.trigger()                                          # a deliberate gesture
    qtbot.waitUntil(lambda: win.s.is_idle() and win.s.preview is not None and bool(win.s.preview.preview.rows),
                    timeout=WAIT)
    assert new_names(win) == {"a.txt": "alpha.txt", "b.txt": "beta.txt"}
    bad = tmp_path / "bad.csv"
    bad.write_text("a.txt,x\na.txt,y\n")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    win.import_pairs(str(bad))
    assert warned and win.chip_pairs.text() == "Imported names: 3"       # all or nothing


def test_names_from_clipboard_lines(win, folder, qtbot, monkeypatch):
    win.open_folder(str(folder))
    idle(qtbot, win)
    win.s.user_select([i for i in win.s.shown if win.s.snapshot.entries[i].text in ("a.txt", "b.txt")], "menu")
    idle(qtbot, win)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    win.names_from_clipboard("one\n")
    assert warned and "1 lines for 2 selected" in warned[0]
    win.names_from_clipboard("first.txt\nsecond.txt\n")
    qtbot.waitUntil(lambda: win.s.is_idle() and new_names(win).get("a.txt") == "first.txt", timeout=WAIT)
    assert new_names(win)["b.txt"] == "second.txt"
    win.s.set_sort("name", True)                       # re-sorting does not move names between files
    qtbot.waitUntil(win.s.is_idle, timeout=WAIT)
    assert new_names(win) == {"a.txt": "first.txt", "b.txt": "second.txt"}


def test_clip_tag_is_captured_once(win, folder, qtbot):
    QGuiApplication.clipboard().setText("CLIP")
    ready(qtbot, win, folder, {"a.txt"}, "add:suffix=_<clip>")
    assert new_names(win)["a.txt"] == "a_CLIP.txt" and win.chip_clip.isVisible()
    QGuiApplication.clipboard().setText("OTHER")
    win.steps.set_recipe(recipe_from_text("add:suffix=-<clip>"))
    qtbot.waitUntil(lambda: win.s.is_idle() and new_names(win)["a.txt"] == "a-CLIP.txt", timeout=WAIT)
    win.capture_clipboard()                            # explicit recapture
    qtbot.waitUntil(lambda: win.s.is_idle() and new_names(win)["a.txt"] == "a-OTHER.txt", timeout=WAIT)


def test_every_action_is_in_a_menu_with_distinct_shortcuts(win):
    seen = {}
    for menu_action in win.menuBar().actions():
        menu = menu_action.menu()
        assert menu is not None and "&" in menu_action.text()           # Alt+letter opens it
        for a in menu.actions():
            sc = a.shortcut().toString()
            if sc:
                assert sc not in seen, f"{sc}: {seen.get(sc)} and {a.text()}"
                seen[sc] = a.text()
    for key in ("Ctrl+D", "F2", "Ctrl+Z", "Ctrl+H", "Ctrl+Shift+V", "Ctrl+Return", "Ctrl+S", "Ctrl+P"):
        assert key in seen, key


def test_clicking_a_problem_moves_the_cursor_to_its_first_row(win, folder, qtbot):
    win.open_folder(str(folder))
    idle(qtbot, win)
    win.steps.set_recipe(recipe_from_text("name:mode=fixed,text=same"))   # a.txt and b.txt collide
    win.s.user_select([i for i in win.s.shown if win.s.snapshot.entries[i].text in ("a.txt", "b.txt")], "menu")
    qtbot.waitUntil(lambda: win.s.is_idle() and win.problems.count() > 0, timeout=WAIT)
    item = win.problems.item(0)
    win._problem_activated(item)
    first = item.data(Qt.UserRole)[0]
    assert win.s.shown[win.view.currentIndex().row()] == first
