"""M8: review -> run in the CLI child process -> result, from the window (PLAN §3.3, §7.4, S13,
S14, S18). The batch really runs in ``batch-name-edit-cli exec`` on the test folder."""
import os

import pytest
from PySide6.QtWidgets import QMessageBox

from batch_name_edit.gui.review import ReviewDialog
from batch_name_edit.gui.steps import recipe_from_text
from gui_fixtures import folder, win  # noqa: F401  (fixtures)

WAIT = 30_000


def idle(qtbot, w):
    qtbot.waitUntil(w.s.is_idle, timeout=10_000)


def ready(qtbot, w, folder, names, steps):
    w.open_folder(str(folder))
    idle(qtbot, w)
    w.steps.set_recipe(recipe_from_text(steps))
    ids = [i for i in w.s.shown if w.s.snapshot.entries[i].text in names]
    w.s.user_select(ids, "menu")
    qtbot.waitUntil(lambda: w.s.is_idle() and w.rename_btn.isEnabled(), timeout=10_000)


def open_review(qtbot, w) -> ReviewDialog:
    w.rename_btn.click()
    qtbot.waitUntil(lambda: w.review_dialog is not None and w.review_dialog.isVisible(), timeout=5000)
    return w.review_dialog


def on_disk(folder):
    return sorted(os.listdir(folder))


def selected_texts(w):
    E = w.s.snapshot.entries
    return sorted(E[i].text for i in w.s.selection.ids())


def test_rename_from_the_window(win, folder, qtbot):
    ready(qtbot, win, folder, {"a.txt", "b.txt"}, "add:suffix=_x")
    assert win.rename_btn.text() == "Review and rename 2 of 2 selected..."
    dlg = open_review(qtbot, win)
    assert "2 items in 1 folder will be renamed: 2 files" in dlg.headline.text()       # S14
    assert dlg.rename_btn.text() == "Rename 2 items" and dlg.rename_btn.isDefault()
    assert dlg.pairs.rowCount() == 2
    dlg.search.setText("b.t")
    assert dlg.pairs.rowCount() == 1
    dlg.rename_btn.click()
    qtbot.waitUntil(lambda: win.last_result is not None, timeout=WAIT)
    assert win.last_result["state"] == "complete", win.last_result
    assert {"a_x.txt", "b_x.txt"} <= set(on_disk(folder)) and "a.txt" not in on_disk(folder)
    assert win.result_dialog is not None and "Done: 2 renamed" in win.result_dialog.headline.text()
    idle(qtbot, win)
    assert selected_texts(win) == ["a_x.txt", "b_x.txt"]                                # S4: same entries
    assert not os.listdir(os.path.join(os.environ["XDG_STATE_HOME"], "batch-name-edit", "pending"))


def test_warnings_must_be_ticked_and_cancel_is_default(win, folder, qtbot):
    ready(qtbot, win, folder, {"a.txt"}, "add:prefix=.")              # becomes hidden: an ACK
    dlg = open_review(qtbot, win)
    assert "BECOMES_HIDDEN" in dlg.acks
    assert not dlg.rename_btn.isEnabled() and dlg.cancel_btn.isDefault() and not dlg.rename_btn.isDefault()
    dlg.acks["BECOMES_HIDDEN"].setChecked(True)
    assert dlg.rename_btn.isEnabled()
    dlg.reject()
    assert on_disk(folder) == sorted(["a.txt", "b.txt", "c.jpg", ".hidden", "sub", "deeper"])


def test_files_and_folders_need_their_own_tick(win, folder, qtbot):            # S18
    ready(qtbot, win, folder, {"a.txt", "sub"}, "add:suffix=_x")
    dlg = open_review(qtbot, win)
    assert "MIXED_FILES_FOLDERS" in dlg.acks and not dlg.rename_btn.isEnabled()
    assert "1 file, 1 folder" in dlg.headline.text()
    dlg.reject()


def test_plan_must_match_the_reviewed_count(win, folder, qtbot, monkeypatch):     # S13
    ready(qtbot, win, folder, {"a.txt", "b.txt"}, "add:suffix=_x")
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: errors.append(a[2]))
    dlg = ReviewDialog(win.s.preview, expected=3, parent=win)
    got = []
    dlg.plan_ready.connect(got.append)
    dlg.rename_btn.click()
    assert errors and "Nothing was renamed" in errors[0] and not got
    assert "a.txt" in on_disk(folder)


def test_cancel_then_put_everything_back(win, folder, qtbot):
    ready(qtbot, win, folder, {"a.txt", "b.txt", "c.jpg"}, "add:suffix=_x")
    before = on_disk(folder)
    dlg = open_review(qtbot, win)
    dlg.rename_btn.click()
    win.progress_dialog.cancel_btn.click()          # before the child started: sent once it has
    qtbot.waitUntil(lambda: win.decision_box is not None and win.decision_box.isVisible(), timeout=WAIT)
    box = win.decision_box
    assert "cancelled" in box.text()
    labels = {b.text(): b for b in box.choices}
    assert set(labels) == {"Put everything back", "Stop here"}                  # nothing to retry
    assert box.defaultButton() is labels["Put everything back"]
    labels["Put everything back"].click()
    qtbot.waitUntil(lambda: win.last_result is not None, timeout=WAIT)
    assert win.last_result["state"] == "rolled_back"
    assert on_disk(folder) == before


@pytest.mark.parametrize("choice,state", [("Put everything back", "rolled_back"), ("Stop here", "stopped")])
def test_a_failed_step_asks(win, folder, qtbot, monkeypatch, choice, state):
    monkeypatch.setenv("BNE_TESTING", "1")
    monkeypatch.setenv("BNE_FAULT", "before_rename@2=errno:EIO")
    ready(qtbot, win, folder, {"a.txt", "b.txt", "c.jpg"}, "add:suffix=_x")
    before = on_disk(folder)
    open_review(qtbot, win).rename_btn.click()
    qtbot.waitUntil(lambda: win.decision_box is not None and win.decision_box.isVisible(), timeout=WAIT)
    box = win.decision_box
    labels = {b.text(): b for b in box.choices}
    assert set(labels) == {"Try again", "Put everything back", "Stop here"}
    # closing the window while the batch waits is refused
    win.close()
    assert win.isVisible() and win.close_box is not None
    win.close_box.done(0)
    labels[choice].click()
    qtbot.waitUntil(lambda: win.last_result is not None, timeout=WAIT)
    assert win.last_result["state"] == state
    if state == "rolled_back":
        assert on_disk(folder) == before
    else:
        assert "a_x.txt" in on_disk(folder) and "Recovery" in win.result_dialog.details.text()
    idle(qtbot, win)
