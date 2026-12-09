"""Recovery (PLAN §5.10): classification, journal damage, outside changes, blocking."""
import os
import tempfile

import pytest

from batch_name_edit.engine import faults, journal, recovery
from batch_name_edit.engine.executor import ExecOptions, execute
from batch_name_edit.engine.faults import Fault, SimulatedCrash
from exec_helpers import fake, inodes, names, plan_fake, run_fake
from fault_batches import KILL_BATCHES, make_batch, power_cut


@pytest.fixture(autouse=True)
def state_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    faults.clear()
    yield
    faults.clear()


def opts(fs, **kw):
    kw.setdefault("volume_check", lambda fd, v: None)
    return ExecOptions(ops=fs, **kw)


def crash(fs, plan, *fl, **kw):
    faults.install(list(fl))
    try:
        run_fake(fs, plan, **kw)
    except SimulatedCrash:
        return True
    finally:
        faults.clear()
    return False


def content(fs, p):
    return fs.tree(b"/")[p][2]


def only_family():
    fams = recovery.unresolved_families()
    assert len(fams) == 1
    return fams[0]


def jpath(fam):
    return fam.root.path


# --- basics ---------------------------------------------------------------------------------------


def test_nothing_to_recover_after_normal_runs():
    fs = fake(["a", "b"])
    assert run_fake(fs, plan_fake(fs, pairs={"a": "b", "b": "a"})).state == "complete"
    assert recovery.unresolved_families() == []


def test_crash_mid_swap_offers_both_ways_and_marks_the_journal():
    fs = fake(["a", "b", "c"])
    before = names(fs)
    plan = plan_fake(fs, pairs={"a": "b", "b": "c", "c": "a"})
    assert crash(fs, plan, Fault("after_ok", "crash", op=2))
    assert any(b"batch-name-edit-tmp-" in p for p in names(fs))
    fam = only_family()
    asm = recovery.assess(fam, opts(fs))
    assert asm.classification == "consistent" and asm.can_undo and asm.can_finish
    assert any(b"batch-name-edit-tmp-" in p.at for p in asm.items.values())
    out = recovery.resolve(fam, "undo", opts(fs))
    assert out.report.state == "complete" and out.marked == "rolled_back"
    assert names(fs) == before
    assert journal.read(jpath(fam)).final_state == "rolled_back"
    assert recovery.unresolved_families() == []


def test_running_batch_is_not_offered():
    fs = fake(["a"])
    plan = plan_fake(fs, pairs={"a": "b"})
    seen = []

    def hook(*a):
        seen.append(recovery.unresolved_families())
    fs.before_rename = hook
    assert run_fake(fs, plan).state == "complete"
    assert seen == [[]]


def test_no_plan_end_is_abandoned_and_never_blocks():
    fs = fake(["a"])
    plan = plan_fake(fs, pairs={"a": "b"})
    assert run_fake(fs, plan).state == "complete"
    p = journal.journal_path(plan.batch_id)
    raw = open(p, "rb").read()
    open(p, "wb").write(raw[:raw.index(b'"t":"plan_end"')].rsplit(b"\n", 1)[0] + b"\n")
    assert recovery.unresolved_families(include_set_aside=False) == []
    fam = only_family()
    assert recovery.assess(fam, opts(fs)).classification == "abandoned"
    assert recovery.mark_abandoned_trivial() == [plan.batch_id]
    assert recovery.unresolved_families() == []


def test_corrupt_plan_section_is_unrecoverable_and_blocks_until_set_aside():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, pairs={"a": "b", "b": "a"})
    assert crash(fs, plan, Fault("before_rename", "crash", op=2))
    p = journal.journal_path(plan.batch_id)
    raw = bytearray(open(p, "rb").read())
    i = raw.index(b'"t":"item"')
    raw[i + 12] ^= 0x01
    open(p, "wb").write(bytes(raw))
    fam = only_family()
    asm = recovery.assess(fam, opts(fs))
    assert asm.classification == "unrecoverable" and "batch-name-edit-tmp-" in asm.reasons[0]
    assert recovery.unresolved_families(include_set_aside=False)
    with pytest.raises(recovery.RecoveryError):
        recovery.resolve(fam, "undo", opts(fs))
    recovery.resolve(fam, "set_aside", opts(fs))
    assert recovery.unresolved_families(include_set_aside=False) == []
    assert [f.batch_id for f in recovery.unresolved_families()] == [plan.batch_id]   # still listed


