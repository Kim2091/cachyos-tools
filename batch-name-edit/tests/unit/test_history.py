"""History, undo / redo, retention (PLAN §5.15)."""
import os
import subprocess
import sys
import time

import pytest

from batch_name_edit.engine import faults, history, journal, recovery
from batch_name_edit.engine.executor import ExecOptions
from batch_name_edit.engine.faults import Fault, SimulatedCrash
from exec_helpers import fake, inodes, names, plan_fake, plan_real, real_tree, run_fake
from conftest import ROOT


@pytest.fixture(autouse=True)
def state_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    faults.clear()
    yield
    faults.clear()


def opts(fs, **kw):
    kw.setdefault("volume_check", lambda fd, v: None)
    return ExecOptions(ops=fs, **kw)


def content(fs, p):
    return fs.tree(b"/")[p][2]


def done(fs, **kw):
    plan = plan_fake(fs, **kw)
    rep = run_fake(fs, plan)
    assert rep.state == "complete"
    return plan.batch_id


def test_undo_redo_and_double_undo_refused():
    fs = fake(["a", "b", "c", "d/x"])
    before, b_inodes = names(fs), inodes(fs)
    bid = done(fs, pairs={"a": "b", "b": "c", "c": "a", "d": "e"})
    after = names(fs)
    rep = history.undo(bid, opts(fs))
    assert rep.state == "complete" and names(fs) == before and inodes(fs) == b_inodes
    with pytest.raises(history.UndoRefused, match="already undone"):
        history.undo(bid, opts(fs))
    uid = history.undone_by(bid, recovery.load_all())
    history.undo(uid, opts(fs))                     # redo
    assert names(fs) == after
    history.undo(bid, opts(fs))                     # the redo undid the undo: allowed again
    assert names(fs) == before and inodes(fs) == b_inodes


def test_entries_newest_first_with_links():
    fs = fake(["a"])
    bid = done(fs, pairs={"a": "b"})
    history.undo(bid, opts(fs))
    es = history.entries()
    assert [e.kind for e in es] == ["undo", "rename"]
    assert es[0].parent == bid and es[1].undone_by == es[0].batch_id
    assert es[1].state == "complete" and es[1].counts == {"RENAMED": 1}


def test_any_batch_can_be_undone_not_only_the_newest():
    fs = fake(["a", "x"])
    b1 = done(fs, pairs={"a": "a1"})
    done(fs, pairs={"x": "x1"})
    history.undo(b1, opts(fs))
    assert set(names(fs)) == {b"/t/a", b"/t/x1"}


def test_changed_item_refuses_whole_undo_then_only_matching():
    fs = fake(["a", "b", "c"])
    bid = done(fs, pairs={"a": "a2", "b": "b2", "c": "c2"})
    fs.nodes[fs.tree(b"/")[b"/t/b2"][1]].mtime_ns += 1          # someone edited b2
    chk = history.check_undo(bid, opts(fs))
    assert not chk.ok and set(chk.problems) == {1} and chk.matching == [0, 2]
    with pytest.raises(history.UndoRefused):
        history.undo(bid, opts(fs))
    assert set(names(fs)) == {b"/t/a2", b"/t/b2", b"/t/c2"}
    history.undo(bid, opts(fs), only_matching=True)
    assert set(names(fs)) == {b"/t/a", b"/t/b2", b"/t/c"}


def test_only_matching_never_undoes_half_a_swap():
    fs = fake(["a", "b", "c"])
    bid = done(fs, pairs={"a": "b", "b": "a", "c": "c2"})
    fs.nodes[fs.tree(b"/")[b"/t/a"][1]].mtime_ns += 1          # one half of the swap changed
    chk = history.check_undo(bid, opts(fs))
    assert chk.matching == [2]
    history.undo(bid, opts(fs), only_matching=True)
    assert set(names(fs)) == {b"/t/a", b"/t/b", b"/t/c"}
    assert content(fs, b"/t/a") == b"/t/b"                    # the swap stays as it was


def test_stranger_at_old_name_refuses():
    fs = fake(["a"])
    bid = done(fs, pairs={"a": "b"})
    fs.make_file(b"/t/a", content=b"new")
    chk = history.check_undo(bid, opts(fs))
    assert 0 in chk.problems and "in the way" in chk.problems[0]
    with pytest.raises(history.UndoRefused):
        history.undo(bid, opts(fs))
    assert content(fs, b"/t/a") == b"new"


def test_wrong_volume_refused():
    fs = fake(["a"])
    bid = done(fs, pairs={"a": "b"})
    with pytest.raises(history.UndoRefused, match="different drive"):
        history.undo(bid, opts(fs, volume_check=lambda fd, v: "a different drive is mounted at this place now"))


