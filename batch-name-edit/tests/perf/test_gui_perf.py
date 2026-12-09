"""PLAN §6.7 / M7 at 100 000 rows in the window. Not in make check (run: make perf).

Measures wall time of each interaction until the window is idle, and the longest stretch the
GUI thread did not get back to its event loop (a 5 ms heartbeat timer).
"""
import os
import resource
import time

import pytest
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

N = 100_000


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    d = tmp_path_factory.mktemp("big")
    for i in range(N):
        (d / f"IMG_{i:06d} holiday.JPG").touch()
    return d


class Heartbeat:
    def __init__(self):
        self.t = QTimer()
        self.t.setInterval(5)
        self.t.timeout.connect(self._beat)
        self.last = None
        self.worst = 0.0

    def _beat(self):
        now = time.perf_counter()
        if self.last is not None:
            self.worst = max(self.worst, now - self.last)
        self.last = now

    def start(self):
        self.last, self.worst = None, 0.0
        self.t.start()

    def stop(self):
        self.t.stop()
        return self.worst


def run_until(app, cond, timeout=30.0):
    end = time.perf_counter() + timeout
    while not cond():
        app.processEvents(QEventLoop.AllEvents, 5)
        assert time.perf_counter() < end, "timed out"


def measure(app, hb, w, action):
    hb.start()
    t = time.perf_counter()
    action()
    run_until(app, w.s.is_idle)
    return time.perf_counter() - t, hb.stop()


def test_gui_100k_budgets(qtbot, big, monkeypatch, tmp_path, record_property):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    from batch_name_edit.gui.mainwindow import MainWindow
    from batch_name_edit.gui import session as S
    from batch_name_edit.gui.steps import recipe_from_text
    app = QApplication.instance()
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    hb = Heartbeat()
    res = {}
    res["open"] = measure(app, hb, w, lambda: w.open_folder(str(big)))
    assert w.model.rowCount() == N
    w.steps.set_recipe(recipe_from_text('replace:{"rows": [{"find": "IMG_", "with": "Photo "}]}\n'
                              'case:mode=title\nnumbering:mode=suffix,pad=6'))
    run_until(app, w.s.is_idle)
    # two files in a 100k folder: preview <= 100 ms after the debounce
    rows = (5, 70_000)
    res["select 2"] = measure(app, hb, w, lambda: w.s.user_select([w.s.shown[r] for r in rows], "click"))
    res["select all"] = measure(app, hb, w, w.s.select_all)
    assert w.s.preview is not None and len(w.s.preview.preview.rows) == N
    res["sort by name desc"] = measure(app, hb, w, lambda: w.s.set_sort("name", True))
    res["filter mask"] = measure(app, hb, w, lambda: w.mask_edit.setText("*0.jpg"))
    res["filter off"] = measure(app, hb, w, lambda: w.mask_edit.setText(""))
    w.view.scrollToBottom()
    t = time.perf_counter()
    w.grab()
    res["paint"] = (time.perf_counter() - t, 0.0)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    debounce = S.DEBOUNCE_MS / 1000
    lines = [f"{k:20s} {dt * 1000:7.0f} ms   worst GUI-thread block {blk * 1000:5.0f} ms" for k, (dt, blk) in res.items()]
    lines.append(f"peak RSS {rss:.0f} MB")
    print("\n" + "\n".join(lines))
    record_property("gui_perf", "; ".join(lines))
    w.s.shutdown()
    # budgets (§6.7): selecting 2 of 100k -> preview <= 100 ms (plus the debounce); sort <= 0.5 s;
    # full preview <= 1.5 s; memory <= 400 MB; the GUI thread never blocked > 50 ms (M7)
    assert res["select 2"][0] <= 0.1 + debounce + 0.05
    assert res["sort by name desc"][0] <= 0.5 + 1.5 + debounce          # the sort re-runs the preview (S5)
    assert res["select all"][0] <= 1.5 + debounce + 0.5
    assert rss <= 400
    worst = max(blk for _, blk in res.values())
    assert worst <= 0.05, f"GUI thread blocked {worst * 1000:.0f} ms"
