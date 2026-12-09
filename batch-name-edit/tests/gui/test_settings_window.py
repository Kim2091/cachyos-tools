"""M9: the window keeps its layout and recent entries in settings.json; recent entries can be
switched off and cleared; nothing about the list or the selection is kept."""
import json
import os

from batch_name_edit.engine import settings as S
from gui_fixtures import folder, win  # noqa: F401  (fixtures)
from test_flow import idle


def test_layout_and_recent_entries_survive_a_restart(win, folder, qtbot):
    win.open_folder(str(folder))
    idle(qtbot, win)
    win.mask_edit.setText("*.txt")
    win.mask_edit.editingFinished.emit()
    win.view.horizontalHeader().resizeSection(0, 333)
    win.layout_actions["all"].trigger()
    win.close()
    st = json.loads(open(os.path.join(os.fsdecode(S.config_dir()), "settings.json")).read())
    assert st["recent"]["mask"] == ["*.txt"] and st["recent"]["path"] == [str(folder)]
    assert "selection" not in json.dumps(st) and st["columns"][0] == 333 and st["steps_layout"] == "all"
    from batch_name_edit.gui.mainwindow import MainWindow
    w2 = MainWindow()
    qtbot.addWidget(w2)
    assert w2.view.horizontalHeader().sectionSize(0) == 333
    assert w2.steps.mode == "all" and w2.layout_actions["all"].isChecked()
    assert w2.mask_edit.completer().model().stringList() == ["*.txt"]
    assert w2.s.snapshot is None                     # no folder is reopened on its own
    w2.act_recent.trigger()                          # off
    assert S.load()["recent_enabled"] is False
    w2.open_folder(str(folder / "sub"))
    assert w2.settings["recent"]["path"] == [str(folder)]
    w2._clear_recent()
    assert S.load()["recent"] == {"mask": [], "path": []}
    w2.s.shutdown()
    w2.close()
