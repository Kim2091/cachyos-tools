"""Background work for the GUI: scans and previews never run on the GUI thread (PLAN M7).

A ``LatestWorker`` runs one job at a time and keeps only the newest waiting job: requests that
were overtaken before they started are never run. Every job carries a generation number; the
receiver drops any result whose generation is not the newest it asked for (S12).
"""
from __future__ import annotations

import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal


def _emit(sig, *args) -> None:
    try:
        sig.emit(*args)
    except RuntimeError:            # the receiver was destroyed while the job ran
        pass


class LatestWorker(QObject):
    # (generation, result or None, error text or None)
    finished = Signal(int, object, object)

    def __init__(self, name: str):
        super().__init__()
        self._cv = threading.Condition()
        self._pending: tuple[int, Callable[[], Any]] | None = None
        self._stop = False
        self.busy = False
        self._t = threading.Thread(target=self._loop, name=name, daemon=True)
        self._t.start()

    def submit(self, gen: int, job: Callable[[], Any]) -> None:
        with self._cv:
            self._pending = (gen, job)
            self._cv.notify()

    def drop_pending(self) -> None:
        with self._cv:
            self._pending = None

    def idle(self) -> bool:
        with self._cv:
            return self._pending is None and not self.busy

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._pending = None
            self._cv.notify()
        # a job still running finishes on its own and is dropped; never hold up closing
        self._t.join(timeout=0.2)

    def _loop(self) -> None:
        while True:
            with self._cv:
                while self._pending is None and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                gen, job = self._pending
                self._pending = None
                self.busy = True
            try:
                res, err = job(), None
            except Exception as e:                 # shown to the user; never crashes the GUI
                res, err = None, f"{type(e).__name__}: {e}"
                if not getattr(e, "user_facing", False):
                    err += "\n" + traceback.format_exc(limit=5)
            with self._cv:
                self.busy = False
                if self._stop:
                    return                  # the window is closing: nobody wants the result
            _emit(self.finished, gen, res, err)


class QueueWorker(QObject):
    """Runs every job in order (no skipping): for independent small jobs like listing one folder."""
    # (tag, result or None, error text or None)
    finished = Signal(object, object, object)

    def __init__(self, name: str):
        super().__init__()
        self._cv = threading.Condition()
        self._jobs: list[tuple[Any, Callable[[], Any]]] = []
        self._stop = False
        self._t = threading.Thread(target=self._loop, name=name, daemon=True)
        self._t.start()

    def submit(self, tag, job: Callable[[], Any]) -> None:
        with self._cv:
            self._jobs.append((tag, job))
            self._cv.notify()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._jobs.clear()
            self._cv.notify()
        # a job still running finishes on its own and is dropped; never hold up closing
        self._t.join(timeout=0.2)

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._jobs and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                tag, job = self._jobs.pop(0)
            try:
                res, err = job(), None
            except Exception as e:
                res, err = None, f"{type(e).__name__}: {e}"
            with self._cv:
                if self._stop:
                    return
            _emit(self.finished, tag, res, err)
