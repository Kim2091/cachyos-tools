"""P1, P3 (errno part) and P6 on FakeFS and on real directories (PLAN §6.2)."""
import errno
import os
import shutil
import tempfile
import uuid

from hypothesis import HealthCheck, assume, event, given, settings
from hypothesis import strategies as st

from batch_name_edit.engine import fakefs, faults, scan
from batch_name_edit.engine.executor import ExecOptions, execute
from batch_name_edit.engine.faults import Fault
from batch_name_edit.engine.model import Recipe
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.planner import build_plan
from batch_name_edit.engine.validate import required_acks, validate
from exec_helpers import VOPTS, inodes, names, report_matches_disk
from helpers import ctx

SET = settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
POOL = [b"a", b"A", b"b", b"c", "é".encode(), "é".encode(), b"x.txt", b"X.TXT", b"y"]
FOLDS = {"sensitive": None, "lower": fakefs.lower_fold,
         "broad": lambda n: __import__("batch_name_edit.engine.fsinfo", fromlist=["x"]).broad_key(os.fsdecode(n))}


@st.composite
def batch(draw):
    fold = draw(st.sampled_from(sorted(FOLDS)))
    fs = fakefs.FakeFS(fold=FOLDS[fold], weak=draw(st.booleans()))
    fs.make_dirs(b"/t")
    seen = set()
    for n in draw(st.lists(st.sampled_from(POOL), min_size=2, max_size=7, unique=True)):
        k = FOLDS[fold](n) if FOLDS[fold] else n
        if k not in seen:
            seen.add(k)
            fs.make_file(b"/t/" + n, content=b"was " + n)
    fs.sync_all()
    snap = fakefs.snapshot_of(fs, b"/t", recursive=False)
    n = len(snap.entries)
    sel = tuple(draw(st.permutations(range(n)))[:draw(st.integers(1, n))])
    perm = draw(st.permutations([snap.entries[i].name for i in sel]))
    targets = {snap.path_of(snap.entries[i]): (draw(st.sampled_from(POOL)) if draw(st.booleans()) else p)
               for i, p in zip(sel, perm)}
    pv = validate(snap, evaluate(snap, Recipe(), ctx(pairs=targets), sel), VOPTS)
    assume(not pv.has_errors and any(r.changed for r in pv.rows))
    return fs, build_plan(snap, pv, acks=required_acks(pv))


def _state(tmp):
    os.environ["XDG_STATE_HOME"] = tmp


@SET
@given(batch(), st.data())
def test_p6_adversary_files_always_survive_in_place(b, data):
    fs, plan = b
    with tempfile.TemporaryDirectory() as tmp:
        _state(tmp)
        before = inodes(fs)
        candidates = sorted({s.to for s in plan.steps} | {it.old for it in plan.items} | {b"zzz"})
        strangers: dict[bytes, bytes] = {}

        def adversary(f, dirfd, old, new):
            if data.draw(st.booleans()):
                name = data.draw(st.sampled_from(candidates))
                if f._lookup(f._walk(b"/t"), name) is None:
                    c = b"STRANGER " + uuid.uuid4().hex.encode()
                    f.make_file(b"/t/" + name, content=c)
                    strangers[b"/t/" + f._stored(name)] = c
        fs.before_rename = adversary
        rep = execute(plan, ExecOptions(ops=fs, volume_check=lambda fd, v: None))
        event(f"{rep.state} with {'' if strangers else 'no '}strangers")
        t = fs.tree(b"/t")
        for p, c in strangers.items():
            assert p in t and t[p][2] == c, f"stranger at {p!r} was moved or overwritten"
        batch_now = inodes(fs) - __import__("collections").Counter(
            (k, ino, c) for _, (k, ino, c) in t.items() if c.startswith(b"STRANGER"))
        assert batch_now == before, "a batch item was lost or altered"
        report_matches_disk(fs, plan, rep)


@SET
@given(batch(), st.integers(1, 12), st.sampled_from([errno.EIO, errno.EACCES, errno.EBUSY, errno.ENOSPC]))
def test_p3_random_errno_then_rollback_equals_original(b, at, code):
    fs, plan = b
    with tempfile.TemporaryDirectory() as tmp:
        _state(tmp)
        before = names(fs)
        calls = [0]

        def inj(op, args):
            if op == "rename":
                calls[0] += 1
                return code if calls[0] == at else None
            return None
        fs.inject = inj
        rep = execute(plan, ExecOptions(ops=fs, volume_check=lambda fd, v: None))
        event(rep.state)
        if rep.state == "complete":
            assert at > len(plan.steps)
        else:
            assert rep.state == "rolled_back" and names(fs) == before


# --- real directories ----------------------------------------------------------------------------

REAL_SET = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
HOME_BASE = os.path.expanduser("~/.cache/batch-name-edit-tests")


@REAL_SET
@given(st.sampled_from(["tmpfs", "home"]),
       st.lists(st.sampled_from([b"a", b"A", b"b", b"c", "é".encode(), "é".encode(), b"x"]),
                min_size=2, max_size=6, unique=True), st.data())
def test_p1_p3_on_real_directories(where, files, data):
    base = None if where == "tmpfs" else HOME_BASE
    if base:
        os.makedirs(base, exist_ok=True)
    root = tempfile.mkdtemp(dir=base)
    state = tempfile.mkdtemp()
    try:
        _state(state)
        r = os.fsencode(root)
        for n in files:
            with open(os.path.join(r, n), "wb") as f:
                f.write(b"was " + n)
        snap = scan.scan_folder(os.path.realpath(r), scan.ScanOptions(include_hidden=True))
        ids = [e.id for e in snap.entries]
        sel = tuple(data.draw(st.permutations(ids)))
        perm = data.draw(st.permutations([snap.entries[i].name for i in sel]))
        targets = {snap.path_of(snap.entries[i]): p for i, p in zip(sel, perm)}
        pv = validate(snap, evaluate(snap, Recipe(), ctx(pairs=targets), sel), VOPTS)
        assume(not pv.has_errors and any(x.changed for x in pv.rows))
        plan = build_plan(snap, pv, acks=required_acks(pv))

        def content():
            out = {}
            for n in os.listdir(r):
                with open(os.path.join(r, n), "rb") as f:
                    out[n] = f.read()
            return out
        before = content()
        fail_at = data.draw(st.integers(0, len(plan.steps)))
        faults.install([Fault("before_rename", "errno:EIO", op=fail_at)] if fail_at else [])
        rep = execute(plan)
        faults.clear()
        after = content()
        assert sorted(after.values()) == sorted(before.values()), "content lost or duplicated"
        if rep.state == "complete":
            want = {pv.rows[k].new_bytes: b"was " + snap.entries[pv.rows[k].entry_id].name for k in range(len(sel))}
            for n, c in want.items():
                assert after[n] == c
        else:
            assert rep.state == "rolled_back" and after == before
    finally:
        faults.clear()
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(state, ignore_errors=True)
