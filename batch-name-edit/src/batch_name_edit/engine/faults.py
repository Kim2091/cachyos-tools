"""Named fault-injection points (PLAN §6.3). A test seam: inert unless explicitly enabled.

Enabled only by ``install()`` (in-process tests) or by BNE_FAULT together with BNE_TESTING=1
(subprocess tests). Spec: ``point[@op][/phase]=action`` items separated by ';', where action
is ``errno:<NAME>``, ``kill``, ``sigterm``, ``sigint``, ``sigusr1`` (the window's Cancel), ``close_control`` or ``crash`` (in-process
tests only: raises SimulatedCrash, which nothing in the engine catches, like a SIGKILL).
"""

from __future__ import annotations

import errno as _errno
import os
import signal
from dataclasses import dataclass
from typing import Callable

POINTS = ("before_op_write", "after_op_write", "after_op_sync", "before_rename", "after_rename",
          "after_verify", "after_dir_fsync", "after_ok", "before_state", "journal_write")
PHASES = ("forward", "unwind", "rollback", "undo", "recovery", "finish")


class SimulatedCrash(BaseException):
    """The process "dies" here: no further code of the run executes, nothing is written."""


@dataclass(frozen=True)
class Fault:
    point: str
    action: str
    op: int | None = None          # the journal op number n; None = every op
    phase: str | None = None
    once: bool = True


_active: list[Fault] = []
_fired: set[int] = set()
close_control_hook: Callable[[], None] | None = None


def parse(spec: str) -> list[Fault]:
    out = []
    for item in filter(None, (x.strip() for x in spec.split(";"))):
        where, _, action = item.partition("=")
        point, phase = where, None
        if "/" in point:
            point, phase = point.split("/", 1)
        op = None
        if "@" in point:
            point, n = point.split("@", 1)
            op = int(n)
        if point not in POINTS or (phase and phase not in PHASES):
            raise ValueError(f"unknown fault point {where!r}")
        if not (action in ("kill", "sigterm", "sigint", "sigusr1", "close_control", "crash") or action.startswith("errno:")):
            raise ValueError(f"unknown fault action {action!r}")
        out.append(Fault(point, action, op, phase))
    return out


def install(faults: list[Fault]) -> None:
    _active[:] = faults
    _fired.clear()


def clear() -> None:
    install([])


def load_from_env() -> None:
    spec = os.environ.get("BNE_FAULT")
    if spec and os.environ.get("BNE_TESTING") == "1":
        install(parse(spec))


def point(name: str, op: int | None = None, phase: str = "forward") -> None:
    if not _active:
        return
    for i, f in enumerate(_active):
        if f.point != name or (f.op is not None and f.op != op) or (f.phase and f.phase != phase):
            continue
        if f.once and i in _fired:
            continue
        _fired.add(i)
        a = f.action
        if a.startswith("errno:"):
            code = getattr(_errno, a[6:])
            raise OSError(code, os.strerror(code) + " (injected)")
        if a == "crash":
            raise SimulatedCrash(f"{name}@{op}/{phase}")
        if a == "kill":
            os.kill(os.getpid(), signal.SIGKILL)
        elif a == "sigterm":
            os.kill(os.getpid(), signal.SIGTERM)
        elif a == "sigint":
            os.kill(os.getpid(), signal.SIGINT)
        elif a == "sigusr1":
            os.kill(os.getpid(), signal.SIGUSR1)
        elif a == "close_control" and close_control_hook:
            close_control_hook()
