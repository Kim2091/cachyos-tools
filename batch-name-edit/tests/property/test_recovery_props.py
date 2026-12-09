"""P3 (kill part), P4 and the stateful machine (PLAN §6.2, M5).

Example counts: BNE_EXAMPLES (default 200; the CI profile uses 2000, ``make soak`` runs long).
"""
import collections
import atexit
import os
import shutil
import random
import tempfile
import uuid

from hypothesis import HealthCheck, assume, event, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from batch_name_edit.engine import fakefs, faults, history, journal, recovery
from batch_name_edit.engine.executor import ExecOptions, execute
from batch_name_edit.engine.faults import Fault, SimulatedCrash
from batch_name_edit.engine.model import Recipe
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.planner import build_plan
from batch_name_edit.engine.validate import required_acks, validate
from exec_helpers import VOPTS, inodes, names
from fault_batches import power_cut
from helpers import ctx
from test_executor_props import FOLDS, POOL, batch

N = int(os.environ.get("BNE_EXAMPLES", "200"))
SET = settings(max_examples=N, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
CRASH_POINTS = ["before_op_write", "after_op_write", "after_op_sync", "before_rename", "after_rename",
                "after_verify", "after_dir_fsync", "after_ok", "before_state"]


def opts(fs):
    return ExecOptions(ops=fs, volume_check=lambda fd, v: None)


def acks():
    return {history.WEAK_ACK}


_STATE_DIRS: list[str] = []


def _fresh_state():
    # test scratch only: remove the previous example's state folder (thousands otherwise pile up in /tmp)
    while _STATE_DIRS:
        shutil.rmtree(_STATE_DIRS.pop(), ignore_errors=True)
    d = tempfile.mkdtemp(prefix="bne-props-")
    _STATE_DIRS.append(d)
    os.environ["XDG_STATE_HOME"] = d


atexit.register(lambda: [shutil.rmtree(d, ignore_errors=True) for d in _STATE_DIRS])


@SET
@given(batch(), st.data())
def test_p3_kill_at_random_op_then_recover(b, data):
    fs, plan = b
    _fresh_state()
    b_names, b_inodes = names(fs), inodes(fs)
    point = data.draw(st.sampled_from(CRASH_POINTS))
    # forward ops are numbered 1..steps; unwinding continues that numbering; rollback restarts at 1
    phase = data.draw(st.sampled_from(["forward"] * 4 + ["unwind", "rollback"]))
    first = data.draw(st.integers(1, len(plan.steps)))
    hi = {"forward": len(plan.steps), "unwind": first + 3, "rollback": first}[phase]
    op = None if point == "before_state" else data.draw(st.integers(1, max(1, hi)))
    fl = [Fault(point, "crash", op=op, phase=phase)]
    if phase != "forward":
        fl.insert(0, Fault("before_rename", "errno:EIO", op=first, phase="forward"))
    faults.install(fl)
    try:
        rep = execute(plan, opts(fs))
        crashed = False
    except SimulatedCrash:
        crashed = True
    finally:
        faults.clear()
    if not crashed:
        event("the fault did not fire")
        return
    power = data.draw(st.booleans())
    if power:
        power_cut(fs)
    assert inodes(fs) == b_inodes
    fam = recovery.unresolved_families()
    assert len(fam) == 1
    asm = recovery.assess(fam[0], opts(fs))
    event(f"{asm.classification}{' after power cut' if power else ''}")
    assert asm.classification in ("untouched", "consistent", "done"), asm.reasons
    action = data.draw(st.sampled_from(["undo", "finish"]))
    if asm.classification == "untouched":
        action = "abandon"
    recovery.resolve(fam[0], action, opts(fs))
    assert inodes(fs) == b_inodes
    if action == "finish":
        want = {it.ino: it.new for it in plan.items}
        for p, ino in names(fs).items():
            if ino in want:
                assert os.path.basename(p) == want[ino] or _shared(plan, ino)
    else:
        assert names(fs) == b_names
    assert recovery.unresolved_families() == []


def _shared(plan, ino):
    return sum(1 for it in plan.items if it.ino == ino) > 1


@SET
@given(batch(), st.data())
def test_p4_undo_restores_or_refuses(b, data):
    fs, plan = b
    _fresh_state()
    b_names, b_inodes = names(fs), inodes(fs)
    assert execute(plan, opts(fs)).state == "complete"
    by_new = {it.new: it for it in plan.items}
    changed: set[int] = set()
    strangers: dict[bytes, bytes] = {}
    for _ in range(data.draw(st.integers(0, 2))):
        kind = data.draw(st.sampled_from(["touch", "stranger", "away"]))
        it = data.draw(st.sampled_from(plan.items))
        t = fs.tree(b"/t")
        if kind == "touch" and b"/t/" + it.new in t:
            fs.nodes[t[b"/t/" + it.new][1]].mtime_ns += 1
            changed.add(it.i)
        elif kind == "stranger" and fs._lookup(fs._walk(b"/t"), it.old) is None:
            c = b"STRANGER " + uuid.uuid4().hex.encode()
            fs.make_file(b"/t/" + it.old, content=c)
            strangers[b"/t/" + fs._stored(it.old)] = c
        elif kind == "away" and b"/t/" + it.new in t:
            fd = fs.open_dir(b"/t")
            fs.rename_noreplace(fd, it.new, b"moved-away-" + uuid.uuid4().hex[:6].encode())
            fs.close(fd)
            changed.add(it.i)
    event(f"{len(changed)} changed, {len(strangers)} strangers")
    chk = history.check_undo(plan.batch_id, opts(fs))
    if not changed and not strangers:
        assert chk.ok, (chk.refusal, chk.problems)
        history.undo(plan.batch_id, opts(fs), acks=acks())
        assert names(fs) == b_names and inodes(fs) == b_inodes
        return
    if not chk.ok:
        before = fs.tree(b"/t")
        try:
            history.undo(plan.batch_id, opts(fs), acks=acks())
            raise AssertionError("undo should have refused")
        except history.UndoRefused:
            pass
        assert fs.tree(b"/t") == before, "a refused undo changed something"
        if chk.matching:
            history.undo(plan.batch_id, opts(fs), acks=acks(), only_matching=True)
    else:
        history.undo(plan.batch_id, opts(fs), acks=acks())
    t = fs.tree(b"/t")
    for p, c in strangers.items():
        assert t.get(p, (None, None, None))[2] == c, "a stranger was moved or overwritten"
    # every item is either back at its old name, or untouched by the undo (still at its new name or moved away)
    for it in plan.items:
        at = [p for p, (_, ino, _) in t.items() if ino == it.ino]
        assert at, "an item was lost"


# --- stateful machine ---------------------------------------------------------------------------------


class Machine(RuleBasedStateMachine):
    """Random sequences of batch / undo / redo / crash / power cut / recover / outside change.

    Invariant: every file ever created is present exactly once (per link) with its content;
    strangers never move.
    """

    @initialize(fold=st.sampled_from(sorted(FOLDS)), weak=st.booleans(),
                files=st.lists(st.sampled_from(POOL), min_size=2, max_size=6, unique=True))
    def setup(self, fold, weak, files):
        _fresh_state()
        self.fs = fakefs.FakeFS(fold=FOLDS[fold], weak=weak)
        self.fs.make_dirs(b"/t")
        seen = set()
        for n in files:
            k = FOLDS[fold](n) if FOLDS[fold] else n
            if k not in seen:
                seen.add(k)
                self.fs.make_file(b"/t/" + n, content=b"item " + n)
        self.fs.sync_all()
        self.contents = collections.Counter(c for _, (_, _, c) in self.fs.tree(b"/t").items())
        self.strangers: dict[bytes, bytes] = {}
        self.set_aside = False

    def unresolved(self):
        return recovery.unresolved_families(include_set_aside=False)

    @precondition(lambda self: hasattr(self, "fs"))
    @rule(data=st.data(), crash=st.booleans(), power=st.booleans())
    def batch(self, data, crash, power):
        fs = self.fs
        snap = fakefs.snapshot_of(fs, b"/t", recursive=False)
        ents = [e for e in snap.entries if not e.name.startswith(b"S")]
        assume(ents)
        sel = tuple(e.id for e in ents)
        perm = data.draw(st.permutations([e.name for e in ents]))
        targets = {snap.path_of(e): (data.draw(st.sampled_from(POOL)) if data.draw(st.booleans()) else p)
                   for e, p in zip(ents, perm)}
        pv = validate(snap, evaluate(snap, Recipe(), ctx(pairs=targets), sel), VOPTS)
        if pv.has_errors or not any(r.changed for r in pv.rows):
            return
        plan = build_plan(snap, pv, acks=required_acks(pv))
        o = opts(fs)
        o.refuse_if_unresolved = True
        if crash:
            point = data.draw(st.sampled_from(CRASH_POINTS))
            op = None if point == "before_state" else data.draw(st.integers(1, len(plan.steps) + 1))
            faults.install([Fault(point, "crash", op=op)])
        try:
            rep = execute(plan, o)
            if self.unresolved() and rep.state == "blocked":
                event("blocked by an unresolved batch")
        except SimulatedCrash:
            event("crashed")
            if power:
                power_cut(fs)
        finally:
            faults.clear()

    @precondition(lambda self: hasattr(self, "fs"))
    @rule(data=st.data())
    def undo_or_redo(self, data):
        es = [e for e in history.entries() if e.kind in ("rename", "undo") and e.state not in (None, "set_aside")]
        if not es:
            return
        e = data.draw(st.sampled_from(es))
        chk = history.check_undo(e.batch_id, opts(self.fs))
        if chk.refusal or not chk.to_move:
            return
        before = self.fs.tree(b"/t")
        try:
            rep = history.undo(e.batch_id, opts(self.fs), acks=acks(), only_matching=data.draw(st.booleans()))
            if rep.state == "blocked":
                assert self.unresolved() and self.fs.tree(b"/t") == before
                event("undo blocked by an unresolved batch")
            else:
                event("undo" if e.kind == "rename" else "redo")
        except history.UndoRefused:
            assert self.fs.tree(b"/t") == before

    @precondition(lambda self: hasattr(self, "fs"))
    @rule(data=st.data())
    def recover(self, data):
        fams = recovery.unresolved_families()
        if not fams:
            return
        fam = fams[0]
        asm = recovery.assess(fam, opts(self.fs))
        event(f"recover: {asm.classification}")
        if not self.strangers and not self.set_aside:
            assert asm.classification in ("untouched", "consistent", "done", "abandoned"), asm.reasons
        if asm.classification in ("untouched", "abandoned"):
            recovery.resolve(fam, "abandon", opts(self.fs))
        elif asm.can_undo or asm.can_finish:
            choices = [a for a, ok in (("undo", asm.can_undo), ("finish", asm.can_finish)) if ok]
            recovery.resolve(fam, data.draw(st.sampled_from(choices)), opts(self.fs))
        else:
            recovery.resolve(fam, "set_aside", opts(self.fs))
            self.set_aside = True

    @precondition(lambda self: hasattr(self, "fs"))
    @rule(name=st.sampled_from(POOL))
    def outside_stranger(self, name):
        fs = self.fs
        n = b"S" + name
        if fs._lookup(fs._walk(b"/t"), n) is None:
            c = b"STRANGER " + uuid.uuid4().hex.encode()
            fs.make_file(b"/t/" + n, content=c)
            fs.sync_all()
            self.strangers[b"/t/" + fs._stored(n)] = c

    @precondition(lambda self: hasattr(self, "fs"))
    @invariant()
    def nothing_lost(self):
        t = self.fs.tree(b"/t")
        got = collections.Counter(c for _, (_, _, c) in t.items() if not c.startswith(b"STRANGER"))
        assert got == self.contents, "an item was lost, duplicated or altered"
        for p, c in self.strangers.items():
            assert t.get(p, (None, None, None))[2] == c, "a stranger moved"

    def teardown(self):
        faults.clear()


Machine.TestCase.settings = settings(max_examples=N, stateful_step_count=15, deadline=None,
                                     suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
test_stateful_machine = Machine.TestCase