# --- journal damage -----------------------------------------------------------------------------


@pytest.mark.parametrize("batch", ["chain", "folder_with_children", "mixed", "swap", "hardlink_chain",
                                   "weak_lookalike_swap", "weak_chain"])
def test_op_log_truncated_at_every_byte_offset(batch):
    """A crash at op k, then the journal cut at every offset a power cut could leave (beyond what
    was synced). Every result must be recoverable both ways without loss."""
    base = os.environ["XDG_STATE_HOME"]
    fs0, plan0 = make_batch(batch)
    n = len(plan0.steps)
    checked = 0
    for k in range(1, n + 1):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(dir=base)
        fs, plan = make_batch(batch)
        b_names, b_inodes = names(fs), inodes(fs)
        if not crash(fs, plan, Fault("after_ok", "crash", op=k)):
            continue
        p = journal.journal_path(plan.batch_id)
        full = open(p, "rb").read()
        lo = journal.DURABLE[p]
        for cut in range(lo, len(full) + 1):
            open(p, "wb").write(full[:cut])
            fam = only_family()
            asm = recovery.assess(fam, opts(fs))
            assert asm.classification in ("consistent", "done", "untouched"), (batch, k, cut, asm.reasons)
            for p_ in asm.items.values():
                assert p_.found
            checked += 1
        open(p, "wb").write(full)
        recovery.resolve(only_family(), "undo", opts(fs))
        assert names(fs) == b_names and inodes(fs) == b_inodes
    assert checked


def _corrupt_op_record(p):
    raw = bytearray(open(p, "rb").read())
    i = raw.index(b'"t":"op"')
    raw[i + 2] = ord("x")       # "t":"xp": CRC mismatch on a line that is not the last
    open(p, "wb").write(bytes(raw))


def test_corrupt_op_log_with_only_fast_items_is_recovered_by_identity():
    fs = fake(["1", "2", "3", "p"])
    before = names(fs)
    plan = plan_fake(fs, pairs={"1": "2", "2": "3", "3": "4", "p": "q"})
    assert all(not s.strict for s in plan.steps)
    assert crash(fs, plan, Fault("after_ok", "crash", op=3))
    _corrupt_op_record(journal.journal_path(plan.batch_id))
    fam = only_family()
    assert fam.root.log_damaged
    asm = recovery.assess(fam, opts(fs))
    assert asm.classification == "consistent"
    recovery.resolve(fam, "undo", opts(fs))
    assert names(fs) == before


def test_corrupt_op_log_with_weak_items_is_inconsistent_and_touches_nothing():
    fs = fake(["a", "b"], weak=True)
    plan = plan_fake(fs, pairs={"a": "b", "b": "a"})
    assert crash(fs, plan, Fault("after_ok", "crash", op=2))
    _corrupt_op_record(journal.journal_path(plan.batch_id))
    fam = only_family()
    snap = names(fs)
    asm = recovery.assess(fam, opts(fs))
    assert asm.classification == "inconsistent"
    assert "cannot be told apart" in " ".join(asm.reasons)
    with pytest.raises(recovery.RecoveryError):
        recovery.resolve(fam, "undo", opts(fs))
    assert names(fs) == snap


# --- outside changes ------------------------------------------------------------------------------


