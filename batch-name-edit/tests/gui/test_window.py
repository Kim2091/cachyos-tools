"""The main window and the selection rules S1-S20 that M7 covers (PLAN §6.6, §7.2).

S13 (review dialog plan check), S18 (files-and-folders ACK in the dialog) and S20 (F2) come
with the dialogs in M8.
"""
import os
import shutil

import pytest
from PySide6.QtCore import QPoint, Qt

from batch_name_edit.engine import api
from batch_name_edit.gui.steps import recipe_from_text
from gui_fixtures import folder, win  # noqa: F401  (fixtures)


def idle(qtbot, w):
    qtbot.waitUntil(w.s.is_idle, timeout=10_000)


def names(w, ids=None):
    E = w.s.snapshot.entries
    return [E[i].text for i in (w.s.shown if ids is None else ids)]


def selected_names(w):
    return sorted(w.s.snapshot.entries[i].text for i in w.s.selection.ids())


def view_rows(w):
    return sorted(ix.row() for ix in w.view.selectionModel().selectedRows())


def click(qtbot, w, row, mod=Qt.NoModifier):
    rect = w.view.visualRect(w.model.index(row, 0))
    qtbot.mouseClick(w.view.viewport(), Qt.LeftButton, mod, rect.center())


def open_(qtbot, w, d):
    w.open_folder(str(d))
    idle(qtbot, w)


def set_steps(qtbot, w, text):
    w.steps.set_recipe(recipe_from_text(text))
    idle(qtbot, w)


def row_of(w, name):
    return names(w).index(name)


# --- S1, S5: identity, sorting -------------------------------------------------------------------

