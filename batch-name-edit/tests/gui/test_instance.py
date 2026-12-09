"""M9: one window per user (requests forwarded over a user-only socket) and drops onto the list
(copy only; nothing selected unless the list was empty)."""
import os
import stat
import subprocess
import sys
import threading

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QMessageBox

from batch_name_edit.gui import instance
from gui_fixtures import folder, win  # noqa: F401  (fixtures)
from test_flow import idle, selected_texts

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def server(win, monkeypatch, tmp_path):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    busy = [False]
    srv = instance.InstanceServer(lambda: busy[0], win)
    srv.request.connect(win.forwarded)
    assert srv.listen()
    srv.busy_flag = busy
    yield srv
    srv.close()


def send_in_thread(qtbot, req):
    out = []
    t = threading.Thread(target=lambda: out.append(instance.send(req)))
    t.start()
    qtbot.waitUntil(lambda: not t.is_alive(), timeout=10_000)
    return out[0]


def test_socket_is_private(server):
    st = os.stat(instance.socket_path())
    assert stat.S_ISSOCK(st.st_mode) and not st.st_mode & 0o077


def test_items_to_an_empty_window_are_listed_and_selected(server, win, folder, qtbot):
    ans = send_in_thread(qtbot, instance.items_request([os.fsencode(str(folder / "a.txt"))]))
    assert ans == {"ok": True}
    idle(qtbot, win)
    assert selected_texts(win) == ["a.txt"]


def test_items_added_to_a_list_are_not_selected(server, win, folder, qtbot):
    win.open_folder(str(folder))
    idle(qtbot, win)
    win.s.user_select([i for i in win.s.shown if win.s.snapshot.entries[i].text == "a.txt"], "menu")
    other = folder / "sub" / "x.txt"
    assert send_in_thread(qtbot, instance.items_request([os.fsencode(str(other))]))["ok"]
    box = win.forward_box
    add = next(b for b in box.buttons() if b.text() == "Add to the list")
    assert box.defaultButton() is add
    add.click()
    idle(qtbot, win)
    texts = {win.s.snapshot.entries[i].text for i in win.s.shown}
    assert {"a.txt", "b.txt", "x.txt"} <= texts
    assert selected_texts(win) == ["a.txt"]                       # S4: the added item is not selected


def test_folder_request_asks_before_replacing(server, win, folder, qtbot):
    win.open_folder(str(folder))
    idle(qtbot, win)
    assert send_in_thread(qtbot, instance.folder_request(os.fsencode(str(folder / "sub"))))["ok"]
    box = win.forward_box
    assert "replaced" in box.informativeText()
    next(b for b in box.buttons() if b.text() == "Open").click()
    idle(qtbot, win)
    assert {win.s.snapshot.entries[i].text for i in win.s.shown} == {"x.txt"}
    assert not win.s.selection.ids()                              # S19: opening selects nothing


def test_refused_while_a_batch_runs(server, win, folder, qtbot):
    server.busy_flag[0] = True
    ans = send_in_thread(qtbot, instance.items_request([os.fsencode(str(folder / "a.txt"))]))
    assert ans["ok"] is False and "renaming" in ans["why"]
    assert win.s.snapshot is None


def test_second_invocation_hands_over_and_exits(server, win, folder, qtbot):
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"), QT_QPA_PLATFORM="offscreen")
    p = subprocess.Popen([sys.executable, "-m", "batch_name_edit.gui.main", "--items", str(folder / "b.txt")],
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    qtbot.waitUntil(lambda: p.poll() is not None, timeout=20_000)
    assert p.returncode == 0, p.stderr.read()
    idle(qtbot, win)
    assert selected_texts(win) == ["b.txt"]


def drop(view, paths, actions=Qt.CopyAction | Qt.MoveAction):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    ev = QDropEvent(QPointF(5, 5), actions, mime, Qt.LeftButton, Qt.NoModifier)
    view.dropEvent(ev)
    return ev


def test_drop_on_an_empty_list_selects_those_items(win, folder, qtbot):
    ev = drop(win.view, [folder / "a.txt", folder / "c.jpg"])
    assert ev.isAccepted() and ev.dropAction() == Qt.CopyAction      # never a move
    idle(qtbot, win)
    assert selected_texts(win) == ["a.txt", "c.jpg"]
    assert os.path.exists(folder / "a.txt")


def test_drop_on_a_list_adds_without_selecting(win, folder, qtbot):
    win.open_folder(str(folder / "sub"))
    idle(qtbot, win)
    drop(win.view, [folder / "a.txt"])
    idle(qtbot, win)
    assert {win.s.snapshot.entries[i].text for i in win.s.shown} == {"x.txt", "a.txt"}
    assert not win.s.selection.ids()


def test_move_only_drops_are_refused(win, folder, qtbot):
    ev = drop(win.view, [folder / "a.txt"], actions=Qt.MoveAction)
    assert not ev.isAccepted() and win.s.snapshot is None
