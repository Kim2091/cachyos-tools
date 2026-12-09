"""Exhaustive kill loop (PLAN §5.10 tests, §6.3, M5).

Every canonical batch x every fault point x every op, in forward, unwinding, rollback and
recovery runs, with and without a power cut afterwards. The process "dies" at the fault
(SimulatedCrash: nothing more of the run executes). Recovery must then classify the batch as
untouched / consistent / done, and both ways out must work: undo gives back the original tree,
finish gives the planned tree, nothing is ever lost, and a second crash during recovery is
recovered the same way.
"""
import os
import tempfile

import pytest

from batch_name_edit.engine import faults, recovery
from batch_name_edit.engine.executor import ExecOptions
from batch_name_edit.engine.faults import Fault, SimulatedCrash
from exec_helpers import inodes, names, run_fake
from fault_batches import KILL_BATCHES, POINTS, make_batch, power_cut

KILL_POINTS = POINTS + ["before_state"]


@pytest.fixture(autouse=True)
def state_base(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("states")
    monkeypatch.setenv("XDG_STATE_HOME", str(base / "init"))
    faults.clear()
    yield base
    faults.clear()


def _fresh_state(base, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", tempfile.mkdtemp(dir=base))


def _opts(fs):
    return ExecOptions(ops=fs, volume_check=lambda fd, v: None)


def _expected(name):
    fs, plan = make_batch(name)
    rep = run_fake(fs, plan)
    assert rep.state == "complete"
    return names(fs), len(plan.steps)


def _crash(fs, plan, fl, **kw) -> bool:
    faults.install(fl)
    try:
        run_fake(fs, plan, **kw)
        return False
    except SimulatedCrash:
        return True
    finally:
        faults.clear()


def _recover(fs, action, b_names, b_inodes, a_names, ctx):
    fams = recovery.unresolved_families()
    assert len(fams) == 1, ctx
    asm = recovery.assess(fams[0], _opts(fs))
    assert asm.classification in ("untouched", "consistent", "done"), (ctx, asm.classification, asm.reasons)
    if asm.classification == "untouched":
        action = "abandon"
    out = recovery.resolve(fams[0], action, _opts(fs))
    assert inodes(fs) == b_inodes, ("lost or altered", ctx)
    if action in ("undo", "abandon"):
        assert names(fs) == b_names, ctx
    else:
        assert names(fs) == a_names, ctx
    assert out.marked in ("rolled_back", "complete", "abandoned"), ctx
    assert recovery.unresolved_families() == [], ctx


def _loop(batch, phase_faults, monkeypatch, state_base, power):
    a_names, n_ops = _expected(batch)
    fired = 0
    for k in range(1, n_ops + 3):
        for point in KILL_POINTS:
            for action in ("undo", "finish"):
                _fresh_state(state_base, monkeypatch)
                fs, plan = make_batch(batch)
                b_names, b_inodes = names(fs), inodes(fs)
                op = None if point == "before_state" else k
                if point == "before_state" and k > 1:
                    continue
                if not _crash(fs, plan, phase_faults(point, op)):
                    continue
                fired += 1
                if power:
                    power_cut(fs)
                assert inodes(fs) == b_inodes
                _recover(fs, action, b_names, b_inodes, a_names, (batch, point, k, action, power))
    assert fired, "no crash fired: the loop does not test what it claims"


@pytest.mark.parametrize("power", [False, True], ids=["kill", "powercut"])
@pytest.mark.parametrize("batch", list(KILL_BATCHES))
def test_crash_forward(batch, power, monkeypatch, state_base):
    _loop(batch, lambda p, op: [Fault(p, "crash", op=op, phase="forward")], monkeypatch, state_base, power)


UNWIND = ["swap", "cycle3", "mixed", "same_key", "dir_swap_with_children", "weak_lookalike_swap"]
ROLLBACK = ["mixed", "same_key", "chain", "folder_with_children", "weak_chain", "weak_dirs_with_children"]


@pytest.mark.parametrize("power", [False, True], ids=["kill", "powercut"])
@pytest.mark.parametrize("batch,phase", [(b, "unwind") for b in UNWIND] + [(b, "rollback") for b in ROLLBACK])
def test_crash_while_unwinding_or_rolling_back(batch, phase, power, monkeypatch, state_base):
    a_names, n_ops = _expected(batch)
    fired = 0
    for first in range(1, n_ops + 1):
        for k in range(1, n_ops + 3):
            for point in KILL_POINTS[:-1]:
                _fresh_state(state_base, monkeypatch)
                fs, plan = make_batch(batch)
                b_names, b_inodes = names(fs), inodes(fs)
                fl = [Fault("before_rename", "errno:EIO", op=first, phase="forward"),
                      Fault(point, "crash", op=k, phase=phase)]
                if not _crash(fs, plan, fl):
                    continue
                fired += 1
                if power:
                    power_cut(fs)
                action = "undo" if (first + k) % 2 else "finish"
                _recover(fs, action, b_names, b_inodes, a_names, (batch, phase, first, point, k, power))
    assert fired


DOUBLE = ["mixed", "dir_swap_with_children", "weak_lookalike_swap", "folder_with_children", "hardlink_chain"]


@pytest.mark.parametrize("power", [False, True], ids=["kill", "powercut"])
@pytest.mark.parametrize("batch", DOUBLE)
def test_crash_during_recovery(batch, power, monkeypatch, state_base):
    """Double crash: the run dies, then the recovery run dies too; recovery still works."""
    a_names, n_ops = _expected(batch)
    fired = 0
    for first in range(1, n_ops + 1):
        for action in ("undo", "finish"):
            for k in range(1, n_ops + 2):
                for point in ("after_op_write", "before_rename", "after_rename", "after_ok"):
                    _fresh_state(state_base, monkeypatch)
                    fs, plan = make_batch(batch)
                    b_names, b_inodes = names(fs), inodes(fs)
                    if not _crash(fs, plan, [Fault("after_rename", "crash", op=first, phase="forward")]):
                        continue
                    if power:
                        power_cut(fs)
                    fam = recovery.unresolved_families()[0]
                    asm = recovery.assess(fam, _opts(fs))
                    if asm.classification == "untouched":
                        continue
                    phase = "finish" if action == "finish" else "rollback"
                    faults.install([Fault(point, "crash", op=k, phase=phase)])
                    try:
                        recovery.resolve(fam, action, _opts(fs))
                        continue
                    except SimulatedCrash:
                        fired += 1
                    finally:
                        faults.clear()
                    if power:
                        power_cut(fs)
                    assert inodes(fs) == b_inodes
                    other = "finish" if (k % 2) else "undo"
                    _recover(fs, other, b_names, b_inodes, a_names, (batch, first, action, point, k, power))
    assert fired
