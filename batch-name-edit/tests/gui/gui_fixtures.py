import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402


@pytest.fixture
def folder(tmp_path):
    """a.txt b.txt c.jpg .hidden sub/ sub/x.txt deeper/ deeper/y.txt"""
    d = tmp_path / "f"
    d.mkdir()
    for n in ("a.txt", "b.txt", "c.jpg", ".hidden", "sub/x.txt", "deeper/y.txt"):
        p = d / n
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(n.encode())
    return d


@pytest.fixture
def win(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))   # settings saved on close
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    from batch_name_edit.gui.mainwindow import MainWindow
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    yield w
    # destroy the window for real: its folder-tree model watches the filesystem in a thread
    # and would keep reacting to every temp folder later tests create
    w.s.shutdown()
    w.close()
    w.tree.shutdown()
    w.deleteLater()
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
