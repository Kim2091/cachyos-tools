"""M7: automatic full collections are off while a window is open; they run when it is idle."""
import gc

from batch_name_edit.gui import gcpace


def test_idle_collector_thresholds_and_idle_collect(qtbot, monkeypatch):
    before = gc.get_threshold()
    idle = [False]
    runs = []
    monkeypatch.setattr(gcpace.gc, "collect", lambda *a: runs.append(a) or 0)
    c = gcpace.IdleCollector(lambda: idle[0])
    try:
        assert gc.get_threshold()[2] == gcpace.NEVER
        assert gc.get_threshold()[:2] == before[:2]
        promoted = [c._seen + 1]         # young collections promoted objects since
        c._promotions = lambda: promoted[0]
        c._tick()
        assert runs == []                # busy: never
        idle[0] = True
        c._tick()
        assert runs == []                # idle for less than a whole interval: not yet
        c._tick()
        assert len(runs) == 1
        c._tick()
        assert len(runs) == 1            # nothing promoted since: no second collection
    finally:
        c.stop()
    assert gc.get_threshold() == before