def test_weak_volume_needs_acknowledgement():
    fs = fake(["a", "b"], weak=True)
    bid = done(fs, pairs={"a": "b", "b": "a"})
    with pytest.raises(history.UndoRefused, match="acknowledgement"):
        history.undo(bid, opts(fs))
    history.undo(bid, opts(fs), acks={history.WEAK_ACK})
    assert content(fs, b"/t/a") == b"/t/a"


def test_weak_double_undo_of_lookalike_swap_is_refused():
    """The case 'already undone' exists for: identity alone would let it swap them again."""
    fs = fake(["a", "b"], weak=True)
    bid = done(fs, pairs={"a": "b", "b": "a"})
    history.undo(bid, opts(fs), acks={history.WEAK_ACK})
    with pytest.raises(history.UndoRefused, match="already undone"):
        history.undo(bid, opts(fs), acks={history.WEAK_ACK})
    assert content(fs, b"/t/a") == b"/t/a"


def test_undo_after_remount():
    fs = fake(["d/x", "d/y"])
    before, b_inodes = names(fs), inodes(fs)
    bid = done(fs, steps=[("add", {"suffix": "_R"})])
    fs.remount()
    history.undo(bid, opts(fs))
    assert names(fs) == before and inodes(fs) == b_inodes


def test_undo_nested_folders():
    fs = fake(["p/q/r/f", "p/g", "p/q/h"])
    before, b_inodes = names(fs), inodes(fs)
    bid = done(fs, steps=[("case", {"mode": "upper"})])
    assert b"/t/P/Q/R/F" in names(fs)
    history.undo(bid, opts(fs))
    assert names(fs) == before and inodes(fs) == b_inodes


def test_refusals_for_interrupted_and_rollback_batches():
    fs = fake(["a", "b", "c"])
    plan = plan_fake(fs, pairs={"a": "a2", "b": "b2"})
    faults.install([Fault("before_rename", "errno:EIO", op=2)])
    rep = run_fake(fs, plan)
    faults.clear()
    assert rep.state == "rolled_back"
    with pytest.raises(history.UndoRefused, match="automatic rollback"):
        history.undo(rep.rollback_batch_id, opts(fs))
    with pytest.raises(history.UndoRefused, match="nothing to undo"):
        history.undo(plan.batch_id, opts(fs))
    plan2 = plan_fake(fs, pairs={"c": "c2"})
    faults.install([Fault("after_ok", "crash", op=1)])
    with pytest.raises(SimulatedCrash):
        run_fake(fs, plan2)
    faults.clear()
    with pytest.raises(history.UndoRefused, match="interrupted"):
        history.undo(plan2.batch_id, opts(fs))


def test_undo_of_a_stopped_batch_restores_the_part_that_was_done():
    fs = fake(["a", "b", "c"])
    before = names(fs)
    plan = plan_fake(fs, pairs={"a": "a2", "b": "b2", "c": "c2"})
    faults.install([Fault("before_rename", "errno:EIO", op=3)])
    rep = run_fake(fs, plan, on_error="stop")
    faults.clear()
    assert rep.state == "stopped"
    history.undo(plan.batch_id, opts(fs))
    assert names(fs) == before


def test_crash_during_undo_is_recovered():
    fs = fake(["a", "b", "c"])
    before, b_inodes = names(fs), inodes(fs)
    bid = done(fs, pairs={"a": "b", "b": "c", "c": "a"})
    faults.install([Fault("after_ok", "crash", op=2, phase="undo")])
    with pytest.raises(SimulatedCrash):
        history.undo(bid, opts(fs))
    faults.clear()
    fams = recovery.unresolved_families()
    assert len(fams) == 1 and fams[0].root.kind == "undo" and fams[0].root.parent == bid
    recovery.resolve(fams[0], "finish", opts(fs))       # finish the undo
    assert names(fs) == before and inodes(fs) == b_inodes
    with pytest.raises(history.UndoRefused, match="already undone"):
        history.undo(bid, opts(fs))


# --- retention ------------------------------------------------------------------------------------


def test_prune_keeps_recent_and_unresolved():
    fs = fake([f"f{i}" for i in range(6)])
    ids = [done(fs, pairs={f"f{i}": f"g{i}"}) for i in range(4)]
    plan = plan_fake(fs, pairs={"f5": "g5"})
    faults.install([Fault("after_ok", "crash", op=1)])
    with pytest.raises(SimulatedCrash):
        run_fake(fs, plan)
    faults.clear()
    jdir = journal.journal_dir()
    other = os.path.join(jdir, b"notes.txt")
    open(other, "wb").write(b"not ours")
    assert history.prune(now=time.time() + 10 * 86400) == []           # all recent
    removed = history.prune(now=time.time() + 100 * 86400, keep=2)
    assert set(removed) == set(ids[:3])                                # the 2 newest kept: ids[3] + the crashed one
    assert os.path.exists(journal.journal_path(plan.batch_id))
    assert os.path.exists(other)
    assert history.prune(now=time.time() + 100 * 86400, keep=0) == [ids[3]]   # unresolved never pruned


