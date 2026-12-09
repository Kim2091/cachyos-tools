"""Canonical batches for the fault loops (PLAN §6.3): errno (M4) and kill / power-cut (M5)."""
from __future__ import annotations

import os

from batch_name_edit.engine import fakefs, journal
from batch_name_edit.engine.fakefs import snapshot_of
from exec_helpers import fake, plan_from

POINTS = ["before_op_write", "after_op_write", "after_op_sync", "before_rename", "after_rename",
          "after_verify", "after_dir_fsync", "after_ok"]


def _hardlinked():
    fs = fake(["a", "keep"])
    fs.hardlink(b"/t/a", b"/t/b")
    fs.sync_all()
    return fs


# kw: steps / pairs / recursive / select_names (only these entry names are selected)
BATCHES = {
    "chain": (lambda: fake(["1", "2", "3"]), dict(pairs={"1": "2", "2": "3", "3": "4"})),
    "swap": (lambda: fake(["a", "b"]), dict(pairs={"a": "b", "b": "a"})),
    "cycle3": (lambda: fake(["a", "b", "c"]), dict(pairs={"a": "b", "b": "c", "c": "a"})),
    "same_key": (lambda: fake(["Photo.JPG", "x.JPG"], fold=fakefs.lower_fold),
                 dict(steps=[("extension", {"mode": "lower"})])),
    "hardlink_chain": (_hardlinked, dict(pairs={"a": "b", "b": "c"})),
    "folder_with_children": (lambda: fake(["d/x", "d/y", "d/e/z"]), dict(steps=[("add", {"suffix": "_R"})])),
    "dir_swap_with_children": (lambda: fake(["dA/f", "dB/g"]), dict(pairs={"dA": "dB", "dB": "dA"},
                                                                    recursive=False, select_names={b"dA", b"dB"})),
    "mixed": (lambda: fake(["a", "b", "c", "1", "2", "p"]),
              dict(pairs={"a": "b", "b": "c", "c": "a", "1": "2", "2": "3", "p": "q"})),
}
# M5 additions: WEAK identity (look-alike files: same size and time, different content).
KILL_BATCHES = dict(BATCHES, **{
    "weak_lookalike_swap": (lambda: fake(["a", "b"], weak=True), dict(pairs={"a": "b", "b": "a"})),
    "weak_chain": (lambda: fake(["1", "2", "3"], weak=True), dict(pairs={"1": "2", "2": "3", "3": "4"})),
    "weak_dirs_with_children": (lambda: fake(["dA/f", "dB/g", "dB/h"], weak=True),
                                dict(steps=[("add", {"suffix": "_R"})])),
})


def make_batch(name, table=None):
    mk, kw = (table or KILL_BATCHES)[name]
    fs = mk()
    kw = dict(kw)
    snap = snapshot_of(fs, b"/t", recursive=kw.pop("recursive", True))
    sel = None
    if "select_names" in kw:
        sel = [e.id for e in snap.entries if e.name in kw["select_names"]]
    plan = plan_from(snap, kw.get("steps", ()), kw.get("pairs"), sel)
    return fs, plan


def power_cut(fs) -> None:
    """Everything not fsynced is gone: FakeFS directories and every journal's unsynced tail."""
    fs.crash()
    jdir = journal.journal_dir()
    for n in os.listdir(jdir):
        p = os.path.join(jdir, n)
        keep = journal.DURABLE.get(p, 0)
        if os.path.getsize(p) > keep:
            os.truncate(p, keep)     # test code only: simulates the lost page cache
