"""Running a batch from the window (PLAN §3.3, M8).

Execution always happens in ``batch-name-edit-cli exec --plan FILE``, started in its own
session: the window can crash or be killed and the batch still finishes (or rolls back), and
the next start shows the result. Progress arrives as JSON lines on the child's stdout; a
decision (a step failed, or Cancel) is answered on its stdin. If the window is gone, the child
reads EOF and applies the safe default itself (roll back).
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from collections import deque

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QTextEdit, QVBoxLayout)

import batch_name_edit
from ..engine import api


def cli_command() -> list[str]:
    """The executor, run by the interpreter that runs the window, from the same package."""
    # -P: never put the current folder first on the import path (a stray regex.py there must not load)
    return [sys.executable, "-P", "-m", "batch_name_edit.cli.main"]


def _child_env() -> dict:
    env = dict(os.environ)
    root = os.path.dirname(os.path.dirname(os.path.abspath(batch_name_edit.__file__)))
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.pop("QT_QPA_PLATFORM", None)
    return env


class BatchRun(QObject):
    """One batch in a child process. Signals arrive on the GUI thread (queued from the reader)."""
    started = Signal(str, int)              # batch id, steps
    progress = Signal(int, int)             # done, total
    decision_needed = Signal(dict)
    finished = Signal(dict)                 # the child's result record (or one made up if it had none)

    def __init__(self, plan, parent=None):
        super().__init__(parent)
        self.plan = plan
        self.proc: subprocess.Popen | None = None
        self.result: dict | None = None
        self.cancel_requested = False
        self.has_started = False                # the child reported "started" (its handlers are in place)
        self._stderr: deque[str] = deque(maxlen=20)

    @property
    def running(self) -> bool:
        return self.proc is not None and self.result is None

    def start(self) -> None:
        path = api.write_pending_plan(self.plan)
        try:
            self.proc = subprocess.Popen(cli_command() + ["exec", "--plan", os.fsdecode(path)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         env=_child_env(), start_new_session=True, close_fds=True)
        except OSError as e:
            api.discard_pending_plan(path)          # never started: the plan must not linger
            self._finish({"event": "result", "state": "refused", "exit_code": 2,
                          "refused": [f"could not start the renaming process: {e}"]})
            return
        threading.Thread(target=self._read_err, daemon=True).start()
        threading.Thread(target=self._read_out, daemon=True).start()

    def _read_err(self) -> None:
        for line in self.proc.stderr:
            self._stderr.append(line.decode("utf-8", "replace").rstrip())

    def _read_out(self) -> None:
        result = None
        for raw in self.proc.stdout:
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            ev = rec.get("event")
            if ev == "started":
                self.has_started = True
                if self.cancel_requested:
                    self._signal_cancel()
                self.started.emit(rec.get("batch_id", ""), int(rec.get("steps", 0)))
            elif ev == "progress":
                self.progress.emit(int(rec["done"]), int(rec["total"]))
            elif ev == "decision_needed":
                self.decision_needed.emit(rec)
            elif ev == "result":
                result = rec
        code = self.proc.wait()
        if result is None:
            result = {"event": "result", "state": "unknown", "exit_code": code, "batch_id": self.plan.batch_id,
                      "failure": "the renaming process ended without a report: " + " | ".join(self._stderr)}
        self._finish(result)

    def _finish(self, result: dict) -> None:
        self.result = result
        self.finished.emit(result)

    def decide(self, choice: str) -> None:
        try:
            self.proc.stdin.write((json.dumps({"decision": choice}) + "\n").encode())
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass        # the child is gone or does not read: it applies the safe default itself

    def cancel(self) -> None:
        """Cancel: the child stops at its next safe point and then asks what to do (SIGUSR1).
        Sent only once the child reported "started": before that its handler may not be set yet."""
        if self.running and self.proc is not None and not self.cancel_requested:
            self.cancel_requested = True
            if self.has_started:
                self._signal_cancel()

    def _signal_cancel(self) -> None:
        try:
            os.kill(self.proc.pid, signal.SIGUSR1)
        except ProcessLookupError:
            pass


class ProgressDialog(QDialog):
    def __init__(self, run: BatchRun, total: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Renaming")
        self.setModal(True)
        self.run = run
        v = QVBoxLayout(self)
        self.label = QLabel(f"Renaming {total} items...")
        v.addWidget(self.label)
        self.bar = QProgressBar()
        self.bar.setRange(0, max(1, total))
        v.addWidget(self.bar)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setToolTip("Stops after the current step; you then choose to put everything back or "
                                   "leave it as it is")
        self.cancel_btn.clicked.connect(self._cancel)
        v.addWidget(self.cancel_btn, 0, Qt.AlignRight)
        run.progress.connect(self._progress)
        self.resize(420, 120)

    def _progress(self, done: int, total: int) -> None:
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        self.label.setText(f"Renaming: step {done} of {total}")

    def _cancel(self) -> None:
        self.cancel_btn.setEnabled(False)
        self.label.setText("Stopping after the current step...")
        self.run.cancel()

    def reject(self) -> None:        # Esc / window close: the same as Cancel, never "hide and forget"
        if self.run.running:
            self._cancel()
        else:
            super().reject()


CHOICE_TEXT = {"retry": "Try again", "rollback": "Put everything back", "stop": "Stop here"}
CHOICE_TIP = {"retry": "Retry the step that failed",
              "rollback": "Undo the renames done so far: every item gets its old name back",
              "stop": "Leave the items as they are now; the batch can be finished or undone later"}


def ask_decision(parent, rec: dict, cancelled: bool) -> QMessageBox:
    """A window-modal question; the answer goes back to the child. Esc means 'Put everything back'."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question if cancelled else QMessageBox.Warning)
    box.setWindowTitle("Renaming stopped" if cancelled else "A rename failed")
    box.setText("You cancelled the batch. What should happen to the items renamed so far?" if cancelled
                else f"A rename failed: {rec.get('text', '')}")
    buttons = {}
    for c in rec.get("choices", ["rollback", "stop"]):
        b = box.addButton(CHOICE_TEXT.get(c, c), QMessageBox.ActionRole)
        b.setToolTip(CHOICE_TIP.get(c, ""))
        buttons[b] = c
        if c == "rollback":
            box.setDefaultButton(b)
            box.setEscapeButton(b)
    box.choices = buttons
    return box