# --- real folders, fresh process ------------------------------------------------------------------------


def test_undo_from_a_fresh_process_on_real_folders(realdir):
    for n in ("a", "b", "c"):
        (realdir / n).write_bytes(n.encode())
    (realdir / "sub").mkdir()
    (realdir / "sub" / "x").write_bytes(b"x")
    before = real_tree(realdir)
    from batch_name_edit.engine.executor import execute
    plan = plan_real(realdir, pairs={"a": "b", "b": "c", "c": "a", "sub": "SUB"})
    assert execute(plan).state == "complete"
    code = ("import sys; from batch_name_edit.engine import history; "
            f"r = history.undo({plan.batch_id!r}); sys.exit(r.exit_code)")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert real_tree(realdir) == before


def test_undo_back_to_a_name_whose_other_spelling_coexisted():
    """Found by P4: on a case-insensitive but normalisation-sensitive filesystem (NTFS-like)
    'é' (NFC) and 'é' (NFD) coexist. Renaming one away and undoing must not call the other
    one "in the way": the journal records that they shared the key before (old_peers)."""
    from batch_name_edit.engine import fakefs as F
    nfc, nfd = "\u00e9".encode(), "e\u0301".encode()
    fs = fake([nfc, nfd], fold=F.lower_fold)
    before, b_inodes = names(fs), inodes(fs)
    bid = done(fs, pairs={nfd: b"a"})
    jd = journal.read(journal.journal_path(bid))
    assert jd.of("item")[0]["old_peers_b64"]
    history.undo(bid, opts(fs))
    assert names(fs) == before and inodes(fs) == b_inodes
    history.undo(history.undone_by(bid, recovery.load_all()), opts(fs))   # redo: nfd -> a
    fs.make_file(b"/t/E\xcc\x81", content=b"new stranger")    # a spelling that was NOT there before
    with pytest.raises(history.UndoRefused, match="in the way"):
        history.undo(bid, opts(fs))


def test_undo_is_blocked_while_another_batch_is_unresolved():
    fs = fake(["a", "x"])
    bid = done(fs, pairs={"a": "a1"})
    plan = plan_fake(fs, pairs={"x": "x1"})
    faults.install([Fault("before_op_write", "crash", op=1)])
    with pytest.raises(SimulatedCrash):
        run_fake(fs, plan)
    faults.clear()
    rep = history.undo(bid, opts(fs))
    assert rep.state == "blocked" and rep.exit_code == 5 and b"/t/a1" in names(fs)
    recovery.resolve(recovery.unresolved_families()[0], "abandon", opts(fs))
    assert history.undo(bid, opts(fs)).state == "complete"


def test_stranger_sharing_a_key_with_a_batch_item_still_blocks_undo():
    """M6 review: on an NTFS-like folder (exact-name lookups, case-insensitive name keys) a new
    'A.txt' must be reported "in the way" even while a batch item currently holds 'a.txt'."""
    fs = fake(["a.txt", "b"], strip_trailing_dot=True)
    bid = done(fs, pairs={"a.txt": "x", "b": "a.txt"})
    fs.make_file(b"/t/A.txt", content=b"stranger")
    after = names(fs)
    with pytest.raises(history.UndoRefused, match="in the way"):
        history.undo(bid, opts(fs))
    assert names(fs) == after


def test_deleted_journal_of_a_finished_batch_refuses_undo_plainly_and_blocks_nothing():
    fs = fake(["a", "b"])
    bid = done(fs, pairs={"a": "x"})
    os.unlink(journal.journal_path(bid))
    with pytest.raises(recovery.RecoveryError, match="no journal"):
        history.undo(bid, opts(fs))
    assert all(e.batch_id != bid for e in history.entries())
    assert recovery.unresolved_families() == []
    assert done(fs, pairs={"b": "y"})          # later batches are not blocked


def test_rollback_whose_parent_journal_vanished_blocks_nothing(monkeypatch):
    from batch_name_edit.engine import faults as F
    fs = fake(["a", "b", "c", "z"])
    plan = plan_fake(fs, pairs={"a": "b", "b": "c", "c": "a", "z": "zz"})
    before = names(fs)
    orig = F.point

    def point(name, op=None, phase="forward"):
        p = journal.journal_path(plan.batch_id)
        if name == "before_op_write" and op == 4 and phase == "forward" and os.path.exists(p):
            os.unlink(p)
        return orig(name, op, phase)
    monkeypatch.setattr(F, "point", point)
    rep = run_fake(fs, plan)
    monkeypatch.setattr(F, "point", orig)
    assert rep.rollback_batch_id and rep.journal_lost and names(fs) == before
    assert recovery.unresolved_families() == []
    chk = history.check_undo(rep.rollback_batch_id)
    assert chk.refusal and "rollback" in chk.refusal
    assert done(fs, pairs={"z": "q"})
