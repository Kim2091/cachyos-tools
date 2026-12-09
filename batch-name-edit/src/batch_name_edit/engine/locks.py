"""flock-based locks (PLAN §5.13). Lock files live only in the app's own state directory."""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager


class LockBusy(RuntimeError):
    pass


def state_dir() -> bytes:
    v = os.environ.get("XDG_STATE_HOME")
    base = v if v and os.path.isabs(v) else os.path.expanduser("~/.local/state")
    return os.fsencode(os.path.join(base, "batch-name-edit"))


def ensure_state_dir() -> bytes:
    d = state_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


@contextmanager
def exec_lock():
    """One execute, undo or recovery run at a time per user, across GUI and CLI."""
    d = ensure_state_dir()
    p = os.path.join(d, b"exec.lock")
    assert os.path.dirname(p) == d and d.endswith(b"/batch-name-edit")
    fd = os.open(p, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LockBusy("another Batch Name Edit run is in progress") from None
        yield
    finally:
        os.close(fd)


def try_lock_fd(fd: int) -> bool:
    """True if nobody else holds an exclusive lock on fd's file (it is then held by us)."""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