def test_stranger_at_an_old_name_blocks_undo_then_restore_safe():
    fs = fake(["a", "b", "x"])
    plan = plan_fake(fs, pairs={"a": "a2", "b": "b2", "x": "x2"})
    assert crash(fs, plan, Fault("after_ok", "crash", op=3))   # all renamed, state not written
    fs.make_file(b"/t/a", content=b"stranger")               # someone made a new "a"
    fam = only_family()
    asm = recovery.assess(fam, opts(fs))
    assert asm.classification == "done" and not asm.can_undo
    assert set(asm.blocked_back) == {0} and not asm.blocked_forward
    assert asm.restorable == [1, 2]
    with pytest.raises(recovery.RecoveryError):
        recovery.resolve(fam, "undo", opts(fs))
    out = recovery.resolve(fam, "restore_safe", opts(fs))
    assert out.report.state == "complete" and out.marked is None
    assert set(names(fs)) == {b"/t/a", b"/t/a2", b"/t/b", b"/t/x"}
    assert content(fs, b"/t/a") == b"stranger"
    assert recovery.unresolved_families()          # a2 is still out of place: not resolved
    recovery.resolve(only_family(), "set_aside", opts(fs))
    assert recovery.unresolved_families(include_set_aside=False) == []


def test_restore_safe_never_does_half_a_swap():
    fs = fake(["a", "b", "c"])
    plan = plan_fake(fs, pairs={"a": "b", "b": "a", "c": "c2"})
    assert crash(fs, plan, Fault("after_ok", "crash", op=4))    # swap + c done; no state
    fs.make_file(b"/t/c", content=b"stranger")
    asm = recovery.assess(only_family(), opts(fs))
    assert asm.restorable == [0, 1]                               # the swap as a whole, not c


def test_missing_item_is_reported_not_guessed():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, pairs={"a": "a2", "b": "b2"})
    assert crash(fs, plan, Fault("after_ok", "crash", op=1))
    fs.rename_noreplace(fs.open_dir(b"/t"), b"a2", b"elsewhere")   # the user moved it
    asm = recovery.assess(only_family(), opts(fs))
    assert asm.classification == "inconsistent"
    assert not asm.items[0].found and asm.items[1].found
    assert asm.restorable == []          # b is at its old name already; a cannot be placed


def test_wrong_volume_is_detected():
    fs = fake(["a"])
    plan = plan_fake(fs, pairs={"a": "b"})
    assert crash(fs, plan, Fault("after_ok", "crash", op=1))
    asm = recovery.assess(only_family(), opts(fs, volume_check=lambda fd, v: "a different drive is mounted here"))
    assert asm.classification == "volume_missing" and "set the batch aside" in asm.reasons[-1]
    with pytest.raises(recovery.RecoveryError):
        recovery.resolve(only_family(), "undo", opts(fs, volume_check=lambda fd, v: "a different drive"))


def test_remount_changes_device_numbers_and_recovery_still_works():
    fs = fake(["d/x", "d/y", "a"])
    before, b_inodes = names(fs), inodes(fs)
    plan = plan_fake(fs, steps=[("add", {"suffix": "_R"})])
    assert crash(fs, plan, Fault("after_ok", "crash", op=2))
    fs.remount()
    fam = only_family()
    assert recovery.assess(fam, opts(fs)).classification == "consistent"
    recovery.resolve(fam, "undo", opts(fs))
    assert names(fs) == before and inodes(fs) == b_inodes


def test_weak_remount_renumbers_inodes_and_the_log_still_places_items():
    fs = fake(["a", "b"], weak=True)
    before = {p: content(fs, p) for p in names(fs)}
    plan = plan_fake(fs, pairs={"a": "b", "b": "a"})
    assert crash(fs, plan, Fault("after_ok", "crash", op=2))
    fs.remount()
    recovery.resolve(only_family(), "undo", opts(fs))
    assert {p: content(fs, p) for p in names(fs)} == before


