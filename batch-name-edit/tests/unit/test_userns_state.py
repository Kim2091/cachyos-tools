"""Tier C: a tiny tmpfs as the state directory (PLAN §5.14 "journal disk full").

Each test runs inside ``unshare -Urm`` so the small mount vanishes with the process.
"""
import json
import os
import subprocess
import sys
import textwrap

import pytest

from test_userns import _userns_ok

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

pytestmark = pytest.mark.skipif(not _userns_ok(), reason="user namespaces unavailable")

PRELUDE = """
import errno, json, os, subprocess, sys
sys.path[:0] = [%r, %r]
W = %r
os.makedirs(W + "/state"); os.makedirs(W + "/data")
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=" + SIZE, "none", W + "/state"], check=True)
os.environ["XDG_STATE_HOME"] = W + "/state"
from exec_helpers import plan_real
from batch_name_edit.engine import faults, journal, recovery
from batch_name_edit.engine.executor import execute

def files(n):
    for i in range(n):
        with open("%%s/data/f%%04d" %% (W, i), "wb") as f:
            f.write(b"%%d" %% i)

def tree():
    out = {}
    for n in os.listdir(W + "/data"):
        st = os.lstat(W + "/data/" + n)
        with open(W + "/data/" + n, "rb") as f:
            out[n] = [st.st_ino, f.read().decode()]
    return out

def fill():
    fd = os.open(W + "/state/filler", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        while True:
            os.write(fd, b"\\0" * 4096)
    except OSError as e:
        return e.errno
    finally:
        os.close(fd)

def journals():
    d = W + "/state/batch-name-edit/journal"
    return sorted(os.listdir(d)) if os.path.isdir(d) else []

out = {}
"""


def run_ns(size: str, body: str, tmp_path) -> dict:
    script = ("SIZE = %r\n" % size + PRELUDE % (os.path.join(ROOT, "src"), os.path.join(ROOT, "tests"),
                                                  str(tmp_path / "w"))
              + textwrap.dedent(body) + "\nprint(json.dumps(out))\n")
    r = subprocess.run(["unshare", "-Urm", sys.executable, "-I", "-c", script],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_state_disk_too_small_refuses_before_any_rename_and_leaves_no_half_journal(tmp_path):
    out = run_ns("16k", """
        files(300)
        before = tree()
        rep = execute(plan_real(W + "/data", [("add", {"suffix": "_renamed_with_a_long_suffix"})]))
        out["state"], out["refused"] = rep.state, [r for _, r in rep.refused]
        out["same"] = tree() == before
        out["journals"] = journals()
        # space is still there for a batch that fits
        small = plan_real(W + "/data", [("add", {"suffix": "_s"})], select=[0, 1, 2])
        out["small"] = execute(small).state
    """, tmp_path)
    assert out["state"] == "refused" and "No space left" in out["refused"][0]
    assert out["same"] and out["journals"] == []
    assert out["small"] == "complete"


def test_state_disk_filled_mid_batch_still_completes_from_the_reservation(tmp_path):
    out = run_ns("1m", """
        files(300)
        before = tree()
        orig, filled = faults.point, []
        def point(name, op=None, phase="forward"):
            if name == "after_rename" and op == 1 and not filled:
                filled.append(fill())
            return orig(name, op, phase)
        faults.point = point
        rep = execute(plan_real(W + "/data", [("add", {"suffix": "_renamed"})]))
        faults.point = orig
        out["filled"] = filled
        out["state"], out["final"] = rep.state, journal.read(rep.journal_path).final_state
        after = tree()
        out["renamed"] = sum(n.endswith("_renamed") for n in after)
        out["same_files"] = sorted(map(tuple, after.values())) == sorted(map(tuple, before.values()))
    """, tmp_path)
    assert out["filled"] == [28]                          # ENOSPC: the disk really was full
    assert out["state"] == out["final"] == "complete"
    assert out["renamed"] == 300 and out["same_files"]


def test_state_disk_full_when_a_rollback_is_needed_is_recoverable_once_space_is_back(tmp_path):
    out = run_ns("1m", """
        files(300)
        before = tree()
        orig, filled = faults.point, []
        def point(name, op=None, phase="forward"):
            if name == "after_rename" and op == 1 and not filled:
                filled.append(fill())
            return orig(name, op, phase)
        faults.point = point
        faults.install([faults.Fault("before_rename", "errno:EIO", op=200)])
        rep = execute(plan_real(W + "/data", [("add", {"suffix": "_renamed"})]))
        faults.point = orig
        faults.clear()
        out["state"], out["final"] = rep.state, journal.read(rep.journal_path).final_state
        out["journals"] = len(journals())                 # the half rollback journal is gone
        mid = tree()
        out["mid_same_files"] = sorted(map(tuple, mid.values())) == sorted(map(tuple, before.values()))
        os.unlink(W + "/state/filler")                    # the user frees space (test code, not the app)
        fams = recovery.unresolved_families()
        out["unresolved"] = len(fams)
        o = recovery.resolve(fams[0], "undo")
        out["outcome"] = o.state if hasattr(o, "state") else str(o)
        out["restored"] = tree() == before
        out["left"] = len(recovery.unresolved_families())
    """, tmp_path)
    assert out["state"] == out["final"] == "rollback_incomplete"
    assert out["journals"] == 1 and out["mid_same_files"]
    assert out["unresolved"] == 1
    assert out["restored"] and out["left"] == 0
