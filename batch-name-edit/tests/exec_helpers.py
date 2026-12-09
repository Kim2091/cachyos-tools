"""Shared helpers for executor/journal/recovery tests."""
from __future__ import annotations

import os
from collections import Counter

from batch_name_edit.engine import fakefs, scan
from batch_name_edit.engine.executor import ExecOptions, execute
from batch_name_edit.engine.model import Recipe, Step
from batch_name_edit.engine.pipeline import evaluate
from batch_name_edit.engine.planner import build_plan
from batch_name_edit.engine.protected import ProtectedPaths
from batch_name_edit.engine.validate import ValidateOptions, required_acks, validate
from helpers import ctx

VOPTS = ValidateOptions(protected=ProtectedPaths(home=b"/nonexistent-home", user=b"nobody",
                                                 app=(b"/nonexistent-app",)), euid=os.getuid())


def fake(spec, root=b"/t", **kw) -> fakefs.FakeFS:
    """spec: relative paths; a trailing '/' makes a directory. File content = its original path."""
    fs = fakefs.FakeFS(**kw)
    fs.make_dirs(root)
    for f in spec:
        p = root + b"/" + (f if isinstance(f, bytes) else f.encode())
        if p.endswith(b"/"):
            fs.make_dirs(p.rstrip(b"/"))
        else:
            fs.make_dirs(os.path.dirname(p))
            fs.make_file(p, content=p)
    fs.sync_all()
    return fs


def plan_from(snap, steps=(), pairs=None, select=None, root=b"/t", acks=None):
    rec = Recipe(tuple(Step(k, True, p) for k, p in steps))
    c = ctx(pairs={(root + b"/" + (k if isinstance(k, bytes) else k.encode())):
                   (v if isinstance(v, bytes) else v.encode()) for k, v in (pairs or {}).items()})
    sel = tuple(range(len(snap.entries))) if select is None else tuple(select)
    pv = validate(snap, evaluate(snap, rec, c, sel), VOPTS)
    assert not pv.has_errors, [(r.new_text, r.diagnostics) for r in pv.rows if r.diagnostics]
    return build_plan(snap, pv, acks=required_acks(pv) if acks is None else acks)


def plan_fake(fs, steps=(), pairs=None, select=None, root=b"/t", recursive=True):
    return plan_from(fakefs.snapshot_of(fs, root, recursive=recursive), steps, pairs, select, root)


def plan_real(path, steps=(), pairs=None, select=None, recursive=False):
    root = os.path.realpath(os.fsencode(str(path)))
    snap = scan.scan_folder(root, scan.ScanOptions(recursive=recursive, include_hidden=True))
    return plan_from(snap, steps, pairs, select, root)


def run_fake(fs, plan, **kw):
    kw.setdefault("volume_check", lambda fd, v: None)
    return execute(plan, ExecOptions(ops=fs, **kw))


def inodes(fs, root=b"/t") -> Counter:
    """Multiset of (kind, inode, content): unchanged means nothing lost, nothing altered."""
    return Counter((k, ino, c) for _, (k, ino, c) in fs.tree(root).items())


def names(fs, root=b"/t") -> dict[bytes, int]:
    return {p: ino for p, (_, ino, _) in fs.tree(root).items()}


def real_tree(path) -> dict[bytes, tuple[int, bytes]]:
    out = {}
    root = os.fsencode(str(path))
    for dp, dns, fns in os.walk(root):
        for n in dns + fns:
            p = os.path.join(dp, n)
            st = os.lstat(p)
            c = b""
            if os.path.isfile(p) and not os.path.islink(p):
                with open(p, "rb") as f:
                    c = f.read()
            out[os.path.relpath(p, root)] = (st.st_ino, c)
    return out


def report_matches_disk(fs, plan, rep) -> None:
    dirs = {d.d: d for d in plan.dirs}
    items = {it.i: it for it in plan.items}
    for i, res in rep.items.items():
        if res.at is None:
            continue
        it = items[i]
        d = dirs[it.d]
        # the directory may itself have been renamed: look the item up by inode anywhere
        hits = [p for p, (_, ino, _) in fs.tree(b"/").items() if ino == it.ino and os.path.basename(p) == res.at]
        assert hits, f"report says item {it.old!r} is at {res.at!r}, but it is not ({d.path!r})"
