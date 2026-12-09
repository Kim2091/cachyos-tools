"""Exhaustive errno loop (PLAN §6.3, M4): canonical batches x every fault point x every op.

Kill/power-cut variants (M5) are in tests/faults/test_kill.py.
"""
import pytest

from batch_name_edit.engine import faults
from batch_name_edit.engine.faults import Fault
from exec_helpers import inodes, names, report_matches_disk, run_fake

from fault_batches import BATCHES, POINTS, make_batch


@pytest.fixture(autouse=True)
def state_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    faults.clear()
    yield
    faults.clear()


def _make(name):
    return make_batch(name, BATCHES)


def _expected_after(name):
    fs, plan = _make(name)
    rep = run_fake(fs, plan)
    assert rep.state == "complete"
    return names(fs), len(plan.steps)


CASES = [(b, p) for b in BATCHES for p in POINTS]


def _check(fs, plan, rep, before_names, before_inodes, after_names):
    assert inodes(fs) == before_inodes, "an item was lost, duplicated or altered"
    report_matches_disk(fs, plan, rep)
    now = names(fs)
    if rep.state == "complete":
        assert now == after_names
    elif rep.state == "rolled_back":
        assert now == before_names
    else:
        assert rep.state in ("stopped", "rollback_incomplete", "interrupted")
    if rep.state in ("complete", "rolled_back", "stopped"):
        assert not any(b"batch-name-edit-tmp" in p for p in now), "a temporary name survived a normal stop"


@pytest.mark.parametrize("batch,point", CASES)
@pytest.mark.parametrize("policy", ["rollback", "stop"])
def test_errno_at_every_point_and_op(batch, point, policy):
    after_names, n_ops = _expected_after(batch)
    for k in range(1, n_ops + 1):
        fs, plan = _make(batch)
        b_names, b_inodes = names(fs), inodes(fs)
        faults.install([Fault(point, "errno:EIO", op=k, phase="forward")])
        rep = run_fake(fs, plan, on_error=policy)
        _check(fs, plan, rep, b_names, b_inodes, after_names)
        if policy == "stop" and rep.state == "stopped":
            # completed renames are whole cycles only: every item at its old or its new name
            for it in plan.items:
                assert rep.items[it.i].at in (it.old, it.new), (batch, point, k, rep.items[it.i])


# A pure cycle is fully undone by unwinding, so the rollback phase only exists for batches with
# steps outside cycles (or with more than one cycle).
SECOND = [(b, "unwind") for b in ("swap", "cycle3", "mixed", "same_key", "dir_swap_with_children")] + \
         [(b, "rollback") for b in ("mixed", "same_key", "chain", "folder_with_children")]


@pytest.mark.parametrize("batch,phase", SECOND)
def test_second_fault_during_unwinding_or_rollback(batch, phase):
    after_names, n_ops = _expected_after(batch)
    reached = 0
    for first in range(1, n_ops + 1):
        for second in range(1, n_ops + 3):   # unwinding continues the op numbering
            fs, plan = _make(batch)
            b_names, b_inodes = names(fs), inodes(fs)
            faults.install([Fault("before_rename", "errno:EIO", op=first, phase="forward"),
                            Fault("before_rename", "errno:EIO", op=second, phase=phase)])
            rep = run_fake(fs, plan)
            _check(fs, plan, rep, b_names, b_inodes, after_names)
            if rep.state == "rollback_incomplete":
                assert rep.failure is not None and ("undoing" in rep.failure.text or "rolling back" in rep.failure.text)
            reached += rep.unwind_failed or rep.state == "rollback_incomplete"
    assert reached, "the second fault never fired: the loop does not test what it claims"