def test_s1_s5_sort_keeps_the_same_entries_selected_and_renumbers(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.user_select([win.s.shown[row_of(win, "a.txt")], win.s.shown[row_of(win, "c.jpg")]], "click")
    set_steps(qtbot, win, "numbering:mode=prefix")
    first = {win.s.snapshot.entries[r.entry_id].text: r.new_text for r in win.s.preview.preview.rows}
    win.view.horizontalHeader().sectionClicked.emit(0)      # sort by name, descending
    win.view.horizontalHeader().sectionClicked.emit(0) if not win.s.sort_desc else None
    idle(qtbot, win)
    assert win.s.sort_desc
    assert selected_names(win) == ["a.txt", "c.jpg"]
    assert [names(win)[r] for r in view_rows(win)] == ["c.jpg", "a.txt"]
    second = {win.s.snapshot.entries[r.entry_id].text: r.new_text for r in win.s.preview.preview.rows}
    assert first["a.txt"].startswith("1") and second["a.txt"].startswith("2")   # numbering follows the sort


# --- S2, S19: nothing selected ------------------------------------------------------------------

def test_s2_s19_opening_a_folder_selects_nothing_and_the_button_says_so(qtbot, win, folder):
    open_(qtbot, win, folder)
    set_steps(qtbot, win, "case:mode=upper")
    assert not win.s.selection.ids() and view_rows(win) == []
    assert not win.rename_btn.isEnabled() and win.rename_btn.text() == "Select the items to rename"
    assert win.hint.isVisible()
    assert all(win.model.index(r, 1).data() == "" for r in range(win.model.rowCount()))


# --- S3, S7: filters ----------------------------------------------------------------------------

def test_s3_s7_filter_hiding_selected_rows_deselects_with_notice_and_restore(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.select_all()
    idle(qtbot, win)
    assert selected_names(win) == ["a.txt", "b.txt", "c.jpg", "deeper", "sub"]
    win.mask_edit.setText("*.txt")
    idle(qtbot, win)
    assert selected_names(win) == ["a.txt", "b.txt"]
    assert any("3 selected items are hidden by the filter" in t for t in win.notice_texts())
    win.mask_edit.setText("")
    idle(qtbot, win)
    assert selected_names(win) == ["a.txt", "b.txt"]           # showing them again does not re-select
    win._notice_action("filter")
    idle(qtbot, win)
    assert selected_names(win) == ["a.txt", "b.txt", "c.jpg", "deeper", "sub"]


def test_s3_hidden_entries_are_not_listed_unless_asked(qtbot, win, folder):
    open_(qtbot, win, folder)
    assert ".hidden" not in names(win)
    win.hidden_cb.setChecked(True)
    idle(qtbot, win)
    assert ".hidden" in names(win)


# --- S4, S16: select all ------------------------------------------------------------------------

def test_s16_ctrl_a_selects_visible_rows_and_summary_splits_kinds(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.view.setFocus()
    qtbot.keyClick(win.view, Qt.Key_A, Qt.ControlModifier)
    idle(qtbot, win)
    assert len(win.s.selection.ids()) == 5
    assert win.summary.text().startswith("5 selected (3 files, 2 folders)")
    win.s.select_kind(False)
    idle(qtbot, win)
    assert selected_names(win) == ["a.txt", "b.txt", "c.jpg"]


def test_s4_items_launch_selects_exactly_those_items(qtbot, win, folder):
    win.s.open_items([os.fsencode(str(folder / "b.txt")), os.fsencode(str(folder / ".hidden"))])
    idle(qtbot, win)
    assert selected_names(win) == [".hidden", "b.txt"] and sorted(names(win)) == [".hidden", "b.txt"]


# --- S6: rescan ---------------------------------------------------------------------------------

def test_s6_rescan_drops_vanished_and_replaced_never_adds(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.user_select([win.s.shown[row_of(win, n)] for n in ("a.txt", "b.txt", "c.jpg")], "click")
    idle(qtbot, win)
    (folder / "a.txt").unlink()                                   # test setup, not the app
    os.replace(folder / "c.jpg", folder / "c.old")
    (folder / "c.jpg").write_bytes(b"new file, new inode")
    (folder / "new.txt").write_bytes(b"n")
    qtbot.keyClick(win.view, Qt.Key_F5)
    idle(qtbot, win)
    assert selected_names(win) == ["b.txt"]
    assert "new.txt" in names(win)
    assert any("2 of 3 selected items are gone or changed" in t for t in win.notice_texts())


# --- S8: folder change --------------------------------------------------------------------------

def test_s8_changing_folder_clears_the_selection(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.select_all()
    open_(qtbot, win, folder / "sub")
    assert not win.s.selection.ids() and names(win) == ["x.txt"]
    assert not win.act_restore.isEnabled()


# --- S9: replace, restore, empty space ----------------------------------------------------------

def test_s9_click_replacing_a_selection_says_so_and_restore_brings_it_back(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.select_all()
    idle(qtbot, win)
    click(qtbot, win, row_of(win, "b.txt"))
    idle(qtbot, win)
    assert selected_names(win) == ["b.txt"]
    assert any("Selection of 5 replaced" in t for t in win.notice_texts())
    qtbot.keyClick(win.view, Qt.Key_Backspace, Qt.AltModifier)
    idle(qtbot, win)
    assert len(win.s.selection.ids()) == 5 and len(view_rows(win)) == 5
    assert not any("replaced" in t for t in win.notice_texts())


def test_s9c_clicking_empty_space_keeps_the_selection(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.select_all()
    idle(qtbot, win)
    vp = win.view.viewport()
    qtbot.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, QPoint(vp.width() // 2, vp.height() - 5))
    idle(qtbot, win)
    assert len(win.s.selection.ids()) == 5


def test_ctrl_click_adds_and_shift_click_extends(qtbot, win, folder):
    open_(qtbot, win, folder)
    click(qtbot, win, 0)
    click(qtbot, win, 2, Qt.ControlModifier)
    idle(qtbot, win)
    assert view_rows(win) == [0, 2] and len(win.s.selection.ids()) == 2
    click(qtbot, win, 4, Qt.ShiftModifier)
    idle(qtbot, win)
    assert len(win.s.selection.ids()) >= 3


# --- S10: pin -------------------------------------------------------------------------------------

def test_s10_pinned_selection_ignores_clicks_and_keys(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.user_select([win.s.shown[0], win.s.shown[1]], "menu")
    qtbot.keyClick(win, Qt.Key_K, Qt.ControlModifier)
    assert win.s.selection.pinned and win.chip_pin.isVisible()
    before = win.s.selection.ids()
    click(qtbot, win, 3)
    qtbot.keyClick(win.view, Qt.Key_Down, Qt.ShiftModifier)
    idle(qtbot, win)
    assert win.s.selection.ids() == before and view_rows(win) == [0, 1]
    win.s.invert()                                               # the Select menu still works
    idle(qtbot, win)
    assert len(win.s.selection.ids()) == 3


# --- S11, S12, S14: one preview, one count --------------------------------------------------------

def test_s12_button_disabled_while_the_preview_is_not_current(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.select_all()
    set_steps(qtbot, win, "case:mode=upper")
    assert win.rename_btn.isEnabled(), (win.rename_btn.text(), win.rename_btn.toolTip(), win.summary.text())
    win.steps.set_recipe(recipe_from_text("add:suffix=_x"))
    assert not win.rename_btn.isEnabled() and win.rename_btn.text() == "Updating preview..."
    idle(qtbot, win)
    assert win.rename_btn.isEnabled()


def test_s11_s14_button_summary_and_review_use_the_same_preview_and_number(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.user_select([win.s.shown[row_of(win, n)] for n in ("a.txt", "b.txt", "c.jpg")], "click")
    set_steps(qtbot, win, "extension:mode=upper")
    # c.jpg -> c.JPG, a.txt -> a.TXT, b.txt -> b.TXT: all 3 change
    assert win.rename_btn.text() == "Review and rename 3 of 3 selected..."
    assert "3 selected (3 files, 0 folders) · 3 will change · 0 conflicts" == win.summary.text()
    got = []
    win.review_requested.connect(got.append)
    qtbot.mouseClick(win.rename_btn, Qt.LeftButton)
    assert len(got) == 1 and got[0] is win.s.preview
    plan = api.plan(got[0], acks=got[0].acks_needed())
    assert len([it for it in plan.items if it.old != it.new]) == 3


def test_conflicts_disable_the_button_and_name_the_other_row(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.user_select([win.s.shown[row_of(win, n)] for n in ("a.txt", "b.txt")], "click")
    set_steps(qtbot, win, 'name:mode=fixed,text="same"')
    assert not win.rename_btn.isEnabled()
    status = win.model.index(row_of(win, "a.txt"), 2).data()
    assert "same new name as row" in status and "b.txt" in status
    assert win.tabs.tabText(1).startswith("Problems (")
    # Problems tab: deselect the group
    win.problems.setCurrentRow(0)
    win._deselect_problem()
    idle(qtbot, win)
    assert not win.s.selection.ids()


# --- S15: lenses ---------------------------------------------------------------------------------

def test_s15_lens_hides_rows_without_deselecting_and_disables_the_button(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.user_select([win.s.shown[row_of(win, n)] for n in ("a.txt", "c.jpg")], "click")
    set_steps(qtbot, win, "extension:mode=upper")
    win.lens_actions["changes"].trigger()
    win.s.set_recipe(win.s.recipe)            # keep the same steps; force a recompute
    idle(qtbot, win)
    assert sorted(names(win)) == ["a.txt", "c.jpg"]
    assert not win.rename_btn.isEnabled() and "partial view" in win.rename_btn.toolTip()
    assert win.chip_lens.isVisible()
    click(qtbot, win, 0)                      # clicking inside the lens keeps the lens-hidden rows selected
    idle(qtbot, win)
    win.lens_actions["all"].trigger()
    idle(qtbot, win)
    assert win.rename_btn.isEnabled()


# --- S17: subfolders --------------------------------------------------------------------------------

def test_s17_subfolders_switch_folders_off_with_a_notice(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.select_all()
    idle(qtbot, win)
    win.sub_cb.setChecked(True)
    idle(qtbot, win)
    assert not win.folders_cb.isChecked()
    assert sorted(names(win)) == ["a.txt", "b.txt", "c.jpg", "x.txt", "y.txt"]
    assert any("Folders are hidden while listing subfolders" in t for t in win.notice_texts())
    assert selected_names(win) == ["a.txt", "b.txt", "c.jpg"]       # folders deselected (S7), nothing added
    assert not win.view.isColumnHidden(3)                            # Folder column with subfolders


# --- states drawn and readable ------------------------------------------------------------------------

def test_states_have_text_and_unselected_rows_show_no_new_name(qtbot, win, folder):
    open_(qtbot, win, folder)
    win.s.user_select([win.s.shown[row_of(win, n)] for n in ("a.txt", "b.txt")], "click")
    set_steps(qtbot, win, 'replace:{"rows": [{"find": "a", "with": "z"}]}')
    st = {names(win)[r]: win.model.index(r, 2).data() for r in range(win.model.rowCount())}
    assert st["b.txt"] == "no change" and st["c.jpg"] == ""
    assert win.model.index(row_of(win, "a.txt"), 2).data() == "will change"
    win.grab()                                   # paints every state through the delegate


def test_unsupported_filesystem_banner(qtbot, win):
    if not os.path.isdir("/proc/self"):
        pytest.skip("no /proc")
    open_(qtbot, win, "/proc/self")
    assert win.banner.isVisible() and "not available" in win.banner.text()
    win.s.select_all()
    idle(qtbot, win)
    assert not win.rename_btn.isEnabled()


def test_scan_error_is_a_notice_not_a_crash(qtbot, win, folder):
    open_(qtbot, win, folder)
    gone = folder / "deeper"
    shutil.rmtree(gone)
    win.s.root = os.fsencode(str(gone))
    win.s.rescan()
    qtbot.waitUntil(lambda: not win.s.scanning, timeout=5000)
    assert win.s.scan_error and any("deeper" in t or "No such" in t for t in win.notice_texts())
