"""Executor behaviour (PLAN §5.6-5.11) on FakeFS and on real filesystems."""
import errno
import os

import pytest

from batch_name_edit.engine import fakefs, faults, journal
from batch_name_edit.engine.executor import ExecOptions, execute
from batch_name_edit.engine.faults import Fault
from exec_helpers import (fake, inodes, names, plan_fake, plan_real, real_tree, report_matches_disk,
                          run_fake)


@pytest.fixture(autouse=True)
def state_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    faults.clear()
    yield
    faults.clear()


SWAP = {"a.txt": "b.txt", "b.txt": "a.txt"}
CYCLE3 = {"a": "b", "b": "c", "c": "a"}


# --- success ---------------------------------------------------------------------------------

def test_simple_success_and_journal_shape():
    fs = fake(["a.txt", "b.txt"])
    plan = plan_fake(fs, [("add", {"prefix": "x_"})])
    rep = run_fake(fs, plan)
    assert rep.state == "complete" and rep.exit_code == 0
    assert set(names(fs)) == {b"/t/x_a.txt", b"/t/x_b.txt"}
    jd = journal.read(rep.journal_path)
    assert jd.plan_complete and jd.final_state == "complete"
    assert [r["t"] for r in jd.records][:1] == ["header"]
    assert len(jd.of("op")) == 2 and len(jd.of("ok")) == 2
    assert os.stat(rep.journal_path).st_mode & 0o777 == 0o600


@pytest.mark.parametrize("pairs", [SWAP, CYCLE3])
def test_swaps_and_cycles(pairs):
    fs = fake(list(pairs))
    before = inodes(fs)
    rep = run_fake(fs, plan_fake(fs, pairs=pairs))
    assert rep.state == "complete" and inodes(fs) == before
    for old, new in pairs.items():
        assert fs.tree(b"/t")[b"/t/" + new.encode()][2] == b"/t/" + old.encode()


def test_case_only_on_folding_fs():
    fs = fake(["Photo.JPG"], fold=fakefs.lower_fold)
    rep = run_fake(fs, plan_fake(fs, [("extension", {"mode": "lower"})]))
    assert rep.state == "complete" and set(names(fs)) == {b"/t/Photo.jpg"}


def test_nested_folders():
    fs = fake(["dirA/x.txt", "dirA/inner/y.txt", "top.txt"])
    before = inodes(fs)
    rep = run_fake(fs, plan_fake(fs, [("add", {"suffix": "_R"})]))
    assert rep.state == "complete" and inodes(fs) == before
    assert b"/t/dirA_R/inner_R/y_R.txt" in names(fs)


def test_batch_id_never_runs_twice():
    fs = fake(["a"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    run_fake(fs, plan)
    rep = run_fake(fs, plan)
    assert rep.state == "refused"       # pre-flight: items moved; and the journal exists anyway


# --- pre-flight (stale list) -------------------------------------------------------------------

def _mut_delete(fs):
    d = fs._walk(b"/t"); del d.children[b"a"]


def _mut_new_inode(fs):
    d = fs._walk(b"/t"); del d.children[b"a"]; fs.make_file(b"/t/a", content=b"/t/a")


def _mut_dir(fs):
    d = fs._walk(b"/t"); del d.children[b"a"]; fs.make_dir(b"/t/a")


def _mut_touch(fs):
    fs.nodes[fs._walk(b"/t").children[b"a"]].mtime_ns += 1


def _mut_append(fs):
    fs.nodes[fs._walk(b"/t").children[b"a"]].size += 1


def _mut_swap(fs):
    d = fs._walk(b"/t"); d.children[b"a"], d.children[b"b"] = d.children[b"b"], d.children[b"a"]


def _mut_stranger_target(fs):
    fs.make_file(b"/t/xa", content=b"stranger")


def _mut_parent_symlink(fs):
    root = fs._walk(b"/")
    ino = root.children.pop(b"t")
    root.children[b"t-real"] = ino
    fs.symlink(b"/t", b"t-real")


def _mut_temp_taken(fs):
    pass  # handled in its own test


@pytest.mark.parametrize("mutate", [_mut_delete, _mut_new_inode, _mut_dir, _mut_touch, _mut_append, _mut_swap,
                                    _mut_stranger_target, _mut_parent_symlink])
def test_preflight_refuses_stale_list_and_touches_nothing(mutate):
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    mutate(fs)
    before = names(fs)
    rep = run_fake(fs, plan)
    assert rep.state == "refused" and rep.exit_code == 2 and rep.refused
    assert names(fs) == before and rep.journal_path is None


def test_preflight_symlink_retargeted():
    fs = fake(["t1", "t2"])
    fs.symlink(b"/t/l", b"t1"); fs.sync_all()
    plan = plan_fake(fs, [("add", {"prefix": "x"})], select=[0])
    assert plan.items[0].old == b"l"
    d = fs._walk(b"/t"); fs.nodes[d.children[b"l"]].target = b"t2"
    assert run_fake(fs, plan).state == "refused"


def test_preflight_dir_count_when_count_tag_used():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"suffix": "_<count>"})])
    fs.make_file(b"/t/new", content=b"")
    rep = run_fake(fs, plan)
    assert rep.state == "refused" and "number of items changed" in rep.refused[0][1]