def test_directory_at_its_temp_name_with_children():
    fs = fake(["dA/f", "dB/g"])
    from batch_name_edit.engine.fakefs import snapshot_of
    from exec_helpers import plan_from
    snap = snapshot_of(fs, b"/t", recursive=False)
    plan = plan_from(snap, pairs={"dA": "dB", "dB": "dA"})
    b_inodes = inodes(fs)
    assert crash(fs, plan, Fault("after_ok", "crash", op=1))
    assert any(b"batch-name-edit-tmp-" in p and p.endswith(b"/f") for p in names(fs))
    recovery.resolve(only_family(), "finish", opts(fs))
    assert inodes(fs) == b_inodes
    assert content(fs, b"/t/dB/f") == b"/t/dA/f" and content(fs, b"/t/dA/g") == b"/t/dB/g"


# --- blocking, unfinished state record ---------------------------------------------------------------


def test_unresolved_batch_blocks_new_batches_until_set_aside():
    fs = fake(["a", "b", "c"])
    assert crash(fs, plan_fake(fs, pairs={"a": "a2"}), Fault("after_ok", "crash", op=1))
    plan2 = plan_fake(fs, pairs={"b": "b2"})
    rep = execute(plan2, opts(fs, refuse_if_unresolved=True))
    assert rep.state == "blocked" and rep.exit_code == 5 and b"/t/b" in names(fs)
    recovery.resolve(only_family(), "set_aside", opts(fs))
    assert execute(plan2, opts(fs, refuse_if_unresolved=True)).state == "complete"


def test_final_state_write_failure_is_classified_done_and_finish_marks_it():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, pairs={"a": "b", "b": "a"})
    faults.install([Fault("before_state", "errno:ENOSPC")])
    rep = run_fake(fs, plan)
    faults.clear()
    assert rep.state == "complete" and rep.journal_unfinished
    fam = only_family()
    asm = recovery.assess(fam, opts(fs))
    assert asm.classification == "done" and asm.can_undo
    out = recovery.resolve(fam, "finish", opts(fs))
    assert out.report is None and out.marked == "complete"
    assert recovery.unresolved_families() == []


def test_crash_during_rollback_is_one_family():
    fs = fake(["a", "b", "c", "1", "2", "p"])
    before, b_inodes = names(fs), inodes(fs)
    plan = plan_fake(fs, pairs={"a": "b", "b": "c", "c": "a", "1": "2", "2": "3", "p": "q"})
    n = len(plan.steps)
    assert crash(fs, plan, Fault("before_rename", "errno:EIO", op=n), Fault("after_ok", "crash", op=2, phase="rollback"))
    fam = only_family()
    assert [m.kind for m in fam.members] == ["rename", "rollback"]
    recovery.resolve(fam, "undo", opts(fs))
    assert names(fs) == before and inodes(fs) == b_inodes
    assert journal.read(fam.members[1].path).final_state == "superseded"


def test_resolve_refuses_a_resolved_batch():
    fs = fake(["a"])
    assert crash(fs, plan_fake(fs, pairs={"a": "b"}), Fault("after_ok", "crash", op=1))
    fam = only_family()
    recovery.resolve(fam, "finish", opts(fs))
    with pytest.raises(recovery.RecoveryError):
        recovery.resolve(fam, "undo", opts(fs))


# --- real folders, real SIGKILL --------------------------------------------------------------------

_CHILD = """
import os, sys
from batch_name_edit.engine import faults
from batch_name_edit.engine.executor import execute
sys.path.insert(0, {tests!r})
from exec_helpers import plan_real
faults.load_from_env()
plan = plan_real({root!r}, pairs={{"a": "b", "b": "c", "c": "a", "sub": "SUB", "p": "q"}})
execute(plan)
"""


@pytest.mark.parametrize("fault", ["after_op_sync@2=kill", "after_rename@3=kill", "after_ok@4=kill",
                                   "before_rename@5=kill", "before_state=kill"])
