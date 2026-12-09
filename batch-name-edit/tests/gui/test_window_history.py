"""M8: rename -> undo -> redo from the window, the interrupted-batch dialog, and a window killed
in the middle of a batch (the batch finishes; the next start sees the result)."""
import os
import subprocess
import sys
import textwrap

from batch_name_edit.engine import api
from batch_name_edit.gui.steps import recipe_from_text
from gui_fixtures import folder, win  # noqa: F401  (fixtures)
from test_flow import WAIT, idle, on_disk, open_review, ready, selected_texts

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run_and_wait(qtbot, w, start):
    w.last_result = None
    start()
    qtbot.waitUntil(lambda: w.last_result is not None, timeout=WAIT)
    idle(qtbot, w)
    return w.last_result


def test_rename_undo_redo(win, folder, qtbot):
    ready(qtbot, win, folder, {"a.txt", "b.txt"}, "add:suffix=_x")
    res = run_and_wait(qtbot, win, lambda: open_review(qtbot, win).rename_btn.click())
    assert res["state"] == "complete" and "a_x.txt" in on_disk(folder)
    win.result_dialog.done(0)
    # Undo from History (Ctrl+Z): the pre-check is shown first
    win.act_last.trigger()
    hist = win.history_dialog
    assert hist is not None and hist.current().kind == "rename"
    conf = hist.confirm
    assert conf is not None and "2 items get their earlier names back" in conf.headline.text()
    assert conf.cancel_btn.isDefault()
    res = run_and_wait(qtbot, win, conf.ok_btn.click)
    assert res["state"] == "complete", res
    assert "a.txt" in on_disk(folder) and "a_x.txt" not in on_disk(folder)
    assert selected_texts(win) == ["a.txt", "b.txt"]            # the same entries, followed
    # the rename is now marked undone; the undo itself can be undone (= redo)
    hist.reload()
    assert hist.entries[0].kind == "undo" and hist.entries[1].undone_by == hist.entries[0].batch_id
    hist.table.selectRow(0)
    assert hist.undo_btn.text() == "Redo..." and hist.undo_btn.isEnabled()
    hist.undo_btn.click()
    res = run_and_wait(qtbot, win, hist.confirm.ok_btn.click)
    assert res["state"] == "complete" and {"a_x.txt", "b_x.txt"} <= set(on_disk(folder))
    hist.table.selectRow(1)
    assert not hist.undo_btn.isEnabled()                        # already undone
    hist.done(0)


def test_undo_refuses_changed_items_unless_only_matching(win, folder, qtbot):
    ready(qtbot, win, folder, {"a.txt", "b.txt"}, "add:suffix=_x")
    run_and_wait(qtbot, win, lambda: open_review(qtbot, win).rename_btn.click())
    win.result_dialog.done(0)
    os.rename(folder / "b_x.txt", folder / "b_other.txt")      # someone else renamed it since
    win.act_last.trigger()
    conf = win.history_dialog.confirm
    assert "1 of the items changed" in conf.headline.text() and not conf.ok_btn.isEnabled()
    conf.only_cb.setChecked(True)
    res = run_and_wait(qtbot, win, conf.ok_btn.click)
    assert res["state"] == "complete"
    assert "a.txt" in on_disk(folder) and "b_other.txt" in on_disk(folder)
    win.history_dialog.done(0)


def _killed_batch(env, folder, names):
    """A CLI rename SIGKILLed after its first rename: the journal is left unfinished."""
    e = dict(env, BNE_TESTING="1", BNE_FAULT="after_ok@1=kill")
    r = subprocess.run([sys.executable, "-m", "batch_name_edit.cli.main", "rename", "--yes",
                        "--step", "add:suffix=_x", *[str(folder / n) for n in names]],
                       env=e, capture_output=True, text=True, timeout=60)
    assert r.returncode == -9, r.stderr


def test_interrupted_batch_is_offered_first(win, folder, qtbot):
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    _killed_batch(env, folder, ["a.txt", "b.txt"])
    assert "a_x.txt" in on_disk(folder) and "b.txt" in on_disk(folder)
    # a new batch is refused until it is dealt with: the review opens the recovery dialog instead
    ready(qtbot, win, folder, {"c.jpg"}, "add:suffix=_y")
    win.rename_btn.click()
    dlg = win.recovery_dialog
    assert dlg is not None and win.review_dialog is None
    assert "1 of 2 items have their new name" in dlg.headline.text()
    assert dlg.buttons["rollback"].isEnabled() and dlg.buttons["finish"].isEnabled()
    assert dlg.buttons["set_aside"].isDefault()
    res = run_and_wait(qtbot, win, dlg.buttons["rollback"].click)
    assert res["state"] in ("complete", "ok"), res
    assert {"a.txt", "b.txt"} <= set(on_disk(folder)) and "a_x.txt" not in on_disk(folder)
    assert not api.unresolved(include_set_aside=True)
    # now the review opens normally
    qtbot.waitUntil(lambda: win.s.is_idle() and win.rename_btn.isEnabled(), timeout=10_000)
    win.rename_btn.click()
    assert win.review_dialog is not None
    win.review_dialog.reject()


def test_window_killed_mid_batch_the_batch_finishes(win, folder, qtbot, tmp_path):
    """Another 'window' process starts a batch and dies at once; the batch completes on its own
    and this window's History shows it complete."""
    names = [f"f{i:03d}" for i in range(60)]
    for n in names:
        (folder / n).write_bytes(b"")
    script = tmp_path / "dying_window.py"
    script.write_text(textwrap.dedent(f"""
        import os, sys
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication([])
        from batch_name_edit.engine import api
        from batch_name_edit.engine.model import Recipe, Step
        from batch_name_edit.gui.runner import BatchRun
        paths = [os.fsencode(os.path.join({str(folder)!r}, n)) for n in {names!r}]
        res = api.preview_items(paths, Recipe((Step("add", True, {{"suffix": "_k"}}),)))
        run = BatchRun(api.plan(res, res.acks_needed()))
        run.started.connect(lambda *a: os._exit(0))      # the window dies right after the start
        run.start()
        app.exec()
    """))
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"), QT_QPA_PLATFORM="offscreen")
    subprocess.run([sys.executable, str(script)], env=env, timeout=60, check=True)
    qtbot.waitUntil(lambda: all(n + "_k" in os.listdir(folder) for n in names), timeout=WAIT)
    qtbot.waitUntil(lambda: api.history_entries() and api.history_entries()[0].state == "complete", timeout=WAIT)
    assert not api.unresolved(include_set_aside=True)
    hist = win.open_history()
    assert hist.entries[0].state == "complete" and hist.entries[0].items == len(names)
    hist.done(0)