def test_preflight_temp_name_in_use():
    fs = fake(["a.txt", "b.txt"])
    plan = plan_fake(fs, pairs=SWAP)
    tmp = next(s.to for s in plan.steps if s.kind == "to_temp")
    fs.make_file(b"/t/" + tmp, content=b"x")
    rep = run_fake(fs, plan)
    assert rep.state == "refused" and "temporary name" in rep.refused[0][1]


def test_preflight_volume_check():
    fs = fake(["a"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    rep = execute(plan, ExecOptions(ops=fs, volume_check=lambda fd, v: "a different drive is mounted here"))
    assert rep.state == "refused" and "different drive" in rep.refused[0][1]


# --- failures ----------------------------------------------------------------------------------

def _inject_rename_errno(fs, at_call, code):
    calls = [0]

    def inj(op, args):
        if op == "rename":
            calls[0] += 1
            if calls[0] == at_call:
                return code
        return None
    fs.inject = inj


@pytest.mark.parametrize("at", [1, 2, 3, 4])
def test_errno_mid_cycle_unwinds_then_rolls_back(at):
    fs = fake(list(CYCLE3) + ["z"])
    plan = plan_fake(fs, pairs={**CYCLE3, "z": "zz"})
    before = names(fs)
    _inject_rename_errno(fs, at, errno.EIO)
    rep = run_fake(fs, plan)
    assert rep.state == "rolled_back" and rep.exit_code == 3
    assert names(fs) == before
    report_matches_disk(fs, plan, rep)
    assert not any(b"batch-name-edit-tmp" in p for p in names(fs))


@pytest.mark.parametrize("at", [1, 2, 3, 4, 5])
def test_stop_policy_keeps_whole_cycles_only(at):
    fs = fake(list(CYCLE3) + ["z"])
    plan = plan_fake(fs, pairs={**CYCLE3, "z": "zz"})
    before = inodes(fs)
    _inject_rename_errno(fs, at, errno.EACCES)
    rep = run_fake(fs, plan, on_error="stop")
    assert rep.state in ("stopped", "complete")
    assert inodes(fs) == before
    cyc = {rep.items[it.i].at == it.new for it in plan.items if it.old in (b"a", b"b", b"c")}
    assert len(cyc) == 1, "a cycle must be all done or all undone"
    assert not any(b"batch-name-edit-tmp" in p for p in names(fs))
    report_matches_disk(fs, plan, rep)


def test_eexist_from_a_stranger_mid_run_never_overwrites():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])

    def adversary(f, dirfd, old, new):
        if new == b"xb" and b"xb" not in f._walk(b"/t").children:
            f.make_file(b"/t/xb", content=b"STRANGER")
    fs.before_rename = adversary
    rep = run_fake(fs, plan)
    assert rep.state == "rolled_back"
    t = fs.tree(b"/t")
    assert t[b"/t/xb"][2] == b"STRANGER" and t[b"/t/a"][2] == b"/t/a" and t[b"/t/b"][2] == b"/t/b"