STATE_TEXT = {
    "complete": "Done: {renamed} renamed.",
    "rolled_back": "Nothing was changed: the batch was stopped and every item has its old name again.",
    "refused": "Nothing was renamed.",
    "stopped": "The batch stopped part way; the items are as listed below.",
    "interrupted": "The batch was interrupted part way; the items are as listed below.",
    "rollback_incomplete": "Putting the names back did not finish; the items are as listed below.",
    "blocked": "Nothing was renamed: an interrupted batch needs attention first.",
    "unknown": "The renaming process ended unexpectedly.",
}
STATUS_TEXT = {"RENAMED": "renamed", "NOT_ATTEMPTED": "not attempted", "FAILED": "failed",
               "ROLLED_BACK": "restored", "LEFT_AT": "left at a temporary name", "UNRECOGNISED_AT": "unrecognised",
               "UNKNOWN": "unknown"}


class ResultDialog(QDialog):
    undo_requested = Signal(str)

    def __init__(self, result: dict, plan, parent=None):
        super().__init__(parent)
        self.result = result
        st = result.get("state", "unknown")
        counts = result.get("counts") or {}
        self.setWindowTitle("Renamed" if st == "complete" else "Renaming result")
        v = QVBoxLayout(self)
        self.headline = QLabel("<b>" + STATE_TEXT.get(st, st).format(renamed=counts.get("RENAMED", 0)) + "</b>")
        self.headline.setWordWrap(True)
        v.addWidget(self.headline)
        lines = []
        if counts:
            lines.append(", ".join(f"{k} {STATUS_TEXT.get(s, s)}" for s, k in sorted(counts.items())))
        for r in result.get("refused") or []:
            lines.append(r)
        if result.get("failure"):
            lines.append("Reason: " + result["failure"])
        if st in ("stopped", "interrupted", "rollback_incomplete", "unknown"):
            lines.append("The next start of the window offers to finish or undo it (Recovery).")
        if result.get("journal_unfinished") or result.get("journal_lost"):
            lines.append("The batch record could not be completed; Recovery will check the items.")
        if result.get("batch_id"):
            lines.append(f"Batch {result['batch_id'][:8]}")
        self.details = QLabel("\n".join(lines))
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.details)
        items = result.get("items") or []
        bad = [it for it in items if it.get("status") != "RENAMED"]
        if bad and plan is not None:
            t = QTextEdit()
            t.setReadOnly(True)
            t.setAccessibleName("Items not renamed")
            byi = {it.i: it for it in plan.items}
            t.setPlainText("\n".join(
                f"{os.fsdecode(byi[it['i']].old) if it['i'] in byi else it['i']}: "
                f"{STATUS_TEXT.get(it['status'], it['status'])}" + (f" ({it['text']})" if it.get("text") else "")
                for it in bad[:5000]))
            v.addWidget(t, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        self.undo_btn = None
        if st == "complete" and result.get("batch_id"):
            self.undo_btn = bb.addButton("Undo this batch", QDialogButtonBox.ActionRole)
            self.undo_btn.clicked.connect(lambda: (self.undo_requested.emit(result["batch_id"]), self.accept()))
        bb.button(QDialogButtonBox.Close).clicked.connect(self.accept)
        v.addWidget(bb)
        self.resize(520, 220 if not bad else 420)


def new_names(plan, result: dict) -> dict:
    """Selection key (as in ``selection.key_of``) -> the name the item has now, for S4."""
    out = {}
    byi = {it.i: it for it in plan.items}
    for it in result.get("items") or []:
        p = byi.get(it.get("i"))
        at = it.get("at") if it.get("at") is not None else ({"b64": it["at_b64"]} if it.get("at_b64") else None)
        if p is None or at is None:
            continue
        d = plan.dirs[p.d]
        name = _at_bytes(at)
        out[(d.dev, d.ino, p.old, p.dev, p.ino, p.kind.value)] = name
    return out


def new_paths(plan, result: dict) -> dict[bytes, bytes]:
    """Old full path -> full path now, for the items the batch moved."""
    out = {}
    byi = {it.i: it for it in plan.items}
    for it in result.get("items") or []:
        p = byi.get(it.get("i"))
        at = it.get("at") if it.get("at") is not None else ({"b64": it["at_b64"]} if it.get("at_b64") else None)
        if p is None or at is None:
            continue
        d = plan.dirs[p.d].path
        out[d + b"/" + p.old] = d + b"/" + _at_bytes(at)
    return out


def _at_bytes(at) -> bytes:
    """``at`` as the CLI writes it (see cli.main._j): text, or ``at_b64`` for a non-UTF-8 name."""
    if isinstance(at, str):
        return os.fsencode(at)
    if isinstance(at, dict) and "b64" in at:
        import base64
        return base64.b64decode(at["b64"])
    raise ValueError(f"unexpected name {at!r}")


def refuse_close(parent, run: BatchRun) -> None:
    """Closing the window while a batch runs is refused (PLAN §3.3)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle("A batch is running")
    box.setText("Renaming is in progress. The window stays open until it has finished.")
    wait = box.addButton("Keep waiting", QMessageBox.AcceptRole)
    stop = box.addButton("Stop the batch", QMessageBox.DestructiveRole)
    box.setDefaultButton(wait)
    box.setEscapeButton(wait)
    box.buttonClicked.connect(lambda b: run.cancel() if b is stop else None)
    box.open()
    return box


class CliRun(QObject):
    """A CLI command (undo, recover) in a child process in its own session; ``finished`` carries
    its JSON result record (``{"t": "result", ...}``) or a made-up one if it printed none."""
    finished = Signal(dict)

    def __init__(self, args: list[str], parent=None):
        super().__init__(parent)
        self.args = args
        self.proc: subprocess.Popen | None = None
        self.result: dict | None = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.result is None

    def start(self) -> None:
        try:
            self.proc = subprocess.Popen(cli_command() + self.args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, env=_child_env(), start_new_session=True,
                                         close_fds=True)
        except OSError as e:
            self._done({"t": "result", "state": "refused", "exit_code": 2, "refused": [str(e)]})
            return
        threading.Thread(target=self._wait, daemon=True).start()

    def _wait(self) -> None:
        out, err_ = self.proc.communicate()
        result = None
        for line in out.decode("utf-8", "replace").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("t") == "result":
                result = rec
        if result is None:
            text = err_.decode("utf-8", "replace").strip().splitlines()
            result = {"t": "result", "state": "ok" if self.proc.returncode == 0 else "refused",
                      "exit_code": self.proc.returncode, "refused": text[-3:] if self.proc.returncode else [],
                      "output": out.decode("utf-8", "replace")}
        self._done(result)

    def _done(self, result: dict) -> None:
        self.result = result
        self.finished.emit(result)


class BusyDialog(QDialog):
    """Shown while an undo or a recovery runs; it cannot be dismissed (the child decides itself:
    on a failure it puts everything back)."""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Working")
        self.setModal(True)
        v = QVBoxLayout(self)
        v.addWidget(QLabel(text))
        bar = QProgressBar()
        bar.setRange(0, 0)
        v.addWidget(bar)
        self.resize(380, 90)

    def reject(self) -> None:
        pass