@pytest.mark.parametrize("action", ["undo", "finish"])
def test_real_sigkill_then_recover(realdir, fault, action):
    import subprocess
    import sys
    from conftest import ROOT
    from exec_helpers import real_tree
    for n in ("a", "b", "c", "p"):
        (realdir / n).write_bytes(n.encode())
    (realdir / "sub").mkdir()
    (realdir / "sub" / "x").write_bytes(b"x")
    before = real_tree(realdir)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), BNE_TESTING="1", BNE_FAULT=fault)
    code = _CHILD.format(tests=str(ROOT / "tests"), root=str(realdir))
    p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode == -9, p.stderr                    # SIGKILL
    fam = only_family()
    asm = recovery.assess(fam)
    assert asm.classification in ("consistent", "done", "untouched"), asm.reasons
    if asm.classification == "untouched":
        action = "abandon"
    recovery.resolve(fam, action)
    after = real_tree(realdir)
    assert sorted(v for v in after.values()) == sorted(v for v in before.values())   # same inodes and bytes
    if action in ("undo", "abandon"):
        assert after == before
    else:
        assert set(after) == {b"a", b"b", b"c", b"SUB", b"SUB/x", b"q"}
        assert after[b"b"] == before[b"a"] and after[b"q"] == before[b"p"]
    assert recovery.unresolved_families() == []


def test_interrupted_recovery_attempt_is_superseded_when_a_later_one_succeeds():
    fs = fake(["a", "b", "c"])
    before = names(fs)
    assert crash(fs, plan_fake(fs, [("add", {"prefix": "x"})]), Fault("after_ok", "crash", op=2))
    fam = only_family()
    faults.install([Fault("after_ok", "sigint", op=1, phase="rollback")])
    try:
        recovery.resolve(fam, "undo", opts(fs, handle_signals=True))
    finally:
        faults.clear()
    fam = only_family()
    assert [m.state for m in fam.members][1:] == ["interrupted"]
    recovery.resolve(fam, "undo", opts(fs))
    assert names(fs) == before
    assert recovery.unresolved_families() == []          # the interrupted attempt no longer blocks
    assert journal.read(fam.members[1].path).final_state == "superseded"


def test_marking_after_a_torn_last_line_is_not_lost():
    """M6 review F5a: recovery's state record must not fuse with a torn, newline-less tail."""
    fs = fake(["a", "b", "c"])
    before = names(fs)
    assert crash(fs, plan_fake(fs, [("add", {"prefix": "x"})]), Fault("after_ok", "crash", op=2))
    fam = only_family()
    with open(jpath(fam), "ab") as f:          # test code only: a torn final record
        f.write(b'{"t":"op","n":3,"s":3,"rev":fal')
    assert journal.read(jpath(fam)).torn_tail
    recovery.resolve(only_family(), "undo", opts(fs))
    assert names(fs) == before
    assert recovery.unresolved_families() == []              # one recover is enough
    jd = journal.read(jpath(fam))
    assert jd.final_state == "rolled_back" and jd.corrupt_line is None and jd.torn_tail


def test_unreadable_journal_is_reported():
    """§5.10: a journal whose header cannot be read is listed, not silently dropped. It cannot
    block: without a complete plan section no rename can have run (I3)."""
    fs = fake(["a"])
    run_fake(fs, plan_fake(fs, pairs={"a": "b"}))
    bad = os.path.join(journal.journal_dir(), b"00000000-dead-beef-0000-000000000000.jsonl")
    with open(bad, "wb") as f:                     # test code only
        f.write(b"\x00garbage")
    assert recovery.unreadable_journals() == [bad]
    assert recovery.unresolved_families() == []


def test_a_parent_batch_id_does_not_bypass_the_block():
    """M6 review N5: only recovery itself (which turns the check off) may run past an
    unresolved batch, never a plan that merely names it as its parent."""
    import dataclasses
    from batch_name_edit.engine.planner import make_plan
    fs = fake(["a", "x"])
    assert crash(fs, plan_fake(fs, pairs={"a": "a2"}), Fault("after_ok", "crash", op=1))
    fam = only_family()
    p = plan_fake(fs, pairs={"x": "x2"})
    p = make_plan(p.batch_id, "undo", fam.batch_id, None, p.volumes, p.dirs, p.items, p.steps, p.uses_dir_count)
    rep = execute(p, opts(fs, refuse_if_unresolved=True))
    assert rep.state == "blocked" and b"/t/x" in names(fs)