def test_wrong_file_after_rename_is_left_alone_and_reported():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    swapped = [False]

    def swap_in(f, dirfd, old, new):
        if old == b"b" and not swapped[0]:      # replace b by a different file just before its rename
            swapped[0] = True
            d = f._walk(b"/t"); del d.children[b"b"]; f.make_file(b"/t/b", content=b"OTHER", mtime_ns=1)
    fs.before_rename = swap_in
    rep = run_fake(fs, plan)
    t = fs.tree(b"/t")
    # either caught by the identity check before the rename, or after it: never moved back blindly
    assert any(c == b"OTHER" for _, (_, _, c) in t.items())
    # the stranger was moved and our b is gone: the disk is not what it was, so never "rolled_back"
    assert rep.state == "rollback_incomplete" and rep.exit_code == 4
    assert t[b"/t/a"][2] == b"/t/a"


def test_name_altering_filesystem_detected_byte_exactly():
    fs = fake(["a"], strip_trailing_dot=True)
    # pretend the folder follows POSIX rules (an unknown name-altering fs): validation would allow "b."
    snap = fakefs.snapshot_of(fs, b"/t", fstype="tmpfs")
    import dataclasses
    from batch_name_edit.engine.model import NameRules, CaseRule
    d = dataclasses.replace(snap.dirs[0], name_rules=NameRules.POSIX, key_rule=CaseRule.SENSITIVE,
                            case_rule=CaseRule.SENSITIVE,
                            volume=dataclasses.replace(snap.dirs[0].volume, name_rules=NameRules.POSIX))
    snap = dataclasses.replace(snap, dirs=(d,))
    from exec_helpers import plan_from
    plan = plan_from(snap, [("name", {"mode": "fixed", "text": "b."})])
    rep = run_fake(fs, plan)
    assert rep.state == "rolled_back" and "stored" in rep.failure.text
    assert set(names(fs)) == {b"/t/a"}


def test_unwind_failure_is_reported_and_strangers_survive():
    fs = fake(list(CYCLE3))
    plan = plan_fake(fs, pairs=CYCLE3)
    calls = [0]

    def inj(op, args):
        if op == "rename":
            calls[0] += 1
            if calls[0] == 3:
                return errno.EIO      # third forward rename fails -> unwind starts
        return None
    fs.inject = inj

    def adversary(f, dirfd, old, new):
        if calls[0] >= 3 and new == b"c" and b"c" not in f._walk(b"/t").children:
            f.make_file(b"/t/c", content=b"STRANGER")
    fs.before_rename = adversary
    rep = run_fake(fs, plan)
    t = fs.tree(b"/t")
    assert t[b"/t/c"][2] == b"STRANGER"
    assert rep.state == "rollback_incomplete" and rep.unwind_failed
    contents = sorted(c for _, (_, _, c) in t.items())
    assert contents == sorted([b"/t/a", b"/t/b", b"/t/c", b"STRANGER"])
    report_matches_disk(fs, plan, rep)


# --- decisions, cancel, signals ----------------------------------------------------------------

def test_decide_retry_then_success():
    fs = fake(list(CYCLE3))
    plan = plan_fake(fs, pairs=CYCLE3)
    _inject_rename_errno(fs, 2, errno.EBUSY)
    asked = []
    rep = run_fake(fs, plan, decide=lambda f: asked.append(f.text) or "retry")
    assert rep.state == "complete" and len(asked) == 1


def test_decide_stop_and_control_channel_lost():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    _inject_rename_errno(fs, 2, errno.EIO)
    rep = run_fake(fs, plan, decide=lambda f: "stop")
    assert rep.state == "stopped" and rep.exit_code == 4
    fs2 = fake(["a", "b"])
    plan2 = plan_fake(fs2, [("add", {"prefix": "x"})])
    _inject_rename_errno(fs2, 2, errno.EIO)

    def lost(f):
        raise EOFError
    rep = run_fake(fs2, plan2, decide=lost)
    assert rep.state == "rolled_back" and set(names(fs2)) == {b"/t/a", b"/t/b"}


def test_cancel_stops_after_unwinding():
    fs = fake(list(CYCLE3))
    plan = plan_fake(fs, pairs=CYCLE3)
    n = [0]
    rep = run_fake(fs, plan, cancel=lambda: (n.__setitem__(0, n[0] + 1) or n[0] > 2), on_error="stop")
    assert rep.state == "stopped" and set(names(fs)) == {b"/t/a", b"/t/b", b"/t/c"}
    assert all(r.status == "NOT_ATTEMPTED" or r.status == "ROLLED_BACK" for r in rep.items.values())


