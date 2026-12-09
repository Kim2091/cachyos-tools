"""systemd-logind *delay* inhibitor while a batch runs (PLAN §5.11), best effort.

Runs ``systemd-inhibit --mode=delay ... cat`` with a pipe as its stdin. If this process dies
in any way (even SIGKILL) the pipe closes, ``cat`` exits and the inhibitor is released, so it
can never outlive the run. If systemd-inhibit is missing or refused, the batch runs anyway.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from contextlib import contextmanager


@contextmanager
def inhibit(why: str):
    exe = shutil.which("systemd-inhibit") if os.environ.get("BNE_NO_INHIBIT") != "1" else None
    proc = None
    if exe:
        try:
            proc = subprocess.Popen(
                [exe, "--what=sleep:shutdown", "--mode=delay", "--who=Batch Name Edit", f"--why={why}", "cat"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        except OSError:
            proc = None
    try:
        yield proc
    finally:
        if proc is not None:
            try:
                proc.stdin.close()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
