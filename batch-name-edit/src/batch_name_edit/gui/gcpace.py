"""Full garbage collections only while the window is idle.

A full (oldest-generation) collection walks every live container object: with 100 000 listed
entries and their preview rows that is 70-110 ms, and it runs in whichever thread allocates -
a worker holding the GIL blocks the GUI thread just the same (M7: no block over 50 ms). Young
collections stay automatic (cheap: they only see new objects); the oldest generation is
collected here, once the session has been idle for a whole timer interval, and only if young
collections promoted anything since the last one. Memory freed by reference counting is
unaffected: only garbage in reference cycles waits for the idle moment.
"""
from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer

IDLE_MS = 1000
NEVER = 1_000_000_000       # gen-2 threshold: automatic full collections effectively off


class IdleCollector(QObject):
    def __init__(self, is_idle, parent=None):
        super().__init__(parent)
        self._is_idle = is_idle
        self._old = gc.get_threshold()
        gc.set_threshold(self._old[0], self._old[1], NEVER)
        self._seen = self._promotions()
        self._was_idle = False
        self._timer = QTimer(self)
        self._timer.setInterval(IDLE_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    @staticmethod
    def _promotions() -> int:
        return gc.get_stats()[1]["collections"]     # gen-1 runs: what moves objects to gen 2

    def _tick(self) -> None:
        idle = self._is_idle()
        if idle and self._was_idle and self._promotions() != self._seen:
            gc.collect()
            self._seen = self._promotions()
        self._was_idle = idle

    def stop(self) -> None:
        """Back to the interpreter's thresholds (the process may go on without this window)."""
        self._timer.stop()
        gc.set_threshold(*self._old)