def test_sigint_interrupts_without_rollback():
    fs = fake(["a", "b", "c"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    faults.install([Fault("after_ok", "sigint", op=1)])
    rep = run_fake(fs, plan, handle_signals=True)
    assert rep.state == "interrupted" and rep.exit_code == 4
    assert sum(r.status == "RENAMED" for r in rep.items.values()) == 1


# --- journal full ------------------------------------------------------------------------------

def test_enospc_on_any_record_write_never_leads_to_a_rename():
    probe = fake(list(CYCLE3) + ["z"])
    pl = plan_fake(probe, pairs={**CYCLE3, "z": "zz"})
    rep = run_fake(probe, pl)
    total_writes = len(journal.read(rep.journal_path).records)
    for k in range(2, total_writes + 3):
        faults.clear()
        fs = fake(list(CYCLE3) + ["z"])
        plan = plan_fake(fs, pairs={**CYCLE3, "z": "zz"})
        before = inodes(fs)
        renames = []
        fs.before_rename = lambda f, d, o, n: renames.append((o, n))
        faults.install([Fault("journal_write", "errno:ENOSPC", op=k)])
        rep = run_fake(fs, plan)
        assert inodes(fs) == before
        ops = []
        for p in filter(None, [rep.journal_path, rep.rollback_journal_path]):
            ops += journal.read(p).of("op")
        assert len(renames) <= len(ops), f"write {k}: a rename happened without its op record"
        report_matches_disk(fs, plan, rep)


def _delete_journal_at(monkeypatch, plan, at, how="unlink"):
    """Delete (or replace) the batch's journal just before the forward op ``at`` is recorded."""
    orig, gone = faults.point, []

    def point(name, op=None, phase="forward"):
        if name == "before_op_write" and op == at and phase == "forward" and not gone:
            p = journal.journal_path(plan.batch_id)
            if how == "unlink":
                os.unlink(p)
            else:                       # moved away and a look-alike put in its place
                os.rename(p, p + b".moved")
                with open(p, "wb") as f:
                    f.write(b"")
            gone.append(op)
        return orig(name, op, phase)
    monkeypatch.setattr(faults, "point", point)
    return gone


@pytest.mark.parametrize("how", ["unlink", "replace"])
@pytest.mark.parametrize("at", [1, 2, 3, 4])
def test_deleted_journal_refuses_every_later_forward_rename(monkeypatch, at, how):
    fs = fake(list(CYCLE3) + ["z"])
    plan = plan_fake(fs, pairs={**CYCLE3, "z": "zz"})
    before, before_names = inodes(fs), names(fs)
    renames = []
    fs.before_rename = lambda f, d, o, n: renames.append((o, n))
    gone = _delete_journal_at(monkeypatch, plan, at, how)
    rep = run_fake(fs, plan, on_error="stop")
    assert gone == [at]
    # the op that found the journal gone, and every forward op after it, never renamed;
    # a cycle that was half done was put back (unwind), so no temp name is left behind
    assert rep.state == "stopped" and rep.exit_code == 4
    assert rep.failure is not None and "journal" in rep.failure.text
    assert rep.failure.retryable is False
    assert inodes(fs) == before
    assert not any(n.startswith(b"/t/.bne") or b".bne-" in n for n in names(fs))
    report_matches_disk(fs, plan, rep)
    assert rep.journal_lost
    if at == 1:
        # op 1 passed its check before the delete; op 2 is refused and op 1 is put back
        assert len(renames) == 2 and renames[1] == renames[0][::-1] and names(fs) == before_names


@pytest.mark.parametrize("at", [1, 3])
def test_deleted_journal_with_rollback_puts_everything_back(monkeypatch, at):
    fs = fake(list(CYCLE3) + ["z"])
    plan = plan_fake(fs, pairs={**CYCLE3, "z": "zz"})
    before = names(fs)
    _delete_journal_at(monkeypatch, plan, at)
    rep = run_fake(fs, plan)
    assert names(fs) == before
    assert rep.exit_code != 0
    assert rep.journal_lost


def test_journal_lost_is_not_reported_for_a_normal_run():
    fs = fake(list(CYCLE3))
    rep = run_fake(fs, plan_fake(fs, pairs=CYCLE3))
    assert rep.state == "complete" and not rep.journal_lost


# --- real filesystems --------------------------------------------------------------------------

@pytest.mark.realfs
def test_real_cycle_and_rollback(realdir):
    for n in ("a", "b", "c", "keep"):
        (realdir / n).write_bytes(n.encode())
    before = real_tree(realdir)
    rep = execute(plan_real(realdir, pairs=CYCLE3))
    assert rep.state == "complete" and (realdir / "b").read_bytes() == b"a"
    faults.install([Fault("before_rename", "errno:EIO", op=3)])
    rep = execute(plan_real(realdir, pairs={"b": "a", "c": "b", "a": "c"}))
    assert rep.state == "rolled_back"
    assert (realdir / "b").read_bytes() == b"a"     # still the state after the first batch
    assert set(real_tree(realdir)) == set(before)


@pytest.mark.realfs
def test_real_nested_and_preflight(realdir):
    (realdir / "d" / "inner").mkdir(parents=True)
    (realdir / "d" / "inner" / "f").write_bytes(b"f")
    plan = plan_real(realdir, [("add", {"suffix": "_R"})], recursive=True)
    (realdir / "d" / "inner" / "f").write_bytes(b"changed!")    # size changes: stale
    rep = execute(plan)
    assert rep.state == "refused"
    plan = plan_real(realdir, [("add", {"suffix": "_R"})], recursive=True)
    rep = execute(plan)
    assert rep.state == "complete" and (realdir / "d_R" / "inner_R" / "f_R").read_bytes() == b"changed!"


@pytest.mark.realfs
def test_real_exec_lock(realdir):
    from batch_name_edit.engine.locks import LockBusy, exec_lock
    (realdir / "a").write_bytes(b"")
    plan = plan_real(realdir, [("add", {"prefix": "x"})])
    with exec_lock():
        with pytest.raises(LockBusy):
            execute(plan)
    assert (realdir / "a").exists()


@pytest.mark.realfs
def test_real_adversary_takes_target_and_old_names_mid_run(realdir):
    """P6 on a real filesystem: strangers created at a target and at a vacated old name survive."""
    from batch_name_edit.engine.sysops import RealOps, rename_noreplace
    for n in ("a", "b", "c", "d"):
        (realdir / n).write_bytes(n.encode())
    plan = plan_real(realdir, pairs={"a": "b", "b": "c", "c": "a", "d": "e"})
    root = os.fsencode(os.path.realpath(str(realdir)))
    calls = [0]

    class Adversary(RealOps):
        @staticmethod
        def rename_noreplace(dirfd, old, new):
            calls[0] += 1
            if calls[0] == 3:      # mid-cycle: take the name the cycle needs next, and a free target
                for name in (new, b"e"):
                    p = os.path.join(root, name)
                    if not os.path.lexists(p):
                        with open(p, "xb") as f:
                            f.write(b"STRANGER " + name)
            return rename_noreplace(dirfd, old, new)
    rep = execute(plan, ExecOptions(ops=Adversary()))
    got = {n: (realdir / n).read_bytes() for n in os.listdir(realdir)}
    strangers = {n: c for n, c in got.items() if c.startswith(b"STRANGER")}
    assert strangers and all(c == b"STRANGER " + n.encode() for n, c in strangers.items())
    ours = sorted(c for c in got.values() if not c.startswith(b"STRANGER"))
    assert ours == [b"a", b"b", b"c", b"d"]
    assert rep.state in ("rolled_back", "rollback_incomplete")


# --- retry is offered only when repeating the step is sound (M6 review) --------------------------

def _altering_plan(fs, new=b"b."):
    import dataclasses
    from batch_name_edit.engine.model import NameRules, CaseRule
    from exec_helpers import plan_from
    snap = fakefs.snapshot_of(fs, b"/t", fstype="tmpfs")
    d = dataclasses.replace(snap.dirs[0], name_rules=NameRules.POSIX, key_rule=CaseRule.SENSITIVE,
                            case_rule=CaseRule.SENSITIVE,
                            volume=dataclasses.replace(snap.dirs[0].volume, name_rules=NameRules.POSIX))
    snap = dataclasses.replace(snap, dirs=(d,))
    sel = [k for k, e in enumerate(snap.entries) if e.name == b"a"]
    return plan_from(snap, [("name", {"mode": "fixed", "text": new.decode()})], select=sel)


def test_retry_after_a_failed_name_check_is_refused_never_marked_complete():
    fs = fake(["a"], strip_trailing_dot=True)
    seen = []
    rep = run_fake(fs, _altering_plan(fs), decide=lambda f: seen.append(f.retryable) or "retry")
    assert seen == [False]
    assert rep.state == "stopped" and rep.exit_code == 4


def test_retry_after_the_rename_took_effect_is_not_offered():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    faults.install([Fault("after_verify", "errno:EIO", op=1)])
    seen = []
    rep = run_fake(fs, plan, decide=lambda f: seen.append(f.retryable) or "retry")
    assert seen == [False]                          # asked once; the refused retry becomes "stop"
    assert rep.state == "stopped" and set(names(fs)) == {b"/t/xa", b"/t/b"}
    assert "internal" not in rep.failure.text


def test_retry_before_the_rename_is_still_offered():
    fs = fake(["a", "b"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    _inject_rename_errno(fs, 2, errno.EBUSY)
    seen = []
    rep = run_fake(fs, plan, decide=lambda f: seen.append(f.retryable) or "retry")
    assert seen == [True] and rep.state == "complete"


def test_altered_name_never_resolved_to_an_untouched_hard_link(monkeypatch):
    from batch_name_edit.engine import executor
    orig = executor._Runner._find_actual
    # look at the untouched link first (a set's order is otherwise arbitrary)
    monkeypatch.setattr(executor._Runner, "_find_actual",
                        lambda self, fd, it, ns: orig(self, fd, it, sorted(ns, key=lambda n: n != b"z_link")))
    fs = fake(["a"], strip_trailing_dot=True)
    fs.hardlink(b"/t/a", b"/t/z_link")              # same inode, not selected, must keep its name
    plan = _altering_plan(fs)
    rep = run_fake(fs, plan, on_error="rollback")
    assert rep.state in ("rolled_back", "rollback_incomplete")
    assert b"/t/z_link" in names(fs)


def test_rolled_back_is_only_written_once_the_rollback_is_durable():
    """M6 review F1: the filesystem may commit the forward renames on its own; a power cut
    after "rolled_back" is recorded must not find them still renamed."""
    from fault_batches import power_cut
    from batch_name_edit.engine import recovery
    fs = fake(["a", "b", "c"])
    before = names(fs)
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    calls = [0]

    def inj(op, args):
        if op == "rename":
            calls[0] += 1
            if calls[0] == 3:
                d = fs._walk(b"/t")
                d.durable = dict(d.children)      # the kernel flushed xa, xb by itself
                return errno.EIO
        return None
    fs.inject = inj
    rep = run_fake(fs, plan)
    assert rep.state == "rolled_back"
    fs.inject = None
    power_cut(fs)
    assert names(fs) == before or recovery.unresolved_families()


def test_no_final_state_when_a_folder_cannot_be_synced():
    from batch_name_edit.engine import recovery
    fs = fake(["a", "b", "c"])
    plan = plan_fake(fs, [("add", {"prefix": "x"})])
    calls = [0]

    def inj(op, args):
        if op == "rename":
            calls[0] += 1
            return errno.EIO if calls[0] == 3 else None
        return errno.EIO if op == "fsync_dir" else None
    fs.inject = inj
    rep = run_fake(fs, plan)
    fs.inject = None
    assert rep.journal_unfinished and journal.read(rep.journal_path).final_state is None
    assert len(recovery.unresolved_families()) == 1


@pytest.mark.parametrize("err", ["ENOSPC", "EIO"])
def test_journal_that_could_not_be_created_is_not_left_behind(err):
    fs = fake(list(CYCLE3))
    plan = plan_fake(fs, pairs=CYCLE3)
    faults.install([Fault("journal_write", f"errno:{err}", op=1)])
    rep = run_fake(fs, plan)
    assert rep.state == "refused" and rep.refused and names(fs) == names(fake(list(CYCLE3)))
    assert not os.path.exists(journal.journal_path(plan.batch_id))      # no half journal holds the disk
    faults.clear()
    assert run_fake(fs, plan).state == "complete"                        # the same plan can run once space is back


def test_existing_journal_is_never_discarded():
    fs = fake(list(CYCLE3))
    plan = plan_fake(fs, pairs=CYCLE3)
    assert run_fake(fs, plan).state == "complete"
    p = journal.journal_path(plan.batch_id)
    size = os.path.getsize(p)
    from batch_name_edit.engine import history
    assert history.discard_unstarted(plan.batch_id) is False
    assert run_fake(fs, plan).state == "refused"
    assert os.path.getsize(p) == size


def test_failed_rollback_journal_is_discarded_and_the_parent_records_why(monkeypatch):
    from batch_name_edit.engine.journal import Journal
    fs = fake(list(CYCLE3) + ["z"])
    plan = plan_fake(fs, pairs={**CYCLE3, "z": "zz"})
    real_create, made = Journal.create, []

    def create(p):
        made.append(p.batch_id)
        if len(made) == 2:                       # the rollback journal: disk full half way
            faults.install([Fault("journal_write", "errno:ENOSPC")])
        return real_create(p)
    monkeypatch.setattr(Journal, "create", staticmethod(create))
    faults.install([Fault("before_rename", "errno:EIO", op=5)])
    rep = run_fake(fs, plan)
    faults.clear()
    assert rep.state == "rollback_incomplete" and "rolling back was not possible" in rep.failure.text
    assert len(made) == 2 and not os.path.exists(journal.journal_path(made[1]))
    assert journal.read(rep.journal_path).final_state == "rollback_incomplete"


# --- a program writing to a file while it is renamed (PLAN §5.14) --------------------------------

class _Writer:
    """Appends numbered lines to an open file until stopped; keeps what it wrote."""

    def __init__(self, path):
        import threading
        self.fd = os.open(path, os.O_WRONLY | os.O_APPEND)
        self.written = b""
        self.stop = threading.Event()
        self.t = threading.Thread(target=self._loop, daemon=True)

    def write_once(self):
        line = b"line %d\n" % (len(self.written),)
        os.write(self.fd, line)
        self.written += line

    def _loop(self):
        while not self.stop.is_set():
            self.write_once()

    def start(self):
        self.write_once()           # at least one change before the caller goes on
        self.t.start()
        return self

    def finish(self):
        self.stop.set()
        self.t.join()
        os.close(self.fd)


def _content_by_inode(path):
    return {ino: c for ino, c in real_tree(path).values()}


@pytest.mark.realfs
def test_real_file_written_after_preview_is_stale_and_nothing_moves(realdir):
    for n in "abcdefgh":
        (realdir / n).write_bytes(n.encode())
    plan = plan_real(realdir, [("add", {"suffix": "_x"})])
    before = sorted(os.listdir(realdir))
    ino_h = os.stat(realdir / "h").st_ino
    w = _Writer(realdir / "h").start()
    try:
        rep = execute(plan)
    finally:
        w.finish()
    assert rep.state == "refused" and rep.exit_code == 2
    assert sorted(os.listdir(realdir)) == before
    assert _content_by_inode(realdir)[ino_h] == b"h" + w.written       # nothing the writer wrote is lost


@pytest.mark.realfs
@pytest.mark.parametrize("on_error", ["rollback", "stop"])
def test_real_writer_starting_mid_batch_is_never_moved_and_loses_nothing(realdir, monkeypatch, on_error):
    for n in "abcdefgh":
        (realdir / n).write_bytes(n.encode())
    plan = plan_real(realdir, [("add", {"suffix": "_x"})])
    ino_h = os.stat(realdir / "h").st_ino
    orig, box = faults.point, []

    def point(name, op=None, phase="forward"):
        if name == "after_rename" and op == 1 and phase == "forward" and not box:
            box.append(_Writer(realdir / "h").start())
        return orig(name, op, phase)
    monkeypatch.setattr(faults, "point", point)
    try:
        rep = execute(plan, ExecOptions(on_error=on_error))
    finally:
        for w in box:
            w.finish()
    assert box, "the writer never started"
    now = os.listdir(realdir)
    assert "h" in now and "h_x" not in now                         # the changing file stayed put
    assert not any("tmp" in n for n in now)
    assert _content_by_inode(realdir)[ino_h] == b"h" + box[0].written
    assert rep.failure is not None and "changed" in rep.failure.text
    if on_error == "rollback":
        assert rep.state == "rolled_back" and sorted(now) == list("abcdefgh")
    else:
        assert rep.state == "stopped" and len(now) == 8
